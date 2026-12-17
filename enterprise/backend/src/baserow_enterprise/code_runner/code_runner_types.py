import json
import os
import selectors
import subprocess  # nosec
import time
from typing import Any

from django.conf import settings

from baserow.core.code_runner.exceptions import (
    CodeRunnerExecutionError,
    CodeRunnerImproperlyConfigured,
    CodeRunnerResultError,
)
from baserow.core.code_runner.registries import (
    CodeRunnerType,
)
from baserow.core.isolated_functions.registries import isolated_function_registry
from baserow_isolated_runner.protocol import RunnerError

from .isolated_functions import QuickJSFunction, QuickJSRuntime

_MSGPACK_MIN_INTEGER = -(2**63)
_MSGPACK_MAX_INTEGER = 2**64 - 1


class WasmtimeQuickJSCodeRunnerType(QuickJSRuntime, CodeRunnerType):
    """
    Runs user JavaScript in a QuickJS WASI module launched by wasmtime.
    """

    type = "wasmtime_quickjs"

    def __init__(
        self,
        wasmtime_executable: str | None = None,
        quickjs_wasm_path: str | None = None,
        timeout_seconds: int | None = None,
        memory_limit_bytes: int | None = None,
        fuel_limit: int | None = None,
        output_size_limit_bytes: int | None = None,
    ):
        self.wasmtime_executable = wasmtime_executable or getattr(
            settings,
            "ENTERPRISE_CODE_RUNNER_WASMTIME_EXECUTABLE",
            "wasmtime",
        )
        self.quickjs_wasm_path = quickjs_wasm_path or getattr(
            settings,
            "ENTERPRISE_CODE_RUNNER_QUICKJS_WASM_PATH",
            "",
        )
        self.timeout_seconds = timeout_seconds or getattr(
            settings,
            "ENTERPRISE_CODE_RUNNER_TIMEOUT_SECONDS",
            5,
        )
        self.memory_limit_bytes = memory_limit_bytes or getattr(
            settings,
            "ENTERPRISE_CODE_RUNNER_MEMORY_LIMIT_BYTES",
            16 * 1024 * 1024,
        )
        self.fuel_limit = (
            fuel_limit
            if fuel_limit is not None
            else getattr(settings, "ENTERPRISE_CODE_RUNNER_FUEL_LIMIT", 1_000_000_000)
        )
        self.output_size_limit_bytes = (
            output_size_limit_bytes or self.output_size_limit_bytes
        )

    def run(self, context_data: dict[str, Any], code: str) -> dict[str, Any]:
        """Keep validation and service errors identical for both execution modes."""
        if isolated_function_registry.socket_for(QuickJSFunction) is not None:
            try:
                reply = QuickJSFunction.run(context=context_data, code=code)
            except RunnerError:
                raise CodeRunnerExecutionError(
                    "The isolated code runner failed."
                ) from None
            if reply["error"]:
                raise CodeRunnerExecutionError(reply["error"])
            stdout = reply["stdout"]
        else:
            if not self.quickjs_wasm_path:
                raise CodeRunnerImproperlyConfigured(
                    "The QuickJS WASM runtime path is not configured."
                )
            stdout = self._run_process(context_data, code).stdout

        try:
            payload = json.loads(stdout)
            if not isinstance(payload, dict):
                raise ValueError
        except (ValueError, RecursionError) as exc:
            raise CodeRunnerExecutionError(
                "The code returned an invalid response."
            ) from exc

        if "error" in payload:
            raise CodeRunnerExecutionError(f"Code execution failed: {payload['error']}")

        result = payload.get("result")
        if not isinstance(result, dict):
            raise CodeRunnerResultError("The code must return an object.")

        self._validate_result(result)

        return result

    def _validate_result(self, value: Any) -> None:
        """
        Validate that the returned JSON value can be sent through Channels Redis.

        Channels Redis serializes websocket payloads with msgpack. Python can
        parse JSON integers with arbitrary precision, but msgpack can only
        encode integers in the 64-bit signed/unsigned range.
        """

        if isinstance(value, bool):
            return

        if isinstance(value, int):
            if value < _MSGPACK_MIN_INTEGER or value > _MSGPACK_MAX_INTEGER:
                raise CodeRunnerResultError(
                    "The code returned an integer outside the supported range."
                )
            return

        if isinstance(value, dict):
            for child_value in value.values():
                self._validate_result(child_value)
            return

        if isinstance(value, list):
            for child_value in value:
                self._validate_result(child_value)

    def _run_process(
        self, context_data: dict[str, Any], code: str
    ) -> subprocess.CompletedProcess:
        command = self.command()
        # We send the context data and the code through STDIN to the js process
        payload = json.dumps({"context": context_data, "code": code})

        try:
            completed_process = self._communicate_with_output_limit(command, payload)
        except subprocess.TimeoutExpired as exc:
            raise CodeRunnerExecutionError("The code timed out.") from exc
        except subprocess.CalledProcessError as exc:
            message = exc.stderr.strip() or exc.stdout.strip() or str(exc)
            raise CodeRunnerExecutionError(
                self._format_process_error_message(message)
            ) from exc
        except OSError as exc:
            raise CodeRunnerExecutionError(
                self._format_process_error_message(str(exc))
            ) from exc

        if completed_process.returncode != 0:
            message = (
                completed_process.stderr.strip()
                or completed_process.stdout.strip()
                or f"Command returned non-zero exit status {completed_process.returncode}."
            )
            raise CodeRunnerExecutionError(self._format_process_error_message(message))

        return completed_process

    def _communicate_with_output_limit(
        self, command: list[str], payload: str
    ) -> subprocess.CompletedProcess:
        """
        Run the code runner command with the given stdin payload.

        This intentionally avoids subprocess.communicate() so stdout and stderr can
        be read incrementally by _read_bounded_process_output(), enforcing both the
        execution timeout and per-stream output size limit while the process is
        still running. If setup, writing, reading, or waiting fails, the child
        process is killed before the original exception is re-raised.
        """

        process = subprocess.Popen(  # noqa: S603
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        try:
            deadline = time.monotonic() + self.timeout_seconds

            self._write_process_input(process, payload, deadline)
            stdout, stderr = self._read_bounded_process_output(process, deadline)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(process.args, self.timeout_seconds)

            return subprocess.CompletedProcess(
                command,
                process.wait(timeout=remaining),
                stdout=stdout.decode(errors="replace"),
                stderr=stderr.decode(errors="replace"),
            )
        except Exception:
            if process.poll() is None:
                process.kill()
                process.wait()
            raise

    def _write_process_input(
        self, process: subprocess.Popen, payload: str, deadline: float
    ) -> None:
        """
        Write stdin without allowing a full stdin pipe to bypass the timeout.
        """

        if process.stdin is None:
            raise CodeRunnerExecutionError("The code stdin pipe was not created.")

        selector = selectors.DefaultSelector()
        stdin_fd = process.stdin.fileno()
        os.set_blocking(stdin_fd, False)
        selector.register(process.stdin, selectors.EVENT_WRITE)

        data = payload.encode()
        written = 0

        try:
            while written < len(data):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(process.args, self.timeout_seconds)

                for _, _ in selector.select(timeout=remaining):
                    try:
                        written += os.write(stdin_fd, data[written:])
                    except BlockingIOError:
                        continue
                    except BrokenPipeError:
                        return
        finally:
            selector.unregister(process.stdin)
            try:
                process.stdin.close()
            except BrokenPipeError:
                pass

    def _read_bounded_process_output(
        self, process: subprocess.Popen, deadline: float
    ) -> tuple[bytes, bytes]:
        """
        Read stdout and stderr from a running process without blocking indefinitely.

        Both streams are switched to nonblocking mode and monitored together so a
        full stderr pipe cannot block stdout, or vice versa. Reading continues
        until both streams close, the configured timeout expires, or either stream
        exceeds the configured output size limit.
        """

        if process.stdout is None or process.stderr is None:
            raise CodeRunnerExecutionError("The code output pipes were not created.")

        selector = selectors.DefaultSelector()
        streams = {
            process.stdout: bytearray(),
            process.stderr: bytearray(),
        }

        for stream in streams:
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ)

        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(process.args, self.timeout_seconds)

            for key, _ in selector.select(timeout=remaining):
                stream = key.fileobj
                chunk = stream.read(8192)
                if not chunk:
                    selector.unregister(stream)
                    continue

                output = streams[stream]
                output.extend(chunk)
                if len(output) > self.output_size_limit_bytes:
                    raise CodeRunnerExecutionError("The code produced too much output.")

        return bytes(streams[process.stdout]), bytes(streams[process.stderr])
