from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import Mock, patch

from django.conf import settings
from django.db import connection, transaction
from django.test.utils import override_settings

import pytest
from celery.app.task import Task

from baserow.contrib.database.api.rows.serializers import serialize_rows_for_response
from baserow.contrib.database.data_sync.exceptions import SyncError
from baserow.contrib.database.data_sync.handler import DataSyncHandler
from baserow.contrib.database.data_sync.registries import (
    data_sync_type_registry,
    two_way_sync_strategy_type_registry,
)
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.trash.models import TrashedRows
from baserow.core.db import specific_iterator
from baserow.core.notifications.models import Notification
from baserow.core.trash.handler import TrashHandler
from tests.baserow.contrib.database.data_sync.fake_pg import FakePostgreSQLServer


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_create_row_in_postgresql_table(
    enterprise_data_fixture, create_postgresql_test_table, synced_roles
):
    enterprise_data_fixture.enable_enterprise()
    default_database = settings.DATABASES["default"]
    user = enterprise_data_fixture.create_user()

    database = enterprise_data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        two_way_sync=True,
        synced_properties=[
            "id",
            "text_col",
            "int_col",
            "numeric_col",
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

    fields = specific_iterator(data_sync.table.field_set.all().order_by("id"))
    id_field = fields[0]
    text_field = fields[1]
    int_field = fields[2]
    numeric_field = fields[3]
    decimal_field = fields[4]
    date_field = fields[5]
    datetime_field = fields[6]
    boolean_field = fields[7]

    row_handler = RowHandler()
    rows = row_handler.create_rows(
        user=user,
        table=data_sync.table,
        rows_values=[
            {
                f"field_{text_field.id}": "text",
                f"field_{int_field.id}": 1,
                f"field_{numeric_field.id}": "1",
                f"field_{decimal_field.id}": "1",
                f"field_{date_field.id}": "2021-01-01",
                f"field_{datetime_field.id}": "2021-01-01 12:00",
                f"field_{boolean_field.id}": True,
            }
        ],
        signal_params={"skip_two_way_sync": True},
    ).created_rows

    model = data_sync.table.get_model()
    serialized_rows = serialize_rows_for_response(rows, model)
    data_sync_type = data_sync_type_registry.get_by_model(data_sync)
    two_way_sync_strategy = two_way_sync_strategy_type_registry.get(
        data_sync_type.two_way_sync_strategy_type
    )

    two_way_sync_strategy.rows_created(Task(), serialized_rows, data_sync)

    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT id, text_col, int_col, numeric_col, decimal_col, date_col, datetime_col, boolean_col "
            f"FROM {create_postgresql_test_table} ORDER BY id DESC LIMIT 1"
        )
        result = cursor.fetchone()
        assert result is not None
        fetched_id = result[0]
        assert result[1] == "text"
        assert result[2] == 1
        assert result[3] == Decimal("1")
        assert result[4] == Decimal("1")
        assert result[5] == date(2021, 1, 1)
        assert result[6].replace(tzinfo=timezone.utc) == datetime(
            2021, 1, 1, 12, 0, tzinfo=timezone.utc
        )
        assert result[7] is True

    rows[0].refresh_from_db()
    postgres_id = getattr(rows[0], f"field_{id_field.id}")
    assert postgres_id == fetched_id


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_update_row_in_postgresql_table(
    enterprise_data_fixture,
    create_postgresql_test_table,
    synced_roles,
):
    enterprise_data_fixture.enable_enterprise()
    default_database = settings.DATABASES["default"]
    user = enterprise_data_fixture.create_user()

    database = enterprise_data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        two_way_sync=True,
        synced_properties=[
            "id",
            "text_col",
            "int_col",
            "numeric_col",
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
    int_field = fields[2]
    numeric_field = fields[3]
    decimal_field = fields[4]
    date_field = fields[5]
    datetime_field = fields[6]
    boolean_field = fields[7]

    model = data_sync.table.get_model()
    rows = model.objects.all()

    row_handler = RowHandler()

    with transaction.atomic():
        rows = row_handler.update_rows(
            user=user,
            table=data_sync.table,
            rows_values=[
                {
                    "id": rows[0].id,
                    f"field_{text_field.id}": "text",
                    f"field_{int_field.id}": 1,
                    f"field_{numeric_field.id}": "1",
                    f"field_{decimal_field.id}": "1",
                    f"field_{date_field.id}": "2021-01-01",
                    f"field_{datetime_field.id}": "2021-01-01 12:00",
                    f"field_{boolean_field.id}": True,
                }
            ],
            signal_params={"skip_two_way_sync": True},
        )[0]

    serialized_rows = serialize_rows_for_response(rows, model)
    data_sync_type = data_sync_type_registry.get_by_model(data_sync)
    two_way_sync_strategy = two_way_sync_strategy_type_registry.get(
        data_sync_type.two_way_sync_strategy_type
    )

    two_way_sync_strategy.rows_updated(
        Task(),
        serialized_rows,
        data_sync,
        updated_field_ids=[
            text_field.id,
            int_field.id,
            numeric_field.id,
            decimal_field.id,
            date_field.id,
            datetime_field.id,
            boolean_field.id,
        ],
    )

    with connection.cursor() as cursor:
        row_id = getattr(rows[0], f"field_{id_field.id}")
        cursor.execute(
            f"SELECT id, text_col, int_col, numeric_col, decimal_col, date_col, datetime_col, boolean_col "
            f"FROM {create_postgresql_test_table} WHERE id = {row_id} LIMIT 1"
        )
        result = cursor.fetchone()
        assert result is not None
        assert result[0] == row_id
        assert result[1] == "text"
        assert result[2] == 1
        assert result[3] == Decimal("1")
        assert result[4] == Decimal("1")
        assert result[5] == date(2021, 1, 1)
        assert result[6].replace(tzinfo=timezone.utc) == datetime(
            2021, 1, 1, 12, 0, tzinfo=timezone.utc
        )
        assert result[7] is True


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
@pytest.mark.parametrize("pk2", ["A", ""])
def test_update_row_in_postgresql_table_with_multiple_primary_keys(
    enterprise_data_fixture,
    create_postgresql_test_table,
    synced_roles,
    pk2,
):
    enterprise_data_fixture.enable_enterprise()
    default_database = settings.DATABASES["default"]
    user = enterprise_data_fixture.create_user()

    table_name = "test_table_multi_pk"
    create_table_sql = f"""
    CREATE TABLE {table_name} (
        id INTEGER NOT NULL,
        pk2 TEXT NOT NULL,
        text_col TEXT,
        PRIMARY KEY (id, pk2)
    )
    """
    insert_sql = f"""
    INSERT INTO {table_name} (id, pk2, text_col)
    VALUES (%s, %s, %s)
    """

    with connection.cursor() as cursor:
        cursor.execute(create_table_sql)
        cursor.execute(insert_sql, (1, pk2, "original"))
    transaction.commit()

    try:
        database = enterprise_data_fixture.create_database_application(user=user)
        handler = DataSyncHandler()

        data_sync = handler.create_data_sync_table(
            user=user,
            database=database,
            table_name="Test",
            type_name="postgresql",
            two_way_sync=True,
            synced_properties=[
                "id",
                "pk2",
                "text_col",
            ],
            postgresql_host=default_database["HOST"],
            postgresql_username=default_database["USER"],
            postgresql_password=default_database["PASSWORD"],
            postgresql_port=default_database["PORT"],
            postgresql_database=default_database["NAME"],
            postgresql_table=table_name,
            postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
        )

        handler.sync_data_sync_table(user=user, data_sync=data_sync)

        fields = specific_iterator(data_sync.table.field_set.all().order_by("id"))
        id_field = fields[0]
        pk2_field = fields[1]
        text_field = fields[2]

        model = data_sync.table.get_model()
        rows = model.objects.all()

        row_handler = RowHandler()

        with transaction.atomic():
            rows = row_handler.update_rows(
                user=user,
                table=data_sync.table,
                rows_values=[
                    {
                        "id": rows[0].id,
                        f"field_{text_field.id}": "updated",
                    }
                ],
                signal_params={"skip_two_way_sync": True},
            )[0]

        serialized_rows = serialize_rows_for_response(rows, model)
        data_sync_type = data_sync_type_registry.get_by_model(data_sync)
        two_way_sync_strategy = two_way_sync_strategy_type_registry.get(
            data_sync_type.two_way_sync_strategy_type
        )

        two_way_sync_strategy.rows_updated(
            Task(),
            serialized_rows,
            data_sync,
            updated_field_ids=[text_field.id],
        )

        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT id, pk2, text_col
                FROM {table_name}
                ORDER BY id
                """
            )
            results = cursor.fetchall()
            assert results[0][2] == "updated"

    finally:
        # Clean up dynamically created table
        with connection.cursor() as cursor:
            cursor.execute(f"DROP TABLE IF EXISTS {table_name}")
        transaction.commit()


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_skip_update_row_in_postgresql_table_if_unique_primary_is_empty(
    enterprise_data_fixture,
    create_postgresql_test_table,
    synced_roles,
):
    enterprise_data_fixture.enable_enterprise()
    default_database = settings.DATABASES["default"]
    user = enterprise_data_fixture.create_user()

    database = enterprise_data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        two_way_sync=True,
        synced_properties=[
            "id",
            "text_col",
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

    model = data_sync.table.get_model()
    rows = list(model.objects.all())
    old_id = getattr(rows[0], f"field_{id_field.id}")
    setattr(rows[0], f"field_{id_field.id}", None)
    rows[0].save()

    row_handler = RowHandler()

    with transaction.atomic():
        rows = row_handler.update_rows(
            user=user,
            table=data_sync.table,
            rows_values=[
                {
                    "id": rows[0].id,
                    f"field_{text_field.id}": "new",
                }
            ],
            signal_params={"skip_two_way_sync": True},
        )[0]

    serialized_rows = serialize_rows_for_response(rows, model)
    data_sync_type = data_sync_type_registry.get_by_model(data_sync)
    two_way_sync_strategy = two_way_sync_strategy_type_registry.get(
        data_sync_type.two_way_sync_strategy_type
    )

    two_way_sync_strategy.rows_updated(
        Task(),
        serialized_rows,
        data_sync,
        updated_field_ids=[text_field.id],
    )

    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT id, text_col "
            f"FROM {create_postgresql_test_table} WHERE id = {old_id} LIMIT 1"
        )
        result = cursor.fetchone()
        assert result is not None
        # Should still  have the old value because the unique primary is empty, and
        # it's therefore not allowed to do the update on the row.
        assert result[1] == (
            "Lorem ipsum dolor sit amet, consectetur adipiscing elit. Maecenas non "
            "nunc et sapien ultricies blandit. "
        )


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_delete_row_in_postgresql_table(
    enterprise_data_fixture,
    create_postgresql_test_table,
    synced_roles,
):
    enterprise_data_fixture.enable_enterprise()
    default_database = settings.DATABASES["default"]
    user = enterprise_data_fixture.create_user()

    database = enterprise_data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        two_way_sync=True,
        synced_properties=[
            "id",
            "text_col",
            "int_col",
            "numeric_col",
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

    model = data_sync.table.get_model()
    rows = model.objects.all()
    serialized_rows = serialize_rows_for_response([rows[0]], model)

    row_handler = RowHandler()

    with transaction.atomic():
        row_handler.delete_rows(
            user=user,
            table=data_sync.table,
            row_ids=[rows[0].id],
            signal_params={"skip_two_way_sync": True},
        )

    data_sync_type = data_sync_type_registry.get_by_model(data_sync)
    two_way_sync_strategy = two_way_sync_strategy_type_registry.get(
        data_sync_type.two_way_sync_strategy_type
    )

    two_way_sync_strategy.rows_deleted(Task(), serialized_rows, data_sync)

    with connection.cursor() as cursor:
        row_id = serialized_rows[0][f"field_{id_field.id}"]
        cursor.execute(
            f"SELECT count(*) FROM {create_postgresql_test_table} WHERE id = %s",
            [row_id],
        )
        result = cursor.fetchone()
        assert result[0] == 0


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_skip_delete_row_in_postgresql_table_if_unique_primary_is_empty(
    enterprise_data_fixture,
    create_postgresql_test_table,
    synced_roles,
):
    enterprise_data_fixture.enable_enterprise()
    default_database = settings.DATABASES["default"]
    user = enterprise_data_fixture.create_user()

    database = enterprise_data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        two_way_sync=True,
        synced_properties=[
            "id",
            "text_col",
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

    model = data_sync.table.get_model()
    rows = list(model.objects.all())
    old_id = getattr(rows[0], f"field_{id_field.id}")
    setattr(rows[0], f"field_{id_field.id}", None)
    rows[0].save()

    serialized_rows = serialize_rows_for_response([rows[0]], model)

    row_handler = RowHandler()

    with transaction.atomic():
        row_handler.delete_rows(
            user=user,
            table=data_sync.table,
            row_ids=[rows[0].id],
            signal_params={"skip_two_way_sync": True},
        )

    data_sync_type = data_sync_type_registry.get_by_model(data_sync)
    two_way_sync_strategy = two_way_sync_strategy_type_registry.get(
        data_sync_type.two_way_sync_strategy_type
    )

    two_way_sync_strategy.rows_deleted(Task(), serialized_rows, data_sync)

    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT count(*) FROM {create_postgresql_test_table} WHERE id = %s",
            [old_id],
        )
        result = cursor.fetchone()
        assert result[0] == 1


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_two_way_sync_writes_the_decimals_with_the_sync_that_raises_the_places(
    enterprise_data_fixture, create_postgresql_test_table, synced_roles
):
    enterprise_data_fixture.enable_enterprise()
    default_database = settings.DATABASES["default"]
    user = enterprise_data_fixture.create_user()
    database = enterprise_data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()
    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        two_way_sync=True,
        synced_properties=["id", "decimal_col"],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )
    handler.sync_data_sync_table(user=user, data_sync=data_sync)
    field = data_sync.synced_properties.get(key="decimal_col").field.specific
    FieldHandler().update_field(user=user, field=field, number_decimal_places=0)

    handler.sync_data_sync_table(user=user, data_sync=data_sync)

    field.refresh_from_db()
    model = data_sync.table.get_model()
    values = model.objects.order_by("id").values_list(f"field_{field.id}", flat=True)
    assert (field.number_decimal_places, list(values)) == (
        2,
        [Decimal("99999999.22"), None],
    )


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_trashing_and_restoring_a_copy_keeps_the_source_rows(
    enterprise_data_fixture,
    create_postgresql_test_table,
    synced_roles,
):
    enterprise_data_fixture.enable_enterprise()
    default_database = settings.DATABASES["default"]
    user = enterprise_data_fixture.create_user()

    database = enterprise_data_fixture.create_database_application(user=user)
    handler = DataSyncHandler()

    data_sync = handler.create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        two_way_sync=True,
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
    id_field = data_sync.synced_properties.get(key="id").field
    copy = data_sync.table.get_model().objects.create(**{f"field_{id_field.id}": 1})

    handler.sync_data_sync_table(user=user, data_sync=data_sync)
    trashed_copy = TrashedRows.objects.get(row_ids=[copy.id])
    TrashHandler.restore_item(user, "rows", trashed_copy.id, data_sync.table.id)

    with connection.cursor() as cursor:
        cursor.execute(f"SELECT id FROM {create_postgresql_test_table} ORDER BY id")
        assert cursor.fetchall() == [(1,), (2,)]


def create_two_way_data_sync(enterprise_data_fixture, server):
    enterprise_data_fixture.enable_enterprise()
    user = enterprise_data_fixture.create_user()
    database = enterprise_data_fixture.create_database_application(user=user)
    data_sync = DataSyncHandler().create_data_sync_table(
        user=user,
        database=database,
        table_name="Test",
        type_name="postgresql",
        two_way_sync=True,
        synced_properties=["id", "name"],
        **server.source,
    )
    return data_sync, *data_sync.table.field_set.order_by("id")


@pytest.mark.django_db
@override_settings(BASEROW_POSTGRESQL_DATA_SYNC_STATEMENT_TIMEOUT=1, DEBUG=True)
@patch(
    "baserow.contrib.database.data_sync.postgresql_data_sync_type.SYNC_READ_MARGIN_SECONDS",
    0,
)
def test_update_row_in_postgresql_table_gives_up_when_source_stops_answering(
    enterprise_data_fixture, synced_roles
):
    with FakePostgreSQLServer("hang_commit") as server:
        data_sync, id_field, name_field = create_two_way_data_sync(
            enterprise_data_fixture, server
        )
        row = {f"field_{id_field.id}": 1, f"field_{name_field.id}": "name"}
        data_sync_type = data_sync_type_registry.get_by_model(data_sync)

        with pytest.raises(SyncError) as error:
            data_sync_type.update_rows([row], data_sync, [name_field.id])

    assert str(error.value) == "The PostgreSQL server did not answer in time."


@pytest.mark.django_db
@pytest.mark.parametrize(
    "mode,retries,failures",
    [
        ("hang_commit", 0, 1),
        ("drop_commit", 0, 1),
        ("reject_commit", 1, 0),
        ("hang_insert", 1, 0),
        ("drop_insert", 1, 0),
    ],
)
@override_settings(BASEROW_POSTGRESQL_DATA_SYNC_STATEMENT_TIMEOUT=1, DEBUG=True)
@patch(
    "baserow.contrib.database.data_sync.postgresql_data_sync_type.SYNC_READ_MARGIN_SECONDS",
    0,
)
def test_create_row_is_retried_unless_source_may_have_committed_it(
    mode, retries, failures, enterprise_data_fixture, synced_roles
):
    task_context = Mock()
    task_context.request.retries = 0
    with FakePostgreSQLServer(mode) as server:
        data_sync, _, name_field = create_two_way_data_sync(
            enterprise_data_fixture, server
        )
        strategy = two_way_sync_strategy_type_registry.get(
            data_sync_type_registry.get_by_model(data_sync).two_way_sync_strategy_type
        )

        strategy.rows_created(
            task_context, [{"id": 1, f"field_{name_field.id}": "name"}], data_sync
        )

    assert task_context.retry.call_count == retries
    notifications = Notification.objects.values_list("type", flat=True)
    assert list(notifications) == ["two_way_sync_update_failed"] * failures
    data_sync.refresh_from_db()
    assert data_sync.two_way_sync_consecutive_failures == failures
