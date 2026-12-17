"""Client transports and mutually authenticated TLS configuration."""

import os
import socket
import ssl
import time
from abc import ABC, abstractmethod
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from functools import lru_cache
from itertools import cycle
from urllib.parse import urlsplit

from .errors import (
    SUPERVISOR_ERRORS,
    RunnerConnectionError,
    RunnerProtocolError,
    RunnerTimeoutError,
    RunnerTLSError,
)
from .protocol import (
    CALL_TIMEOUT,
    MAX_BYTES,
    call_inline,
    private_path,
    receive,
    remaining,
    send,
    unpack,
)

VERSION = 1
ALPN = f"baserow-runner/{VERSION}"


@dataclass(frozen=True)
class TLSConfig:
    ca: str
    cert: str
    key: str

    @classmethod
    def from_environment(cls):
        return cls(
            os.getenv("BASEROW_ISOLATED_RUNNER_TLS_CA", ""),
            os.getenv("BASEROW_ISOLATED_RUNNER_TLS_CERT", ""),
            os.getenv("BASEROW_ISOLATED_RUNNER_TLS_KEY", ""),
        )

    def context(self, *, server=False):
        """Trust only the configured CA, with certificates required on both ends."""
        if not (self.ca and self.cert and self.key):
            raise ValueError("Runner TLS requires a CA, certificate and private key.")
        context = ssl.SSLContext(
            ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT
        )
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        context.verify_mode = ssl.CERT_REQUIRED
        context.load_verify_locations(cafile=self.ca)
        context.load_cert_chain(self.cert, self.key, password=b"")
        context.set_alpn_protocols([ALPN])
        return context


class RunnerTransport(ABC):
    @abstractmethod
    def call(self, function, params, *, propagate=()): ...


class InlineTransport(RunnerTransport):
    def call(self, function, params, *, propagate=()):
        try:
            return call_inline(type(function), params, propagate=propagate)
        except (ValueError, TypeError, RecursionError):
            raise RunnerProtocolError from None


class SocketTransport(RunnerTransport):
    @abstractmethod
    def connect(self, deadline): ...

    def exchange(self, request, *, max_bytes=MAX_BYTES, timeout=CALL_TIMEOUT):
        """Use a single connection and deadline. Never replay a failed request."""
        deadline = time.monotonic() + timeout
        try:
            with self.connect(deadline) as conn:
                # A saturated supervisor may reply before it reads the request.
                try:
                    send(conn, request, deadline, max_bytes)
                except BrokenPipeError:
                    reply = receive(conn, deadline, max_bytes)
                    if "runner_error" not in reply:
                        raise
                else:
                    reply = receive(conn, deadline, max_bytes)
        except TimeoutError:
            raise RunnerTimeoutError from None
        except ssl.SSLError:
            raise RunnerTLSError from None
        except OSError:
            raise RunnerConnectionError from None
        except (ValueError, TypeError, RecursionError):
            raise RunnerProtocolError from None
        if "runner_error" in reply:
            code = reply["runner_error"]
            if set(reply) != {"runner_error"} or not isinstance(code, str):
                raise RunnerProtocolError
            raise SUPERVISOR_ERRORS.get(code, RunnerProtocolError)
        return reply

    def call(self, function, params, *, propagate=()):
        reply = self.exchange(
            {"function": function.type, "params": params},
            max_bytes=function.max_bytes,
            timeout=function.call_timeout,
        )
        return unpack(reply, type(function))

    def check(self):
        if self.exchange({"health": VERSION}) != {"version": VERSION}:
            raise RunnerProtocolError


@dataclass(frozen=True)
class UnixSocketTransport(SocketTransport):
    path: str

    @contextmanager
    def connect(self, deadline):
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(remaining(deadline))
            conn.connect(private_path(self.path))
            yield conn


@dataclass(frozen=True)
class TLSTransport(SocketTransport):
    host: str
    port: int
    context: ssl.SSLContext

    def _open(self, deadline):
        """Share the connection budget across all addresses of the chosen host."""
        for family, kind, proto, _, address in socket.getaddrinfo(
            self.host, self.port, type=socket.SOCK_STREAM
        ):
            conn = socket.socket(family, kind, proto)
            try:
                conn.settimeout(remaining(deadline))
                conn.connect(address)
                return conn
            except TimeoutError:
                conn.close()
                raise
            except OSError:
                conn.close()
        raise ConnectionError

    @contextmanager
    def connect(self, deadline):
        """Verify the server name and negotiate the protocol before sending data."""
        with self._open(deadline) as raw:
            raw.settimeout(remaining(deadline))
            with self.context.wrap_socket(raw, server_hostname=self.host) as conn:
                if conn.selected_alpn_protocol() != ALPN:
                    raise RunnerProtocolError
                yield conn
                # A complete framed reply is final even if the peer closes early.
                with suppress(OSError):
                    conn.settimeout(remaining(deadline))
                    conn.unwrap().close()


def parse_endpoint(url):
    """Reject ambiguous addresses, credentials and plaintext network endpoints."""
    if url == "inline://":
        return urlsplit(url)
    if any(c.isspace() or ord(c) < 32 or c in "?#@,%" for c in url):
        raise ValueError("Invalid runner URL")
    endpoint = urlsplit(url)
    if (
        endpoint.scheme == "unix"
        and url.startswith("unix:///")
        and not endpoint.netloc
        and endpoint.path.startswith("/")
    ):
        return endpoint
    if (
        endpoint.scheme == "tls"
        and endpoint.hostname
        and endpoint.port
        and not endpoint.path
    ):
        return endpoint
    raise ValueError("Expected inline://, unix:///absolute/path or tls://host:port")


def endpoints(urls):
    parsed = tuple(parse_endpoint(url.strip()) for url in urls.split(","))
    if len(parsed) > 1 and any(endpoint.scheme != "tls" for endpoint in parsed):
        raise ValueError("Only TLS runner URLs can be combined")
    return parsed


@lru_cache(maxsize=32)
def _pool(urls, tls, pid):
    """Keep TLS contexts and round-robin state local to each prefork child."""
    parsed = endpoints(urls)
    first = parsed[0]
    if first.scheme == "inline":
        return cycle([InlineTransport()])
    if first.scheme == "unix":
        return cycle([UnixSocketTransport(first.path)])
    try:
        context = tls.context()
    except (OSError, ValueError):
        raise RunnerTLSError from None
    return cycle([TLSTransport(item.hostname, item.port, context) for item in parsed])


def transport_for(urls, tls):
    return next(_pool(urls, tls, os.getpid()))
