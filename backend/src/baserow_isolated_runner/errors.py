"""Bounded JSON diagnostics for exceptions raised by registered functions."""

import os
import re
from collections import deque

MAX_FRAMES = 12
DEFAULT_MESSAGE = "Isolated function failed"
NAME = re.compile(r"[a-zA-Z0-9_.<>-]{1,128}")


class RunnerError(Exception):
    """The function failed before any external request was made."""


class RunnerInfrastructureError(RunnerError):
    """Stable failure category with no input or operating system details."""

    code: str

    def __init__(self):
        super().__init__(f"Isolated runner failure ({self.code})")


class RunnerConnectionError(RunnerInfrastructureError):
    code = "connection"


class RunnerTLSError(RunnerInfrastructureError):
    code = "tls"


class RunnerCapacityError(RunnerInfrastructureError):
    code = "capacity"


class RunnerTimeoutError(RunnerInfrastructureError):
    code = "timeout"


class RunnerProtocolError(RunnerInfrastructureError):
    code = "protocol"


class RunnerWorkerError(RunnerInfrastructureError):
    code = "worker"


# Only the supervisor can send these codes. Never resolve a class from the wire.
SUPERVISOR_ERRORS = {
    cls.code: cls
    for cls in (
        RunnerCapacityError,
        RunnerTimeoutError,
        RunnerProtocolError,
        RunnerWorkerError,
        RunnerConnectionError,
    )
}


class RemoteExecutionError(RunnerError):
    """A function failed with a sanitized diagnostic, locally or remotely."""

    def __init__(self, diagnostic):
        self.diagnostic = diagnostic
        super().__init__(diagnostic["message"])

    def declared_exception(self, function):
        """Only construct a locally declared exception with an approved message."""
        for cls in function.exceptions:
            if (cls.__module__, cls.__qualname__) == (
                self.diagnostic["module"],
                self.diagnostic["type"],
            ):
                try:
                    return cls(self.diagnostic["message"])
                except Exception:
                    # An SDK exception may require more than a message.
                    return None
        return None


def safe_name(name):
    return name if isinstance(name, str) and NAME.fullmatch(name) else "unknown"


def error_reply(function, exc):
    """Copy only code locations, never source, locals, paths or arbitrary text."""
    frames = deque(maxlen=MAX_FRAMES)
    tb = exc.__traceback__
    while tb is not None:
        code = tb.tb_frame.f_code
        frames.append(
            {
                "file": safe_name(os.path.basename(code.co_filename)),
                "function": safe_name(code.co_name),
                "line": tb.tb_lineno,
            }
        )
        tb = tb.tb_next

    message = DEFAULT_MESSAGE
    if (
        len(exc.args) == 1
        and type(exc.args[0]) is str
        and exc.args[0] in function.safe_error_messages
    ):
        message = exc.args[0]
    return {
        "error": {
            "type": safe_name(type(exc).__qualname__),
            "module": safe_name(type(exc).__module__),
            "message": message,
            "traceback": list(frames),
        }
    }


def validate_error(error, function=None):
    """Reject malformed diagnostics before forwarding or reconstructing them."""
    if not isinstance(error, dict) or set(error) != {
        "module",
        "type",
        "message",
        "traceback",
    }:
        raise ValueError
    for name in (error["type"], error["module"]):
        if safe_name(name) != name:
            raise ValueError
    message = error["message"]
    if not isinstance(message, str) or not message.isprintable() or len(message) > 256:
        raise ValueError
    if (
        function is not None
        and message != DEFAULT_MESSAGE
        and message not in function.safe_error_messages
    ):
        raise ValueError
    frames = error["traceback"]
    if not isinstance(frames, list) or len(frames) > MAX_FRAMES:
        raise ValueError
    for frame in frames:
        if (
            not isinstance(frame, dict)
            or set(frame) != {"file", "function", "line"}
            or safe_name(frame["file"]) != frame["file"]
            or safe_name(frame["function"]) != frame["function"]
            or type(frame["line"]) is not int
            or not 0 <= frame["line"] <= 2**31 - 1
        ):
            raise ValueError
