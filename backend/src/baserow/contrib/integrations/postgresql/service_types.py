import json
from decimal import Decimal
from typing import Any, Dict, Generator, List, Optional, Tuple

from django.contrib.auth.models import AbstractUser

from loguru import logger
from rest_framework import serializers

from baserow.api.exceptions import RequestBodyValidationException
from baserow.contrib.integrations.postgresql.adhoc_refinements import (
    adhoc_refinements,
    schema_refinement_properties,
)
from baserow.contrib.integrations.postgresql.constants import (
    POSTGRESQL_QUERY_DEFAULT_RESULT_LIMIT,
    POSTGRESQL_QUERY_MAX_DESCRIBED_TABLES,
    POSTGRESQL_QUERY_MAX_RESULT_LIMIT,
    POSTGRESQL_QUERY_STATEMENT_TIMEOUT,
)
from baserow.contrib.integrations.postgresql.integration_types import (
    PostgreSQLIntegrationType,
)
from baserow.contrib.integrations.postgresql.models import (
    PostgreSQLIntegration,
    PostgreSQLQueryParameter,
    PostgreSQLQueryService,
)
from baserow.core.formula.types import BaserowFormulaObject
from baserow.core.postgresql.connection import (
    CONNECT_TIMEOUT,
    PostgreSQLConnectionConfig,
    PostgreSQLConnectionError,
    PostgreSQLQueryError,
    PostgreSQLStatementTimeout,
    postgresql_cursor,
)
from baserow.core.postgresql.query import (
    POSITION_COLUMN,
    InvalidQuery,
    ValidatedQuery,
    check_parameters_bound,
    describe,
    fetch_rows,
    json_schema_for_oid,
    start_read_only,
    validate_select,
)
from baserow.core.postgresql.schema import (
    describe_table,
    describe_table_and_related,
    list_tables,
)
from baserow.core.registry import Instance
from baserow.core.services.dispatch_context import DispatchContext
from baserow.core.services.exceptions import (
    DoesNotExist,
    RuntimeDispatchException,
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.services.registries import (
    DispatchTypes,
    ListServiceTypeMixin,
    ServiceType,
)
from baserow.core.services.types import DispatchResult, FormulaToResolve, ServiceDict


def ensure_query_value(value: Any) -> Any:
    """
    A parameter is bound to the query as a value, never written into it, so any
    plain value can be passed. A list becomes a PostgreSQL array, for `= ANY(:ids)`,
    and an object its JSON, for a `json` or `jsonb` comparison. Anything else is
    passed as its text.
    """

    if value is None or isinstance(value, (bool, int, float, str, Decimal)):
        return value
    if isinstance(value, (list, tuple)):
        return [ensure_query_value(item) for item in value]
    if isinstance(value, dict):
        return json.dumps(value, default=str)
    return str(value)


class PostgreSQLQueryServiceType(ListServiceTypeMixin, ServiceType):
    """
    Runs a read-only query, written by the user, against the database of a
    PostgreSQL integration. It returns the first row, or a page of the rows when
    `returns_list` is set.
    """

    type = "postgresql_query"
    model_class = PostgreSQLQueryService
    dispatch_types = [DispatchTypes.DATA]
    integration_type = PostgreSQLIntegrationType.type
    is_external = True

    # A row is given its position as `_id` when the query has no `id` column.
    position_id_property = "_id"

    allowed_fields = ["integration_id", "query", "returns_list"]
    serializer_field_names = [
        "integration_id",
        "query",
        "returns_list",
        "parameters",
        "columns_error",
    ]
    request_serializer_field_names = [
        "integration_id",
        "query",
        "returns_list",
        "parameters",
    ]
    # Visitors of a published page never get the query, only how to read rows.
    public_serializer_field_names = ["returns_list"]
    # A parameter may hold a literal, such as a password, rather than a formula.
    sensitive_fields = ["parameters"]

    class SerializedDict(ServiceDict):
        query: str
        returns_list: bool
        parameters: List[Dict[str, Any]]
        columns: Optional[List[Dict[str, Any]]]

    @property
    def serializer_field_overrides(self):
        from baserow.contrib.integrations.api.postgresql.serializers import (
            PostgreSQLQueryParameterSerializer,
        )

        return {
            "integration_id": serializers.IntegerField(
                required=False,
                allow_null=True,
                help_text="The id of the PostgreSQL integration.",
            ),
            "query": serializers.CharField(
                required=False,
                allow_blank=True,
                default="",
                help_text=PostgreSQLQueryService._meta.get_field("query").help_text,
            ),
            "returns_list": serializers.BooleanField(
                required=False,
                default=False,
                help_text=PostgreSQLQueryService._meta.get_field(
                    "returns_list"
                ).help_text,
            ),
            "parameters": PostgreSQLQueryParameterSerializer(
                many=True,
                required=False,
                help_text="The values bound to the query's `:name` parameters.",
            ),
            "columns_error": serializers.CharField(
                read_only=True,
                help_text=PostgreSQLQueryService._meta.get_field(
                    "columns_error"
                ).help_text,
            ),
        }

    @property
    def request_serializer_field_overrides(self):
        overrides = dict(self.serializer_field_overrides)
        overrides.pop("columns_error")
        return overrides

    @property
    def public_serializer_field_overrides(self):
        return {"returns_list": self.serializer_field_overrides["returns_list"]}

    def returns_list(self, service: PostgreSQLQueryService) -> bool:
        return service.returns_list

    def get_max_result_limit(self, service: PostgreSQLQueryService):
        return POSTGRESQL_QUERY_MAX_RESULT_LIMIT

    def get_default_result_limit(self, service: PostgreSQLQueryService):
        return POSTGRESQL_QUERY_DEFAULT_RESULT_LIMIT

    def max_dispatch_seconds(self, service: PostgreSQLQueryService) -> int:
        return CONNECT_TIMEOUT + POSTGRESQL_QUERY_STATEMENT_TIMEOUT

    def enhance_queryset(self, queryset):
        return super().enhance_queryset(queryset).prefetch_related("parameters")

    def prepare_values(
        self,
        values: Dict[str, Any],
        user: AbstractUser,
        instance: Optional[PostgreSQLQueryService] = None,
    ) -> Dict[str, Any]:
        """
        Refuses a query that doesn't only read, and parameters named twice. A
        blank query is accepted, so a new data source can be saved before it's
        written.
        """

        # When a service of another type becomes this one, `instance` is the
        # old service, which has no query nor parameters.
        current = instance if isinstance(instance, PostgreSQLQueryService) else None
        query = values.get("query", current.query if current else "")
        if query:
            if "parameters" in values:
                names = [parameter["key"] for parameter in values["parameters"]]
            elif current is not None:
                names = [parameter.key for parameter in current.parameters.all()]
            else:
                names = []
            try:
                check_parameters_bound(query, validate_select(query), names)
            except InvalidQuery as e:
                raise RequestBodyValidationException(
                    {"query": [{"detail": str(e), "code": "invalid_query"}]}
                )

        if "parameters" in values:
            keys = [parameter["key"] for parameter in values["parameters"]]
            duplicates = sorted({key for key in keys if keys.count(key) > 1})
            if duplicates:
                raise RequestBodyValidationException(
                    {
                        "parameters": [
                            {
                                "detail": f'The parameter "{duplicates[0]}" is set '
                                "twice.",
                                "code": "duplicate_parameter",
                            }
                        ]
                    }
                )

        return super().prepare_values(values, user, instance)

    def after_create(self, instance: PostgreSQLQueryService, values: Dict):
        if "parameters" in values:
            instance.parameters.all().delete()
            PostgreSQLQueryParameter.objects.bulk_create(
                [
                    PostgreSQLQueryParameter(
                        service=instance,
                        key=parameter["key"],
                        value=parameter["value"],
                    )
                    for parameter in values["parameters"]
                ]
            )
        self.refresh_columns(instance)

    def after_update(
        self,
        instance: PostgreSQLQueryService,
        values: Dict,
        changes: Dict[str, Tuple],
    ):
        if "parameters" in values:
            instance.parameters.all().delete()
            PostgreSQLQueryParameter.objects.bulk_create(
                [
                    PostgreSQLQueryParameter(
                        service=instance,
                        key=parameter["key"],
                        value=parameter["value"],
                    )
                    for parameter in values["parameters"]
                ]
            )
        if "query" in changes or "integration" in changes:
            self.refresh_columns(instance)

    def _get_integration(
        self, service: PostgreSQLQueryService
    ) -> Optional[PostgreSQLIntegration]:
        if not service.integration_id:
            return None
        integration = service.integration.specific
        if not isinstance(integration, PostgreSQLIntegration):
            return None
        return integration

    def get_connection_config(
        self, service: PostgreSQLQueryService
    ) -> PostgreSQLConnectionConfig:
        """
        :raises ServiceImproperlyConfiguredDispatchException: When the service has
            no PostgreSQL integration.
        :return: How to connect to the database of the service's integration.
        """

        integration = self._get_integration(service)
        if integration is None:
            raise ServiceImproperlyConfiguredDispatchException(
                "Choose a PostgreSQL integration first."
            )
        return integration.get_connection_config()

    def list_tables(self, service: PostgreSQLQueryService) -> List[str]:
        """
        Lists the tables of the database of the service's integration that its
        user can read. No row is read.

        :raises ServiceImproperlyConfiguredDispatchException: Without integration.
        :raises PostgreSQLConnectionError: When the database can't be reached.
        """

        with postgresql_cursor(
            self.get_connection_config(service),
            statement_timeout=POSTGRESQL_QUERY_STATEMENT_TIMEOUT,
        ) as cursor:
            start_read_only(cursor)
            return list_tables(cursor)

    def describe_table(
        self, service: PostgreSQLQueryService, table: str, with_related: bool = False
    ) -> List[Dict[str, Any]]:
        """
        Describes a table of the database of the service's integration, and the
        tables its foreign keys point to when `with_related` is set, see
        `describe_table_and_related`. No row is read.

        :raises TableNotFound: When the table doesn't exist or can't be read.
        :raises ServiceImproperlyConfiguredDispatchException: Without integration.
        :raises PostgreSQLConnectionError: When the database can't be reached.
        """

        with postgresql_cursor(
            self.get_connection_config(service),
            statement_timeout=POSTGRESQL_QUERY_STATEMENT_TIMEOUT,
        ) as cursor:
            start_read_only(cursor)
            if with_related:
                return describe_table_and_related(
                    cursor, table, POSTGRESQL_QUERY_MAX_DESCRIBED_TABLES
                )
            return [describe_table(cursor, table)]

    def refresh_columns(self, service: PostgreSQLQueryService):
        """
        Finds the columns the query returns, which give the data source its
        schema, by running it without reading a row. When they can't be found,
        the service is saved without them and says why.
        """

        columns, error = None, ""
        integration = self._get_integration(service)
        if not service.query.strip():
            error = ""
        elif integration is None:
            error = "Choose a PostgreSQL integration to find the query's columns."
        else:
            try:
                validated = validate_select(service.query)
                with postgresql_cursor(
                    integration.get_connection_config(),
                    statement_timeout=POSTGRESQL_QUERY_STATEMENT_TIMEOUT,
                ) as cursor:
                    start_read_only(cursor)
                    columns = describe(cursor, validated)
            except PostgreSQLQueryError as e:
                error = f"PostgreSQL: {e.detail}" if e.detail else str(e)
            except (InvalidQuery, PostgreSQLConnectionError) as e:
                error = str(e)

        service.columns = columns
        service.columns_error = error
        service.save(update_fields=["columns", "columns_error"])

    def get_configuration_errors(
        self, service: PostgreSQLQueryService
    ) -> dict[str, str]:
        if not service.query.strip():
            return {"query": "required"}
        return {}

    def formulas_to_resolve(
        self, service: PostgreSQLQueryService
    ) -> list[FormulaToResolve]:
        return [
            FormulaToResolve(
                f"parameter_{parameter.key}",
                parameter.value,
                ensure_query_value,
                f'parameter "{parameter.key}"',
            )
            for parameter in service.parameters.all()
        ]

    def get_test_value_keys(self, service: PostgreSQLQueryService) -> Dict[str, str]:
        # A test value is typed in for a value of the query, by its key.
        return {
            parameter.key: f"parameter_{parameter.key}"
            for parameter in service.parameters.all()
        }

    def formula_generator(
        self, service: PostgreSQLQueryService
    ) -> Generator[str | Instance, str, None]:
        yield from super().formula_generator(service)

        for parameter in service.parameters.all():
            new_formula = yield BaserowFormulaObject.to_formula(parameter.value)
            if new_formula is not None:
                parameter.value = new_formula
                yield parameter

    def export_prepared_values(self, instance: PostgreSQLQueryService):
        values = super().export_prepared_values(instance)
        # The parameters live on their own model, so undo and redo need them
        # in the shape `after_update` restores them from.
        values["parameters"] = [
            {"key": parameter.key, "value": parameter.value}
            for parameter in instance.parameters.all()
        ]
        return values

    def serialize_property(
        self,
        service: PostgreSQLQueryService,
        prop_name: str,
        import_export_config=None,
        files_zip=None,
        storage=None,
        cache=None,
    ):
        if prop_name == "parameters":
            return [
                {"key": parameter.key, "value": parameter.value}
                for parameter in service.parameters.all()
            ]

        return super().serialize_property(
            service,
            prop_name,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
        )

    def create_instance_from_serialized(
        self,
        serialized_values,
        id_mapping,
        files_zip=None,
        storage=None,
        cache=None,
        **kwargs,
    ):
        parameters = serialized_values.pop("parameters", None) or []
        service = super().create_instance_from_serialized(
            serialized_values,
            id_mapping,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
            **kwargs,
        )
        PostgreSQLQueryParameter.objects.bulk_create(
            [
                PostgreSQLQueryParameter(
                    service=service,
                    key=parameter["key"],
                    value=parameter.get("value") or {},
                )
                for parameter in parameters
            ]
        )
        return service

    def _column_names(self, service: PostgreSQLQueryService) -> List[str]:
        return [column["name"] for column in service.columns or []]

    def _has_id_column(self, service: PostgreSQLQueryService) -> bool:
        return "id" in self._column_names(service)

    def get_id_property(self, service: PostgreSQLQueryService) -> str:
        return "id" if self._has_id_column(service) else self.position_id_property

    def get_schema_name(self, service: PostgreSQLQueryService) -> str:
        return f"PostgreSQLQuery{service.id}Schema"

    def generate_schema(
        self,
        service: PostgreSQLQueryService,
        allowed_fields: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        if service.columns is None:
            return None

        properties = {
            column["name"]: {
                **json_schema_for_oid(column.get("oid")),
                "title": column["name"],
                **(
                    schema_refinement_properties(column, index)
                    if service.returns_list
                    else {}
                ),
            }
            for index, column in enumerate(service.columns)
            if allowed_fields is None or column["name"] in allowed_fields
        }
        if service.returns_list and not self._has_id_column(service):
            properties[self.position_id_property] = {
                "type": "integer",
                "title": self.position_id_property,
                "filterable": False,
                "sortable": False,
                "searchable": False,
            }

        row_schema = {"type": "object", "properties": properties}
        if service.returns_list:
            return {
                "type": "array",
                "items": row_schema,
                "title": self.get_schema_name(service),
            }
        return {**row_schema, "title": self.get_schema_name(service)}

    def extract_properties(
        self, service: PostgreSQLQueryService, path: List[str], **kwargs
    ) -> List[str]:
        if not path:
            # The whole row is used, e.g. `get('data_source.Orders')`.
            return self._column_names(service)
        return [path[0]]

    def sanitize_result(self, service, result, allowed_field_names):
        if result is None:
            return None
        # What tells the rows apart is always kept, for a collection element to
        # find a row again.
        allowed = [*allowed_field_names, self.get_id_property(service)]
        if service.returns_list:
            allowed.append(self.position_id_property)
        return super().sanitize_result(service, result, allowed)

    def prepare_record_ids(self, record_ids: List[Any]) -> List[Any]:
        # A row's `id` can be text as much as a number.
        return [
            record_id if isinstance(record_id, int) else str(record_id)
            for record_id in record_ids
            if record_id not in ("", None)
        ]

    def dispatch_data(
        self,
        service: PostgreSQLQueryService,
        resolved_values: Dict[str, Any],
        dispatch_context: DispatchContext,
    ) -> Any:
        integration = self._get_integration(service)
        if integration is None:
            raise ServiceImproperlyConfiguredDispatchException(
                "The data source has no PostgreSQL integration."
            )
        try:
            validated = validate_select(service.query)
        except InvalidQuery as e:
            raise ServiceImproperlyConfiguredDispatchException(str(e)) from e

        values = {
            parameter.key: resolved_values.get(f"parameter_{parameter.key}")
            for parameter in service.parameters.all()
        }

        try:
            with postgresql_cursor(
                integration.get_connection_config(),
                statement_timeout=POSTGRESQL_QUERY_STATEMENT_TIMEOUT,
            ) as cursor:
                start_read_only(cursor)
                if self._is_test(service, dispatch_context):
                    self._update_columns(service, describe(cursor, validated))
                if service.returns_list:
                    return self._dispatch_list(
                        service, validated, values, cursor, dispatch_context
                    )
                rows = fetch_rows(cursor, validated, values, limit=1)
                for row in rows:
                    row.pop(POSITION_COLUMN)
        except InvalidQuery as e:
            raise ServiceImproperlyConfiguredDispatchException(str(e)) from e
        except PostgreSQLStatementTimeout as e:
            raise RuntimeDispatchException(
                f"The query took longer than {POSTGRESQL_QUERY_STATEMENT_TIMEOUT} "
                "seconds."
            ) from e
        except PostgreSQLConnectionError as e:
            logger.info("PostgreSQL query data source failed: {}", e)
            raise ServiceImproperlyConfiguredDispatchException(str(e)) from e

        if not rows:
            raise DoesNotExist("The query returned no row.")
        return rows[0]

    def _is_test(
        self, service: PostgreSQLQueryService, dispatch_context: DispatchContext
    ) -> bool:
        """
        Whether the dispatch is the editor's test, which stores its result as
        the sample data.
        """

        return dispatch_context.use_sample_data and (
            dispatch_context.update_sample_data_for is None
            or service in dispatch_context.update_sample_data_for
        )

    def _update_columns(
        self, service: PostgreSQLQueryService, columns: List[Dict[str, Any]]
    ):
        """
        A test that runs finds the columns again, so a data source whose columns
        couldn't be found, or that the database changed since, is right again
        without editing its query.
        """

        if service.columns == columns and not service.columns_error:
            return
        service.columns = columns
        service.columns_error = ""
        service.save(update_fields=["columns", "columns_error"])

    def _dispatch_list(
        self,
        service: PostgreSQLQueryService,
        validated: ValidatedQuery,
        values: Dict[str, Any],
        cursor,
        dispatch_context: DispatchContext,
    ) -> Dict[str, Any]:
        has_id_column = self._has_id_column(service)

        def with_row_id(row: Dict[str, Any]) -> Dict[str, Any]:
            # Without an `id` column, a row is identified by its place among all
            # the query's rows, which filtering and sorting don't change.
            position = row.pop(POSITION_COLUMN)
            if not has_id_column:
                row[self.position_id_property] = position
            return row

        if (
            dispatch_context.only_record_id is not None
            and dispatch_context.is_adhoc_refinable(service)
        ):
            # One row the page already shows, found again by what identifies it.
            record_id = str(dispatch_context.only_record_id)
            if has_id_column:
                where = "baserow_query.id::text = %(record_id)s"
            elif record_id.isascii() and record_id.isdigit():
                where = f"baserow_query.{POSITION_COLUMN} = %(record_id)s::bigint"
            else:
                return {"results": [], "has_next_page": False}
            rows = fetch_rows(
                cursor,
                validated,
                values,
                limit=1,
                where=where,
                where_values={"record_id": record_id},
            )
            return {
                "results": [with_row_id(row) for row in rows],
                "has_next_page": False,
            }

        offset, count = dispatch_context.range(service)
        if count is None:
            count = self.get_default_result_limit(service)
        count = min(count, self.get_max_result_limit(service))

        refinements = adhoc_refinements(
            service, service.columns or [], dispatch_context
        )
        # One row more than asked for says whether there's a next page, without
        # counting every row.
        rows = fetch_rows(
            cursor,
            validated,
            values,
            limit=count + 1,
            offset=offset,
            where=refinements.where,
            where_values=refinements.values,
            order_by=refinements.order_by,
        )
        return {
            "results": [with_row_id(row) for row in rows[:count]],
            "has_next_page": len(rows) > count,
        }

    def dispatch_transform(self, data: Any) -> DispatchResult:
        return DispatchResult(data=data)
