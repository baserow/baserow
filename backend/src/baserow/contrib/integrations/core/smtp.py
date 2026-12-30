import smtplib
from contextlib import suppress

from django.conf import settings
from django.core.mail.backends.smtp import EmailBackend

from baserow.core.utils import is_hostname_safe, resolve_and_validate_hostname


class SMTPAddressNotAllowed(Exception):
    """The integration's SMTP server did not resolve to public addresses."""


def _allows_private_addresses(host: str) -> bool:
    return (
        settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS is True
        or host.lower() in settings.INTEGRATIONS_ALLOWED_SMTP_HOSTS
    )


def is_smtp_host_allowed(host: str) -> bool:
    """Check a workflow before it starts. The connection checks the host again."""

    return _allows_private_addresses(host) or is_hostname_safe(host)


class _PublicSMTP(smtplib.SMTP):
    def _get_socket(self, host, port, timeout):
        """
        Connect to a checked address while keeping the original hostname for
        certificate verification. Try addresses in DNS order, just as
        socket.create_connection does, and propagate the last connection error.
        """

        try:
            addresses = resolve_and_validate_hostname(host)
        except ValueError as exc:
            raise SMTPAddressNotAllowed from exc

        for address in addresses[:-1]:
            with suppress(OSError):
                return super()._get_socket(address, port, timeout)
        return super()._get_socket(addresses[-1], port, timeout)


class _PublicSMTPSSL(smtplib.SMTP_SSL, _PublicSMTP):
    """SMTP_SSL wraps the socket it gets from super()._get_socket in TLS."""


class IntegrationEmailBackend(EmailBackend):
    """Apply the instance's address policy to user-configured SMTP servers."""

    @property
    def connection_class(self):
        if _allows_private_addresses(self.host):
            return super().connection_class
        return _PublicSMTPSSL if self.use_ssl else _PublicSMTP
