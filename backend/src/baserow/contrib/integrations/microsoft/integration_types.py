from django.contrib.auth.models import AbstractUser

from rest_framework import serializers

from baserow.contrib.integrations.oauth_account.integration_types import (
    OAuthAccountIntegrationDict,
    OAuthAccountIntegrationTypeMixin,
)
from baserow.core.feature_flags import (
    FF_MICROSOFT_INTEGRATION,
    feature_flag_is_enabled,
)
from baserow.core.integrations.registries import IntegrationType
from baserow.core.models import Application

from .models import MicrosoftIntegration
from .provider import MicrosoftProvider


class MicrosoftIntegrationType(OAuthAccountIntegrationTypeMixin, IntegrationType):
    """
    A Microsoft account, connected by signing in with Microsoft through the
    OAuth account endpoints, never by sending tokens to the integration API.
    """

    type = "microsoft"
    model_class = MicrosoftIntegration
    provider = MicrosoftProvider()

    class SerializedDict(OAuthAccountIntegrationDict):
        tenant_id: str
        client_mode: str
        client_id: str
        client_secret: str
        connected_client: str

    allowed_fields = ["client_mode", "client_id", "client_secret"]
    request_serializer_field_names = allowed_fields
    secret_field_dependencies = {"client_secret": ["client_id", "client_mode"]}

    serializer_field_names = [
        *OAuthAccountIntegrationTypeMixin.serializer_field_names,
        "account_type",
        *allowed_fields,
    ]
    serializer_field_overrides = {
        **OAuthAccountIntegrationTypeMixin.serializer_field_overrides,
        "account_type": serializers.CharField(
            read_only=True,
            help_text="`work_or_school`, `personal`, or empty before the first "
            "sign-in.",
        ),
    }

    @property
    def sensitive_fields(self) -> list[str]:
        return [*super().sensitive_fields, "client_secret"]

    @property
    def secret_fields(self) -> list[str]:
        return [*super().secret_fields, "client_secret"]

    def is_enabled(self, user: AbstractUser | None = None) -> bool:
        return feature_flag_is_enabled(FF_MICROSOFT_INTEGRATION, user=user)

    def get_dropped_secrets(
        self, values: dict, instance: MicrosoftIntegration
    ) -> set[str]:
        """Discard the custom secret when switching to the installation client."""
        return {"client_secret"} if values.get("client_mode") == "default" else set()

    def prepare_values(
        self,
        values: dict,
        user: AbstractUser,
        application: Application | None = None,
        instance: MicrosoftIntegration | None = None,
    ) -> dict:
        """
        Validate availability and invalidate tokens when client settings change.

        Updates hold the integration lock shared with OAuth callbacks. Advancing
        the generation prevents an in-flight sign-in from restoring old tokens.
        Client settings stay outside the undo log through secret dependencies.

        :raises FeatureDisabledException: When the feature flag is off.
        """

        feature_flag_is_enabled(
            FF_MICROSOFT_INTEGRATION, user=user, raise_if_disabled=True
        )
        values = super().prepare_values(
            values, user, application=application, instance=instance
        )
        if values.get("client_mode") == "default":
            values["client_secret"] = ""
        if instance and any(
            key in values and values[key] != getattr(instance, key)
            for key in self.allowed_fields
        ):
            fields = instance.clear_tokens()
            instance.generation += 1
            instance.save(update_fields=[*fields, "generation"])
        return values

    def deserialize_property(self, prop_name, value, id_mapping, **kwargs):
        """Use the model default for a client secret redacted from an export."""
        if prop_name == "client_secret" and value is None:
            return self.model_class._meta.get_field(prop_name).get_default()
        return super().deserialize_property(prop_name, value, id_mapping, **kwargs)
