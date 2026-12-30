from contextlib import ExitStack
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import patch

from django.conf import settings
from django.db import connection, connections, transaction
from django.test.utils import override_settings
from django.urls import reverse

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from rest_framework.status import HTTP_200_OK, HTTP_400_BAD_REQUEST

from baserow.config.celery import _TaskRun
from baserow.contrib.database.data_sync.constants import (
    DATA_SYNC_JOB_STATE_DELETING_ROWS,
    DATA_SYNC_JOB_STATE_FETCHING_ROWS,
    DATA_SYNC_JOB_STATE_WRITING_ROWS,
)
from baserow.contrib.database.data_sync.exceptions import (
    DataSyncCredentialRequired,
    SyncError,
)
from baserow.contrib.database.data_sync.handler import DataSyncHandler
from baserow.contrib.database.data_sync.models import (
    DataSync,
    PostgreSQLDataSync,
    SyncDataSyncTableJob,
)
from baserow.contrib.database.data_sync.postgresql_data_sync_type import (
    SERVER_ID_QUERY,
    DateTimePostgreSQLSyncProperty,
    NumberPostgreSQLSyncProperty,
    PostgreSQLDataSyncType,
    TextPostgreSQLSyncProperty,
)
from baserow.contrib.database.data_sync.utils import SpooledRows
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.fields.models import NumberField
from baserow.contrib.database.table.handler import TableHandler
from baserow.core.db import specific_iterator
from baserow.core.registries import ImportExportConfig, application_type_registry
from baserow.core.utils import Progress
from tests.baserow.contrib.database.data_sync.fake_pg import FakePostgreSQLServer


@pytest.mark.django_db(transaction=True)
def test_create_postgresql_data_sync(data_fixture, create_postgresql_test_table):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=[
            "id",
            "text_col",
            "char_col",
            "int_col",
            "numeric_col",
            "numeric2_col",
            "smallint_col",
            "bigint_col",
            "decimal_col",
            "date_col",
            "datetime_col",
            "boolean_col",
        ],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )

    assert isinstance(data_sync, PostgreSQLDataSync)
    assert data_sync.postgresql_host == default_database["HOST"]
    assert data_sync.postgresql_username == default_database["USER"]
    assert data_sync.postgresql_password == default_database["PASSWORD"]
    assert data_sync.postgresql_database == default_database["NAME"]
    assert data_sync.postgresql_port == default_database["PORT"]
    assert data_sync.postgresql_schema == "public"
    assert data_sync.postgresql_table == create_postgresql_test_table
    assert data_sync.postgresql_sslmode == default_database["OPTIONS"].get(
        "sslmode", "prefer"
    )

    fields = specific_iterator(data_sync.table.field_set.all().order_by("id"))
    assert len(fields) == 12
    assert fields[0].name == "id 2"
    assert isinstance(fields[0], NumberField)
    assert fields[0].primary is True
    assert fields[0].read_only is True
    assert fields[0].immutable_type is True
    assert fields[0].immutable_properties is False
    assert fields[0].number_decimal_places == 0


@pytest.mark.django_db(transaction=True)
def test_sync_postgresql_data_sync(data_fixture, create_postgresql_test_table):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=[
            "id",
            "text_col",
            "char_col",
            "int_col",
            "float_col",
            "numeric_col",
            "numeric2_col",
            "smallint_col",
            "bigint_col",
            "decimal_col",
            "date_col",
            "datetime_col",
            "boolean_col",
        ],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )

    handler.sync_data_sync_table(user=user, data_sync=data_sync)

    fields = specific_iterator(data_sync.table.field_set.all().order_by("id"))
    id_field = fields[0]
    text_field = fields[1]
    char_field = fields[2]
    int_field = fields[3]
    float_field = fields[4]
    numeric_field = fields[5]
    numeric2_field = fields[6]
    smallint_field = fields[7]
    bigint_field = fields[8]
    decimal_field = fields[9]
    date_field = fields[10]
    datetime_field = fields[11]
    boolean_field = fields[12]

    model = data_sync.table.get_model()
    rows = list(model.objects.all())
    assert len(rows) == 2
    filled_row = rows[0]
    empty_row = rows[1]

    assert getattr(filled_row, f"field_{id_field.id}") == 1
    assert (
        getattr(filled_row, f"field_{text_field.id}")
        == "Lorem ipsum dolor sit amet, consectetur adipiscing elit. Maecenas non nunc et sapien ultricies blandit. "
    )
    assert getattr(filled_row, f"field_{char_field.id}") == "Short char"
    assert getattr(filled_row, f"field_{int_field.id}") == 10
    assert getattr(filled_row, f"field_{float_field.id}") == Decimal("10.1")
    assert getattr(filled_row, f"field_{numeric_field.id}") == 100
    # Decimal places should be set because it's defined in column type.
    assert getattr(filled_row, f"field_{numeric2_field.id}") == Decimal("10.4444")
    assert getattr(filled_row, f"field_{smallint_field.id}") == 200
    assert getattr(filled_row, f"field_{bigint_field.id}") == 99999999
    assert getattr(filled_row, f"field_{decimal_field.id}") == Decimal("99999999.22")
    assert [
        (field.name, field.number_decimal_places)
        for field in (int_field, float_field, numeric2_field, decimal_field)
    ] == [("int_col", 0), ("float_col", 1), ("numeric2_col", 4), ("decimal_col", 2)]
    assert getattr(filled_row, f"field_{date_field.id}") == date(2023, 1, 17)
    assert getattr(filled_row, f"field_{datetime_field.id}") == datetime(
        2022, 2, 28, 12, 0, tzinfo=timezone.utc
    )
    assert getattr(filled_row, f"field_{boolean_field.id}") is True

    assert getattr(empty_row, f"field_{id_field.id}") == 2
    assert getattr(empty_row, f"field_{text_field.id}") is None
    assert getattr(empty_row, f"field_{char_field.id}") is None
    assert getattr(empty_row, f"field_{int_field.id}") is None
    assert getattr(empty_row, f"field_{float_field.id}") is None
    assert getattr(empty_row, f"field_{numeric_field.id}") is None
    assert getattr(empty_row, f"field_{numeric2_field.id}") is None
    assert getattr(empty_row, f"field_{smallint_field.id}") is None
    assert getattr(empty_row, f"field_{bigint_field.id}") is None
    assert getattr(empty_row, f"field_{decimal_field.id}") is None
    assert getattr(empty_row, f"field_{date_field.id}") is None
    assert getattr(empty_row, f"field_{datetime_field.id}") is None
    assert getattr(empty_row, f"field_{boolean_field.id}") is False


@pytest.mark.django_db(transaction=True)
@patch("baserow.contrib.database.data_sync.handler.DATA_SYNC_ROWS_BATCH_SIZE", 2)
@patch(
    "baserow.contrib.database.data_sync.postgresql_data_sync_type"
    ".DATA_SYNC_ROWS_BATCH_SIZE",
    2,
)
def test_sync_postgresql_data_sync_with_more_rows_than_fit_in_a_batch(
    data_fixture, create_postgresql_test_table
):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    def source(query):
        with connection.cursor() as cursor:
            cursor.execute(query)

    source(
        f"DELETE FROM {create_postgresql_test_table};"  # noqa: S608
        f"INSERT INTO {create_postgresql_test_table} (id, text_col) "
        f"SELECT number, 'row ' || number FROM generate_series(1, 7) number"
    )

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=["id", "text_col"],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )
    fields = {p.key: f"field_{p.field_id}" for p in data_sync.synced_properties.all()}

    def synced_rows():
        model = data_sync.table.get_model()
        return {
            int(getattr(row, fields["id"])): getattr(row, fields["text_col"])
            for row in model.objects.all()
        }

    handler.sync_data_sync_table(user=user, data_sync=data_sync)
    assert data_sync.last_error is None
    assert synced_rows() == {number: f"row {number}" for number in range(1, 8)}
    row_ids = set(data_sync.table.get_model().objects.values_list("id", flat=True))

    source(
        f"UPDATE {create_postgresql_test_table} SET text_col = 'changed' "  # noqa: S608
        f"WHERE id IN (1, 6);"
        f"DELETE FROM {create_postgresql_test_table} WHERE id IN (2, 7);"
        f"INSERT INTO {create_postgresql_test_table} (id, text_col) "
        f"VALUES (8, 'row 8'), (9, 'row 9'), (10, 'row 10')"
    )

    progress = Progress(100)
    states = []
    progress.register_updated_event(
        lambda percentage, state: states.append((percentage, state))
    )
    handler.sync_data_sync_table(
        user=user,
        data_sync=data_sync,
        progress_builder=progress.create_child_builder(represents_progress=100),
    )

    assert data_sync.last_error is None
    assert synced_rows() == {
        1: "changed",
        3: "row 3",
        4: "row 4",
        5: "row 5",
        6: "changed",
        8: "row 8",
        9: "row 9",
        10: "row 10",
    }
    # The rows that stayed in the source are updated in place, not recreated.
    new_row_ids = set(data_sync.table.get_model().objects.values_list("id", flat=True))
    assert len(new_row_ids & row_ids) == 5

    percentages = [percentage for percentage, state in states]
    assert percentages == sorted(percentages)
    assert percentages[-1] == 100
    assert [state for percentage, state in states if state] == [
        DATA_SYNC_JOB_STATE_FETCHING_ROWS,
        DATA_SYNC_JOB_STATE_WRITING_ROWS,
        DATA_SYNC_JOB_STATE_DELETING_ROWS,
    ]


@pytest.mark.django_db(transaction=True)
def test_sync_postgresql_data_sync_nothing_changed(
    data_fixture, create_postgresql_test_table
):
    with connection.cursor() as cursor:
        cursor.execute(
            f"ALTER TABLE {create_postgresql_test_table} "
            "ALTER float_col TYPE double precision"
        )
        cursor.execute(
            f"UPDATE {create_postgresql_test_table} SET numeric_col = CASE id "
            "WHEN 1 THEN 0.12345678901 ELSE 12345678901234567890.5 END, "
            "numeric2_col = CASE id WHEN 1 THEN 10.45 END, "
            "float_col = 0.1::float8 + 0.2::float8"
        )
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=[
            "id",
            "text_col",
            "char_col",
            "int_col",
            "float_col",
            "numeric_col",
            "numeric2_col",
            "smallint_col",
            "bigint_col",
            "decimal_col",
            "date_col",
            "datetime_col",
            "boolean_col",
        ],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )

    reads = []
    original_iter = SpooledRows.__iter__

    def counting_iter(self):
        reads.append(self)
        return original_iter(self)

    with patch.object(SpooledRows, "__iter__", counting_iter), transaction.atomic():
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    # The fetched rows are read once for all the columns without a scale together.
    assert len(reads) == 1
    assert {
        key: data_sync.synced_properties.get(
            key=key
        ).field.specific.number_decimal_places
        for key in ("numeric_col", "float_col")
    } == {"numeric_col": 10, "float_col": 1}
    user_set_places = {"numeric2_col": 1, "float_col": 3}
    for key, places in user_set_places.items():
        field = data_sync.synced_properties.get(key=key).field.specific
        FieldHandler().update_field(
            user=user, field=field, number_decimal_places=places
        )

    model = data_sync.table.get_model()
    rows = list(model.objects.all())
    row_1 = rows[0]
    row_2 = rows[1]

    row_1_last_modified = row_1.updated_on
    row_2_last_modified = row_2.updated_on

    with transaction.atomic():
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    row_1.refresh_from_db()
    row_2.refresh_from_db()

    # Because none of the values have changed in the source (interesting) table,
    # we don't expect the rows to have been updated. If they have been updated,
    # it means that the `is_equal` method of `BaserowFieldDataSyncProperty` is not
    # working as expected.
    assert row_1.updated_on == row_1_last_modified
    assert row_2.updated_on == row_2_last_modified
    assert {
        key: data_sync.synced_properties.get(
            key=key
        ).field.specific.number_decimal_places
        for key in user_set_places
    } == user_set_places


@pytest.mark.django_db(transaction=True)
def test_sync_postgresql_data_sync_auto_add_new_properties(
    data_fixture, create_postgresql_test_table
):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        auto_add_new_properties=True,
        synced_properties=[
            "id",
            "text_col",
            "char_col",
            "int_col",
            "float_col",
            "numeric_col",
            "numeric2_col",
            "smallint_col",
            "bigint_col",
            "decimal_col",
            "date_col",
            "datetime_col",
            "boolean_col",
        ],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )

    with transaction.atomic():
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                ALTER TABLE {create_postgresql_test_table} ADD COLUMN new_col TEXT;
            """
            )

    with transaction.atomic():
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    data_sync.refresh_from_db()
    synced_properties = [field.name for field in data_sync.table.field_set.all()]
    assert "new_col" in synced_properties


@pytest.mark.django_db(transaction=True)
def test_postgresql_data_sync_get_properties(
    data_fixture, api_client, create_postgresql_test_table
):
    default_database = settings.DATABASES["default"]
    user, token = data_fixture.create_user_and_token()
    database = data_fixture.create_database_application(user=user)

    url = reverse(
        "api:database:data_sync:properties",
        kwargs={"database_id": database.id},
    )
    response = api_client.post(
        url,
        {
            "type": "postgresql",
            "postgresql_host": default_database["HOST"],
            "postgresql_username": default_database["USER"],
            "postgresql_password": default_database["PASSWORD"],
            "postgresql_port": default_database["PORT"],
            "postgresql_database": default_database["NAME"],
            "postgresql_table": create_postgresql_test_table,
            "postgresql_sslmode": default_database["OPTIONS"].get("sslmode", "prefer"),
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    assert response.json() == [
        {
            "unique_primary": True,
            "key": "id",
            "name": "id",
            "field_type": "number",
            "initially_selected": True,
        },
        {
            "unique_primary": False,
            "key": "text_col",
            "name": "text_col",
            "field_type": "long_text",
            "initially_selected": True,
        },
        {
            "unique_primary": False,
            "key": "char_col",
            "name": "char_col",
            "field_type": "text",
            "initially_selected": True,
        },
        {
            "unique_primary": False,
            "key": "int_col",
            "name": "int_col",
            "field_type": "number",
            "initially_selected": True,
        },
        {
            "unique_primary": False,
            "key": "float_col",
            "name": "float_col",
            "field_type": "number",
            "initially_selected": True,
        },
        {
            "unique_primary": False,
            "key": "numeric_col",
            "name": "numeric_col",
            "field_type": "number",
            "initially_selected": True,
        },
        {
            "unique_primary": False,
            "key": "numeric2_col",
            "name": "numeric2_col",
            "field_type": "number",
            "initially_selected": True,
        },
        {
            "unique_primary": False,
            "key": "smallint_col",
            "name": "smallint_col",
            "field_type": "number",
            "initially_selected": True,
        },
        {
            "unique_primary": False,
            "key": "bigint_col",
            "name": "bigint_col",
            "field_type": "number",
            "initially_selected": True,
        },
        {
            "unique_primary": False,
            "key": "decimal_col",
            "name": "decimal_col",
            "field_type": "number",
            "initially_selected": True,
        },
        {
            "unique_primary": False,
            "key": "date_col",
            "name": "date_col",
            "field_type": "date",
            "initially_selected": True,
        },
        {
            "unique_primary": False,
            "key": "datetime_col",
            "name": "datetime_col",
            "field_type": "date",
            "initially_selected": True,
        },
        {
            "unique_primary": False,
            "key": "boolean_col",
            "name": "boolean_col",
            "field_type": "boolean",
            "initially_selected": True,
        },
    ]


@pytest.mark.django_db(transaction=True)
def test_postgresql_data_sync_get_properties_unsupported_column_types(
    data_fixture, api_client, create_postgresql_test_table
):
    default_database = settings.DATABASES["default"]
    user, token = data_fixture.create_user_and_token()
    database = data_fixture.create_database_application(user=user)

    with patch(
        "baserow.contrib.database.data_sync.postgresql_data_sync_type.column_type_to_baserow_field_type",
        new={
            "integer": NumberPostgreSQLSyncProperty,
            "character": TextPostgreSQLSyncProperty,
        },
    ):
        url = reverse(
            "api:database:data_sync:properties",
            kwargs={"database_id": database.id},
        )
        response = api_client.post(
            url,
            {
                "type": "postgresql",
                "postgresql_host": default_database["HOST"],
                "postgresql_username": default_database["USER"],
                "postgresql_password": default_database["PASSWORD"],
                "postgresql_port": default_database["PORT"],
                "postgresql_database": default_database["NAME"],
                "postgresql_table": create_postgresql_test_table,
                "postgresql_sslmode": default_database["OPTIONS"].get(
                    "sslmode", "prefer"
                ),
            },
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_200_OK
    assert response.json() == [
        {
            "unique_primary": True,
            "key": "id",
            "name": "id",
            "field_type": "number",
            "initially_selected": True,
        },
        {
            "unique_primary": False,
            "key": "char_col",
            "name": "char_col",
            "field_type": "text",
            "initially_selected": True,
        },
        {
            "unique_primary": False,
            "key": "int_col",
            "name": "int_col",
            "field_type": "number",
            "initially_selected": True,
        },
    ]


@pytest.mark.django_db(transaction=True)
def test_postgresql_data_sync_get_properties_private_host_rejected(
    data_fixture, api_client
):
    user, token = data_fixture.create_user_and_token()
    database = data_fixture.create_database_application(user=user)

    url = reverse(
        "api:database:data_sync:properties",
        kwargs={"database_id": database.id},
    )
    with override_settings(BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS=False, TESTS=False):
        response = api_client.post(
            url,
            {
                "type": "postgresql",
                "postgresql_host": "192.168.1.1",
                "postgresql_username": "user",
                "postgresql_password": "pass",
                "postgresql_port": 5432,
                "postgresql_database": "db",
                "postgresql_table": "t",
                "postgresql_sslmode": "prefer",
            },
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_SYNC_ERROR"
    assert "not allowed" in response.json()["detail"]


@pytest.mark.django_db(transaction=True)
def test_postgresql_data_sync_sync_private_host_rejected(
    data_fixture, create_postgresql_test_table
):
    """Syncing an existing data sync that points at a private host fails
    gracefully when BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS is False."""

    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=["id"],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )

    data_sync.postgresql_host = "192.168.1.1"
    data_sync.save(update_fields=["postgresql_host"])

    with override_settings(TESTS=False, BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS=False):
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    data_sync.refresh_from_db()
    assert data_sync.last_error == "It's not allowed to connect to this hostname."


def _own_server_kwargs(**overrides):
    default_database = settings.DATABASES["default"]
    return {
        "postgresql_host": default_database["HOST"],
        "postgresql_username": default_database["USER"],
        "postgresql_password": default_database["PASSWORD"],
        "postgresql_port": default_database["PORT"],
        "postgresql_database": default_database["NAME"],
        "postgresql_table": "test_table",
        "postgresql_sslmode": default_database["OPTIONS"].get("sslmode", "prefer"),
        **overrides,
    }


def _own_server_configured_under(host=None):
    return override_settings(
        BASEROW_PREVENT_POSTGRESQL_DATA_SYNC_CONNECTION_TO_DATABASE=True,
        DATABASES={
            alias: {**database, "HOST": host or database["HOST"]}
            for alias, database in settings.DATABASES.items()
        },
    )


@pytest.mark.django_db(transaction=True, databases=["default", "default-copy"])
@pytest.mark.parametrize(
    "configured_host,source_overrides",
    [
        (None, {}),
        ("own-db.invalid", {}),
        ("own-db.invalid", {"postgresql_database": "postgres"}),
    ],
)
def test_postgresql_data_sync_table_connect_to_same_database(
    data_fixture, create_postgresql_test_table, configured_host, source_overrides
):
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    source = _own_server_kwargs(**source_overrides)

    with _own_server_configured_under(configured_host), pytest.raises(SyncError) as e:
        DataSyncHandler().create_data_sync_table(
            user=user,
            database=database,
            table_name="Test",
            type_name="postgresql",
            synced_properties=["id"],
            **source,
        )

    assert str(e.value) == "It's not allowed to connect to this hostname."


OVERRIDABLE_SERVER_ID_QUERY = (
    "SELECT coalesce(current_setting('test.own_server_id', true), "
    "system_identifier::text)::bigint FROM pg_catalog.pg_control_system()"
)


@pytest.mark.django_db(transaction=True, databases=["default", "default-copy"])
@pytest.mark.parametrize(
    "server_id_query,own_server_ids,expected_error",
    [
        (SERVER_ID_QUERY, {}, "It's not allowed to connect to this hostname."),
        ("SELECT system_identifier FROM pg_catalog.no_such_function()", {}, None),
        (
            OVERRIDABLE_SERVER_ID_QUERY,
            {"default": "unreadable", "default-copy": "unreadable"},
            None,
        ),
        (
            OVERRIDABLE_SERVER_ID_QUERY,
            {"default": "1"},
            "It's not allowed to connect to this hostname.",
        ),
    ],
    ids=["refused", "source-without-id", "own-server-without-id", "replica-id"],
)
def test_postgresql_data_sync_existing_table_on_own_server_next_sync(
    data_fixture,
    create_postgresql_test_table,
    server_id_query,
    own_server_ids,
    expected_error,
):
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()
    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=["id"],
        **_own_server_kwargs(),
    )
    handler.sync_data_sync_table(user=user, data_sync=data_sync)

    with ExitStack() as stack:
        stack.enter_context(_own_server_configured_under("own-db.invalid"))
        stack.enter_context(
            patch(
                "baserow.contrib.database.data_sync.postgresql_data_sync_type.SERVER_ID_QUERY",
                server_id_query,
            )
        )
        for alias, server_id in own_server_ids.items():
            stack.enter_context(transaction.atomic(using=alias))
            with connections[alias].cursor() as cursor:
                cursor.execute(f"SET LOCAL test.own_server_id = '{server_id}'")
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    data_sync.refresh_from_db()
    assert data_sync.last_error == expected_error
    assert data_sync.table.get_model().objects.count() == 2


@pytest.mark.django_db(transaction=True)
def test_postgresql_data_sync_table_connect_to_blacklist(data_fixture):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    with pytest.raises(SyncError) as e:
        with override_settings(
            BASEROW_POSTGRESQL_DATA_SYNC_BLACKLIST=["localhost", "baserow.io"]
        ):
            data_sync = handler.create_data_sync_table(
                user=user,
                database=database,
                table_name="Test",
                type_name="postgresql",
                synced_properties=["id"],
                postgresql_host="localhost",
                postgresql_username=default_database["USER"],
                postgresql_password=default_database["PASSWORD"],
                postgresql_port=default_database["PORT"],
                postgresql_database=default_database["NAME"],
                postgresql_table="test_table",
                postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
            )
            handler.sync_data_sync_table(user=user, data_sync=data_sync)

    # This is expected to fail because `postgresql_host` is equal to the to one of the
    # hostnames in BASEROW_POSTGRESQL_DATA_SYNC_BLACKLIST.
    assert str(e.value) == "It's not allowed to connect to this hostname."


@pytest.mark.django_db(transaction=True)
def test_postgresql_data_sync_table_does_not_exist(data_fixture):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    with pytest.raises(SyncError) as e:
        data_sync = handler.create_data_sync_table(
            user=user,
            database=database,
            table_name="Test",
            type_name="postgresql",
            synced_properties=["id"],
            postgresql_host=default_database["HOST"],
            postgresql_username=default_database["USER"],
            postgresql_password=default_database["PASSWORD"],
            postgresql_port=default_database["PORT"],
            postgresql_database=default_database["NAME"],
            postgresql_table="test_table_DOES_NOT_EXIST",
            postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
        )
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    assert str(e.value) == "The table test_table_DOES_NOT_EXIST does not exist."


@pytest.mark.django_db
def test_postgresql_data_sync_connection_error(data_fixture):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    with pytest.raises(SyncError) as e:
        data_sync = handler.create_data_sync_table(
            user=user,
            database=database,
            table_name="Test",
            type_name="postgresql",
            synced_properties=["id"],
            postgresql_host=default_database["HOST"],
            postgresql_username="NOT_EXISTING_USER",
            postgresql_password=default_database["PASSWORD"],
            postgresql_port=default_database["PORT"],
            postgresql_database=default_database["NAME"],
            postgresql_table="test_table_DOES_NOT_EXIST",
            postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
        )
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    error_message = str(e.value)
    assert "Could not connect" in error_message
    assert "NOT_EXISTING_USER" not in error_message
    assert default_database["HOST"] not in error_message


@pytest.mark.django_db(transaction=True)
def test_postgresql_data_sync_initial_table_limit(
    data_fixture, create_postgresql_test_table
):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=["id"],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )

    with override_settings(INITIAL_TABLE_DATA_LIMIT=1):
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    assert data_sync.last_sync is None
    assert data_sync.last_error == "The table can't contain more than 1 records."


@pytest.mark.django_db(transaction=True)
@override_settings(INITIAL_TABLE_DATA_LIMIT=5)
def test_postgresql_data_sync_initial_table_limit_when_source_lies_about_count(
    data_fixture,
):
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()
    with FakePostgreSQLServer("lie_count", count=1, rows=50) as server:
        data_sync = handler.create_data_sync_table(
            user=user,
            database=database,
            table_name="Test",
            type_name="postgresql",
            synced_properties=["id", "name"],
            **server.source,
        )
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    assert data_sync.last_error == "The table can't contain more than 5 records."
    assert data_sync.table.get_model().objects.count() == 0
    assert server.rows_sent <= 6


@pytest.mark.django_db(transaction=True)
@override_settings(BASEROW_POSTGRESQL_DATA_SYNC_STATEMENT_TIMEOUT=1)
@patch(
    "baserow.contrib.database.data_sync.postgresql_data_sync_type.SYNC_READ_MARGIN_SECONDS",
    0,
)
def test_postgresql_data_sync_gives_up_when_source_stops_answering(data_fixture):
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()
    with FakePostgreSQLServer("hang_select") as server:
        data_sync = handler.create_data_sync_table(
            user=user,
            database=database,
            table_name="Test",
            type_name="postgresql",
            synced_properties=["id", "name"],
            **server.source,
        )
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    assert data_sync.last_error == "The PostgreSQL server did not answer in time."


@pytest.mark.django_db
@patch(
    "baserow.contrib.database.data_sync.postgresql_data_sync_type.COLUMN_READ_SECONDS",
    1,
)
def test_postgresql_data_sync_get_properties_gives_up_when_source_stops_answering(
    data_fixture, api_client
):
    user, token = data_fixture.create_user_and_token()
    database = data_fixture.create_database_application(user=user)
    url = reverse(
        "api:database:data_sync:properties",
        kwargs={"database_id": database.id},
    )
    with FakePostgreSQLServer("hang_query") as server:
        response = api_client.post(
            url,
            {"type": "postgresql", **server.source},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_SYNC_ERROR",
        "detail": "The PostgreSQL server did not answer in time.",
    }


@pytest.mark.django_db(transaction=True)
def test_get_data_sync(data_fixture, api_client, create_postgresql_test_table):
    default_database = settings.DATABASES["default"]
    user, token = data_fixture.create_user_and_token()
    database = data_fixture.create_database_application(user=user)

    handler = DataSyncHandler()
    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=["id"],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )

    url = reverse("api:database:data_sync:item", kwargs={"data_sync_id": data_sync.id})
    response = api_client.get(
        url,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert "postgresql_password" not in response_json


@pytest.mark.django_db(transaction=True)
def test_update_data_sync_table_changing_primary_key(
    data_fixture, create_postgresql_test_table
):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)

    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=["id"],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )

    handler.sync_data_sync_table(user=user, data_sync=data_sync)

    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            ALTER TABLE {create_postgresql_test_table}
            RENAME COLUMN id TO new_id;
        """
        )

    with transaction.atomic():
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    fields = specific_iterator(data_sync.table.field_set.all().order_by("id"))
    assert len(fields) == 1
    assert fields[0].name == "new_id"
    assert fields[0].primary is True


@pytest.mark.django_db(transaction=True)
def test_update_data_sync_table_changing_primary_key_with_different_primary_field(
    data_fixture, create_postgresql_test_table
):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)

    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=["id", "text_col"],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )

    handler.sync_data_sync_table(user=user, data_sync=data_sync)

    fields = specific_iterator(data_sync.table.field_set.all().order_by("id"))

    with transaction.atomic():
        FieldHandler().change_primary_field(
            user=user, table=data_sync.table, new_primary_field=fields[1]
        )

    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            ALTER TABLE {create_postgresql_test_table}
            RENAME COLUMN id TO new_id;
        """
        )

    with transaction.atomic():
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    fields = specific_iterator(data_sync.table.field_set.all().order_by("id"))
    assert len(fields) == 2
    assert fields[0].name == "text_col"
    assert fields[0].primary is True
    assert fields[1].name == "new_id"
    assert fields[1].primary is False


@pytest.mark.django_db(transaction=True)
def test_update_data_sync_table_changing_table_with_different_primary_key(
    data_fixture, create_postgresql_test_table
):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)

    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=["id", "text_col"],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )

    handler.sync_data_sync_table(user=user, data_sync=data_sync)

    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            CREATE TABLE {create_postgresql_test_table}_2 (
                car_id SERIAL PRIMARY KEY,
                make VARCHAR(50) NOT NULL,
                model VARCHAR(50) NOT NULL
            );
        """
        )
        cursor.execute(
            f"""
            INSERT INTO {create_postgresql_test_table}_2
                (make, model)
            VALUES
                ('make 1', 'model 2'),
                ('make 2', 'model 2'),
                ('make 3', 'model 3')
        """
        )

    with transaction.atomic():
        data_sync = handler.update_data_sync_table(
            user=user,
            data_sync=data_sync,
            synced_properties=["car_id"],
            postgresql_table=f"{create_postgresql_test_table}_2",
            postgresql_password=default_database["PASSWORD"],
        )
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    fields = specific_iterator(data_sync.table.field_set.all().order_by("id"))
    assert len(fields) == 1
    assert fields[0].name == "car_id"
    assert fields[0].primary is True

    model = data_sync.table.get_model()
    rows = model.objects.all()
    assert len(rows) == 3

    assert getattr(rows[0], f"field_{fields[0].id}") == Decimal("1")
    assert getattr(rows[1], f"field_{fields[0].id}") == Decimal("2")
    assert getattr(rows[2], f"field_{fields[0].id}") == Decimal("3")


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("first_action", ["sync", "change"])
@pytest.mark.parametrize("copy_kind", ["duplicate", "old_export"])
def test_copied_postgresql_data_sync_syncs_and_changes(
    data_fixture, create_postgresql_test_table, copy_kind, first_action
):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=["id", "text_col"],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )
    handler.sync_data_sync_table(user=user, data_sync=data_sync)
    with transaction.atomic():
        FieldHandler().change_primary_field(
            user=user,
            table=data_sync.table,
            new_primary_field=data_sync.table.field_set.get(name="text_col").specific,
        )

    if copy_kind == "duplicate":
        copied_table = TableHandler().duplicate_table(user, data_sync.table)
    else:
        database_type = application_type_registry.get("database")
        config = ImportExportConfig(
            include_permission_data=True, exclude_sensitive_data=False
        )
        serialized = database_type.export_serialized(database, config)
        for serialized_property in serialized["tables"][0]["data_sync"]["properties"]:
            serialized_property.pop("unique_primary", None)
        imported_database = database_type.import_serialized(
            workspace, serialized, config, {}, None, None
        )
        copied_table = imported_database.table_set.get()

    copied_data_sync = copied_table.data_sync.specific
    assert copied_data_sync.synced_properties.get(key="id").unique_primary is (
        copy_kind == "duplicate"
    )

    if first_action == "change":
        with transaction.atomic():
            handler.update_data_sync_table(
                user=user, data_sync=copied_data_sync, synced_properties=["id"]
            )
        expected_fields = {"id 2": True}
    else:
        handler.sync_data_sync_table(user=user, data_sync=copied_data_sync)
        expected_fields = {"id 2": False, "text_col": True}

    copied_data_sync.refresh_from_db()
    assert copied_data_sync.last_error is None
    key_property = copied_data_sync.synced_properties.get(key="id")
    assert key_property.unique_primary is True
    assert key_property.field.name == "id 2"
    assert {f.name: f.primary for f in copied_table.field_set.all()} == (
        expected_fields
    )
    rows = copied_table.get_model().objects.all()
    assert sorted(getattr(row, f"field_{key_property.field_id}") for row in rows) == [
        Decimal("1"),
        Decimal("2"),
    ]


@pytest.mark.django_db(transaction=True)
def test_postgresql_data_sync_reserved_column_name_changes_type(
    data_fixture, create_postgresql_test_table
):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    with connection.cursor() as cursor:
        cursor.execute(
            f'ALTER TABLE {create_postgresql_test_table} ADD COLUMN "order" TEXT'
        )

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=["id", "order"],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )
    handler.sync_data_sync_table(user=user, data_sync=data_sync)

    with connection.cursor() as cursor:
        cursor.execute(
            f"ALTER TABLE {create_postgresql_test_table} "
            'ALTER COLUMN "order" TYPE INTEGER USING NULL'
        )

    with transaction.atomic():
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

    data_sync.refresh_from_db()
    assert data_sync.last_error is None
    order_field = data_sync.synced_properties.get(key="order").field.specific
    assert order_field.name == "order 2"
    assert isinstance(order_field, NumberField)


@pytest.mark.django_db(transaction=True)
def test_create_data_sync_via_api_without_a_primary_property(
    data_fixture, api_client, create_postgresql_test_table
):
    default_database = settings.DATABASES["default"]
    user, token = data_fixture.create_user_and_token()
    database = data_fixture.create_database_application(user=user)

    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            CREATE TABLE {create_postgresql_test_table}_3 (id integer)
            """
        )

    url = reverse("api:database:data_sync:list", kwargs={"database_id": database.id})
    response = api_client.post(
        url,
        {
            "table_name": "Test 1",
            "type": "postgresql",
            "synced_properties": ["id"],
            "postgresql_host": default_database["HOST"],
            "postgresql_username": default_database["USER"],
            "postgresql_password": default_database["PASSWORD"],
            "postgresql_port": default_database["PORT"],
            "postgresql_database": default_database["NAME"],
            "postgresql_table": create_postgresql_test_table + "_3",
            "postgresql_sslmode": default_database["OPTIONS"].get("sslmode", "prefer"),
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    response_json = response.json()
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response_json["error"] == "ERROR_UNIQUE_PRIMARY_PROPERTY_NOT_FOUND"


@pytest.mark.django_db(transaction=True)
def test_create_data_sync_with_negative_int_and_positive_baserow_number_field(
    data_fixture, api_client, create_postgresql_test_table
):
    default_database = settings.DATABASES["default"]
    user, token = data_fixture.create_user_and_token()
    database = data_fixture.create_database_application(user=user)

    url = reverse("api:database:data_sync:list", kwargs={"database_id": database.id})
    response = api_client.post(
        url,
        {
            "table_name": "Test 1",
            "type": "postgresql",
            "synced_properties": ["id", "int_col"],
            "postgresql_host": default_database["HOST"],
            "postgresql_username": default_database["USER"],
            "postgresql_password": default_database["PASSWORD"],
            "postgresql_port": default_database["PORT"],
            "postgresql_database": default_database["NAME"],
            "postgresql_table": create_postgresql_test_table,
            "postgresql_sslmode": default_database["OPTIONS"].get("sslmode", "prefer"),
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    data_sync_id = response.json()["data_sync"]["id"]

    data_sync = DataSync.objects.get(pk=data_sync_id)
    fields = specific_iterator(data_sync.table.field_set.all().order_by("id"))
    assert len(fields) == 2

    FieldHandler().update_field(user=user, field=fields[1], number_negative=False)

    # Inserts a couple of random rows for testing purposes.
    insert_sql = f"""
    INSERT INTO {create_postgresql_test_table} (int_col)
    VALUES (%s)
    """

    with connection.cursor() as cursor:
        cursor.execute(
            insert_sql,
            (-10,),
        )

    transaction.commit()

    api_client.post(
        reverse(
            "api:database:data_sync:sync_table",
            kwargs={"data_sync_id": data_sync_id},
        ),
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    job = SyncDataSyncTableJob.objects.all().first()

    response = api_client.get(
        reverse(
            "api:jobs:item",
            kwargs={"job_id": job.id},
        ),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    job = response.json()
    assert job["state"] == "failed"
    assert job["type"] == "sync_data_sync_table"
    assert job["progress_percentage"] > 0
    assert job["data_sync"]["id"] == data_sync_id
    assert (
        job["human_readable_error"]
        == f"The value for field {fields[1].id} cannot be negative."
    )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "target_field,new_value",
    [
        ("postgresql_host", "attacker.com"),
        ("postgresql_port", 9999),
        ("postgresql_username", "other_user"),
        ("postgresql_database", "other_database"),
        ("postgresql_schema", "other_schema"),
        ("postgresql_table", "other_table"),
        ("postgresql_sslmode", "require"),
    ],
)
def test_postgresql_update_rejects_target_change_without_password(
    data_fixture, create_postgresql_test_table, target_field, new_value
):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=["id"],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )
    data_sync.refresh_from_db()
    original_value = getattr(data_sync, target_field)

    with pytest.raises(DataSyncCredentialRequired):
        handler.update_data_sync_table(
            user=user,
            data_sync=data_sync,
            synced_properties=["id"],
            **{target_field: new_value},
        )

    data_sync.refresh_from_db()
    assert getattr(data_sync, target_field) == original_value


@pytest.mark.django_db(transaction=True)
def test_postgresql_update_turning_on_columns_needs_password(
    data_fixture, create_postgresql_test_table
):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=["id", "text_col"],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )

    with pytest.raises(DataSyncCredentialRequired):
        handler.update_data_sync_table(
            user=user,
            data_sync=data_sync,
            synced_properties=["id", "text_col", "int_col"],
        )
    with pytest.raises(DataSyncCredentialRequired):
        handler.update_data_sync_table(
            user=user,
            data_sync=data_sync,
            synced_properties=["id", "text_col"],
            auto_add_new_properties=True,
        )

    def synced_keys():
        return set(data_sync.synced_properties.values_list("key", flat=True))

    data_sync.refresh_from_db()
    assert synced_keys() == {"id", "text_col"}
    assert data_sync.auto_add_new_properties is False

    with transaction.atomic():
        data_sync = handler.update_data_sync_table(
            user=user, data_sync=data_sync, synced_properties=["id"]
        )
    assert synced_keys() == {"id"}

    with transaction.atomic():
        data_sync = handler.update_data_sync_table(
            user=user,
            data_sync=data_sync,
            synced_properties=["id", "int_col"],
            postgresql_password=default_database["PASSWORD"],
        )
    assert synced_keys() == {"id", "int_col"}


@pytest.mark.django_db(transaction=True)
def test_postgresql_update_allows_host_change_with_password(
    data_fixture, create_postgresql_test_table
):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=["id"],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )

    data_sync = handler.update_data_sync_table(
        user=user,
        data_sync=data_sync,
        synced_properties=["id"],
        postgresql_host=default_database["HOST"],
        postgresql_password=default_database["PASSWORD"],
    )
    assert data_sync.postgresql_host == default_database["HOST"]


@pytest.mark.django_db(transaction=True)
def test_postgresql_update_allows_non_target_change_without_password(
    data_fixture, create_postgresql_test_table
):
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=["id"],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )

    data_sync = handler.update_data_sync_table(
        user=user,
        data_sync=data_sync,
        synced_properties=["id"],
        postgresql_schema="public",
    )
    assert data_sync.postgresql_schema == "public"


def test_check_host_not_blocked_ipv4_mapped_bypass():
    """IPv4-mapped IPv6 addresses are normalized before blacklist comparison,
    preventing ::ffff:<ip> from bypassing the app-database check."""

    with override_settings(
        BASEROW_PREVENT_POSTGRESQL_DATA_SYNC_CONNECTION_TO_DATABASE=True,
        DATABASES={"default": {"HOST": "172.18.0.2"}},
    ):
        # Direct IPv4 is blocked
        with pytest.raises(SyncError):
            PostgreSQLDataSyncType._check_host_not_blocked("172.18.0.2", ["172.18.0.2"])

        # IPv4-mapped IPv6 of the same address is also blocked
        with pytest.raises(SyncError):
            PostgreSQLDataSyncType._check_host_not_blocked(
                "::ffff:172.18.0.2", ["::ffff:172.18.0.2"]
            )


def test_check_host_not_blocked_read_replica():
    with override_settings(
        BASEROW_PREVENT_POSTGRESQL_DATA_SYNC_CONNECTION_TO_DATABASE=True,
        DATABASES={"default": {"HOST": "10.9.9.8"}, "read_1": {"HOST": "10.9.9.9"}},
    ):
        with pytest.raises(SyncError):
            PostgreSQLDataSyncType._check_host_not_blocked("10.9.9.9", ["10.9.9.9"])


def test_check_host_not_blocked_ipv4_mapped_blacklist():
    """IPv4-mapped addresses are also caught by the blacklist."""

    with override_settings(
        BASEROW_PREVENT_POSTGRESQL_DATA_SYNC_CONNECTION_TO_DATABASE=False,
        BASEROW_POSTGRESQL_DATA_SYNC_BLACKLIST=["10.0.0.5"],
    ):
        with pytest.raises(SyncError):
            PostgreSQLDataSyncType._check_host_not_blocked(
                "::ffff:10.0.0.5", ["::ffff:10.0.0.5"]
            )


def test_normalize_ip():
    assert PostgreSQLDataSyncType._normalize_ip("::ffff:10.0.0.1") == "10.0.0.1"
    assert PostgreSQLDataSyncType._normalize_ip("10.0.0.1") == "10.0.0.1"
    assert PostgreSQLDataSyncType._normalize_ip("2001:db8::1") == "2001:db8::1"


@pytest.fixture
def postgresql_types_table():
    with connection.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE types_table (
                k uuid, at timestamp, c "char", n numeric, span interval, spot point,
                ids int4range, days daterange, tm time, j json, arr int[],
                PRIMARY KEY (k, at)
            );
            INSERT INTO types_table (k, at, n, span, spot, ids, days) VALUES (
                '00000000-0000-0000-0000-000000000001', '2020-01-01 10:00', 'NaN',
                '1 day', '(1,2)', '[1,5)', '[2026-01-01,2026-02-01)'
            );
            """
        )
    yield "types_table"
    with connection.cursor() as cursor:
        cursor.execute("DROP TABLE types_table")


@pytest.mark.django_db(transaction=True)
def test_postgresql_data_sync_takes_only_column_types_and_keys_it_can_hold(
    data_fixture, postgresql_types_table
):
    offered = {
        **dict.fromkeys(["k", "c"], TextPostgreSQLSyncProperty),
        "at": DateTimePostgreSQLSyncProperty,
        "n": NumberPostgreSQLSyncProperty,
    }
    default_database = settings.DATABASES["default"]
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()
    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        synced_properties=list(offered),
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=postgresql_types_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )
    properties = PostgreSQLDataSyncType().get_properties(data_sync)
    assert {p.key: type(p) for p in properties} == offered

    handler.sync_data_sync_table(user=user, data_sync=data_sync)
    model = data_sync.table.get_model()
    n_field = f"field_{data_sync.synced_properties.get(key='n').field_id}"
    rows = list(model.objects.values_list("id", n_field))
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {model._meta.db_table} SET {n_field} = 'NaN'")
    handler.sync_data_sync_table(user=user, data_sync=data_sync)

    data_sync.refresh_from_db()
    assert data_sync.last_error is None
    assert len(rows) == 1 and rows[0][1] is None
    assert list(model.objects.values_list("id", n_field)) == rows

    for primary_key, refused_column in [("k, span", "span"), ("n", "n")]:
        with connection.cursor() as cursor:
            cursor.execute(
                f"ALTER TABLE {postgresql_types_table} DROP CONSTRAINT "
                f"{postgresql_types_table}_pkey, ADD PRIMARY KEY ({primary_key})"
            )
        handler.sync_data_sync_table(user=user, data_sync=data_sync)
        data_sync.refresh_from_db()
        assert f'"{refused_column}"' in data_sync.last_error
        assert list(model.objects.values_list("id", n_field)) == rows


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("delete_unmatched_rows", [True, False])
def test_sync_postgresql_data_sync_keeps_one_row_per_key_also_zero_empty_or_false(
    data_fixture, delete_unmatched_rows
):
    with connection.cursor() as cursor:
        cursor.execute(
            "CREATE TABLE falsy_key (num integer, code text, flag boolean, name text, "
            "PRIMARY KEY (num, code, flag));"
            "INSERT INTO falsy_key VALUES (0, '', false, 'zero'), (1, 'a', true, 'one')"
        )
    try:
        default_database = settings.DATABASES["default"]
        user = data_fixture.create_user()
        database = data_fixture.create_database_application(user=user)
        handler = DataSyncHandler()
        data_sync = handler.create_data_sync_table(
            user=user,
            database=database,
            table_name="Test",
            type_name="postgresql",
            synced_properties=["num", "code", "flag", "name"],
            delete_unmatched_rows=delete_unmatched_rows,
            postgresql_host=default_database["HOST"],
            postgresql_username=default_database["USER"],
            postgresql_password=default_database["PASSWORD"],
            postgresql_port=default_database["PORT"],
            postgresql_database=default_database["NAME"],
            postgresql_table="falsy_key",
            postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
        )
        handler.sync_data_sync_table(user=user, data_sync=data_sync)
        model = data_sync.table.get_model()
        first_ids = list(model.objects.order_by("id").values_list("id", flat=True))
        copy = model.objects.get(id=first_ids[0])
        copy.id = None
        copy.save()

        handler.sync_data_sync_table(user=user, data_sync=data_sync)
        handler.sync_data_sync_table(user=user, data_sync=data_sync)

        assert list(model.objects.order_by("id").values_list("id", flat=True)) == (
            first_ids
        )
        assert model.objects_and_trash.get(id=copy.id).trashed
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE IF EXISTS falsy_key")


@pytest.mark.django_db
@pytest.mark.parametrize("statement_timeout,total", [(10, None), (10, 10), (0, None)])
def test_unresponsive_postgresql_source_honours_the_task_limit(
    settings, statement_timeout, total
):
    settings.BASEROW_POSTGRESQL_DATA_SYNC_STATEMENT_TIMEOUT = statement_timeout
    run = _TaskRun("remote_database")
    with FakePostgreSQLServer("hang_query") as server:
        instance = PostgreSQLDataSync(**server.source)

        def fetch():
            with PostgreSQLDataSyncType()._connection(instance, total):
                pytest.fail("The source never answers")

        run.set_time_limits(0.5, 5, None)
        with pytest.raises(SoftTimeLimitExceeded):
            run.call(fetch)
