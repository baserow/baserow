import dataclasses
from typing import Any, Dict, Optional

from django.conf import settings
from django.contrib.auth.models import AbstractUser

from baserow.contrib.integrations.postgresql.models import PostgreSQLIntegration
from baserow.core.exceptions import ApplicationOperationNotSupported
from baserow.core.handler import CoreHandler
from baserow.core.integrations.exceptions import IntegrationDoesNotExist
from baserow.core.integrations.handler import IntegrationHandler
from baserow.core.integrations.operations import (
    CreateIntegrationOperationType,
    CreateIntegrationWorkspaceOperationType,
    UpdateIntegrationOperationType,
    UpdateWorkspaceIntegrationOperationType,
)
from baserow.core.integrations.registries import (
    check_secret_targets_unchanged,
    integration_type_registry,
)
from baserow.core.integrations.service import IntegrationService
from baserow.core.postgresql.connection import (
    PostgreSQLConnectionConfig,
    postgresql_cursor,
)

# Seconds a connection test may take, beyond the connect timeout.
TEST_CONNECTION_STATEMENT_TIMEOUT = 10


class PostgreSQLIntegrationService:
    def get_integration_for_update(
        self, user: AbstractUser, integration_id: int
    ) -> PostgreSQLIntegration:
        """
        Returns the PostgreSQL integration if the user may change it. Testing a
        connection uses its stored password, so it needs the same permission as
        editing it.

        :param user: Who asks.
        :param integration_id: The integration.
        :raises IntegrationDoesNotExist: When it doesn't exist or isn't a
            PostgreSQL integration.
        :return: The integration.
        """

        integration = IntegrationHandler().get_integration(integration_id).specific
        if not isinstance(integration, PostgreSQLIntegration):
            raise IntegrationDoesNotExist()
        IntegrationService().check_integration_permission(
            user,
            integration,
            UpdateIntegrationOperationType.type,
            UpdateWorkspaceIntegrationOperationType.type,
        )
        return integration

    def test_connection(
        self,
        user: AbstractUser,
        integration_id: int,
        values: Optional[Dict[str, Any]] = None,
    ) -> str:
        """
        Connects to the integration's database, with the given settings in place
        of the stored ones, so changes can be tried before they're saved. A blank
        or missing password means the stored one, which is only used with the
        stored host, port, database, username and SSL mode, like an update.

        :param user: Who asks.
        :param integration_id: The integration.
        :param values: Settings to try instead of the stored ones, any of host,
            port, database, username, password and sslmode.
        :raises IntegrationDoesNotExist: When it doesn't exist or isn't a
            PostgreSQL integration.
        :raises IntegrationCredentialRequired: When the stored password would be
            used with another host, port, database, username or SSL mode.
        :raises PostgreSQLConnectionError: When the connection or query fails,
            with a message safe to show.
        :return: The server's version, as `SHOW server_version` gives it.
        """

        integration = self.get_integration_for_update(user, integration_id)
        values = dict(values or {})
        if not values.get("password"):
            values.pop("password", None)
            if integration.password:
                check_secret_targets_unchanged(
                    "password",
                    integration.get_type().secret_field_dependencies["password"],
                    values,
                    lambda target: getattr(integration, target),
                )
        config = dataclasses.replace(integration.get_connection_config(), **values)
        return self._get_server_version(config)

    def test_unsaved_connection(
        self, user: AbstractUser, application_id: int, values: Dict[str, Any]
    ) -> str:
        """
        Connects with settings that aren't saved yet, so a new integration can
        be tried before it's created. Needs the permission to create an
        integration in the application, which must accept PostgreSQL
        integrations.

        :param user: Who asks.
        :param application_id: The application the integration would be in.
        :param values: The host, port, database, username, password and sslmode.
        :raises ApplicationDoesNotExist: When the application doesn't exist.
        :raises ApplicationOperationNotSupported: When the application can't
            hold a PostgreSQL integration.
        :raises PostgreSQLConnectionError: When the connection or query fails,
            with a message safe to show.
        :return: The server's version, as `SHOW server_version` gives it.
        """

        application = CoreHandler().get_application(application_id)
        operation_name, context = IntegrationService()._get_operation_and_context(
            application,
            CreateIntegrationOperationType.type,
            CreateIntegrationWorkspaceOperationType.type,
        )
        CoreHandler().check_permissions(
            user, operation_name, workspace=application.workspace, context=context
        )
        integration_type = integration_type_registry.get_by_model(PostgreSQLIntegration)
        if not application.get_type().supports_integration_type(integration_type):
            raise ApplicationOperationNotSupported()
        return self._get_server_version(
            PostgreSQLConnectionConfig(
                **values,
                allow_private_address=settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS,
            )
        )

    def _get_server_version(self, config: PostgreSQLConnectionConfig) -> str:
        """
        Must not run in a transaction: the server may take a while to answer.
        `postgresql_cursor` refuses hosts that aren't allowed.

        :param config: Where and how to connect.
        :return: The server's version, as `SHOW server_version` gives it.
        """

        with postgresql_cursor(
            config, statement_timeout=TEST_CONNECTION_STATEMENT_TIMEOUT
        ) as cursor:
            cursor.execute("SHOW server_version")
            return cursor.fetchone()[0]
