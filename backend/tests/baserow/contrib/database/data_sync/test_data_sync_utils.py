import ipaddress
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from django.test.utils import override_settings

import netifaces
import pytest
import requests
import responses

from advocate.exceptions import UnacceptableAddressException
from baserow.contrib.database.data_sync.utils import (
    ServerLocalAddressValidator,
    SpooledRows,
    get_data_sync_request_function,
    get_data_sync_session,
)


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
