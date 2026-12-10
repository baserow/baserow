"""Google-specific configuration for the shared OAuth account implementation."""

from django.conf import settings

from baserow.contrib.integrations.oauth_account.exceptions import (
    OAuthFailed,
    ProviderUnavailable,
)
from baserow.contrib.integrations.oauth_account.providers import (
    REQUEST_EXCEPTIONS,
    AccountIdentity,
    OAuthClient,
    OAuthProvider,
    TokenSet,
)
from baserow.contrib.integrations.utils import send_http_request
from baserow.core.fields import is_unreadable_secret

GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"


class GoogleOAuthProvider(OAuthProvider):
    name = "Google"
    base_scopes = ["openid", "email"]

    def get_instance_client(self) -> OAuthClient | None:
        """Return the installation client only when both credentials are configured."""
        if settings.GOOGLE_OAUTH_CLIENT_ID and settings.GOOGLE_OAUTH_CLIENT_SECRET:
            return OAuthClient(
                settings.GOOGLE_OAUTH_CLIENT_ID, settings.GOOGLE_OAUTH_CLIENT_SECRET
            )
        return None

    def get_client(self, integration=None) -> OAuthClient | None:
        """
        Return the configured client, or None when its credentials are unavailable.

        An incomplete or unreadable custom client never falls back to the
        installation client, because its tokens belong to a different client.
        """
        if integration is not None and integration.client_mode == "custom":
            if (
                not integration.client_id
                or not integration.client_secret
                or is_unreadable_secret(integration.client_secret)
            ):
                return None
            return OAuthClient(integration.client_id, integration.client_secret)
        return self.get_instance_client()

    def missing_scopes(self, granted, required) -> list[str]:
        """A Sheets write grant also authorizes Sheets read-only operations."""
        granted = self.normalize_scopes(granted)
        if "https://www.googleapis.com/auth/spreadsheets" in granted:
            granted.append("https://www.googleapis.com/auth/spreadsheets.readonly")
        return super().missing_scopes(granted, required)

    def get_authorization_endpoint(self, client: OAuthClient) -> str:
        return "https://accounts.google.com/o/oauth2/v2/auth"

    def get_token_endpoint(self, client: OAuthClient) -> str:
        return "https://oauth2.googleapis.com/token"

    def get_extra_authorization_params(self) -> dict[str, str]:
        """Request offline access and retain grants when adding service permissions."""
        return {
            "access_type": "offline",
            "include_granted_scopes": "true",
            "prompt": "consent",
        }

    def normalize_scope(self, scope: str) -> str:
        """Match Google's expanded email grant to the OIDC alias we request."""
        return (
            "https://www.googleapis.com/auth/userinfo.email"
            if scope == "email"
            else scope
        )

    def identify(
        self, client: OAuthClient, token_set: TokenSet, deadline: float
    ) -> AccountIdentity:
        """
        Resolve the verified account through OpenID without mailbox read access.

        :param deadline: Monotonic deadline shared with the sign-in operation.
        :return: Account identity with the client fingerprint used for this sign-in.
        :raises ProviderUnavailable: When Google cannot be reached.
        :raises OAuthFailed: When Google does not return a verified account identity.
        """
        try:
            response = send_http_request(
                method="GET",
                url="https://openidconnect.googleapis.com/v1/userinfo",
                headers={"Authorization": f"Bearer {token_set.access_token}"},
                deadline=deadline,
                allow_redirects=False,
                send_netrc_credentials=False,
            )
        except REQUEST_EXCEPTIONS as exc:
            raise ProviderUnavailable("Google could not be reached.") from exc
        try:
            identity = response.json()
        except ValueError:
            identity = None
        if (
            response.status_code != 200
            or not isinstance(identity, dict)
            or not isinstance(identity.get("sub"), str)
            or not isinstance(identity.get("email"), str)
            or identity.get("email_verified") is not True
        ):
            raise OAuthFailed("Google did not identify a verified account.")
        return AccountIdentity(
            account_id=identity["sub"],
            email=identity["email"],
            name=identity.get("name", ""),
            extra={"connected_client": client.fingerprint},
        )
