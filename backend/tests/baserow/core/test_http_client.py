import json
import os
import secrets
import socket
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

import pytest
from loguru import logger
from requests import exceptions as request_exceptions

try:
    from compression import zstd
except ImportError:
    zstd = None

from baserow.core.http_client import (
    RequestDeadline,
    _pending_deadlines,
    _watchdog,
    stream_http_request,
)


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # A client hanging up mid answer is what these tests provoke.
        pass


@contextmanager
def local_server(routes):
    """
    Serves `routes`, a dict of path to handler function, on a free port on
    127.0.0.1. Yields the base URL and the list of (method, path) it was asked
    for, in order.

    A real socket rather than a mock: how long a read blocks is decided inside
    urllib3, and a mock handing over tiny chunks hides exactly that.
    """

    seen = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _route(self):
            seen.append((self.command, self.path))
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            routes[self.path](self)

        do_GET = _route
        do_POST = _route

        def log_message(self, *args):
            pass

    server = _QuietServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", seen
    finally:
        server.shutdown()
        server.server_close()


def answer(body=b"{}", headers=None, status=200):
    def handle(handler):
        handler.send_response(status)
        for key, value in (headers or {}).items():
            handler.send_header(key, value)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    return handle


def redirect(to, delay=0.0, status=302):
    def handle(handler):
        time.sleep(delay)
        handler.send_response(status)
        handler.send_header("Location", to)
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    return handle


def trickle(status=200, headers=None, length=100):
    """A byte every 0.1 seconds, so `length` bytes take `length / 10` seconds."""

    def handle(handler):
        handler.send_response(status)
        for key, value in (headers or {}).items():
            handler.send_header(key, value)
        handler.send_header("Content-Length", str(length))
        handler.end_headers()
        try:
            for _ in range(length):
                handler.wfile.write(b"x")
                handler.wfile.flush()
                time.sleep(0.1)
        except OSError:
            pass

    return handle


def stall(length=10, seconds=10.0):
    """Headers, then nothing at all."""

    def handle(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", str(length))
        handler.end_headers()
        handler.wfile.flush()
        time.sleep(seconds)

    return handle


def chunked(parts):
    def handle(handler):
        handler.send_response(200)
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        for part in parts:
            handler.wfile.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
        handler.wfile.write(b"0\r\n\r\n")

    return handle


def compressed_trickle(encoding, compress):
    """
    A compressed body with no length, so the client reads until the connection
    closes, sent a byte every 0.1 seconds and taking well over 10 seconds.
    """

    body = compress(json.dumps({"title": secrets.token_hex(1024)}).encode())

    def handle(handler):
        handler.send_response(200)
        handler.send_header("Content-Encoding", encoding)
        handler.send_header("Connection", "close")
        handler.end_headers()
        try:
            for byte in body:
                handler.wfile.write(bytes([byte]))
                handler.wfile.flush()
                time.sleep(0.1)
        except OSError:
            pass

    return handle


def header_trickle(length=50, delay=0.2):
    """
    A status line straight to the socket, then one header byte every `delay`
    seconds, so the headers alone take `length * delay` seconds to arrive and
    are never completed.
    """

    def handle(handler):
        handler.wfile.write(b"HTTP/1.1 200 OK\r\n")
        try:
            for _ in range(length):
                handler.wfile.write(b"x")
                handler.wfile.flush()
                time.sleep(delay)
        except OSError:
            pass

    return handle


def test_a_failed_hang_up_does_not_log_the_address():
    class FailingClose(socket.socket):
        # Named like a real socket, so its repr is as short as one: loguru
        # cuts a long repr off before the address it would otherwise show.
        __module__ = "socket"
        __qualname__ = "socket"

        def shutdown(self, how):
            # Left connected: on Linux a shut down socket still names its
            # peer, which macOS forgets as soon as it is shut down.
            pass

        def close(self):
            # Not an `OSError`, which the hang-up shrugs off per socket.
            raise RuntimeError("boom")

    written = []
    sink_id = logger.add(written.append, level="DEBUG", diagnose=True, backtrace=True)
    try:
        with local_server({}) as (base, _):
            host, port = base.removeprefix("http://").split(":")
            connected = socket.create_connection((host, int(port)))
            failing = FailingClose(fileno=os.dup(connected.fileno()))
            request_deadline = RequestDeadline(time.monotonic())
            request_deadline._sockets.append(failing)
            _watchdog.watch(request_deadline)
            for _ in range(50):
                if written:
                    break
                time.sleep(0.1)

            socket.socket.close(failing)
            connected.close()
    finally:
        logger.remove(sink_id)

    logged = "".join(written)
    assert "RuntimeError" in logged
    assert "raddr" not in logged
    assert port not in logged


def test_a_socket_that_fails_to_close_does_not_stop_the_hang_up():
    """
    The sockets after one that fails to close are still shut down, rather than
    left open for as long as the server likes.
    """

    failing = Mock(spec=socket.socket)
    failing.close.side_effect = OSError("boom")
    after = Mock(spec=socket.socket)
    request_deadline = RequestDeadline(time.monotonic())
    request_deadline._sockets.extend([failing, after])

    request_deadline.hang_up()

    after.shutdown.assert_called_once_with(socket.SHUT_RDWR)
    after.close.assert_called_once_with()
    assert request_deadline._sockets == []


def test_stream_socket_timeout_before_watchdog_is_still_a_timeout():
    with local_server({"/": stall(seconds=3)}) as (base, _):
        with (
            patch.object(_watchdog, "watch"),
            pytest.raises(request_exceptions.Timeout),
        ):
            with stream_http_request(
                "GET", base + "/", deadline=time.monotonic() + 0.5, validator=None
            ) as response:
                list(response.iter_content(chunk_size=10))
        assert not _pending_deadlines()


def status_line_trickle(handler):
    try:
        for _ in range(20):
            handler.wfile.write(b"x")
            handler.wfile.flush()
            time.sleep(0.1)
    except OSError:
        pass


@pytest.mark.parametrize("route", [header_trickle(), status_line_trickle])
def test_a_request_the_watchdog_hangs_up_on_keeps_its_request(route):
    with local_server({"/": route}) as (base, _):
        with pytest.raises(request_exceptions.Timeout) as error:
            with stream_http_request(
                "POST",
                base + "/",
                deadline=time.monotonic() + 0.5,
                validator=None,
                json={"a": 1},
            ):
                pass
    assert error.value.request.method == "POST"
    assert error.value.request.body == b'{"a": 1}'


def test_stream_deadline_does_not_accept_a_watchdog_shutdown_as_eof():
    def no_length(handler):
        handler.send_response(200)
        handler.send_header("Connection", "close")
        handler.end_headers()
        for _ in range(30):
            handler.wfile.write(b"x")
            handler.wfile.flush()
            time.sleep(0.1)

    with local_server({"/": no_length}) as (base, _):
        with pytest.raises(request_exceptions.Timeout):
            with stream_http_request(
                "GET",
                base + "/",
                deadline=time.monotonic() + 0.5,
                validator=None,
            ) as response:
                list(response.iter_content(chunk_size=100))
        assert not _pending_deadlines()
