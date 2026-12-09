from typing import Any, Dict

from baserow.contrib.integrations.postgresql.models import PostgreSQLIntegration
from baserow.core.application_types import SharedApplicationType
from baserow.core.integrations.registries import IntegrationType
from baserow.core.integrations.types import IntegrationDict
from baserow.core.postgresql.connection import DEFAULT_PORT, DEFAULT_SSLMODE


class PostgreSQLIntegrationType(IntegrationType):
    type = "postgresql"
    model_class = PostgreSQLIntegration

    class SerializedDict(IntegrationDict):
        host: str
        port: int
        database: str
        username: str
        password: str
        sslmode: str

    serializer_field_names = [
        "host",
        "port",
        "database",
        "username",
        "password",
        "sslmode",
    ]
    request_serializer_field_names = serializer_field_names
    allowed_fields = serializer_field_names
    sensitive_fields = serializer_field_names
    secret_fields = ["password"]
    # Changing where the connection goes, or weakening its SSL mode, would send
    # the stored password somewhere its owner never agreed to. The database and
    # the user are checked by the same server, so they may change freely.
    secret_field_dependencies = {
        "password": ["host", "port", "database", "username", "sslmode"]
    }

    serializer_field_extra_kwargs = {
        "port": {"min_value": 1, "max_value": 65535},
        "password": {
            "help_text": "The PostgreSQL password. Write-only: it is never "
            "returned, see `has_password`. Omit it to keep the stored password; "
            "send an empty string to clear it."
        },
    }

    def get_api_urls(self):
        from django.urls import include, path

        from baserow.contrib.integrations.api.postgresql import urls as api_urls

        return [
            path(
                "integrations/postgresql/",
                include(api_urls, namespace="postgresql_integration"),
            )
        ]

    def supports_application_type(self, application_type) -> bool:
        # The shared application holds the workspace integrations, which the
        # builders and automations of the workspace use.
        return application_type.type in (
            "builder",
            "automation",
            SharedApplicationType.type,
        )

    def deserialize_property(
        self,
        prop_name: str,
        value: Any,
        id_mapping: Dict[str, Any],
        **kwargs,
    ) -> Any:
        # Exports leave the connection out, so the defaults are used instead.
        if prop_name in ("host", "database", "username", "password"):
            return value if value is not None else ""
        if prop_name == "port":
            return value if value is not None else DEFAULT_PORT
        if prop_name == "sslmode":
            return value if value is not None else DEFAULT_SSLMODE
        return super().deserialize_property(prop_name, value, id_mapping, **kwargs)
