from django.db import models

from baserow.contrib.integrations.oauth_account.models import (
    OAuthAccountIntegrationMixin,
)
from baserow.core.fields import EncryptedTextField
from baserow.core.integrations.models import Integration

# The tenant every personal Microsoft account signs in from.
PERSONAL_ACCOUNT_TENANT_ID = "9188040d-6c67-4c5b-b112-36a304b66dad"


class MicrosoftIntegration(OAuthAccountIntegrationMixin, Integration):
    """
    One Microsoft account, signed in through an instance or custom Entra app. Services
    act as that account with a delegated token, asked for with the permissions
    they need when they need them.
    """

    client_mode = models.CharField(
        max_length=16,
        choices=[("default", "Instance"), ("custom", "Custom")],
        default="default",
        db_default="default",
    )
    client_id = models.CharField(max_length=2000, blank=True, default="", db_default="")
    client_secret = EncryptedTextField(
        context="integrations.microsoftintegration.client_secret",
        blank=True,
        default="",
        db_default="",
    )
    connected_client = models.CharField(
        max_length=64, blank=True, default="", db_default=""
    )

    tenant_id = models.CharField(
        max_length=64,
        blank=True,
        default="",
        db_default="",
        help_text="The tenant (`tid`) the account signed in from.",
    )
    access_token = EncryptedTextField(
        context="integrations.microsoftintegration.access_token",
        blank=True,
        default="",
        db_default="",
    )
    refresh_token = EncryptedTextField(
        context="integrations.microsoftintegration.refresh_token",
        blank=True,
        default="",
        db_default="",
    )

    extra_connection_fields = ("tenant_id", "connected_client")

    @property
    def connected(self) -> bool:
        """Keep tokens bound to their client; retain legacy instance connections."""

        from .provider import MicrosoftProvider

        if self.client_mode == "default" and not self.connected_client:
            return super().connected
        client = MicrosoftProvider().get_client(self)
        # Older connections used a full-credentials fingerprint. Accept it only
        # while the credentials still match; after a secret change it cannot
        # identify the original client safely without prior normalization.
        return bool(
            super().connected
            and client
            and self.connected_client
            in (MicrosoftProvider.connection_fingerprint(client), client.fingerprint)
        )

    @classmethod
    def get_cleared_token_values(cls) -> dict:
        return {**super().get_cleared_token_values(), "connected_client": ""}

    @property
    def is_personal_account(self) -> bool:
        return self.tenant_id == PERSONAL_ACCOUNT_TENANT_ID

    @property
    def account_type(self) -> str:
        if not self.account_id:
            return ""
        return "personal" if self.is_personal_account else "work_or_school"
