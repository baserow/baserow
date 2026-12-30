import smtplib
from contextlib import suppress

from django.conf import settings
from django.core.mail.backends.smtp import EmailBackend

from baserow.contrib.integrations.core.constants import SMTP_EMAIL_TIMEOUT
from baserow.contrib.integrations.core.models import SMTPIntegration
from baserow.core.fields import is_unreadable_secret
from baserow.core.services.exceptions import (
    ServiceImproperlyConfiguredDispatchException,
)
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
    """Send through an integration without inheriting the instance's SMTP account."""

    def __init__(self, integration: SMTPIntegration):
        # Django substitutes the instance's mail host for an empty host and
        # the instance's credentials for a None username or password.
        if not integration.host:
            raise ServiceImproperlyConfiguredDispatchException(
                "Choose a server for this SMTP integration."
            )
        if is_unreadable_secret(integration.password):
            raise ServiceImproperlyConfiguredDispatchException(
                "The password of this SMTP server can't be read. Enter it again in "
                "the integration."
            )
        super().__init__(
            host=integration.host,
            port=integration.port,
            username=integration.username or "",
            password=integration.password or "",
            use_tls=integration.use_tls,
            use_ssl=integration.use_ssl,
            timeout=SMTP_EMAIL_TIMEOUT,
        )

    @property
    def connection_class(self):
        if _allows_private_addresses(self.host):
            return super().connection_class
        return _PublicSMTPSSL if self.use_ssl else _PublicSMTP
