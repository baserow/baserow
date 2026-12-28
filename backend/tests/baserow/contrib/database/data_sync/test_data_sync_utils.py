import ipaddress
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from django.test.utils import override_settings

import netifaces
import pytest
import requests
import responses
from celery.exceptions import SoftTimeLimitExceeded

from advocate.exceptions import UnacceptableAddressException
from baserow.config.celery import _TaskRun
from baserow.contrib.database.data_sync.utils import (
    ServerLocalAddressValidator,
    SpooledRows,
    get_data_sync_request_function,
    get_data_sync_session,
)
from tests.baserow.core.test_http_client import answer, local_server, stall, trickle


@override_settings(BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS=True)
def test_data_sync_session_bounds_each_read_and_recovers_after_timeout(monkeypatch):
    base = "http://example.test/"
    routes = {
        base: answer(),
        base + "slow": trickle(length=10),
        base + "stalled": stall(seconds=3),
    }
    with local_server(routes) as (proxy, seen), get_data_sync_session() as session:
        monkeypatch.setenv("http_proxy", proxy)
        monkeypatch.setenv("no_proxy", "")
        assert session.get(base, timeout=1).json() == {}
        # Takes a second in total, but never half a second without a byte.
        assert session.get(base + "slow", timeout=0.5).content == b"x" * 10
        start = time.monotonic()
        with pytest.raises(requests.Timeout):
            session.get(base + "stalled", timeout=0.5)
        assert time.monotonic() - start < 2
        assert session.get(base, timeout=1).json() == {}
        assert [path for _, path in seen] == [
            base,
            base + "slow",
            base + "stalled",
            base,
        ]


@override_settings(BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS=True)
def test_data_sync_session_reuses_its_connection_within_the_task_deadline(
    monkeypatch,
):
    page, slow = "http://example.test/", "http://example.test/slow"
    clients = []

    def answer_page(handler):
        clients.append(handler.client_address)
        answer()(handler)

    def answer_slowly(handler):
        clients.append(handler.client_address)
        trickle(length=30)(handler)

    with (
        local_server({page: answer_page, slow: answer_slowly}) as (proxy, _),
        get_data_sync_session() as session,
    ):
        monkeypatch.setenv("http_proxy", proxy)
        monkeypatch.setenv("no_proxy", "")
        for _ in range(3):
            session.get(page, timeout=5)
        run = _TaskRun("data-sync")
        run.set_time_limits(0.5, None, None)
        start = time.monotonic()
        with pytest.raises(SoftTimeLimitExceeded):
            run.call(session.get, slow, timeout=5)
        assert time.monotonic() - start < 2
    assert len(clients) == 4
    assert len(set(clients)) == 1


@override_settings(BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS=True)
def test_data_sync_proxy_cannot_trickle_past_task_deadline(monkeypatch):
    url = "http://example.test/ical.ics"
    with local_server({url: trickle(length=30)}) as (proxy, seen):
        monkeypatch.setenv("http_proxy", proxy)
        monkeypatch.setenv("no_proxy", "")
        run = _TaskRun("data-sync")
        run.set_time_limits(0.5, None, None)
        start = time.monotonic()
        with pytest.raises(SoftTimeLimitExceeded):
            run.call(get_data_sync_request_function(), "GET", url, timeout=5)
        assert time.monotonic() - start < 2
        assert seen == [("GET", url)]


@pytest.mark.parametrize(
    "ip,allowed",
    [
        ("::1", False),
        ("169.254.169.254", False),
        ("::ffff:127.0.0.1", False),
        ("10.9.8.7", False),
        ("10.0.0.5", True),
        ("93.184.216.34", True),
    ],
)
def test_server_local_address_validator(monkeypatch, ip, allowed):
    monkeypatch.setattr(
        "baserow.core.utils._get_local_addresses",
        lambda: {ipaddress.ip_address("10.9.8.7")},
    )
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    sockaddr = (ip, 8081, 0, 0) if family == socket.AF_INET6 else (ip, 8081)
    addrinfo = (family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)
    assert ServerLocalAddressValidator().is_addrinfo_allowed(addrinfo) is allowed


def test_server_local_address_validator_survives_vanishing_interface(monkeypatch):
    real_interfaces = netifaces.interfaces
    monkeypatch.setattr(
        netifaces, "interfaces", lambda: real_interfaces() + ["vethgone0"]
    )
    assert ServerLocalAddressValidator().is_ip_allowed("10.255.255.1") is True


@override_settings(BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS=True)
@responses.activate
def test_data_sync_requests_check_redirect_targets():
    responses.add(
        responses.GET,
        "http://192.168.1.10:8081/",
        status=302,
        headers={"Location": "http://127.0.0.1:8081/"},
    )
    responses.add_passthru("http://127.0.0.1:8081")
    with pytest.raises(UnacceptableAddressException):
        get_data_sync_request_function()("GET", "http://192.168.1.10:8081/", timeout=5)


@pytest.mark.parametrize("allow_private", [True, False])
def test_data_sync_requests_through_proxy(monkeypatch, allow_private):
    received = []

    class Proxy(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(self.path)
            self.send_response(200)
            self.end_headers()

    proxy = HTTPServer(("127.0.0.1", 0), Proxy)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{proxy.server_port}")
    monkeypatch.setenv("no_proxy", "")
    url = "http://127.0.0.1:80/ical.ics"
    request = get_data_sync_request_function()
    with override_settings(BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS=allow_private):
        if allow_private:
            assert request("GET", url, timeout=5).status_code == 200
        else:
            with pytest.raises(requests.exceptions.ProxyError):
                request("GET", url, timeout=5)
    proxy.shutdown()
    assert received == ([url] if allow_private else [])


@override_settings(BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS=False)
def test_get_data_sync_request_function_rejects_private_ip():
    # Port 80 is in advocate's whitelist, so the private IP check itself is hit.
    with pytest.raises(UnacceptableAddressException):
        get_data_sync_request_function()("GET", "http://10.0.0.1:80/", timeout=5)


@override_settings(BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS=False)
def test_get_data_sync_session_rejects_private_ip():
    with pytest.raises(UnacceptableAddressException):
        get_data_sync_session().get("http://10.0.0.1:80/", timeout=5)


def test_spooled_rows_can_be_read_more_than_once_in_batches():
    source_rows = [{"id": 1, "name": "A"}, {"id": 2}, {"id": 3, "name": "C"}]

    with SpooledRows(iter(source_rows), batch_size=2) as rows:
        assert len(rows) == 3
        assert rows.property_keys == {"id", "name"}
        assert list(rows.batches()) == [tuple(source_rows[:2]), (source_rows[2],)]
        assert list(rows) == source_rows
        assert list(rows) == source_rows


def test_spooled_rows_without_rows():
    with SpooledRows(iter([]), batch_size=2) as rows:
        assert len(rows) == 0
        assert rows.property_keys == set()
        assert list(rows) == []


def test_spooling_stops_before_fetching_another_batch(mocker):
    run = _TaskRun("spool")
    run.set_time_limits(10, None, None)
    file = mocker.patch("tempfile.TemporaryFile").return_value

    def rows():
        run.check_time_limits(float("inf"))
        yield {"id": 1}
        pytest.fail("Started the next batch")

    with pytest.raises(SoftTimeLimitExceeded):
        run.call(SpooledRows, rows(), batch_size=1)
    file.close.assert_called_once()
