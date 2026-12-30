from io import BytesIO
from unittest.mock import MagicMock, call, patch

import pytest

from baserow.contrib.integrations.core.smtp import (
    IntegrationEmailBackend,
    SMTPAddressNotAllowed,
)


def _backend(implicit_tls=True):
    return IntegrationEmailBackend(
        host="smtp.example.com",
        port=465 if implicit_tls else 587,
        username="",
        password="",
        use_ssl=implicit_tls,
        use_tls=not implicit_tls,
        timeout=5,
    )


@pytest.mark.parametrize("addresses", [[], ["1.1.1.1", "fd00::1"]])
def test_smtp_requires_all_addresses_to_be_public(settings, addresses):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = False
    backend = _backend()

    with (
        patch("baserow.core.utils.get_all_ips", return_value=addresses),
        patch("socket.create_connection", side_effect=AssertionError) as connect,
        pytest.raises(SMTPAddressNotAllowed),
    ):
        backend.open()

    connect.assert_not_called()


@pytest.mark.parametrize("implicit_tls", [False, True])
def test_smtp_uses_checked_addresses_and_the_configured_tls_name(
    settings, implicit_tls
):
    settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = False
    settings.INTEGRATIONS_ALLOWED_SMTP_HOSTS = {"postfix"}
    host = "smtp.example.com"
    port = 465 if implicit_tls else 587
    backend = _backend(implicit_tls)
    sock = MagicMock()
    replies = b"220 Ready\r\n"
    if not implicit_tls:
        replies += b"250-mail\r\n250 STARTTLS\r\n220 Ready\r\n"
    sock.makefile.return_value = BytesIO(replies + b"221 Bye\r\n")
    addresses = ["2606:4700:4700::1111", "1.1.1.1"]
    with (
        patch("baserow.core.utils.get_all_ips", return_value=addresses) as resolve,
        patch("socket.create_connection", side_effect=[OSError(), sock]) as connect,
        patch.object(backend.ssl_context, "wrap_socket", return_value=sock) as wrap,
    ):
        assert backend.open()
        backend.close()

    resolve.assert_called_once_with(host)
    assert connect.call_args_list == [call((ip, port), 5, None) for ip in addresses]
    wrap.assert_called_once_with(sock, server_hostname=host)
