"""Isolated runner. Only deployment code can select executable modules."""

import argparse
import asyncio
import fcntl
import json
import logging
import os
import signal
import socket
import subprocess  # noqa: S404
import sys
from pathlib import Path

from .ephemeral import EphemeralFunction, EphemeralWorker
from .errors import (
    RunnerCapacityError,
    RunnerConnectionError,
    RunnerError,
    RunnerProtocolError,
    RunnerTimeoutError,
    RunnerWorkerError,
    error_reply,
)
from .functions import load_functions, manifest
from .protocol import (
    CALL_TIMEOUT,
    MAX_BYTES,
    decode,
    frame,
    frame_size,
    private_path,
    receive_async,
    send_async,
    validate_reply,
)
from .transports import ALPN, VERSION, TLSConfig, parse_endpoint, transport_for

MAX_CLIENTS = 16
MAX_PROCESSES = 4
logger = logging.getLogger(__name__)


def module_environment():
    """Use installed packages and explicit source roots, never the working directory."""
    paths = os.environ.get("PYTHONPATH", "").split(os.pathsep)
    return {
        "PYTHONPATH": os.pathsep.join(path for path in paths if os.path.isabs(path))
    }


class PersistentWorker:
    def __init__(self, name, slots):
        self.name = name
        self.functions = {}
        self.slots = slots
        self.lock = asyncio.Lock()
        self.process = None
        self.writer = None
        self.idle_task = None

    async def start(self):
        """Start a clean interpreter with the group allowlist and a private socket."""
        if self.slots.locked():
            raise RunnerCapacityError
        await self.slots.acquire()
        try:
            parent, child = socket.socketpair()
            with child:
                self.reader, self.writer = await asyncio.open_unix_connection(
                    sock=parent
                )
                self.process = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-P",
                    "-m",
                    "baserow_isolated_runner.worker",
                    json.dumps(manifest(self.functions)),
                    stdin=child,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=module_environment(),
                )
        except (Exception, asyncio.CancelledError):
            if self.writer is not None:
                self.writer.close()
            self.slots.release()
            raise
        self.exited = asyncio.create_task(self.process.wait())
        logger.info("Started %s pid=%d", self.name, self.process.pid)

    async def stop(self):
        """Release the worker slot only after the child exits."""
        if self.idle_task is not None:
            self.idle_task.cancel()
            self.idle_task = None
        if self.process is not None:
            self.writer.close()
            if self.process.returncode is None:
                self.process.kill()
            await asyncio.shield(self.exited)
            logger.info("Stopped %s pid=%d", self.name, self.process.pid)
            self.process = None
            self.writer = None
            self.slots.release()

    async def reap(self, idle):
        """Wait for an idle child to exit or reach its idle deadline."""
        # Reuse one process waiter across calls, even when the idle timer resets.
        await asyncio.wait({self.exited}, timeout=idle)
        async with self.lock:
            self.idle_task = None
            await self.stop()

    async def run(self, request, idle):
        """Discard interrupted exchanges, but leave the lock owner alone on queue timeout."""
        async with self.lock:
            if self.idle_task is not None:
                self.idle_task.cancel()
                self.idle_task = None
            try:
                if self.process and self.process.returncode is not None:
                    await self.stop()
                if self.process is None:
                    await self.start()
                limit = self.functions[request["function"]].max_bytes
                await send_async(self.writer, request, limit)
                reply = await receive_async(self.reader, limit)
                validate_reply(reply, self.functions[request["function"]])
                self.idle_task = asyncio.create_task(self.reap(idle))
                return reply
            except (Exception, asyncio.CancelledError):
                await self.stop()
                raise

    async def close(self):
        async with self.lock:
            await self.stop()


class IsolatedRunner:
    def __init__(self, functions, idle=60):
        self.idle = idle
        self.stopping = asyncio.Event()
        self.clients = set()
        slots = asyncio.BoundedSemaphore(MAX_PROCESSES)
        self.functions = functions
        self.workers = {}
        self.ephemeral = EphemeralWorker(slots)
        self.max_bytes = max(
            (f.max_bytes for f in functions.values()), default=MAX_BYTES
        )
        for name, function in functions.items():
            if not issubclass(function, EphemeralFunction):
                group = function.group
                if group not in self.workers:
                    self.workers[group] = PersistentWorker(group, slots)
                self.workers[group].functions[name] = function

    def accept(self, reader, writer):
        """Reserve capacity before scheduling any request work."""
        tls = writer.get_extra_info("ssl_object")
        if tls is not None and tls.selected_alpn_protocol() != ALPN:
            writer.close()
            return
        if self.stopping.is_set():
            self.reject(writer, RunnerConnectionError)
            return
        if len(self.clients) >= MAX_CLIENTS:
            self.reject(writer, RunnerCapacityError)
            return
        started = asyncio.get_running_loop().time()
        task = asyncio.create_task(self.handle(reader, writer, started))
        self.clients.add(task)
        task.add_done_callback(self.clients.discard)

    @staticmethod
    def reject(writer, error):
        """Return a fixed code without scheduling more tasks during overload."""
        logger.warning("Isolated runner failure (%s)", error.code)
        writer.write(frame({"runner_error": error.code}))
        writer.close()

    async def handle(self, reader, writer, started):
        """Apply one deadline to the request, group queue, cold start and reply."""
        request = None
        responding = False
        try:
            async with asyncio.timeout_at(started + CALL_TIMEOUT) as budget:
                size = frame_size(await reader.readexactly(4), self.max_bytes)
                request = decode(await reader.readexactly(size))
                if (
                    set(request) == {"health"}
                    and type(request["health"]) is int
                    and request["health"] == VERSION
                ):
                    reply, limit = {"version": VERSION}, MAX_BYTES
                else:
                    reply, limit = await self.dispatch(request, size, budget, started)
                responding = True
                await send_async(writer, reply, limit)
                writer.close()
                await writer.wait_closed()
                return
        except RunnerCapacityError:
            error = RunnerCapacityError
        except TimeoutError:
            error = RunnerTimeoutError
        except (OSError, EOFError):
            if request is None:
                writer.transport.abort()
                return
            error = RunnerWorkerError
        except asyncio.CancelledError:
            writer.transport.abort()
            raise
        except (KeyError, TypeError, ValueError, RecursionError):
            error = RunnerProtocolError

        # Never append an error frame after a partial reply.
        if responding or writer.is_closing():
            writer.transport.abort()
        else:
            self.reject(writer, error)

    async def dispatch(self, request, size, budget, started):
        """Validate the request before assigning a process or extending its deadline."""
        if set(request) != {"function", "params"} or not isinstance(
            request["params"], dict
        ):
            raise ValueError
        function = self.functions[request["function"]]
        if size > function.max_bytes:
            raise ValueError
        function.validate(request["params"], function.inputs)
        if issubclass(function, EphemeralFunction):
            try:
                adapter = function()
                budget.reschedule(started + adapter.call_timeout)
                result = await self.ephemeral.run(adapter, request["params"])
                reply = {"result": result}
            except RunnerCapacityError:
                raise
            except Exception as exc:
                reply = error_reply(function, exc)
            validate_reply(reply, function)
        else:
            reply = await self.workers[function.group].run(request, self.idle)
        return reply, function.max_bytes

    async def listen_tls(self, host, port, tls):
        """Only authenticated TLS clients can reach the request handler."""
        return await asyncio.start_server(
            self.accept,
            host,
            port,
            ssl=tls.context(server=True),
            ssl_handshake_timeout=CALL_TIMEOUT,
            ssl_shutdown_timeout=1,
            backlog=MAX_CLIENTS,
        )

    async def serve(self, path):
        """Lock before stale socket cleanup. Drain bounded calls before reaping."""
        path = Path(private_path(path))
        with open(str(path) + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            listener = await asyncio.start_unix_server(
                self.accept, path=path, backlog=MAX_CLIENTS, start_serving=False
            )
            await self.run_listener(listener, path)

    async def run_listener(self, listener, path=None):
        """Stop accepting requests before draining calls and reaping workers."""
        try:
            if path is not None:
                os.chmod(path, 0o600)
                await listener.start_serving()
            await self.stopping.wait()
        finally:
            self.stopping.set()
            listener.close()
            await asyncio.gather(*self.clients)
            await listener.wait_closed()
            await asyncio.gather(*(worker.close() for worker in self.workers.values()))


def discover_functions():
    """Release Django and Celery memory before opening the client socket."""
    env = module_environment()
    for name in (
        "BASEROW_OSS_ONLY",
        "BASEROW_PLUGIN_DIR",
        "FEATURE_FLAGS",
        "BASEROW_ENTERPRISE_CODE_RUNNER_DEFAULT_TYPE",
    ):
        if name in os.environ:
            env[name] = os.environ[name]
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-P", "-m", "baserow_isolated_runner.discovery"],
        env=env,
        check=True,
        stdout=subprocess.PIPE,
        timeout=60,
    )
    return load_functions(json.loads(result.stdout))


def main():
    """Start the runner in the foreground for a process manager."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "endpoint", help="Absolute socket path, unix:///path or tls://host:port"
    )
    parser.add_argument(
        "--check", action="store_true", help="Probe a running supervisor and exit"
    )
    parser.add_argument("--idle", type=int, default=60, help="Idle lifetime in seconds")
    parser.add_argument(
        "--workers", choices=("all", "persistent", "ephemeral"), default="all"
    )
    args = parser.parse_args()
    if args.idle < 1:
        parser.error("--idle must be positive")
    logging.basicConfig(level=logging.INFO)
    url = "unix://" + args.endpoint if args.endpoint.startswith("/") else args.endpoint
    tls = TLSConfig.from_environment()
    try:
        endpoint = parse_endpoint(url)
        if endpoint.scheme == "inline":
            parser.error("A supervisor requires a Unix or TLS endpoint")
        if args.check:
            transport_for(url, tls).check()
            return
    except (ValueError, OSError, RunnerError) as exc:
        parser.error(str(exc))
    functions = discover_functions()
    if args.workers != "all":
        functions = {
            name: function
            for name, function in functions.items()
            if issubclass(function, EphemeralFunction) == (args.workers == "ephemeral")
        }
    runner = IsolatedRunner(functions, idle=args.idle)
    with asyncio.Runner() as runtime:
        for sig in (signal.SIGTERM, signal.SIGINT):
            runtime.get_loop().add_signal_handler(sig, runner.stopping.set)
        if endpoint.scheme == "tls":
            listener = runtime.run(
                runner.listen_tls(endpoint.hostname, endpoint.port, tls)
            )
            runtime.run(runner.run_listener(listener))
        else:
            runtime.run(runner.serve(endpoint.path))


if __name__ == "__main__":
    main()
