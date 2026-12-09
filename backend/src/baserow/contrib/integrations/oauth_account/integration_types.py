from datetime import datetime
from typing import Any, Dict, Optional

from django.contrib.auth.models import AbstractUser
from django.db.models import DateTimeField
from django.urls import URLResolver

from rest_framework import serializers

from baserow.core.application_types import SharedApplicationType
from baserow.core.integrations.types import IntegrationDict
from baserow.core.models import Application, WorkspaceUser
from baserow.core.registries import ImportExportConfig

from .models import OAuthAccountIntegrationMixin
from .providers import OAuthProvider


class OAuthAccountIntegrationDict(IntegrationDict):
    account_id: str
    account_email: str
    account_name: str
    scopes: list[str]
    access_token: str
    refresh_token: str
    expires_at: Optional[str]
    connected_at: Optional[str]
    connected_by_id: Optional[int]


class OAuthAccountIntegrationTypeMixin:
    """
    For the integration type of a model with `OAuthAccountIntegrationMixin`.
    The account is connected by signing in, through the endpoints under
    `/api/integrations/oauth/<type>/`, never by sending tokens to the
    integration API: only the name can be changed there.

    Put it before `IntegrationType` in the bases, and set `provider`. A type
    adding fields of its own extends the lists, e.g.
    `serializer_field_names = [*OAuthAccountIntegrationTypeMixin.serializer_field_names, "x"]`.
    """

    provider: OAuthProvider
    """How to sign in to the provider."""

    SerializedDict = OAuthAccountIntegrationDict

    serializer_field_names = [
        "connected",
        "account_email",
        "account_name",
        "scopes",
        "connected_at",
        "connected_by_name",
    ]
    serializer_field_overrides = {
        "connected": serializers.BooleanField(
            read_only=True,
            help_text="Whether an account is connected. False once the provider "
            "stopped accepting its tokens, or it was disconnected.",
        ),
        "account_email": serializers.CharField(read_only=True),
        "account_name": serializers.CharField(read_only=True),
        "scopes": serializers.ListField(
            child=serializers.CharField(),
            read_only=True,
            help_text="The permissions the account granted.",
        ),
        "connected_at": serializers.DateTimeField(read_only=True, allow_null=True),
        "connected_by_name": serializers.CharField(
            source="connected_by.first_name",
            read_only=True,
            allow_null=True,
            help_text="Who signed in. Services act as their account.",
        ),
    }
    request_serializer_field_names = []
    request_serializer_field_overrides = {}
    allowed_fields = []

    @property
    def sensitive_fields(self) -> list[str]:
        """
        The account and its tokens. Never in an export or a template: an
        imported integration must be connected again.
        """

        return self.get_connection_properties()

    @property
    def secret_fields(self) -> list[str]:
        return ["access_token", "refresh_token"]

    def get_connection_properties(self) -> list[str]:
        """
        :return: The serialized names of the fields a sign-in sets.
        """

        return [
            "connected_by_id" if name == "connected_by" else name
            for name in self.model_class.get_connection_fields()
        ]

    def get_sign_in_creation_values(self) -> dict:
        """
        :return: The values an integration a sign-in creates starts with, so
            the client the sign-in went through is the one it keeps using.
        """

        return {}

    def get_api_urls(self) -> list[URLResolver]:
        # The sign-in endpoints are shared by every OAuth account type, and
        # registered once by the integrations plugin.
        return []

    def is_enabled(self, user: AbstractUser | None = None) -> bool:
        """
        Whether accounts of this type can be connected. The sign-in endpoints
        answer as if a disabled type didn't exist.

        :param user: Who asks, when there's someone.
        :return: True unless the type is switched off, e.g. by a feature flag.
        """

        return True

    def supports_application_type(self, application_type) -> bool:
        """
        Not shared with the workspace for now: a workspace integration would let
        everyone who can use it act as the account that signed in. It can't be
        promoted, nor created at the workspace level.
        """

        return application_type.type != SharedApplicationType.type

    def enhance_queryset(self, queryset):
        return queryset.select_related("connected_by")

    def serialize_property(
        self,
        integration: OAuthAccountIntegrationMixin,
        prop_name: str,
        import_export_config=None,
        files_zip=None,
        storage=None,
        cache=None,
    ):
        value = super().serialize_property(
            integration,
            prop_name,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
        )
        return value.isoformat() if isinstance(value, datetime) else value

    def deserialize_property(self, prop_name, value, id_mapping, **kwargs):
        """Restore connection dates through the common import property hook."""

        if prop_name in self.get_connection_properties() and isinstance(
            field := self.model_class._meta.get_field(prop_name), DateTimeField
        ):
            return field.to_python(value)
        return super().deserialize_property(prop_name, value, id_mapping, **kwargs)

    def import_serialized(
        self,
        application: Application,
        serialized_values: Dict[str, Any],
        id_mapping: Dict,
        files_zip=None,
        storage=None,
        cache=None,
        import_export_config: Optional[ImportExportConfig] = None,
    ) -> OAuthAccountIntegrationMixin:
        """
        Only an executable copy keeps the account: a duplicate in a workspace,
        or a live or test execution copy, and only while whoever connected it is a
        member there. Anything else drops the account, tokens, scopes and who
        connected it, so the imported integration must be connected again:
        - a file or template, which anyone could have written;
        - a snapshot, which has no workspace: it never stores the account, so
          restoring one can't bring back an account that was disconnected, or
          one of a member who has left, since it was taken.
        """

        values = dict(serialized_values)
        if not self.keeps_connection(
            application, values, id_mapping, import_export_config
        ):
            for name in self.get_connection_properties():
                values.pop(name, None)
        return super().import_serialized(
            application,
            values,
            id_mapping,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
        )

    def keeps_connection(
        self,
        application: Application,
        values: Dict[str, Any],
        id_mapping: Dict,
        import_export_config: Optional[ImportExportConfig],
    ) -> bool:
        """
        :param application: Where the integration is imported.
        :param values: The serialized integration.
        :param id_mapping: The import's id mapping. A publish names the
            workspace it publishes from.
        :param import_export_config: How it's imported.
        :return: Whether the imported integration keeps the connected account.
        """

        config = import_export_config
        if config is None or getattr(config, "is_template", False):
            return False
        is_publishing = getattr(config, "is_publishing", False)
        is_duplicate = getattr(config, "is_duplicate", False)
        # Execution copies resolve their source workspace, unlike an archived
        # snapshot. They must retain the connection they execute with.
        workspace = application.get_workspace()
        is_execution_copy = application.workspace_id is None and workspace is not None
        if is_publishing or (is_duplicate and is_execution_copy):
            if not self.provider.keep_connection_in_published_copies:
                return False
        elif not (is_duplicate and self.provider.keep_connection_in_duplicates):
            return False
        workspace_id = workspace.id if workspace else None
        if workspace_id is None and is_publishing:
            workspace_id = (id_mapping or {}).get("import_workspace_id")
        connected_by_id = values.get("connected_by_id")
        if workspace_id is None or not isinstance(connected_by_id, int):
            return False
        return WorkspaceUser.objects.filter(
            workspace_id=workspace_id, user_id=connected_by_id
        ).exists()
