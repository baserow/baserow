import gc
import gzip
import ipaddress
import json
import os
import secrets
import signal
import socket
import threading
import time
import weakref
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

import pytest
import requests
from loguru import logger
from requests import exceptions as request_exceptions
from urllib3.exceptions import SSLError

try:
    from compression import zstd
except ImportError:
    zstd = None

import advocate
import baserow.contrib.integrations.utils as utils_module
from advocate import AddrValidator
from advocate.connection import UnacceptableAddressException
from baserow.contrib.integrations.utils import (
    DEADLINE_WATCHDOG_THREAD_NAME,
    MAX_REDIRECTS,
    _check_redirect_stays_on_host,
    _pending_deadlines,
    _read_body,
    _RequestDeadline,
    _watchdog,
    send_http_request,
    stream_http_request,
)
from baserow.core.services.exceptions import (
    RedirectNotAllowedDispatchException,
    ResponseTooLargeDispatchException,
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


class _Unanswered(socket.socket):
    """
    A socket whose connect waits out whatever timeout it was given and then
    times out, the same as one to an address that drops packets. Patched in
    rather than made with a full listen queue, which some kernels answer with
    a reset instead.
    """

    def connect(self, address):
        time.sleep(self.gettimeout() or 5)
        raise TimeoutError("timed out")


def test_a_body_that_trickles_is_hung_up_on_at_the_deadline(settings):
    """
    A body sent a byte at a time is given up on at the deadline rather than
    once it is complete, ten seconds later.
    """

    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    settings.INTEGRATIONS_HTTP_MAX_RESPONSE_BYTES = 1024 * 1024
    with local_server({"/": trickle(length=100)}) as (base, _):
        started = time.monotonic()
        with pytest.raises(request_exceptions.Timeout):
            send_http_request("GET", base + "/", deadline=started + 1)
        elapsed = time.monotonic() - started

    assert elapsed < 5


def test_a_body_that_stops_arriving_is_reported_as_a_timeout(settings):
    """
    A read timeout comes out as the `Timeout` the service answers with a 504,
    not as urllib3's own error or a `ConnectionError`.
    """

    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    settings.INTEGRATIONS_HTTP_MAX_RESPONSE_BYTES = 1024 * 1024
    with local_server({"/": stall()}) as (base, _):
        started = time.monotonic()
        with pytest.raises(request_exceptions.Timeout):
            send_http_request(
                "GET", base + "/", deadline=started + 5, operation_timeout=0.5
            )
        elapsed = time.monotonic() - started

    # The read timed out on its own, well before the watchdog's deadline.
    assert elapsed < 2


def test_a_body_bigger_than_the_ceiling_is_refused(settings):
    """
    The body is read in chunks so an endpoint cannot decide how much memory
    this worker spends.
    """

    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    settings.INTEGRATIONS_HTTP_MAX_RESPONSE_BYTES = 1024
    with local_server({"/": answer(b"x" * 5000)}) as (base, _):
        with pytest.raises(ResponseTooLargeDispatchException):
            send_http_request("GET", base + "/", deadline=time.monotonic() + 5)


def test_a_compressed_body_is_measured_unpacked(settings):
    """
    A small compressed answer that unpacks into a large one is refused too.
    """

    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    settings.INTEGRATIONS_HTTP_MAX_RESPONSE_BYTES = 1024
    route = answer(gzip.compress(b"x" * 5000), headers={"Content-Encoding": "gzip"})
    with local_server({"/": route}) as (base, _):
        with pytest.raises(ResponseTooLargeDispatchException):
            send_http_request("GET", base + "/", deadline=time.monotonic() + 5)


def test_a_compressed_body_is_read_decoded(settings):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    settings.INTEGRATIONS_HTTP_MAX_RESPONSE_BYTES = 1024 * 1024
    body = json.dumps({"title": "x" * 5000}).encode()
    route = answer(gzip.compress(body), headers={"Content-Encoding": "gzip"})
    with local_server({"/": route}) as (base, _):
        response = send_http_request("GET", base + "/", deadline=time.monotonic() + 5)

    assert response.json() == {"title": "x" * 5000}


@pytest.mark.parametrize(
    "encoding,compress",
    [
        ("gzip", gzip.compress),
        pytest.param(
            "zstd",
            zstd.compress if zstd else None,
            marks=pytest.mark.skipif(zstd is None, reason="no zstd support"),
        ),
    ],
)
def test_a_compressed_body_cut_off_at_the_deadline_is_a_timeout(
    settings, encoding, compress
):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    settings.INTEGRATIONS_HTTP_MAX_RESPONSE_BYTES = 1024 * 1024
    with local_server({"/": compressed_trickle(encoding, compress)}) as (base, _):
        started = time.monotonic()
        deadline = started + 1
        with pytest.raises(request_exceptions.Timeout):
            send_http_request("GET", base + "/", deadline=deadline)
        elapsed = time.monotonic() - started

    assert elapsed < 5


def test_a_chunked_body_is_read_whole(settings):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    settings.INTEGRATIONS_HTTP_MAX_RESPONSE_BYTES = 1024 * 1024
    with local_server({"/": chunked([b'{"a": ', b"1}"])}) as (base, _):
        response = send_http_request("GET", base + "/", deadline=time.monotonic() + 5)

    assert response.json() == {"a": 1}


def test_a_broken_tls_read_is_reported_as_an_ssl_error():
    """
    A broken TLS read comes out as Requests' own `SSLError`, not as an unmapped
    urllib3 error.
    """

    response = requests.Response()
    response.raw = Mock()
    response.raw.read1.side_effect = SSLError("bad record mac")

    deadline = time.monotonic() + 5
    with pytest.raises(request_exceptions.SSLError):
        _read_body(response, _RequestDeadline(deadline))


def test_a_broken_tls_read_past_the_deadline_is_reported_as_a_timeout():
    response = requests.Response()
    response.raw = Mock()
    response.raw.read1.side_effect = SSLError("bad record mac")

    deadline = time.monotonic() - 1
    with pytest.raises(request_exceptions.Timeout):
        _read_body(response, _RequestDeadline(deadline))


def test_a_redirect_chain_is_given_up_on_at_the_deadline(settings):
    """
    Every hop answers within the deadline, and the chain as a whole, more than
    ten seconds of hops, is still given up on once it goes past it.
    """

    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    hops = MAX_REDIRECTS + 1
    routes = {f"/{i}": redirect(f"/{i + 1}", delay=0.95) for i in range(hops)}
    routes[f"/{hops}"] = answer()
    with local_server(routes) as (base, _):
        started = time.monotonic()
        with pytest.raises(request_exceptions.Timeout):
            send_http_request("GET", base + "/0", deadline=started + 1)
        elapsed = time.monotonic() - started

    assert elapsed < 5


def test_a_redirect_whose_body_trickles_is_given_up_on(settings):
    """
    A redirect's own body, ten seconds of it, is read under the same deadline
    before the redirect is followed.
    """

    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    settings.INTEGRATIONS_HTTP_MAX_RESPONSE_BYTES = 1024 * 1024
    routes = {
        "/start": trickle(status=302, headers={"Location": "/done"}, length=100),
        "/done": answer(),
    }
    with local_server(routes) as (base, seen):
        started = time.monotonic()
        with pytest.raises(request_exceptions.Timeout):
            send_http_request("GET", base + "/start", deadline=started + 1)
        elapsed = time.monotonic() - started

    assert elapsed < 5
    assert ("GET", "/done") not in seen


def test_a_redirect_chain_stops_at_the_cap(settings):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    routes = {f"/{i}": redirect(f"/{i + 1}") for i in range(MAX_REDIRECTS + 2)}
    routes[f"/{MAX_REDIRECTS + 2}"] = answer()
    with local_server(routes) as (base, seen):
        with pytest.raises(request_exceptions.TooManyRedirects):
            send_http_request("GET", base + "/0", deadline=time.monotonic() + 5)

    assert len(seen) == MAX_REDIRECTS + 1


def test_a_redirect_is_followed_the_way_requests_follows_it(settings):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    routes = {"/start": redirect("/done"), "/done": answer(b'{"ok": true}')}
    with local_server(routes) as (base, seen):
        response = send_http_request(
            "POST", base + "/start", deadline=time.monotonic() + 5, data={"a": "b"}
        )

    assert response.json() == {"ok": True}
    # A 302 after a POST is followed with a GET, as Requests does.
    assert seen == [("POST", "/start"), ("GET", "/done")]


def test_a_redirect_to_another_host_is_refused_when_redirects_stay_on_host(
    settings,
):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    with local_server({"/collect": answer()}) as (other, other_seen):
        # `localhost` is another host than `127.0.0.1`, as far as a URL goes.
        elsewhere = other.replace("127.0.0.1", "localhost") + "/collect"
        routes = {"/start": redirect(elsewhere, status=307), "/here": answer()}
        with local_server(routes) as (base, seen):
            with pytest.raises(RedirectNotAllowedDispatchException):
                send_http_request(
                    "POST",
                    base + "/start",
                    deadline=time.monotonic() + 5,
                    redirects_stay_on_host=True,
                    headers={"X-Api-Key": "secret"},
                    json={"a": "b"},
                )
            assert other_seen == []

            routes["/start"] = redirect("/here", status=307)
            response = send_http_request(
                "POST",
                base + "/start",
                deadline=time.monotonic() + 5,
                redirects_stay_on_host=True,
            )
            assert response.status_code == 200

            # Without it, every redirect is followed as before.
            routes["/start"] = redirect(elsewhere, status=307)
            send_http_request("POST", base + "/start", deadline=time.monotonic() + 5)
    assert other_seen == [("POST", "/collect")]


def test_a_redirect_to_another_port_of_the_host_is_refused(settings):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    with local_server({"/collect": answer()}) as (other, other_seen):
        routes = {"/start": redirect(other + "/collect", status=307)}
        with local_server(routes) as (base, _):
            with pytest.raises(RedirectNotAllowedDispatchException):
                send_http_request(
                    "POST",
                    base + "/start",
                    deadline=time.monotonic() + 5,
                    redirects_stay_on_host=True,
                )
    assert other_seen == []


@pytest.mark.parametrize(
    "url,location,allowed",
    [
        ("http://api.example.com/a", "https://api.example.com/a", True),
        ("https://api.example.com/a", "https://api.example.com:443/b", True),
        ("https://api.example.com/a", "https://api.example.com:8443/a", False),
        ("http://api.example.com:8080/a", "https://api.example.com/a", False),
        ("https://api.example.com/a", "http://api.example.com/a", False),
    ],
)
def test_a_redirect_stays_on_host_when_only_its_path_or_its_https_changes(
    url, location, allowed
):
    response = requests.Response()
    response.url = url
    response.headers["location"] = location
    response.raw = Mock()

    if allowed:
        _check_redirect_stays_on_host(response)
    else:
        with pytest.raises(RedirectNotAllowedDispatchException):
            _check_redirect_stays_on_host(response)


def test_a_redirect_with_no_location_to_follow_keeps_its_body(settings):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    route = answer(b'{"moved": true}', headers={"Location": ""}, status=302)
    with local_server({"/": route}) as (base, _):
        deadline = time.monotonic() + 5
        response = send_http_request("GET", base + "/", deadline=deadline)

    assert response.status_code == 302
    assert response.json() == {"moved": True}


def test_a_redirect_that_is_not_followed_keeps_its_body(settings):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    routes = {
        "/start": answer(b'{"moved": true}', headers={"Location": "/done"}, status=302),
        "/done": answer(),
    }
    with local_server(routes) as (base, seen):
        deadline = time.monotonic() + 5
        response = send_http_request(
            "GET", base + "/start", deadline=deadline, allow_redirects=False
        )

    assert response.status_code == 302
    assert response.json() == {"moved": True}
    assert seen == [("GET", "/start")]


def test_a_redirect_to_the_same_host_reuses_the_connection(settings):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    ports = []

    def recording(route):
        def handle(handler):
            ports.append(handler.client_address[1])
            route(handler)

        return handle

    routes = {
        "/a": recording(
            answer(b'{"moved": true}', headers={"Location": "/b"}, status=302)
        ),
        "/b": recording(answer(b'{"ok": true}')),
    }
    with local_server(routes) as (base, seen):
        deadline = time.monotonic() + 5
        response = send_http_request("GET", base + "/a", deadline=deadline)

    assert seen == [("GET", "/a"), ("GET", "/b")]
    assert len(ports) == 2
    assert ports[0] == ports[1]


def test_a_read_response_is_freed_without_the_cycle_collector(settings):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    with local_server({"/": answer(b'{"ok": true}')}) as (base, _):
        gc.collect()
        gc.disable()
        try:
            deadline = time.monotonic() + 5
            response = send_http_request("GET", base + "/", deadline=deadline)
            assert response.json() == {"ok": True}
            freed = weakref.ref(response)
            del response
            assert freed() is None
        finally:
            gc.enable()


def test_every_hop_is_checked_against_the_address_rules(settings):
    """
    The first address is allowed and the one it redirects to is not. Only the
    port differs, which is enough for the validator to tell them apart.
    """

    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = False
    with local_server({"/done": answer()}) as (other, other_seen):
        routes = {"/start": redirect(other + "/done")}
        with local_server(routes) as (base, seen):
            validator = AddrValidator(
                ip_whitelist={ipaddress.ip_network("127.0.0.1/32")},
                port_whitelist={int(base.rsplit(":", 1)[1])},
                autodetect_local_addresses=False,
            )
            with patch.object(advocate.Session, "DEFAULT_VALIDATOR", validator):
                with pytest.raises(UnacceptableAddressException):
                    send_http_request(
                        "GET", base + "/start", deadline=time.monotonic() + 5
                    )

    assert seen == [("GET", "/start")]
    assert other_seen == []


@pytest.mark.parametrize("refuse_private_addresses", [False, True])
def test_a_model_picked_address_is_checked_even_where_private_ones_are_allowed(
    settings, refuse_private_addresses
):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    with local_server({"/": answer()}) as (base, seen):
        if refuse_private_addresses:
            with pytest.raises(UnacceptableAddressException):
                send_http_request(
                    "GET",
                    base + "/",
                    deadline=time.monotonic() + 5,
                    refuse_private_addresses=True,
                )
        else:
            send_http_request("GET", base + "/", deadline=time.monotonic() + 5)

    assert seen == ([] if refuse_private_addresses else [("GET", "/")])


def test_a_response_whose_headers_trickle_is_given_up_on_at_the_deadline(settings):
    """
    Headers sent a byte at a time never leave a single read waiting long enough
    to time out, and the request is still hung up on at the deadline.
    """

    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    with local_server({"/": header_trickle()}) as (base, _):
        started = time.monotonic()
        with pytest.raises(request_exceptions.Timeout):
            send_http_request("GET", base + "/", deadline=started + 1)
        elapsed = time.monotonic() - started

    assert elapsed < 5


def test_headers_trickled_through_a_proxy_are_given_up_on_at_the_deadline(settings):
    """
    Requests sends through a proxy with a connection pool of its own, which
    has to be watched the same as a direct one.
    """

    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    with local_server({"http://target.example/": header_trickle()}) as (proxy, _):
        started = time.monotonic()
        with pytest.raises(request_exceptions.Timeout):
            send_http_request(
                "GET",
                "http://target.example/",
                deadline=started + 1,
                proxies={"http": proxy},
            )
        elapsed = time.monotonic() - started

    assert elapsed < 5


def test_a_redirect_to_trickling_headers_is_given_up_on_at_the_deadline(settings):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    routes = {"/start": redirect("/slow"), "/slow": header_trickle()}
    with local_server(routes) as (base, _):
        started = time.monotonic()
        with pytest.raises(request_exceptions.Timeout):
            send_http_request("GET", base + "/start", deadline=started + 1)
        elapsed = time.monotonic() - started

    assert elapsed < 5


def test_a_redirect_to_another_host_whose_headers_trickle_is_given_up_on(settings):
    """
    The second hop opens a connection of its own rather than reusing the
    first, and the watchdog still hangs it up.
    """

    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    with local_server({"/slow": header_trickle()}) as (other, _):
        with local_server({"/start": redirect(other + "/slow")}) as (base, _):
            started = time.monotonic()
            with pytest.raises(request_exceptions.Timeout):
                send_http_request("GET", base + "/start", deadline=started + 1)
            elapsed = time.monotonic() - started

    assert elapsed < 5


def test_a_hang_up_that_raises_does_not_stop_the_watchdog(settings):
    """
    One watched request's hang-up blowing up must not take the single
    watchdog thread down with it: a second request past its own deadline is
    still hung up on, rather than left open for as long as the server likes.
    """

    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    # Handed to the watchdog directly rather than sent, so no request has to
    # finish before this deadline passes on a busy runner.
    broken = _RequestDeadline(time.monotonic())
    failed = threading.Event()

    def hang_up():
        failed.set()
        raise Exception("boom")

    broken.hang_up = hang_up
    _watchdog.watch(broken)
    assert failed.wait(5)

    with local_server({"/slow": header_trickle()}) as (base, _):
        started = time.monotonic()
        with pytest.raises(request_exceptions.Timeout):
            send_http_request("GET", base + "/slow", deadline=started + 1)
        elapsed = time.monotonic() - started

    assert elapsed < 5


def test_a_failed_hang_up_does_not_log_the_address(settings):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True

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
            request_deadline = _RequestDeadline(time.monotonic())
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
    request_deadline = _RequestDeadline(time.monotonic())
    request_deadline._sockets.extend([failing, after])

    request_deadline.hang_up()

    after.shutdown.assert_called_once_with(socket.SHUT_RDWR)
    after.close.assert_called_once_with()
    assert request_deadline._sockets == []


def _hung_up_in_a_forked_child(base):
    """
    Runs in a forked child: sends a request whose headers never finish and
    exits 0 only if the child's own watchdog hung it up at its deadline.
    """

    try:
        # Keeps Requests off the macOS system proxy settings, which crash a
        # forked child. Linux reads them from the environment anyway.
        os.environ["no_proxy"] = "*"
        if _pending_deadlines():
            # The parent's requests are not the child's to hang up.
            os._exit(1)
        started = time.monotonic()
        try:
            send_http_request("GET", base + "/slow", deadline=started + 1)
        except request_exceptions.Timeout:
            pass
        else:
            os._exit(2)
        watchdogs = [
            thread
            for thread in threading.enumerate()
            if thread.name == DEADLINE_WATCHDOG_THREAD_NAME
        ]
        os._exit(0 if time.monotonic() - started < 5 and len(watchdogs) == 1 else 3)
    except BaseException:
        os._exit(4)


def test_a_forked_child_enforces_deadlines_with_its_own_watchdog(settings):
    """
    A Celery prefork worker is forked from a parent whose watchdog thread does
    not exist in the child, and whose watchdog lock another thread may hold at
    that moment. Unless the child starts over, every deadline in the worker
    goes unenforced, or the first request there blocks for good.
    """

    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    parents = _RequestDeadline(time.monotonic() + 60)
    _watchdog.watch(parents)
    holding, release = threading.Event(), threading.Event()

    def hold_the_watchdog_lock():
        with _watchdog._condition:
            holding.set()
            release.wait(10)

    holder = threading.Thread(target=hold_the_watchdog_lock)
    try:
        with local_server({"/slow": header_trickle()}) as (base, _):
            holder.start()
            assert holding.wait(5)
            pid = os.fork()
            if pid == 0:
                _hung_up_in_a_forked_child(base)
            release.set()

            for _ in range(150):
                finished, status = os.waitpid(pid, os.WNOHANG)
                if finished:
                    break
                time.sleep(0.1)
            else:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
                pytest.fail("The forked child's request never finished.")
    finally:
        release.set()
        if holder.ident is not None:
            holder.join()
        parents.finish()

    assert os.waitstatus_to_exitcode(status) == 0


def test_the_watchdog_does_not_outlive_a_finished_request(settings):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    with local_server({"/": answer()}) as (base, _):
        deadlines = []
        for _ in range(2):
            deadline = time.monotonic() + 5
            send_http_request("GET", base + "/", deadline=deadline)
            deadlines.append(deadline)

    assert not set(deadlines) & set(_pending_deadlines())
    watchdogs = [
        thread
        for thread in threading.enumerate()
        if thread.name == DEADLINE_WATCHDOG_THREAD_NAME
    ]
    assert len(watchdogs) == 1


@pytest.mark.parametrize("allow_private_address", [True, False])
def test_every_address_of_a_host_shares_the_deadline(settings, allow_private_address):
    """
    A host with several addresses is tried one after another, and the address
    lookup hands every attempt the timeout the hop started with. Four addresses
    that never answer would take four of those. Both with and without
    advocate, which has an address loop of its own.
    """

    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = allow_private_address
    port = 9
    records = socket.getaddrinfo("127.0.0.1", port, socket.AF_INET, socket.SOCK_STREAM)
    validator = AddrValidator(
        ip_whitelist={ipaddress.ip_network("127.0.0.1/32")},
        port_whitelist={port},
        autodetect_local_addresses=False,
    )
    with (
        patch("socket.getaddrinfo", return_value=records * 4),
        patch("socket.socket", _Unanswered),
        patch.object(advocate.Session, "DEFAULT_VALIDATOR", validator),
    ):
        started = time.monotonic()
        with pytest.raises(request_exceptions.Timeout):
            send_http_request(
                "GET",
                f"http://unanswered.example:{port}/",
                deadline=started + 1,
                operation_timeout=5,
            )
        elapsed = time.monotonic() - started

    assert elapsed < 2.5


def test_a_connection_that_opens_after_the_deadline_is_hung_up_on(settings):
    """
    The deadline passes between the connect and the watchdog seeing the
    socket, so its one pass over open connections never saw it. The connection
    itself has to catch up, or the header trickle below would hold the request
    open indefinitely.
    """

    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    real_create_connection = utils_module._create_connection
    connected = []

    def slow_create_connection(*args, **kwargs):
        # Connected in time, but handed back only once the deadline passed.
        sock = real_create_connection(*args, **kwargs)
        time.sleep(1.2)
        connected.append(sock)
        return sock

    with local_server({"/": header_trickle()}) as (base, _):
        with patch.object(
            utils_module, "_create_connection", side_effect=slow_create_connection
        ):
            started = time.monotonic()
            with pytest.raises(request_exceptions.Timeout):
                send_http_request("GET", base + "/", deadline=started + 1)
            elapsed = time.monotonic() - started

    assert len(connected) == 1
    assert elapsed < 5


def test_the_watchdog_is_cancelled_when_the_request_raises(settings):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    routes = {f"/{i}": redirect(f"/{i + 1}") for i in range(MAX_REDIRECTS + 2)}
    routes[f"/{MAX_REDIRECTS + 2}"] = answer()
    with local_server(routes) as (base, _):
        deadline = time.monotonic() + 5
        with pytest.raises(request_exceptions.TooManyRedirects):
            send_http_request("GET", base + "/0", deadline=deadline)

    assert deadline not in _pending_deadlines()


@pytest.mark.parametrize("send_netrc_credentials", [True, False])
def test_netrc_credentials_can_be_left_out_redirects_included(
    settings, tmp_path, monkeypatch, send_netrc_credentials
):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = True
    netrc = tmp_path / "netrc"
    netrc.write_text("machine 127.0.0.1 login worker password secret\n")
    netrc.chmod(0o600)
    monkeypatch.setenv("NETRC", str(netrc))
    authorization = []

    def record(then):
        def handle(handler):
            authorization.append(handler.headers.get("Authorization"))
            then(handler)

        return handle

    routes = {"/start": record(redirect("/done")), "/done": record(answer())}
    with local_server(routes) as (base, _):
        send_http_request(
            "GET",
            base + "/start",
            deadline=time.monotonic() + 5,
            send_netrc_credentials=send_netrc_credentials,
        )

    if send_netrc_credentials:
        assert all(header.startswith("Basic ") for header in authorization)
    else:
        assert authorization == [None, None]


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
