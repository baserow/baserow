from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from baserow.api.applications.errors import (
    ERROR_APPLICATION_DOES_NOT_EXIST,
    ERROR_APPLICATION_OPERATION_NOT_SUPPORTED,
)
from baserow.api.decorators import map_exceptions, validate_body
from baserow.api.integrations.errors import (
    ERROR_INTEGRATION_CREDENTIAL_REQUIRED,
    ERROR_INTEGRATION_DOES_NOT_EXIST,
)
from baserow.api.schemas import get_error_schema
from baserow.contrib.integrations.postgresql.service import (
    PostgreSQLIntegrationService,
)
from baserow.core.exceptions import (
    ApplicationDoesNotExist,
    ApplicationOperationNotSupported,
)
from baserow.core.integrations.exceptions import (
    IntegrationCredentialRequired,
    IntegrationDoesNotExist,
)
from baserow.core.postgresql.connection import PostgreSQLConnectionError

from .errors import ERROR_POSTGRESQL_CONNECTION_FAILED
from .serializers import (
    PostgreSQLTestConnectionSerializer,
    PostgreSQLTestIntegrationConnectionRequestSerializer,
    PostgreSQLTestUnsavedConnectionRequestSerializer,
)


class PostgreSQLTestConnectionView(APIView):
    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="integration_id",
                location=OpenApiParameter.PATH,
                type=OpenApiTypes.INT,
                description="The id of the PostgreSQL integration.",
            )
        ],
        tags=["Integrations"],
        operation_id="test_postgresql_integration_connection",
        description=(
            "Connects to the database with the integration's saved settings, or "
            "with the settings given in the body instead, and returns the "
            "server's version. A blank or missing password is the saved one, "
            "which must be given again when the host, port, database, username or "
            "SSL mode change. "
            "The error doesn't say why a connection failed, only that it did."
        ),
        request=PostgreSQLTestIntegrationConnectionRequestSerializer,
        responses={
            200: PostgreSQLTestConnectionSerializer,
            400: get_error_schema(
                [
                    "ERROR_REQUEST_BODY_VALIDATION",
                    "ERROR_POSTGRESQL_CONNECTION_FAILED",
                    "ERROR_INTEGRATION_CREDENTIAL_REQUIRED",
                ]
            ),
            404: get_error_schema(["ERROR_INTEGRATION_DOES_NOT_EXIST"]),
        },
    )
    @map_exceptions(
        {
            IntegrationDoesNotExist: ERROR_INTEGRATION_DOES_NOT_EXIST,
            IntegrationCredentialRequired: ERROR_INTEGRATION_CREDENTIAL_REQUIRED,
            PostgreSQLConnectionError: ERROR_POSTGRESQL_CONNECTION_FAILED,
        }
    )
    @validate_body(PostgreSQLTestIntegrationConnectionRequestSerializer)
    def post(self, request, integration_id: int, data):
        # No transaction around the view: the server may take a while to answer.
        server_version = PostgreSQLIntegrationService().test_connection(
            request.user, integration_id, data
        )
        return Response(
            PostgreSQLTestConnectionSerializer({"server_version": server_version}).data
        )


class PostgreSQLTestUnsavedConnectionView(APIView):
    @extend_schema(
        tags=["Integrations"],
        operation_id="test_postgresql_unsaved_connection",
        description=(
            "Connects to a database with settings that aren't saved yet, so a "
            "new PostgreSQL integration can be tried before it's created, and "
            "returns the server's version. Needs the permission to create an "
            "integration in the application. The error doesn't say why a "
            "connection failed, only that it did."
        ),
        request=PostgreSQLTestUnsavedConnectionRequestSerializer,
        responses={
            200: PostgreSQLTestConnectionSerializer,
            400: get_error_schema(
                [
                    "ERROR_REQUEST_BODY_VALIDATION",
                    "ERROR_POSTGRESQL_CONNECTION_FAILED",
                    "ERROR_APPLICATION_OPERATION_NOT_SUPPORTED",
                ]
            ),
            404: get_error_schema(["ERROR_APPLICATION_DOES_NOT_EXIST"]),
        },
    )
    @map_exceptions(
        {
            ApplicationDoesNotExist: ERROR_APPLICATION_DOES_NOT_EXIST,
            ApplicationOperationNotSupported: ERROR_APPLICATION_OPERATION_NOT_SUPPORTED,
            PostgreSQLConnectionError: ERROR_POSTGRESQL_CONNECTION_FAILED,
        }
    )
    @validate_body(PostgreSQLTestUnsavedConnectionRequestSerializer)
    def post(self, request, data):
        # No transaction around the view: the server may take a while to answer.
        application_id = data.pop("application_id")
        server_version = PostgreSQLIntegrationService().test_unsaved_connection(
            request.user, application_id, data
        )
        return Response(
            PostgreSQLTestConnectionSerializer({"server_version": server_version}).data
        )
