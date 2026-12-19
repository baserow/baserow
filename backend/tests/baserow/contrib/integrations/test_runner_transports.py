import asyncio
import datetime
import ipaddress
import os
import socket
import ssl
from contextlib import contextmanager

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from baserow.contrib.integrations.google.isolated_functions import GmailPrepareSend
from baserow.core.isolated_functions.registries import isolated_function_registry
from baserow_isolated_runner.errors import (
    RunnerCapacityError,
    RunnerConnectionError,
    RunnerError,
    RunnerProtocolError,
    RunnerTimeoutError,
    RunnerTLSError,
)
from baserow_isolated_runner.protocol import frame
from baserow_isolated_runner.server import IsolatedRunner
from baserow_isolated_runner.transports import (
    ALPN,
    TLSConfig,
    TLSTransport,
    UnixSocketTransport,
    endpoints,
    transport_for,
)

from .isolated_fixture import EchoFunction, InvalidValue


def certificates(directory):
    """Issue a temporary CA and two identities with distinct TLS purposes."""
    directory.mkdir()
    authority = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Test CA")])
    now = datetime.datetime.now(datetime.UTC)

    def issue(name, key, purpose=None):
        """Sign a short-lived certificate for a test-only identity."""
        subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
        builder = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(ca_name)
            .serial_number(x509.random_serial_number())
            .public_key(key.public_key())
            .not_valid_before(now - datetime.timedelta(minutes=1))
            .not_valid_after(now + datetime.timedelta(hours=1))
            .add_extension(
                x509.BasicConstraints(ca=purpose is None, path_length=None),
                critical=True,
            )
        )
        if purpose:
            builder = builder.add_extension(
                x509.ExtendedKeyUsage([purpose]), critical=False
            )
        if purpose == x509.ExtendedKeyUsageOID.SERVER_AUTH:
            builder = builder.add_extension(
                x509.SubjectAlternativeName(
                    [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
                ),
                critical=False,
            )
        cert = builder.sign(authority, hashes.SHA256())
        path = directory / name
        path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        return str(path)

    ca = issue("Test CA", authority)

    def identity(name, purpose):
        key = ec.generate_private_key(ec.SECP256R1())
        key_path = directory / (name + ".key")
        key_path.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        return TLSConfig(ca, issue(name, key, purpose), str(key_path))

    return identity("server", x509.ExtendedKeyUsageOID.SERVER_AUTH), identity(
        "client", x509.ExtendedKeyUsageOID.CLIENT_AUTH
    )


@pytest.fixture
def tls_runner(tmp_path, isolated_runner_loop, settings):
    """Bind on loopback with an OS-assigned port and drain each server on exit."""
    server, client = certificates(tmp_path / "trusted")
    settings.ISOLATED_RUNNER_TLS = client

    @contextmanager
    def start():
        runner = IsolatedRunner(isolated_function_registry.get_functions())
        loop = isolated_runner_loop
        listener = asyncio.run_coroutine_threadsafe(
            runner.listen_tls("127.0.0.1", 0, server), loop
        ).result(3)
        port = listener.sockets[0].getsockname()[1]
        serving = asyncio.run_coroutine_threadsafe(runner.run_listener(listener), loop)
        try:
            yield runner, f"tls://127.0.0.1:{port}"
        finally:
            loop.call_soon_threadsafe(runner.stopping.set)
            serving.result(timeout=7)

    return start


@pytest.mark.usefixtures("adapters")
def test_tls_round_robin_and_errors(tls_runner, settings):
    """Select one endpoint per call, including calls that raise an exception."""
    with tls_runner() as (first, url1), tls_runner() as (second, url2):
        transport_for(url1, settings.ISOLATED_RUNNER_TLS).check()
        assert first.workers[EchoFunction.group].process is None
        settings.ISOLATED_RUNNER_URL = f"{url1},{url2}"
        one = EchoFunction.run(value="one")
        two = EchoFunction.run(value="two")
        assert one["pid"] == first.workers[EchoFunction.group].process.pid
        assert two["pid"] == second.workers[EchoFunction.group].process.pid
        assert one["pid"] != two["pid"]
        with pytest.raises(InvalidValue, match="Invalid test value"):
            EchoFunction.run(value="declared")
        assert EchoFunction.run(value="two") == two
        assert EchoFunction.run(value="one") == one


def test_tls_requires_both_identities_and_version(tls_runner, settings, tmp_path):
    """Reject missing or untrusted clients, server name mismatch and wrong ALPN."""
    client = settings.ISOLATED_RUNNER_TLS
    _, stranger = certificates(tmp_path / "foreign")
    with tls_runner() as (runner, url):
        port = endpoints(url)[0].port
        anonymous = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        anonymous.load_verify_locations(client.ca)
        anonymous.set_alpn_protocols([ALPN])
        foreign = TLSConfig(client.ca, stranger.cert, stranger.key)
        incompatible = client.context()
        incompatible.set_alpn_protocols(["baserow-runner/999"])
        for host, context, expected in [
            ("127.0.0.1", anonymous, RunnerError),
            ("127.0.0.1", foreign.context(), RunnerError),
            ("localhost", client.context(), RunnerTLSError),
            ("127.0.0.1", incompatible, RunnerProtocolError),
            ("127.0.0.1", stranger.context(), RunnerTLSError),
        ]:
            with pytest.raises(expected):
                TLSTransport(host, port, context).check()
        assert runner.workers[GmailPrepareSend.group].process is None
        settings.ISOLATED_RUNNER_URL = url
        assert GmailPrepareSend.run()["method"] == "POST"


@pytest.mark.usefixtures("adapters")
def test_urls_override_legacy_settings(isolated_runner, settings):
    """Exercise all local URL modes and preserve Unix health check support."""
    _, path = isolated_runner
    settings.ISOLATED_RUNNER_URL = "inline://"
    assert EchoFunction.run(value="inline")["pid"] == os.getpid()
    settings.ISOLATED_RUNNER_MODE = "inline"
    settings.ISOLATED_RUNNER_URL = "unix://" + path
    transport_for(settings.ISOLATED_RUNNER_URL, settings.ISOLATED_RUNNER_TLS).check()
    assert EchoFunction.run(value="socket")["pid"] != os.getpid()


@pytest.mark.parametrize(
    "url",
    [
        "http://host:90",
        "tls://host",
        "tls://host:0",
        "tls://user@host:9000",
        "tls://host:9000/path",
        "unix://relative",
        "inline://,tls://host:90",
        "tls://host:90,",
    ],
)
def test_invalid_runner_urls(url):
    with pytest.raises(ValueError):
        endpoints(url)


def test_incomplete_credentials_do_not_fall_back(tls_runner, settings):
    with tls_runner() as (runner, url):
        settings.ISOLATED_RUNNER_MODE = "inline"
        settings.ISOLATED_RUNNER_URL = url
        settings.ISOLATED_RUNNER_TLS = TLSConfig("", "", "")
        with pytest.raises(RunnerTLSError):
            GmailPrepareSend.run()
        assert runner.workers[GmailPrepareSend.group].process is None


@pytest.mark.usefixtures("adapters")
def test_dead_endpoint_is_not_replayed(tls_runner, settings):
    """A failed call consumes its turn without trying any other endpoint."""
    with tls_runner() as (healthy, live_url):
        with tls_runner() as (_, stopped_url):
            settings.ISOLATED_RUNNER_URL = f"{stopped_url},{live_url}"
        with pytest.raises(RunnerConnectionError):
            EchoFunction.run(value="first")
        assert healthy.workers[EchoFunction.group].process is None
        assert EchoFunction.run(value="second")["value"] == "second"


@pytest.mark.parametrize(
    "data, expected",
    [
        (None, RunnerTimeoutError),
        (frame({"unexpected": 1}), RunnerProtocolError),
        (frame({"runner_error": "unknown"}), RunnerProtocolError),
        (frame({"runner_error": "capacity", "result": {}}), RunnerProtocolError),
        (frame({"runner_error": "capacity"}), RunnerCapacityError),
        (b"\x00\x00\x00\x01{", RunnerProtocolError),
    ],
)
def test_probe_failure_categories(monkeypatch, data, expected):
    """Distinguish local timeouts, malformed frames and a capacity refusal."""

    @contextmanager
    def connect(self, deadline):
        client, peer = socket.socketpair()
        with client, peer:
            if data:
                peer.sendall(data)
            yield client

    monkeypatch.setattr(UnixSocketTransport, "connect", connect)
    transport = UnixSocketTransport("/unused")
    with pytest.raises(expected):
        if data:
            transport.check()
        else:
            transport.exchange({"health": 1}, timeout=0.05)


@pytest.mark.parametrize(
    "reply, expected",
    [
        ({"runner_error": "capacity"}, RunnerCapacityError),
        ({"version": 1}, RunnerConnectionError),
    ],
)
def test_early_refusal_after_broken_pipe(monkeypatch, reply, expected):
    """Only an infrastructure refusal can be trusted after a failed send."""

    @contextmanager
    def connect(self, deadline):
        client, peer = socket.socketpair()
        with client, peer:
            peer.sendall(frame(reply))
            peer.shutdown(socket.SHUT_RD)
            yield client

    monkeypatch.setattr(UnixSocketTransport, "connect", connect)
    with pytest.raises(expected):
        UnixSocketTransport("/unused").check()
