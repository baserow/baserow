"""HTTP sessions that end every request at one deadline, redirects included."""

import contextlib
import contextvars
import heapq
import itertools
import os
import socket
import sys
import threading
import time
from collections.abc import Iterator
from typing import Optional

from django.conf import settings

import requests
from loguru import logger
from requests import exceptions as request_exceptions
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import (
    ConnectTimeoutError,
    LocationParseError,
    NameResolutionError,
    NewConnectionError,
    ReadTimeoutError,
)
from urllib3.util.connection import _set_socket_options, allowed_gai_family
from urllib3.util.timeout import _DEFAULT_TIMEOUT

import advocate
from advocate.connection import (
    ValidatingHTTPConnection,
    ValidatingHTTPSConnection,
    attempt_timeout,
)
from advocate.connectionpool import (
    ValidatingHTTPConnectionPool,
    ValidatingHTTPSConnectionPool,
)
from baserow.core.task_limits import task_checkpoint, task_deadline

# The one thread that hangs up requests past their deadline, named so it can be
# told apart in a thread dump.
DEADLINE_WATCHDOG_THREAD_NAME = "http-request-deadline"


class RequestDeadline:
    """
    What the watchdog needs to hang up one request: its deadline and a
    duplicate of every socket it opened.

    A duplicate rather than the connection: http.client lets go of a
    connection's socket as soon as it sees an answer that is read until the
    server closes it, and hands it to the response. Shutting the duplicate
    down cuts the same TCP connection off whoever holds the socket. It is a
    plain `socket.socket` even under TLS, so it leaves the `SSLSocket` a read
    may be blocked on in another thread alone.

    Holds nothing that refers back to the response, so a response carrying it
    is freed as soon as the caller drops it.
    """

    def __init__(self, deadline: float):
        self.deadline = deadline
        self.hung_up = False
        self._finished = False
        self._sockets = []
        # The duplicates are only shut down and only closed under this lock,
        # and the watchdog never touches the caller's own sockets. A number
        # the operating system hands out again once a socket is closed can
        # therefore never be shut down in place of the one that was meant.
        self._lock = threading.Lock()

    def watch(self, sock: socket.socket) -> None:
        watched = socket.socket(fileno=os.dup(sock.fileno()))
        with self._lock:
            # Record and check under one lock: a socket opened while the
            # watchdog hangs up is either shut down by it or sees `hung_up`.
            if not self.hung_up and not self._finished:
                self._sockets.append(watched)
                return
            if self.hung_up:
                try:
                    watched.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            watched.close()

    def hang_up(self) -> None:
        with self._lock:
            if self._finished:
                return
            self.hung_up = True
            for watched in self._sockets:
                # Neither may raise out of the loop, or the sockets after this
                # one would be left open.
                with contextlib.suppress(OSError):
                    watched.shutdown(socket.SHUT_RDWR)
                with contextlib.suppress(OSError):
                    watched.close()
            self._sockets.clear()

    def finish(self) -> None:
        with self._lock:
            if self._finished:
                return
            self._finished = True
            for watched in self._sockets:
                # Runs in `watch_request`'s `finally`, where raising would
                # replace the response or the error the caller should see.
                with contextlib.suppress(OSError):
                    watched.close()
            self._sockets.clear()
        _watchdog.forget(self)


class _Watchdog:
    """
    One daemon thread for the process that hangs up every request still open
    at its deadline, earliest first, instead of a thread per request.
    """

    def __init__(self):
        self._reset()
        # A forked child has no watchdog thread, and a lock held by another
        # thread at the fork would never be released there.
        os.register_at_fork(after_in_child=self._reset)

    def _reset(self):
        self._condition = threading.Condition()
        self._heap = []
        self._counter = itertools.count()
        self._pid = None

    def watch(self, request_deadline: RequestDeadline) -> None:
        with self._condition:
            if self._pid != os.getpid():
                threading.Thread(
                    target=self._run,
                    name=DEADLINE_WATCHDOG_THREAD_NAME,
                    daemon=True,
                ).start()
                self._pid = os.getpid()
            # The counter breaks ties between equal deadlines, which would
            # otherwise compare the states themselves.
            heapq.heappush(
                self._heap,
                (request_deadline.deadline, next(self._counter), request_deadline),
            )
            self._condition.notify()

    def forget(self, request_deadline: RequestDeadline) -> None:
        with self._condition:
            for index, (_, _, pending) in enumerate(self._heap):
                if pending is request_deadline:
                    del self._heap[index]
                    heapq.heapify(self._heap)
                    break

    def pending_deadlines(self) -> list:
        with self._condition:
            return sorted(deadline for deadline, _, _ in self._heap)

    def _run(self):
        condition, heap = self._condition, self._heap
        while True:
            with condition:
                while True:
                    if not heap:
                        condition.wait()
                        continue
                    remaining = heap[0][0] - time.monotonic()
                    if remaining <= 0:
                        _, _, due = heapq.heappop(heap)
                        break
                    condition.wait(remaining)
            # Outside the condition, so a slow shutdown does not hold up
            # requests starting or finishing meanwhile.
            try:
                due.hang_up()
            except Exception as exc:
                # This is the only watchdog thread for the process: letting
                # one request's hang-up kill it would leave every later
                # deadline unenforced. Only the class is logged: loguru prints
                # frame locals beside a traceback, and a watched socket names
                # the address the request went to.
                logger.error(
                    "Failed to hang up a request past its deadline with {exception}.",
                    exception=type(exc).__name__,
                )


_watchdog = _Watchdog()


def _pending_deadlines() -> list:
    """The deadlines the watchdog is still waiting on, for the tests."""

    return _watchdog.pending_deadlines()


# Set by `watch_request` around `session.request`, which opens every
# connection of the request, redirects included, on the calling thread. That is
# how a connection finds the request it belongs to without a class per request.
_current_request_deadline = contextvars.ContextVar(
    "current_request_deadline", default=None
)


def _create_connection(
    address: tuple,
    timeout,
    deadline: Optional[float],
    source_address=None,
    socket_options=None,
) -> socket.socket:
    """
    urllib3's `create_connection`, except that every attempt, across every
    address the host resolves to, only gets the time left until `deadline`.
    urllib3 hands each attempt the timeout the hop started with, so a host
    with several addresses that never answer would take one timeout per
    address. advocate's `validating_create_connection` does the same for the
    connections it validates.
    """

    host, port = address
    if host.startswith("["):
        host = host.strip("[]")
    try:
        host.encode("idna")
    except UnicodeError:
        raise LocationParseError(f"'{host}', label empty or too long") from None
    err = None
    for af, socktype, proto, _, sa in socket.getaddrinfo(
        host, port, allowed_gai_family(), socket.SOCK_STREAM
    ):
        sock = None
        try:
            sock = socket.socket(af, socktype, proto)
            _set_socket_options(sock, socket_options)
            if deadline is not None:
                sock.settimeout(attempt_timeout(timeout, deadline))
            elif timeout is not _DEFAULT_TIMEOUT:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sa)
            # Breaks the reference cycle through the traceback, as urllib3
            # does.
            err = None
            return sock
        except OSError as e:
            err = e
            if sock is not None:
                sock.close()
    if err is not None:
        try:
            raise err
        finally:
            err = None
    raise OSError("getaddrinfo returns an empty list")


class _WatchedConnectionMixin:
    # Read by the connect loop, which cannot see the request itself.
    connect_deadline = None

    def _new_conn(self):
        request_deadline = _current_request_deadline.get()
        if request_deadline is not None:
            self.connect_deadline = request_deadline.deadline
        # The plain TCP socket, before any TLS handshake or tunnel, so the
        # watchdog can hang up on those too.
        sock = super()._new_conn()
        if request_deadline is not None:
            request_deadline.watch(sock)
        return sock

    def request(self, *args, **kwargs):
        request_deadline = _current_request_deadline.get()
        # A kept-alive socket was opened, and only watched, by an earlier request.
        if request_deadline is not None and self.sock is not None:
            request_deadline.watch(self.sock)
        return super().request(*args, **kwargs)


class _DeadlineConnectMixin:
    """
    urllib3's `_new_conn` with `_create_connection` in place of urllib3's
    own, for the connections advocate does not validate.
    """

    def _new_conn(self):
        try:
            sock = _create_connection(
                (self._dns_host, self.port),
                self.timeout,
                self.connect_deadline,
                source_address=self.source_address,
                socket_options=self.socket_options,
            )
        except socket.gaierror as e:
            raise NameResolutionError(self.host, self, e) from e
        except TimeoutError as e:
            raise ConnectTimeoutError(
                self, f"Connection to {self.host} timed out."
            ) from e
        except OSError as e:
            raise NewConnectionError(
                self, f"Failed to establish a new connection: {e}"
            ) from e
        sys.audit("http.client.connect", self, self.host, self.port)
        return sock


class _WatchedHTTPConnection(
    _WatchedConnectionMixin, _DeadlineConnectMixin, HTTPConnection
):
    pass


class _WatchedHTTPSConnection(
    _WatchedConnectionMixin, _DeadlineConnectMixin, HTTPSConnection
):
    pass


# advocate's connections stay the base, so they keep validating every address.
class _WatchedValidatingHTTPConnection(
    _WatchedConnectionMixin, ValidatingHTTPConnection
):
    pass


class _WatchedValidatingHTTPSConnection(
    _WatchedConnectionMixin, ValidatingHTTPSConnection
):
    pass


class _WatchedHTTPConnectionPool(HTTPConnectionPool):
    ConnectionCls = _WatchedHTTPConnection


class _WatchedHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = _WatchedHTTPSConnection


class _WatchedValidatingHTTPConnectionPool(ValidatingHTTPConnectionPool):
    ConnectionCls = _WatchedValidatingHTTPConnection


class _WatchedValidatingHTTPSConnectionPool(ValidatingHTTPSConnectionPool):
    ConnectionCls = _WatchedValidatingHTTPSConnection


class _DeadlineMixin:
    """
    Gives every hop of a request only the time left until one deadline.
    Requests passes the same `timeout` to every hop of a redirect chain, and
    applies it per socket operation: a single read or write may not take
    longer than that, but nothing stops a hop taking many of them, each
    getting the shrunken timeout again. Reading a status line and headers is
    exactly that, many small reads, so a server trickling them out a byte at a
    time could still hold a hop open long past the deadline. The watchdog
    hangs up whatever socket is open once the deadline passes; this checks the
    flag it leaves behind, because a hung-up connection can still hand back a
    response instead of raising.
    """

    request_deadline: RequestDeadline
    operation_timeout: Optional[float] = None
    send_netrc_credentials: bool = True
    watched_pool_classes: dict

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for adapter in self.adapters.values():
            # An instance attribute, on both `PoolManager` and advocate's
            # `ValidatingPoolManager`: this leaves advocate's mount lock, which
            # only guards `session.mount()`, untouched.
            adapter.poolmanager.pool_classes_by_scheme = self.watched_pool_classes

    @contextlib.contextmanager
    def _stream_request(self, method, url, deadline, **kwargs):
        request_deadline = RequestDeadline(task_deadline(deadline))
        with watch_request(request_deadline):
            self.request_deadline = request_deadline
            with super().request(
                method,
                url,
                stream=True,
                hooks={"response": [_discard_redirect_body]},
                **kwargs,
            ) as response:
                yield response
                # A shutdown can look like normal EOF on a close-delimited response.
                if (
                    request_deadline.hung_up
                    or time.monotonic() >= request_deadline.deadline
                ):
                    task_checkpoint()
                    raise request_exceptions.Timeout(
                        "The response did not arrive in time."
                    )

    def request_page(
        self, method, url, *, timeout: float, **kwargs
    ) -> requests.Response:
        """
        Buffer one page. The connection stays open for the session's next page, so
        the caller closes the session.

        :param timeout: The longest a single connect or read may wait. The whole
            request is bounded by the job and task limits, so a large page that
            keeps arriving isn't cut off.
        """

        self.operation_timeout = timeout
        deadline = time.monotonic() + settings.BASEROW_JOB_SOFT_TIME_LIMIT
        with self._stream_request(method, url, deadline, **kwargs) as response:
            # Load the body before disarming the watchdog.
            _ = response.content
            return response

    def rebuild_auth(self, prepared_request, response):
        if self.send_netrc_credentials:
            return super().rebuild_auth(prepared_request, response)
        # What Requests does on a redirect, without adding the new host's
        # `.netrc` credentials.
        headers = prepared_request.headers
        if "Authorization" in headers and self.should_strip_auth(
            response.request.url, prepared_request.url
        ):
            del headers["Authorization"]

    def send(self, request, **kwargs):
        remaining = self.request_deadline.deadline - time.monotonic()
        if remaining <= 0:
            raise request_exceptions.Timeout(
                "The request did not finish in time.", request=request
            )
        # `resolve_redirects` calls `send` again for every hop, so each one
        # gets what is left rather than the whole budget. No single socket
        # operation waits longer than `operation_timeout`, however much of
        # the budget is left, so waiting for the answer cannot use up the
        # time the body was given.
        timeout = remaining
        if self.operation_timeout is not None:
            timeout = min(timeout, self.operation_timeout)
        kwargs["timeout"] = timeout
        try:
            response = super().send(request, **kwargs)
        except request_exceptions.ConnectionError as e:
            # A socket the watchdog hangs up mid-read can come back as this
            # instead of as a response with the flag below to check.
            if self.request_deadline.hung_up:
                raise request_exceptions.Timeout(
                    "The request did not finish in time.", request=request
                ) from e
            raise
        if self.request_deadline.hung_up:
            response.close()
            raise request_exceptions.Timeout(
                "The request did not finish in time.", request=request
            )
        return response


class _WatchedProxyHTTPAdapter(HTTPAdapter):
    """
    Requests' adapter, except that a proxy's connection pools are watched the
    same as direct ones. Requests keeps a pool manager per proxy apart from
    `poolmanager`, so the pool classes put on that do not reach it.
    """

    def proxy_manager_for(self, proxy, **proxy_kwargs):
        manager = super().proxy_manager_for(proxy, **proxy_kwargs)
        manager.pool_classes_by_scheme = self.poolmanager.pool_classes_by_scheme
        return manager


class _WatchedProxySession(requests.Session):
    def __init__(self):
        super().__init__()
        # Mounted before `_DeadlineMixin` puts the watched pool classes on
        # every adapter, which this one then hands on to its proxies. advocate
        # needs none of this: it refuses to send through a proxy at all.
        self.mount("https://", _WatchedProxyHTTPAdapter())
        self.mount("http://", _WatchedProxyHTTPAdapter())


class DeadlineSession(_DeadlineMixin, _WatchedProxySession):
    watched_pool_classes = {
        "http": _WatchedHTTPConnectionPool,
        "https": _WatchedHTTPSConnectionPool,
    }


class DeadlineAdvocateSession(_DeadlineMixin, advocate.Session):
    # Only `send` and the pool classes are changed, so advocate's validating
    # adapter still checks the address of every hop, redirects included.
    watched_pool_classes = {
        "http": _WatchedValidatingHTTPConnectionPool,
        "https": _WatchedValidatingHTTPSConnectionPool,
    }


class ValidatingPageSessionMixin(_DeadlineMixin):
    """For clients that supply validating adapters and read complete pages."""

    watched_pool_classes = DeadlineAdvocateSession.watched_pool_classes
    proxy_pool_classes = DeadlineSession.watched_pool_classes

    def request(self, method, url, *, timeout: float, **kwargs):
        return self.request_page(method, url, timeout=timeout, **kwargs)


def request_provider_page(
    method, url, *, timeout: float, **kwargs
) -> requests.Response:
    """Buffer one page from a fixed provider URL using ordinary Requests networking."""
    with DeadlineSession() as session:
        return session.request_page(method, url, timeout=timeout, **kwargs)


@contextlib.contextmanager
def watch_request(request_deadline: RequestDeadline) -> Iterator[None]:
    _watchdog.watch(request_deadline)
    token = _current_request_deadline.set(request_deadline)
    try:
        yield
    except request_exceptions.RequestException as exc:
        task_checkpoint()
        # Requests wraps a socket read timeout as ConnectionError in iter_content.
        read_timeout = isinstance(
            exc, request_exceptions.ConnectionError
        ) and isinstance(exc.__context__, ReadTimeoutError)
        if (request_deadline.hung_up or read_timeout) and not isinstance(
            exc, request_exceptions.Timeout
        ):
            raise request_exceptions.Timeout(
                "The request did not finish in time.", request=exc.request
            ) from exc
        raise
    finally:
        _current_request_deadline.reset(token)
        request_deadline.finish()


def _discard_redirect_body(response, *args, **kwargs):
    if response.is_redirect:
        # Requests otherwise buffers the entire intermediate body before following.
        response.close()
        response._content = b""
        response._content_consumed = True


@contextlib.contextmanager
def stream_http_request(
    method: str,
    url: str,
    *,
    deadline: float,
    validator: advocate.AddrValidator | None,
    operation_timeout: float | None = None,
    **kwargs,
) -> Iterator[requests.Response]:
    """
    Stream a response within one monotonic deadline including redirects.
    Supply the caller's address validator, or explicitly pass None for plain
    Requests. Consume the body and enforce the caller's byte limit in the block.
    A single connect or read waits at most `operation_timeout` when given.
    """
    session = (
        DeadlineAdvocateSession(validator=validator)
        if validator is not None
        else DeadlineSession()
    )
    session.operation_timeout = operation_timeout
    with (
        session,
        session._stream_request(method, url, deadline, **kwargs) as response,
    ):
        yield response
