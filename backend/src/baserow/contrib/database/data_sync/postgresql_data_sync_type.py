import contextlib
import uuid
from datetime import datetime, timezone
from decimal import MAX_PREC, ROUND_HALF_UP, Context, Decimal, localcontext
from typing import Any, Dict, List, Optional

from django.conf import settings

from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.fields.models import (
    NUMBER_MAX_DECIMAL_PLACES,
    BooleanField,
    DateField,
    LongTextField,
    NumberField,
    TextField,
)
from baserow.core.postgresql.connection import (
    PostgreSQLConnectionConfig,
    PostgreSQLConnectionError,
    PostgreSQLConnectionFailed,
    PostgreSQLHostNotAllowed,
    PostgreSQLServerSilent,
    PostgreSQLStatementTimeout,
    postgresql_cursor,
)
from baserow.core.psycopg import sql
from baserow.core.utils import ChildProgressBuilder

from .exceptions import SyncError
from .models import DataSyncSyncedProperty, PostgreSQLDataSync
from .registries import DataSyncProperty, DataSyncType
from .utils import compare_date

SOURCE_SILENT_ERROR = "The PostgreSQL server did not answer in time."
COLUMN_READ_SECONDS = 15
SYNC_READ_MARGIN_SECONDS = 10


class _SourceCursor:
    """
    The cursor on the source, whose queries and commit raise a `SyncError` when the
    server doesn't answer in time, also when the caller runs them.
    """

    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, *args, **kwargs):
        try:
            return self._cursor.execute(*args, **kwargs)
        except PostgreSQLServerSilent:
            raise SyncError(SOURCE_SILENT_ERROR)

    def commit(self):
        try:
            return self._cursor.commit()
        except PostgreSQLServerSilent:
            raise SyncError(SOURCE_SILENT_ERROR)

    def __getattr__(self, name):
        return getattr(self._cursor, name)


class BasePostgreSQLSyncProperty(DataSyncProperty):
    decimal_places = None

    def prepare_value(self, value):
        return value


class TextPostgreSQLSyncProperty(BasePostgreSQLSyncProperty):
    immutable_properties = True

    def prepare_value(self, value):
        return str(value) if isinstance(value, uuid.UUID) else value

    def to_baserow_field(self) -> TextField:
        return TextField(name=self.name)


class LongTextPostgreSQLSyncProperty(BasePostgreSQLSyncProperty):
    immutable_properties = True

    def to_baserow_field(self) -> LongTextField:
        return LongTextField(name=self.name)


class BooleanPostgreSQLSyncProperty(BasePostgreSQLSyncProperty):
    immutable_properties = True

    def to_baserow_field(self) -> BooleanField:
        return BooleanField(name=self.name)

    def prepare_value(self, value):
        return bool(value)


def count_decimal_places(value: Decimal, significant_digits: int = MAX_PREC) -> int:
    exponent = value.normalize(Context(prec=significant_digits)).as_tuple().exponent
    return max(-exponent, 0)


class NumberPostgreSQLSyncProperty(BasePostgreSQLSyncProperty):
    immutable_properties = False
    decimal_places = 0
    """
    The scale of the column, or `None` when the column has none (`numeric`, `real`,
    `double precision`). Then the field's decimal places grow to fit the values.
    """

    field_decimal_places = NUMBER_MAX_DECIMAL_PLACES
    """The decimal places of the synced field, set before the rows are compared."""

    significant_digits = MAX_PREC

    def __init__(self, key, name):
        super().__init__(key, name)

    def prepare_value(self, value):
        if value is None:
            return None
        value = Decimal(str(value))
        if value.is_finite():
            return value
        if self.unique_primary:
            raise SyncError(
                f'The primary key column "{self.key}" contains {value}, which can\'t '
                "be synced."
            )
        return None

    def is_equal(self, baserow_row_value: Any, data_sync_row_value: Any) -> bool:
        try:
            with localcontext(prec=MAX_PREC, rounding=ROUND_HALF_UP):
                return round(baserow_row_value, self.field_decimal_places) == round(
                    data_sync_row_value, self.field_decimal_places
                )
        except TypeError:
            return super().is_equal(baserow_row_value, data_sync_row_value)

    def to_baserow_field(self) -> NumberField:
        return NumberField(
            name=self.name,
            number_decimal_places=min(
                self.decimal_places or 0, NUMBER_MAX_DECIMAL_PLACES
            ),
            number_negative=True,
        )


class DatePostgreSQLSyncProperty(BasePostgreSQLSyncProperty):
    immutable_properties = False
    include_time = False

    def prepare_value(self, value):
        if isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value

    def is_equal(self, baserow_row_value, data_sync_row_value) -> bool:
        return compare_date(baserow_row_value, data_sync_row_value)

    def to_baserow_field(self) -> DateField:
        return DateField(
            name=self.name,
            date_format="ISO",
            date_include_time=self.include_time,
            date_time_format="24",
            date_show_tzinfo=True,
        )


class FloatPostgreSQLSyncProperty(NumberPostgreSQLSyncProperty):
    significant_digits = 15
    """Digits past these are float noise, e.g. 0.1 + 0.2 = 0.30000000000000004."""


class DateTimePostgreSQLSyncProperty(DatePostgreSQLSyncProperty):
    include_time = True


# Keyed by `information_schema.columns.data_type`. Columns of any other type
# (interval, point, ranges, time, json, arrays, enums, ...) are not offered.
column_type_to_baserow_field_type = {
    "smallint": NumberPostgreSQLSyncProperty,
    "integer": NumberPostgreSQLSyncProperty,
    "bigint": NumberPostgreSQLSyncProperty,
    "numeric": NumberPostgreSQLSyncProperty,
    "real": FloatPostgreSQLSyncProperty,
    "double precision": FloatPostgreSQLSyncProperty,
    "boolean": BooleanPostgreSQLSyncProperty,
    "character varying": TextPostgreSQLSyncProperty,
    "character": TextPostgreSQLSyncProperty,
    '"char"': TextPostgreSQLSyncProperty,
    "uuid": TextPostgreSQLSyncProperty,
    "text": LongTextPostgreSQLSyncProperty,
    "date": DatePostgreSQLSyncProperty,
    "timestamp without time zone": DateTimePostgreSQLSyncProperty,
    "timestamp with time zone": DateTimePostgreSQLSyncProperty,
}


class PostgreSQLDataSyncType(DataSyncType):
    type = "postgresql"
    model_class = PostgreSQLDataSync
    allowed_fields = [
        "postgresql_host",
        "postgresql_username",
        "postgresql_password",
        "postgresql_port",
        "postgresql_database",
        "postgresql_schema",
        "postgresql_table",
        "postgresql_sslmode",
    ]
    sensitive_fields = ["postgresql_password"]
    request_serializer_field_names = [
        "postgresql_host",
        "postgresql_username",
        "postgresql_password",
        "postgresql_port",
        "postgresql_database",
        "postgresql_schema",
        "postgresql_table",
        "postgresql_sslmode",
    ]
    # The `postgresql_password` should not be included because it's a secret value that
    # must only be possible to set and not get.
    serializer_field_names = [
        "postgresql_host",
        "postgresql_username",
        "postgresql_port",
        "postgresql_database",
        "postgresql_schema",
        "postgresql_table",
        "postgresql_sslmode",
    ]
    secret_field_dependencies = {
        "postgresql_password": [
            "postgresql_host",
            "postgresql_port",
            "postgresql_username",
            "postgresql_database",
            "postgresql_schema",
            "postgresql_table",
            "postgresql_sslmode",
        ],
    }
    extending_sync_requires_secrets = True

    @contextlib.contextmanager
    def _connection(self, instance, seconds_in_total=None):
        self.raise_if_not_connected(instance)

        config = PostgreSQLConnectionConfig(
            host=instance.postgresql_host,
            port=instance.postgresql_port,
            database=instance.postgresql_database,
            username=instance.postgresql_username,
            password=instance.postgresql_password,
            sslmode=instance.postgresql_sslmode,
            allow_private_address=settings.BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS,
        )

        statement_timeout = settings.BASEROW_POSTGRESQL_DATA_SYNC_STATEMENT_TIMEOUT
        seconds_per_query = None
        if statement_timeout and not seconds_in_total:
            seconds_per_query = statement_timeout + SYNC_READ_MARGIN_SECONDS

        try:
            with postgresql_cursor(
                config, statement_timeout, seconds_per_query, seconds_in_total
            ) as cursor:
                yield _SourceCursor(cursor)
        except PostgreSQLHostNotAllowed as exc:
            raise SyncError(str(exc))
        except PostgreSQLStatementTimeout:
            raise SyncError(
                "The query exceeded the statement timeout. The table may be "
                "too large or the remote server too slow."
            )
        except PostgreSQLConnectionFailed as exc:
            raise SyncError(str(exc))
        except PostgreSQLServerSilent:
            raise SyncError(SOURCE_SILENT_ERROR)
        except PostgreSQLConnectionError:
            raise SyncError(
                "A database error occurred while synchronizing. Please verify "
                "the table name and column configuration."
            )

    def _get_primary_columns(self, cursor, instance: PostgreSQLDataSync) -> list[str]:
        """
        Returns a list of columns that are primary keys for a synchronized table.

        If a table doesn't have primary key, the list will be empty.
        """

        for orimary_key_query in (
            # This query uses pg_catalog, which can change between PostgreSQL version.
            # This should work for cases when a role is not the owner of the table.
            """
                        SELECT a.attname
                        FROM   pg_catalog.pg_index i
                        JOIN   pg_catalog.pg_attribute a ON a.attrelid = i.indrelid
                                AND a.attnum = ANY(i.indkey)
                        JOIN pg_catalog.pg_type t on t.typrelid = i.indrelid
                        JOIN pg_catalog.pg_namespace n on n.oid = t.typnamespace
                        WHERE n.nspname = %s
                          AND t.typname = %s
                          AND    i.indisprimary;
            """,
            # Fallback query, if the first one won't return any results.
            """
                        SELECT kcu.column_name
                        FROM information_schema.table_constraints tc
                                 JOIN information_schema.key_column_usage kcu
                                      ON tc.constraint_name = kcu.constraint_name
                        WHERE tc.table_schema = %s
                          AND tc.table_name = %s
                          AND tc.constraint_type = 'PRIMARY KEY';
            """,
        ):
            cursor.execute(
                orimary_key_query,
                (instance.postgresql_schema, instance.postgresql_table),
            )
            if result := list(cursor.fetchall()):
                return [row[0] for row in result]
        return []

    def _get_table_columns(self, instance):
        with self._connection(instance, COLUMN_READ_SECONDS) as cursor:
            exists_query = """
                SELECT EXISTS (
                   SELECT FROM information_schema.tables
                   WHERE table_schema = %s
                   AND table_name   = %s
                );
            """

            cursor.execute(
                exists_query, (instance.postgresql_schema, instance.postgresql_table)
            )
            exists = cursor.fetchone()
            if not exists[0]:
                raise SyncError(
                    f"The table {instance.postgresql_table} does not exist."
                )

            primary_columns = self._get_primary_columns(cursor, instance)

            columns_query = """
                SELECT column_name, data_type, numeric_scale
                FROM information_schema.columns
                WHERE table_schema = %s
                AND table_name = %s;
            """

            cursor.execute(
                columns_query, (instance.postgresql_schema, instance.postgresql_table)
            )
            columns = cursor.fetchall()

        return primary_columns, columns

    def get_properties(self, instance) -> List[DataSyncProperty]:
        primary_columns, columns = self._get_table_columns(instance)
        properties = []
        for column_name, column_type, decimal_places in columns:
            property_class = column_type_to_baserow_field_type.get(column_type)
            if property_class is None and column_name in primary_columns:
                raise SyncError(
                    f'The primary key column "{column_name}" has a type that can\'t '
                    "be synced."
                )
            if property_class is None:
                continue

            property_instance = property_class(column_name, column_name)
            property_instance.unique_primary = column_name in primary_columns
            property_instance.decimal_places = decimal_places
            properties.append(property_instance)
        return properties

    def before_rows_written(self, user, instance, properties, rows):
        """
        Raises the decimal places of the fields of columns without a scale to the
        most decimals among the fetched values, so they're stored as the source has
        them. They're never lowered, and the decimal places of the fields of the
        other columns are left to the user.
        """

        number_properties = {
            p.key: p for p in properties if isinstance(p, NumberPostgreSQLSyncProperty)
        }
        field_keys = dict(
            DataSyncSyncedProperty.objects.filter(
                data_sync=instance, key__in=number_properties.keys()
            ).values_list("field_id", "key")
        )
        fields = NumberField.objects.filter(id__in=field_keys).select_for_update(
            of=("field_ptr",)
        )
        for field in fields:
            key = field_keys[field.id]
            data_sync_property = number_properties[key]
            if data_sync_property.decimal_places is None:
                needed_decimal_places = field.number_decimal_places
                for row in rows:
                    if needed_decimal_places >= NUMBER_MAX_DECIMAL_PLACES:
                        break
                    if row[key] is not None:
                        needed_decimal_places = max(
                            needed_decimal_places,
                            count_decimal_places(
                                row[key], data_sync_property.significant_digits
                            ),
                        )
                needed_decimal_places = min(
                    needed_decimal_places, NUMBER_MAX_DECIMAL_PLACES
                )
                if needed_decimal_places > field.number_decimal_places:
                    field = FieldHandler().update_field(
                        user, field, number_decimal_places=needed_decimal_places
                    )
            data_sync_property.field_decimal_places = field.number_decimal_places

    def get_all_rows(
        self,
        instance,
        progress_builder: Optional[ChildProgressBuilder] = None,
    ) -> List[Dict]:
        schema_name = f"{instance.postgresql_schema}"
        table_name = f"{instance.postgresql_table}"
        properties = self.get_properties(instance)
        order_names = [p.key for p in properties if p.unique_primary]
        column_names = [p.key for p in properties]

        with self._connection(instance) as cursor:
            count_query = sql.SQL("SELECT count(*) FROM {}.{}").format(
                sql.Identifier(schema_name), sql.Identifier(table_name)
            )
            cursor.execute(count_query)
            count = cursor.fetchone()[0]

            limit = settings.INITIAL_TABLE_DATA_LIMIT
            too_many_rows = f"The table can't contain more than {limit} records."
            if limit and count > limit:
                raise SyncError(too_many_rows)

            select_query = sql.SQL("SELECT {} FROM {}.{} ORDER BY {}").format(
                sql.SQL(", ").join(map(sql.Identifier, column_names)),
                sql.Identifier(schema_name),
                sql.Identifier(table_name),
                sql.SQL(", ").join(map(sql.Identifier, order_names)),
            )
            if limit:
                select_query += sql.SQL(" LIMIT {}").format(sql.Literal(limit + 1))

            cursor.execute(select_query)
            records = cursor.fetchall()
            if limit and len(records) > limit:
                raise SyncError(too_many_rows)

        return [
            {
                p.key: p.prepare_value(record[index])
                for index, p in enumerate(properties)
            }
            for record in records
        ]
