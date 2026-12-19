"""Wasmtime command and guest wrapper shared by local and supervised runs."""

import json
import os
from types import SimpleNamespace

from baserow_enterprise.config.settings.code_runner import configure_code_runner
from baserow_isolated_runner.ephemeral import EphemeralFunction


class QuickJSRuntime:
    output_size_limit_bytes = 1024 * 1024
    fuel_exhausted_error_message = "The code instruction limit was reached."
    memory_or_stack_limit_error_message = (
        "The code exceeded the runtime memory or stack limit."
    )
    wasm_trap_error_message = "The code stopped because of a runtime execution error."

    def command(self):
        """Pass only trusted configuration and the fixed wrapper on the command line."""
        command = [
            self.wasmtime_executable,
            "run",
            "-W",
            f"timeout={self.timeout_seconds}s",  # Limits the execution time
            "-W",
            f"max-memory-size={self.memory_limit_bytes}",  # Limits memory consumption
            "-W",
            "trap-on-grow-failure=true",  # Ensure a proper exception on memory limit
        ]
        # Fuel limit allow a precise number of instruction to be executed
        # Extra security in addition to memory and timeout.
        if self.fuel_limit > 0:
            command.extend(["-W", f"fuel={self.fuel_limit}"])

        command.extend(
            [
                self.quickjs_wasm_path,
                "--std",  # Give access to STD but it's removed in JS code
                "--eval",
                self._runner_source(),
            ]
        )
        return command

    def _format_process_error_message(self, message: str) -> str:
        if self._is_fuel_exhausted_error(message):
            return self.fuel_exhausted_error_message

        if self._is_memory_or_stack_limit_error(message):
            return self.memory_or_stack_limit_error_message

        if self._is_wasm_trap_error(message):
            return self.wasm_trap_error_message

        return self._sanitize_process_error_message(message)

    def _is_fuel_exhausted_error(self, message: str) -> bool:
        return "all fuel consumed" in message.lower()

    def _is_memory_or_stack_limit_error(self, message: str) -> bool:
        lower_message = message.lower()
        return (
            "memory fault at wasm address" in lower_message
            or "out of bounds memory access" in lower_message
        )

    def _is_wasm_trap_error(self, message: str) -> bool:
        return "wasm trap:" in message.lower()

    def _sanitize_process_error_message(self, message: str) -> str:
        """
        Remove configured host paths from runtime errors before exposing them.

        Wasmtime can include the executable and WASM module paths in trap
        messages, for example when fuel is exhausted. Those paths are host
        implementation details and must not be visible to code-runner callers.
        """

        for path in (self.wasmtime_executable, self.quickjs_wasm_path):
            if path and os.path.sep in path:
                message = message.replace(path, os.path.basename(path))
        return message

    def _runner_source(self) -> str:
        """
        Build the JavaScript wrapper that QuickJS evaluates before running
        user-submitted code.

        Security model
        --------------
        The real isolation boundary is Wasmtime + WASI: the guest is launched
        with no --dir, no --env, and no inherit-network/env capabilities, so
        user code has no host I/O surface even with arbitrary JS execution
        inside the guest. Do not weaken those flags on the assumption that the
        scrubbing in this wrapper provides containment — it does not.

        Defense in depth (this wrapper)
        -------------------------------
        qjs --std injects bridge globals (std, os, bjson, print, console,
        scriptArgs, ...) that connect JS to host capabilities. We capture the
        I/O we need into closure-local references and then ``delete`` those
        globals so user code cannot reach them, even after recovering a real
        ``Function`` via tricks like ``(function(){}).constructor``. This is
        safe because this QuickJS build does NOT register std/os/bjson as
        importable modules either (dynamic ``import("std")`` raises
        "could not load module"), so deletion from globalThis is sufficient at
        the JS layer.

        We intentionally do NOT shadow ECMAScript intrinsics such as
        ``Function``, ``eval``, or ``globalThis``: such shadowing is bypassed
        in one line via the constructor-escape trick, and pretending otherwise
        creates a false sense of security. Those intrinsics are harmless on
        their own — they grant no host access without bridge globals.
        """
        return """
const _stdOutPuts = std.out.puts.bind(std.out);
try {
  const _input = JSON.parse(std.in.getline());
  const _createFunction = Function;

  // Delete the qjs --std bridge globals so user code cannot reach host I/O.
  // Wasmtime + WASI is the real isolation boundary; this is defense in
  // depth. Keep this list in sync with what qjs --std injects.
  const _HOST_GLOBALS = [
    "std", "os", "bjson",
    "print", "console",
    "scriptArgs", "execArgv", "argv0",
    "gc", "queueMicrotask", "performance", "navigator",
    "atob", "btoa",
  ];
  for (const _name of _HOST_GLOBALS) {
    delete globalThis[_name];
  }

  const run = _createFunction("context", `
    "use strict";
    ${_input.code}
    if (typeof main !== "function") {
      throw new Error("The code must define a main function.");
    }
    return main(context);
  `);
  const result = run(_input.context);
  _stdOutPuts(JSON.stringify({ result }) + "\\n");
} catch (error) {
  _stdOutPuts(JSON.stringify({ error: String(error && error.message || error) }) + "\\n");
}
""".strip()


class QuickJSFunction(QuickJSRuntime, EphemeralFunction):
    """Start a fresh Wasmtime instance for each JavaScript call."""

    type = "code.wasmtime_quickjs"
    group = "code"
    inputs = {"context": dict, "code": str}
    outputs = {"stdout": str, "error": str}
    # Allow for JSON escaping around a one MiB guest response.
    max_bytes = 3 * 1024 * 1024

    def __init__(self):
        super().__init__()
        config = SimpleNamespace()
        configure_code_runner(config)
        self.wasmtime_executable = config.ENTERPRISE_CODE_RUNNER_WASMTIME_EXECUTABLE
        self.quickjs_wasm_path = config.ENTERPRISE_CODE_RUNNER_QUICKJS_WASM_PATH
        self.timeout_seconds = config.ENTERPRISE_CODE_RUNNER_TIMEOUT_SECONDS
        self.memory_limit_bytes = config.ENTERPRISE_CODE_RUNNER_MEMORY_LIMIT_BYTES
        self.fuel_limit = config.ENTERPRISE_CODE_RUNNER_FUEL_LIMIT
        self.call_timeout = self.timeout_seconds + 2

    def stdin(self, context, code):
        return json.dumps({"context": context, "code": code}).encode()

    def result(self, status, stdout, stderr):
        if status:
            message = (
                stderr.strip()
                or stdout.strip()
                or f"Command returned non-zero exit status {status}."
            )
            return {"error": self._format_process_error_message(message), "stdout": ""}
        return {"error": "", "stdout": stdout}

    def failure(self, reason):
        messages = {
            "timeout": "The code timed out.",
            "output_limit": "The code produced too much output.",
            "startup": "The code runtime could not be started.",
        }
        return {"error": messages[reason], "stdout": ""}

    def execute(self, context, code):
        """Inline calls retain the same one-shot WASI boundary."""
        from .code_runner_types import WasmtimeQuickJSCodeRunnerType

        completed = WasmtimeQuickJSCodeRunnerType()._run_process(context, code)
        return self.result(completed.returncode, completed.stdout, completed.stderr)
