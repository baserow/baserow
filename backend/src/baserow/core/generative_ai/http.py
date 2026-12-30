import typing
from urllib.parse import urlsplit

from django.conf import settings

import anyio
import httpcore2
import httpx2

from baserow.core.task_limits import task_timeout
from baserow.core.utils import get_all_ips, resolve_and_validate_hostname

# The provider SDKs send their request timeout for every phase, which would also
# let a connection attempt wait that long.
AI_PROVIDER_CONNECT_TIMEOUT = 10
# The OpenAI SDK's own timeout and connection limits.
AI_PROVIDER_TIMEOUT = 600
AI_PROVIDER_MAX_CONNECTIONS = 1000
AI_PROVIDER_MAX_KEEPALIVE_CONNECTIONS = 100

# The serializer context key that makes the provider settings serializers check
# the address of a URL: on when a workspace or an AI integration saves it.
VALIDATE_URL_ADDRESS_CONTEXT = "validate_url_address"

UNSAFE_AI_PROVIDER_ADDRESS_MESSAGE = (
    "The AI provider URL could not be resolved, or it points to a private, local "
    "or reserved address, which this Baserow instance does not allow."
)
UNSAFE_AI_PROVIDER_URL_MESSAGE = (
    "This URL points to a private, local or reserved address, which this Baserow "
    "instance does not allow."
)


class UnsafeAIProviderAddress(httpx2.ConnectError):
    """The AI provider resolves to an address Baserow must not connect to."""

    def __init__(self) -> None:
        # Never the resolved addresses: they would tell what an internal name
        # resolves to.
        super().__init__(UNSAFE_AI_PROVIDER_ADDRESS_MESSAGE)


def allows_private_ai_provider_addresses() -> bool:
    """
    :return: Whether AI provider URLs set by a workspace or an AI integration may
        point to private, local or reserved addresses on this instance.
    """

    return bool(settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS)


def is_ai_provider_url_address_allowed(url: str) -> bool:
    """
    Tells whether a workspace or an AI integration may save this AI provider URL,
    so that a URL that can't work is refused with a clear error. A hostname can
    resolve to another address later, so the clients below check every address
    they connect to.

    :param url: The base URL or host of the AI provider.
    :return: False when the hostname resolves to a private, local or reserved
        address while the instance doesn't allow those. A hostname that doesn't
        resolve right now, or that isn't a valid hostname, can't be judged, so it
        is left to the clients.
    """

    if allows_private_ai_provider_addresses():
        return True
    try:
        hostname = urlsplit(url).hostname
        resolves = bool(hostname) and bool(get_all_ips(hostname))
    except ValueError:
        return True
    if not resolves:
        return True
    try:
        resolve_and_validate_hostname(hostname, False)
    except ValueError:
        return False
    return True


def get_upload_timeout(max_retries: int) -> httpx2.Timeout:
    """
    The provider SDKs apply their timeout to every attempt, so the time left in the
    task is shared between them.

    :param max_retries: How many times the SDK retries a failed request.
    :return: The timeout of one attempt to upload a file.
    """

    attempts = max_retries + 1
    return httpx2.Timeout(
        task_timeout(AI_PROVIDER_TIMEOUT * attempts) / attempts,
        connect=AI_PROVIDER_CONNECT_TIMEOUT,
    )


def _cap_connect_timeout(timeout: float | None) -> float:
    if timeout is None:
        return AI_PROVIDER_CONNECT_TIMEOUT
    return min(timeout, AI_PROVIDER_CONNECT_TIMEOUT)


class _AddressValidatingAsyncBackend(httpcore2.AsyncNetworkBackend):
    """
    Resolves the host itself, checks every address, and connects to a checked
    address. Checking and connecting to the same address means a DNS answer that
    changes between the two can't point the connection somewhere else. TLS still
    verifies the certificate against the original hostname, which httpcore2 passes
    separately when it starts TLS.
    """

    def __init__(self) -> None:
        self._backend = httpcore2.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: typing.Iterable | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        try:
            addresses = await anyio.to_thread.run_sync(
                resolve_and_validate_hostname, host, False
            )
        except ValueError as exc:
            raise UnsafeAIProviderAddress() from exc

        error: Exception | None = None
        for address in addresses:
            try:
                return await self._backend.connect_tcp(
                    address,
                    port,
                    timeout=_cap_connect_timeout(timeout),
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore2.ConnectError, httpcore2.ConnectTimeout, OSError) as exc:
                error = exc
        raise httpcore2.ConnectError(str(error)) from error

    async def connect_unix_socket(self, *args, **kwargs):
        raise UnsafeAIProviderAddress()

    async def sleep(self, seconds: float) -> None:
        await self._backend.sleep(seconds)


class _AddressValidatingBackend(httpcore2.NetworkBackend):
    """The synchronous `_AddressValidatingAsyncBackend`."""

    def __init__(self) -> None:
        self._backend = httpcore2.SyncBackend()

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: typing.Iterable | None = None,
    ) -> httpcore2.NetworkStream:
        try:
            addresses = resolve_and_validate_hostname(host, False)
        except ValueError as exc:
            raise UnsafeAIProviderAddress() from exc

        error: Exception | None = None
        for address in addresses:
            try:
                return self._backend.connect_tcp(
                    address,
                    port,
                    timeout=_cap_connect_timeout(timeout),
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore2.ConnectError, httpcore2.ConnectTimeout, OSError) as exc:
                error = exc
        raise httpcore2.ConnectError(str(error)) from error

    def connect_unix_socket(self, *args, **kwargs):
        raise UnsafeAIProviderAddress()

    def sleep(self, seconds: float) -> None:
        self._backend.sleep(seconds)


class _AddressValidatingAsyncTransport(httpx2.AsyncHTTPTransport):
    def __init__(self) -> None:
        super().__init__(trust_env=False)
        # The pool httpx2 builds, with the validating backend.
        self._pool = httpcore2.AsyncConnectionPool(
            ssl_context=httpx2.create_ssl_context(trust_env=False),
            max_connections=AI_PROVIDER_MAX_CONNECTIONS,
            max_keepalive_connections=AI_PROVIDER_MAX_KEEPALIVE_CONNECTIONS,
            keepalive_expiry=5,
            http1=True,
            http2=False,
            network_backend=_AddressValidatingAsyncBackend(),
        )


class _AddressValidatingTransport(httpx2.HTTPTransport):
    def __init__(self) -> None:
        super().__init__(trust_env=False)
        # The pool httpx2 builds, with the validating backend.
        self._pool = httpcore2.ConnectionPool(
            ssl_context=httpx2.create_ssl_context(trust_env=False),
            max_connections=AI_PROVIDER_MAX_CONNECTIONS,
            max_keepalive_connections=AI_PROVIDER_MAX_KEEPALIVE_CONNECTIONS,
            keepalive_expiry=5,
            http1=True,
            http2=False,
            network_backend=_AddressValidatingBackend(),
        )


def create_address_validating_async_client() -> httpx2.AsyncClient:
    """
    An HTTP client for an AI provider whose URL was set by a workspace or an AI
    integration. It never reaches private, local or reserved addresses, ignores
    proxy environment variables and does not follow redirects.

    :return: The client, which the caller closes.
    """

    return httpx2.AsyncClient(
        transport=_AddressValidatingAsyncTransport(),
        timeout=httpx2.Timeout(
            AI_PROVIDER_TIMEOUT, connect=AI_PROVIDER_CONNECT_TIMEOUT
        ),
        follow_redirects=False,
        trust_env=False,
    )


def create_address_validating_client() -> httpx2.Client:
    """
    The synchronous `create_address_validating_async_client`.

    :return: The client, which the caller closes.
    """

    return httpx2.Client(
        transport=_AddressValidatingTransport(),
        timeout=httpx2.Timeout(
            AI_PROVIDER_TIMEOUT, connect=AI_PROVIDER_CONNECT_TIMEOUT
        ),
        follow_redirects=False,
        trust_env=False,
    )
