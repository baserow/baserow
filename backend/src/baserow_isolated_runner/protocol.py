"""One length-prefixed JSON object per exchange, with a single wall time budget."""

import json
import os
import stat
import time
from pathlib import Path

from .errors import (
    RemoteExecutionError,
    RunnerProtocolError,
    error_reply,
    validate_error,
)
from .errors import RunnerError as RunnerError

MAX_BYTES = 65536
CALL_TIMEOUT = 5


def private_path(path):
    path = Path(path)
    parent = path.parent.stat()
    if (
        not path.is_absolute()
        or parent.st_uid != os.geteuid()
        or stat.S_IMODE(parent.st_mode) != 0o700
    ):
        raise ValueError("Expected an absolute path in a private directory")
    return str(path)


def remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


def encode(value, max_bytes=MAX_BYTES):
    payload = json.dumps(value, allow_nan=False).encode()
    if len(payload) > max_bytes:
        raise ValueError
    return payload


def frame(value, max_bytes=MAX_BYTES):
    payload = encode(value, max_bytes)
    return len(payload).to_bytes(4) + payload


def send(conn, value, deadline, max_bytes=MAX_BYTES):
    data = frame(value, max_bytes)
    conn.settimeout(remaining(deadline))
    conn.sendall(data)


def read_exact(conn, size, deadline):
    """Use one deadline even for a peer that trickles individual bytes."""
    data = bytearray()
    while len(data) < size:
        conn.settimeout(remaining(deadline))
        chunk = conn.recv(size - len(data))
        if not chunk:
            if data:
                raise RunnerProtocolError
            raise ConnectionError
        data.extend(chunk)
    return data


def frame_size(header, max_bytes=MAX_BYTES):
    size = int.from_bytes(header)
    if size > max_bytes:
        raise ValueError
    return size


def decode(payload):
    value = json.loads(payload)
    if not isinstance(value, dict):
        raise ValueError
    return value


def receive(conn, deadline, max_bytes=MAX_BYTES):
    size = frame_size(read_exact(conn, 4, deadline), max_bytes)
    try:
        return decode(read_exact(conn, size, deadline))
    except ConnectionError:
        raise RunnerProtocolError from None


async def receive_async(reader, max_bytes=MAX_BYTES):
    size = frame_size(await reader.readexactly(4), max_bytes)
    return decode(await reader.readexactly(size))


async def send_async(writer, value, max_bytes=MAX_BYTES):
    writer.write(frame(value, max_bytes))
    await writer.drain()


def execute(function, params, *, propagate=()):
    """Keep control-flow exceptions local and serialize adapter errors only."""
    try:
        return {"result": function().execute(**params)}
    except propagate:
        raise
    except Exception as exc:
        return error_reply(function, exc)


def validate_reply(reply, function=None):
    if set(reply) == {"error"}:
        validate_error(reply["error"], function)
    elif set(reply) != {"result"} or not isinstance(reply["result"], dict):
        raise ValueError
    elif function is not None:
        function.validate(reply["result"], function.outputs)


def unpack(reply, function=None):
    try:
        validate_reply(reply, function)
    except (ValueError, TypeError):
        raise RunnerProtocolError from None
    if "error" in reply:
        raise RemoteExecutionError(reply["error"])
    return reply["result"]


def call_inline(function, params, *, propagate=()):
    """Keep the socket protocol's JSON types, size limits and copy semantics."""
    request = json.loads(
        encode({"function": function.type, "params": params}, function.max_bytes)
    )
    function.validate(request["params"], function.inputs)
    reply = execute(function, request["params"], propagate=propagate)
    return unpack(json.loads(encode(reply, function.max_bytes)), function)


def call(path, function, params, *, max_bytes=MAX_BYTES, timeout=CALL_TIMEOUT):
    """Run one offline function. Never retry an interrupted exchange."""
    from .transports import UnixSocketTransport

    reply = UnixSocketTransport(path).exchange(
        {"function": function, "params": params}, max_bytes=max_bytes, timeout=timeout
    )
    return unpack(reply)
