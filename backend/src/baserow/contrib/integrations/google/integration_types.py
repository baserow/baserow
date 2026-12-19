from django.contrib.auth.models import AbstractUser
from django.urls import path

from baserow.contrib.integrations.oauth_account.integration_types import (
    OAuthAccountIntegrationDict,
    OAuthAccountIntegrationTypeMixin,
)
from baserow.core.feature_flags import FF_GOOGLE_INTEGRATION, feature_flag_is_enabled
from baserow.core.integrations.registries import IntegrationType

from .models import GoogleIntegration
from .providers import GoogleOAuthProvider


class GoogleIntegrationType(OAuthAccountIntegrationTypeMixin, IntegrationType):
    """Configure the OAuth client while delegating account lifecycle to shared OAuth."""

    type = "google"
    model_class = GoogleIntegration
    provider = GoogleOAuthProvider()

    class SerializedDict(OAuthAccountIntegrationDict):
        client_mode: str
        client_id: str
        client_secret: str
        connected_client: str

    allowed_fields = ["client_mode", "client_id", "client_secret"]
    serializer_field_names = [
        *OAuthAccountIntegrationTypeMixin.serializer_field_names,
        *allowed_fields,
    ]
    request_serializer_field_names = allowed_fields
    secret_field_dependencies = {"client_secret": ["client_id", "client_mode"]}

    @property
    def sensitive_fields(self):
        return [*super().sensitive_fields, "client_secret"]

    @property
    def secret_fields(self):
        return [*super().secret_fields, "client_secret"]

    def is_enabled(self, user: AbstractUser | None = None) -> bool:
        return feature_flag_is_enabled(FF_GOOGLE_INTEGRATION, user=user)

    def get_api_urls(self):
        from .api import GoogleCalendarsView

        return [
            path(
                "integrations/google/<int:integration_id>/calendars/",
                GoogleCalendarsView.as_view(),
                name="google_calendars",
            )
        ]

    def get_sign_in_creation_values(self):
        """A sign-in creates an integration only through the installation client."""

        return {"client_mode": "default"}

    def get_dropped_secrets(self, values, instance):
        """Discard the custom secret when switching to the installation client."""
        return {"client_secret"} if values.get("client_mode") == "default" else set()

    def prepare_values(self, values, user, application=None, instance=None):
        """
        Prepare client settings and invalidate credentials when the client changes.

        Switching to the installation client discards the saved custom secret.
        An existing integration loses its tokens and advances its generation so
        an in-flight sign-in cannot restore credentials for the previous client.
        Client settings are excluded from the action log: undo restores ordinary
        fields, but keeps the new client and requires the account to reconnect.

        Update callers hold the parent Integration row lock shared with OAuth
        callbacks, then read the provider fields, serializing generation changes.
        """
        feature_flag_is_enabled(
            FF_GOOGLE_INTEGRATION, user=user, raise_if_disabled=True
        )
        values = super().prepare_values(values, user, application, instance)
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
