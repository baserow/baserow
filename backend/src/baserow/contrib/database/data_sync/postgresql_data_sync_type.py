import contextlib
import ipaddress
import os
import socket
import threading
import time
import uuid
from datetime import datetime, timezone
from decimal import MAX_PREC, ROUND_HALF_UP, Context, Decimal, localcontext
from typing import Any, Dict, Iterator, List, Optional

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import DatabaseError, connections, transaction

from loguru import logger

from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.fields.models import (
    NUMBER_MAX_DECIMAL_PLACES,
    BooleanField,
    DateField,
    Field,
    LongTextField,
    NumberField,
    TextField,
)
from baserow.core.db import specific_iterator
from baserow.core.psycopg import psycopg, sql
from baserow.core.task_limits import task_checkpoint, task_timeout
from baserow.core.utils import (
    ChildProgressBuilder,
    are_hostnames_same,
    get_all_ips,
    resolve_and_validate_hostname,
)

from .constants import DATA_SYNC_ROWS_BATCH_SIZE
from .exceptions import SyncError
from .models import DataSyncSyncedProperty, PostgreSQLDataSync
from .registries import DataSyncProperty, DataSyncType
from .utils import compare_date

SOURCE_SILENT_ERROR = "The PostgreSQL server did not answer in time."
COLUMN_READ_SECONDS = 15
SYNC_READ_MARGIN_SECONDS = 10


class _CursorWithDeadline:
    """
    A cursor on the source whose queries and commit give up when the server doesn't
    answer in time. A server that stops answering ignores its own `statement_timeout`,
    so the client ends the wait by shutting down the connection's socket.
    """

    def __init__(self, connection, seconds_per_query=None, seconds_in_total=None):
        self._cursor = connection.cursor()
        self._socket = socket.socket(fileno=os.dup(connection.fileno()))
        self._lock = threading.Lock()
        self._timer = None
        self._went_silent = False
        self._seconds_per_query = seconds_per_query
        if seconds_in_total is not None:
            self._start_timer(seconds_in_total)

    def execute(self, *args, **kwargs):
        return self.run_before_deadline(self._cursor.execute, *args, **kwargs)

    def commit(self):
        return self.run_before_deadline(self._cursor.connection.commit)

    def run_before_deadline(self, call, *args, **kwargs):
        if self._seconds_per_query:
            self._start_timer(task_timeout(self._seconds_per_query))
        try:
            return call(*args, **kwargs)
        except psycopg.Error:
            if self._went_silent:
                task_checkpoint()
                logger.warning("PostgreSQL data sync source did not answer in time")
                raise SyncError(SOURCE_SILENT_ERROR)
            raise
        finally:
            if self._seconds_per_query:
                with self._lock:
                    self._timer.cancel()
                    self._timer = None

    def close(self):
        with self._lock:
            if self._timer:
                self._timer.cancel()
            self._socket.close()
        self._cursor.close()

    def __getattr__(self, name):
        return getattr(self._cursor, name)

    def _start_timer(self, seconds):
        self._timer = threading.Timer(seconds, self._end_connection)
        self._timer.daemon = True
        self._timer.start()

    def _end_connection(self):
        with self._lock:
            ended_call = threading.current_thread() is not self._timer
            if ended_call or self._socket.fileno() == -1:
                return
            self._went_silent = True
            with contextlib.suppress(OSError):
                self._socket.shutdown(socket.SHUT_RDWR)


class BasePostgreSQLSyncProperty(DataSyncProperty):
    decimal_places = None

    def prepare_value(self, value):
        return value

    def observe_value(self, value: Any) -> bool:
        """
        A hook that's called with the value of every fetched row before
        `before_rows_written`, so that the property can learn from the values
        without reading the rows itself.

        :param value: The value of this property in a fetched row.
        :return: Whether the property wants to observe the values of the next rows.
        """

        return False

    def before_rows_written(self, user: AbstractUser, field: Field):
        """
        A hook that's called after the rows are fetched and observed, and before
        they're written to the table, so that the property can change its field
        based on them.

        :param user: The user on whose behalf the table is synced.
        :param field: The field the property is synced to, locked for update.
        """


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

    most_decimal_places = 0
    """The most decimals among the observed values of a column without a scale."""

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

    def observe_value(self, value):
        if self.decimal_places is not None:
            return False
        if value is not None:
            self.most_decimal_places = max(
                self.most_decimal_places,
                count_decimal_places(value, self.significant_digits),
            )
        # More decimals than the maximum can't be stored anyway.
        return self.most_decimal_places < NUMBER_MAX_DECIMAL_PLACES

    def before_rows_written(self, user, field):
        """
        Raises the decimal places of the field of a column without a scale to the
        most decimals among the fetched values, so they're stored as the source has
        them. They're never lowered, and the decimal places of the fields of the
        other columns are left to the user.
        """

        if self.decimal_places is None:
            needed_decimal_places = min(
                self.most_decimal_places, NUMBER_MAX_DECIMAL_PLACES
            )
            if needed_decimal_places > field.number_decimal_places:
                field = FieldHandler().update_field(
                    user, field, number_decimal_places=needed_decimal_places
                )
        self.field_decimal_places = field.number_decimal_places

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


SERVER_ID_QUERY = "SELECT system_identifier FROM pg_catalog.pg_control_system()"


def _own_server_ids() -> set[int]:
    server_ids = set()
    for alias in connections:
        try:
            with (
                transaction.atomic(using=alias),
                connections[alias].cursor() as cursor,
            ):
                cursor.execute(SERVER_ID_QUERY)
                server_ids.add(cursor.fetchone()[0])
        except DatabaseError:
            continue
    return server_ids


def _source_server_id(cursor) -> Optional[int]:
    cursor.execute("SAVEPOINT source_server_id")
    try:
        cursor.execute(SERVER_ID_QUERY)
    except psycopg.Error:
        cursor.execute("ROLLBACK TO SAVEPOINT source_server_id")
        return None
    server_id = cursor.fetchone()[0]
    cursor.execute("RELEASE SAVEPOINT source_server_id")
    return server_id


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

    @staticmethod
    def _normalize_ip(ip_str):
        """
        Normalize an IP string so that IPv4-mapped IPv6 addresses
        (e.g. ``::ffff:172.18.0.2``) are reduced to their IPv4 equivalent.
        """

        ip_obj = ipaddress.ip_address(ip_str)
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped:
            return str(ip_obj.ipv4_mapped)
        return ip_str

    @staticmethod
    def _check_host_not_blocked(postgresql_host, validated_ips):
        """
        Checks whether the target host overlaps with the application database
        or any blacklisted hostname. When *validated_ips* is available (non-test
        mode), IP sets are compared directly to avoid a second DNS lookup of
        the user-supplied hostname. In test mode, falls back to hostname-based
        comparison.

        IPv4-mapped IPv6 addresses are normalized before comparison so that
        ``::ffff:<ip>`` cannot bypass the check.
        """

        normalize = PostgreSQLDataSyncType._normalize_ip
        validated_set = (
            set(normalize(ip) for ip in validated_ips) if validated_ips else None
        )

        def _overlaps(other_hostname):
            if validated_set is not None:
                return bool(
                    validated_set
                    & set(normalize(ip) for ip in get_all_ips(other_hostname))
                )
            return are_hostnames_same(postgresql_host, other_hostname)

        if settings.BASEROW_PREVENT_POSTGRESQL_DATA_SYNC_CONNECTION_TO_DATABASE:
            for database in settings.DATABASES.values():
                if database.get("HOST") and _overlaps(database["HOST"]):
                    raise SyncError("It's not allowed to connect to this hostname.")

        for blacklisted in settings.BASEROW_POSTGRESQL_DATA_SYNC_BLACKLIST:
            if _overlaps(blacklisted):
                raise SyncError("It's not allowed to connect to this hostname.")

    @staticmethod
    def _check_not_own_server(cursor):
        if not settings.BASEROW_PREVENT_POSTGRESQL_DATA_SYNC_CONNECTION_TO_DATABASE:
            return

        source_server_id = _source_server_id(cursor)
        if source_server_id is not None and source_server_id in _own_server_ids():
            raise SyncError("It's not allowed to connect to this hostname.")

    @contextlib.contextmanager
    def _connection(self, instance, seconds_in_total=None):
        cursor = None
        connection = None
        validated_ips = []

        self.raise_if_not_connected(instance)

        if not settings.TESTS:
            try:
                validated_ips = resolve_and_validate_hostname(
                    instance.postgresql_host,
                    allow_private=settings.BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS,
                )
            except ValueError:
                raise SyncError("It's not allowed to connect to this hostname.")

        self._check_host_not_blocked(instance.postgresql_host, validated_ips)

        try:
            connect_kwargs = dict(
                dbname=instance.postgresql_database,
                user=instance.postgresql_username,
                password=instance.postgresql_password,
                port=instance.postgresql_port,
                sslmode=instance.postgresql_sslmode,
                connect_timeout=10,
            )

            if validated_ips:
                # Use libpq's ordered multi-address support: repeat the
                # hostname for each IP so TLS SNI works, and pin the actual
                # addresses via hostaddr. libpq tries them in order and stops
                # on the first successful connection (or auth error).
                connect_kwargs["host"] = ",".join(
                    [instance.postgresql_host] * len(validated_ips)
                )
                connect_kwargs["hostaddr"] = ",".join(validated_ips)
            else:
                connect_kwargs["host"] = instance.postgresql_host

            connection = psycopg.connect(**connect_kwargs)

            statement_timeout = settings.BASEROW_POSTGRESQL_DATA_SYNC_STATEMENT_TIMEOUT
            seconds_per_query = None
            if statement_timeout and not seconds_in_total:
                seconds_per_query = statement_timeout + SYNC_READ_MARGIN_SECONDS
            elif seconds_in_total:
                seconds_in_total = task_timeout(seconds_in_total)
            elif (deadline := task_checkpoint()) is not None:
                seconds_in_total = deadline - time.monotonic()
            cursor = _CursorWithDeadline(
                connection, seconds_per_query, seconds_in_total
            )
            cursor.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                [str(statement_timeout * 1000)],
            )
            self._check_not_own_server(cursor)
            yield cursor
        except psycopg.errors.QueryCanceled:
            logger.warning("PostgreSQL data sync statement timeout", exc_info=True)
            raise SyncError(
                "The query exceeded the statement timeout. The table may be "
                "too large or the remote server too slow."
            )
        except psycopg.OperationalError:
            logger.warning("PostgreSQL data sync connection error", exc_info=True)
            raise SyncError(
                "Could not connect to the PostgreSQL database. Please verify "
                "the hostname, port, credentials, and SSL mode."
            )
        except psycopg.Error:
            logger.warning("PostgreSQL data sync query error", exc_info=True)
            raise SyncError(
                "A database error occurred while synchronizing. Please verify "
                "the table name and column configuration."
            )
        finally:
            if cursor:
                cursor.close()
            if connection:
                connection.close()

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
        Gives every property the chance to prepare its field for the fetched rows,
        see `BasePostgreSQLSyncProperty.before_rows_written`.
        """

        properties_by_key = {p.key: p for p in properties}
        field_keys = dict(
            DataSyncSyncedProperty.objects.filter(
                data_sync=instance, key__in=properties_by_key.keys()
            ).values_list("field_id", "key")
        )

        # The rows are read once for all the synced properties together, because
        # reading them takes long for a large table.
        observing_properties = [properties_by_key[key] for key in field_keys.values()]
        for row in rows:
            observing_properties = [
                p for p in observing_properties if p.observe_value(row[p.key])
            ]
            if not observing_properties:
                break

        fields = specific_iterator(
            Field.objects.filter(id__in=field_keys).select_for_update(of=("self",))
        )
        for field in fields:
            properties_by_key[field_keys[field.id]].before_rows_written(user, field)

    def get_all_rows(
        self,
        instance,
        progress_builder: Optional[ChildProgressBuilder] = None,
    ) -> Iterator[Dict]:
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
            progress = ChildProgressBuilder.build(progress_builder, child_total=count)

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

            # A server-side cursor, so that the rows are fetched in batches instead
            # of all at once. The statement timeout then also applies to a batch
            # instead of to the whole table.
            rows_cursor = cursor.connection.cursor(name="baserow_data_sync_rows")
            try:
                cursor.run_before_deadline(rows_cursor.execute, select_query)
                fetched_count = 0
                while records := cursor.run_before_deadline(
                    rows_cursor.fetchmany, DATA_SYNC_ROWS_BATCH_SIZE
                ):
                    fetched_count += len(records)
                    if limit and fetched_count > limit:
                        raise SyncError(too_many_rows)
                    for record in records:
                        yield {
                            p.key: p.prepare_value(record[index])
                            for index, p in enumerate(properties)
                        }
                    progress.increment(by=len(records))
            finally:
                # The connection can already be gone, and it's closed after this
                # anyway.
                with contextlib.suppress(psycopg.Error):
                    rows_cursor.close()
