"""One trusted command per invocation, with bounded input and output."""

import asyncio
import logging
import shutil
from abc import abstractmethod

from .errors import RunnerCapacityError
from .functions import IsolatedFunction

logger = logging.getLogger(__name__)


class EphemeralFunction(IsolatedFunction):
    """Only deployment code selects the executable. Request data goes to stdin."""

    output_size_limit_bytes: int
    timeout_seconds: int

    @abstractmethod
    def command(self) -> list[str]: ...

    @abstractmethod
    def stdin(self, **params) -> bytes: ...

    @abstractmethod
    def result(self, status: int, stdout: str, stderr: str) -> dict: ...

    @abstractmethod
    def failure(self, reason: str) -> dict: ...


class OutputLimitExceeded(Exception):
    pass


async def write_input(stream, data):
    try:
        stream.write(data)
        await stream.drain()
    except (BrokenPipeError, ConnectionResetError):
        pass
    finally:
        stream.close()


async def read_output(stream, limit):
    data = bytearray()
    while chunk := await stream.read(8192):
        data.extend(chunk)
        if len(data) > limit:
            raise OutputLimitExceeded
    return data.decode(errors="replace")


class EphemeralWorker:
    """Limit simultaneous invocations without serializing a whole group."""

    def __init__(self, slots):
        self.slots = slots

    async def run(self, function, params):
        """Bound runtime separately from the transport and always reap the child."""
        if self.slots.locked():
            raise RunnerCapacityError
        async with self.slots:
            try:
                async with asyncio.timeout(function.timeout_seconds):
                    return await self.execute(function, params)
            except TimeoutError:
                return function.failure("timeout")
            except OutputLimitExceeded:
                return function.failure("output_limit")
            except OSError:
                return function.failure("startup")

    async def execute(self, function, params):
        """Drain both pipes while writing so no stream can stall the others."""
        data = function.stdin(**params)
        command = function.command()
        executable = shutil.which(command[0])
        if not executable:
            raise FileNotFoundError
        process = await asyncio.create_subprocess_exec(
            executable,
            *command[1:],
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={},
        )
        logger.info("Started %s pid=%d", function.group, process.pid)
        limit = function.output_size_limit_bytes
        tasks = [
            asyncio.create_task(write_input(process.stdin, data)),
            asyncio.create_task(read_output(process.stdout, limit)),
            asyncio.create_task(read_output(process.stderr, limit)),
        ]
        try:
            _, stdout, stderr = await asyncio.gather(*tasks)
            status = await process.wait()
            return function.result(status, stdout, stderr)
        finally:
            if process.returncode is None:
                process.kill()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            # A paused pipe can keep wait() pending even after SIGKILL.
            await asyncio.gather(process.stdout.read(), process.stderr.read())
            await process.wait()
            logger.info("Stopped %s pid=%d", function.group, process.pid)
