from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai.providers.openai import OpenAIProvider

from .http import create_address_validating_async_client


class _AddressValidatingClientMixin:
    """Gives a provider an address validating HTTP client that it owns."""

    def __init__(self, *, base_url: str, api_key: str | None = None) -> None:
        http_client = create_address_validating_async_client()
        super().__init__(base_url=base_url, api_key=api_key, http_client=http_client)
        # A client that is passed in stays the caller's to close. This one is the
        # provider's, so it closes and reopens with the model scopes, like the
        # client a provider creates itself.
        self._own_http_client = http_client
        self._http_client_factory = create_address_validating_async_client


class AddressValidatingOpenAIProvider(_AddressValidatingClientMixin, OpenAIProvider):
    """An OpenAI provider for a URL set by a workspace or an AI integration."""


class AddressValidatingOllamaProvider(_AddressValidatingClientMixin, OllamaProvider):
    """An Ollama provider for a host set by a workspace or an AI integration."""
