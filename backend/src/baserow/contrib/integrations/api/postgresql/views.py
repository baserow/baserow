from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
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
from baserow.api.services.errors import ERROR_SERVICE_IMPROPERLY_CONFIGURED
from baserow.api.utils import validate_data
from baserow.contrib.integrations.local_baserow.service_filters.exceptions import (
    ServiceFilterTargetDoesNotExist,
)
from baserow.contrib.integrations.postgresql.service import (
    PostgreSQLIntegrationService,
)
from baserow.contrib.integrations.postgresql.targets import (
    get_postgresql_query_target,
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
from baserow.core.postgresql.schema import TableNotFound
from baserow.core.services.exceptions import (
    ServiceImproperlyConfiguredDispatchException,
)

from .errors import (
    ERROR_POSTGRESQL_CONNECTION_FAILED,
    ERROR_POSTGRESQL_TABLE_NOT_FOUND,
    ERROR_SERVICE_TARGET_DOES_NOT_EXIST,
)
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


POSTGRESQL_TABLES_EXCEPTIONS = {
    ServiceFilterTargetDoesNotExist: ERROR_SERVICE_TARGET_DOES_NOT_EXIST,
    ServiceImproperlyConfiguredDispatchException: ERROR_SERVICE_IMPROPERLY_CONFIGURED,
    PostgreSQLConnectionError: ERROR_POSTGRESQL_CONNECTION_FAILED,
    TableNotFound: ERROR_POSTGRESQL_TABLE_NOT_FOUND,
}

TARGET_PARAMETERS = [
    OpenApiParameter(
        name="kind",
        location=OpenApiParameter.PATH,
        type=OpenApiTypes.STR,
        description="The type of the object running the query, e.g. "
        "`builder_data_source` or `automation_node`.",
    ),
    OpenApiParameter(
        name="owner_id",
        location=OpenApiParameter.PATH,
        type=OpenApiTypes.INT,
        description="The id of the object running the query.",
    ),
]


class PostgreSQLTablesResponseSerializer(serializers.Serializer):
    tables = serializers.ListField(
        child=serializers.CharField(),
        help_text="The tables the integration's user can read, `public` ones "
        "first, without their schema when it's `public`.",
    )


class PostgreSQLColumnSerializer(serializers.Serializer):
    name = serializers.CharField()
    type = serializers.CharField()
    nullable = serializers.BooleanField()


class PostgreSQLForeignKeySerializer(serializers.Serializer):
    columns = serializers.ListField(child=serializers.CharField())
    table = serializers.CharField()
    table_columns = serializers.ListField(child=serializers.CharField())


class PostgreSQLTableSerializer(serializers.Serializer):
    name = serializers.CharField()
    columns = PostgreSQLColumnSerializer(many=True)
    primary_key = serializers.ListField(child=serializers.CharField())
    foreign_keys = PostgreSQLForeignKeySerializer(many=True)


class PostgreSQLTableRequestSerializer(serializers.Serializer):
    table = serializers.CharField(
        max_length=255, help_text="The table, as `schema.table` or `table`."
    )


class PostgreSQLTablesView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(
        parameters=TARGET_PARAMETERS,
        tags=["Integrations"],
        operation_id="list_postgresql_query_target_tables",
        description=(
            "Lists the tables of the database of the integration of an object "
            "running a PostgreSQL query, e.g. a builder data source, as the "
            "integration's user can read them. No row is read."
        ),
        responses={
            200: PostgreSQLTablesResponseSerializer,
            400: get_error_schema(
                [
                    "ERROR_SERVICE_IMPROPERLY_CONFIGURED",
                    "ERROR_POSTGRESQL_CONNECTION_FAILED",
                ]
            ),
            404: get_error_schema(["ERROR_SERVICE_TARGET_DOES_NOT_EXIST"]),
        },
    )
    @map_exceptions(POSTGRESQL_TABLES_EXCEPTIONS)
    def get(self, request, kind: str, owner_id: int):
        _, _, service = get_postgresql_query_target(request.user, kind, owner_id)
        tables = service.get_type().list_tables(service)
        return Response(PostgreSQLTablesResponseSerializer({"tables": tables}).data)


class PostgreSQLTableView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(
        parameters=[
            *TARGET_PARAMETERS,
            OpenApiParameter(
                name="table",
                location=OpenApiParameter.QUERY,
                type=OpenApiTypes.STR,
                description="The table, as `schema.table` or `table`.",
            ),
        ],
        tags=["Integrations"],
        operation_id="get_postgresql_query_target_table",
        description=(
            "Describes a table of the database of the integration of an object "
            "running a PostgreSQL query: its columns, primary key and foreign "
            "keys. No row is read."
        ),
        responses={
            200: PostgreSQLTableSerializer,
            400: get_error_schema(
                [
                    "ERROR_REQUEST_BODY_VALIDATION",
                    "ERROR_SERVICE_IMPROPERLY_CONFIGURED",
                    "ERROR_POSTGRESQL_CONNECTION_FAILED",
                ]
            ),
            404: get_error_schema(
                [
                    "ERROR_SERVICE_TARGET_DOES_NOT_EXIST",
                    "ERROR_POSTGRESQL_TABLE_NOT_FOUND",
                ]
            ),
        },
    )
    @map_exceptions(POSTGRESQL_TABLES_EXCEPTIONS)
    def get(self, request, kind: str, owner_id: int):
        table = validate_data(PostgreSQLTableRequestSerializer, request.query_params)[
            "table"
        ]
        _, _, service = get_postgresql_query_target(request.user, kind, owner_id)
        [described] = service.get_type().describe_table(service, table)
        return Response(PostgreSQLTableSerializer(described).data)
