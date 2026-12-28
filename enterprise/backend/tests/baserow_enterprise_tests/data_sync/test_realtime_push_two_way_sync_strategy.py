from unittest.mock import Mock, patch

from django.conf import settings
from django.db import connection, transaction
from django.test.utils import override_settings
from django.urls import reverse

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from rest_framework.status import HTTP_400_BAD_REQUEST, HTTP_402_PAYMENT_REQUIRED

from baserow.contrib.database.api.rows.serializers import serialize_rows_for_response
from baserow.contrib.database.data_sync.handler import DataSyncHandler
from baserow.contrib.database.data_sync.models import DataSync
from baserow.contrib.database.data_sync.registries import (
    data_sync_type_registry,
    two_way_sync_strategy_type_registry,
)
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.fields.models import Field
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.views.models import GridViewFieldOptions
from baserow.core.db import specific_iterator
from baserow.core.notifications.models import Notification
from baserow.core.trash.handler import TrashHandler
from baserow_enterprise.data_sync.models import (
    DEACTIVATION_REASON_FAILURE,
    DEACTIVATION_REASON_LICENSE_UNAVAILABLE,
)
from baserow_enterprise.data_sync.notification_types import (
    TwoWaySyncDeactivatedNotificationType,
    TwoWaySyncUpdateFailedNotificationType,
)
from baserow_enterprise.data_sync.tasks import (
    call_periodic_data_sync_syncs_that_are_due,
)
from baserow_enterprise.view_ownership_types import RestrictedViewOwnershipType


def _source_rows(table_name):
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT * FROM {table_name} ORDER BY id")
        return cursor.fetchall()


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_create_two_way_data_sync_strategy_without_enterprise_license(
    enterprise_data_fixture, create_postgresql_test_table, api_client
):
    default_database = settings.DATABASES["default"]
    user, token = enterprise_data_fixture.create_user_and_token()
    database = enterprise_data_fixture.create_database_application(user=user)

    url = reverse("api:database:data_sync:list", kwargs={"database_id": database.id})
    response = api_client.post(
        url,
        {
            "table_name": "Test 1",
            "type": "postgresql",
            "synced_properties": ["id", "text_col"],
            "two_way_sync": True,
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
    response_json = response.json()
    assert response_json["error"] == "ERROR_FEATURE_NOT_AVAILABLE"
    assert response.status_code == HTTP_402_PAYMENT_REQUIRED


@pytest.mark.django_db(transaction=True)
def test_update_two_way_data_sync_strategy_without_enterprise_license(
    enterprise_data_fixture, create_postgresql_test_table, api_client
):
    default_database = settings.DATABASES["default"]
    user, token = enterprise_data_fixture.create_user_and_token()
    database = enterprise_data_fixture.create_database_application(user=user)

    url = reverse("api:database:data_sync:list", kwargs={"database_id": database.id})
    response = api_client.post(
        url,
        {
            "table_name": "Test 1",
            "type": "postgresql",
            "synced_properties": ["id", "text_col"],
            "two_way_sync": False,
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
    response_json = response.json()
    data_sync_id = response_json["data_sync"]["id"]

    url = reverse("api:database:data_sync:item", kwargs={"data_sync_id": data_sync_id})
    response = api_client.patch(
        url,
        {
            "two_way_sync": True,
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    response_json = response.json()
    assert response_json["error"] == "ERROR_FEATURE_NOT_AVAILABLE"
    assert response.status_code == HTTP_402_PAYMENT_REQUIRED


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_update_row_is_retried_on_sync_error(
    enterprise_data_fixture, create_postgresql_test_table, api_client, synced_roles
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
    text_field = fields[1]

    row_handler = RowHandler()
    rows = row_handler.create_rows(
        user=user,
        table=data_sync.table,
        rows_values=[
            {
                f"field_{text_field.id}": "text",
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

    # Rename the table, so that the rows_created call will fail.
    with connection.cursor() as cursor:
        cursor.execute(
            f"ALTER TABLE {create_postgresql_test_table} RENAME TO {create_postgresql_test_table}_tmp;"
        )

    mock_task_context = Mock()
    mock_task_context.request.retries = 0
    mock_task_context.retry = Mock()

    two_way_sync_strategy.rows_created(mock_task_context, serialized_rows, data_sync)

    mock_task_context.retry.assert_called_once_with(countdown=2**0)

    # Rename the table, so that the rows_created call will fail.
    with connection.cursor() as cursor:
        cursor.execute(
            f"ALTER TABLE {create_postgresql_test_table}_tmp RENAME TO {create_postgresql_test_table};"
        )


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_two_way_sync_is_notified_after_retries(
    enterprise_data_fixture, create_postgresql_test_table, api_client, synced_roles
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
    text_field = fields[1]

    row_handler = RowHandler()
    rows = row_handler.create_rows(
        user=user,
        table=data_sync.table,
        rows_values=[
            {
                f"field_{text_field.id}": "text",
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

    # Rename the table, so that the rows_created call will fail.
    with connection.cursor() as cursor:
        cursor.execute(
            f"ALTER TABLE {create_postgresql_test_table} RENAME TO {create_postgresql_test_table}_tmp;"
        )

    mock_task_context = Mock()
    mock_task_context.request.retries = 3
    mock_task_context.retry = Mock()

    two_way_sync_strategy.rows_created(mock_task_context, serialized_rows, data_sync)

    all_notifications = list(Notification.objects.all())
    assert len(all_notifications) == 1
    recipient_ids = [r.id for r in all_notifications[0].recipients.all()]
    assert recipient_ids == [user.id]
    notification = all_notifications[0]
    assert notification.type == TwoWaySyncUpdateFailedNotificationType.type
    assert notification.broadcast is False
    assert notification.workspace_id == data_sync.table.database.workspace_id
    assert notification.sender is None
    assert notification.data["data_sync_id"] == data_sync.id
    assert notification.data["table_name"] == data_sync.table.name
    assert notification.data["table_id"] == data_sync.table.id
    assert notification.data["database_id"] == data_sync.table.database_id
    assert notification.data["error"] == (
        "A database error occurred while synchronizing. Please "
        "verify the table name and column configuration."
    )

    mock_task_context.retry.assert_not_called()

    data_sync.refresh_from_db()
    assert data_sync.two_way_sync_consecutive_failures == 1

    # Change the table name back, so that it will properly be deleted when this test
    # finishes.
    with connection.cursor() as cursor:
        cursor.execute(
            f"ALTER TABLE {create_postgresql_test_table}_tmp RENAME TO {create_postgresql_test_table};"
        )


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_two_way_sync_is_deactivated_after_consecutive_failure(
    enterprise_data_fixture, create_postgresql_test_table, api_client, synced_roles
):
    enterprise_data_fixture.enable_enterprise()
    default_database = settings.DATABASES["default"]
    user, token = enterprise_data_fixture.create_user_and_token()

    database = enterprise_data_fixture.create_database_application(user=user)

    # Create a field unrelated to the data sync that is writeable to make sure that
    # one is not set to read_only after the data sync is deactivated.
    enterprise_data_fixture.create_text_field(read_only=False)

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

    data_sync.two_way_sync_consecutive_failures = 8
    data_sync.save()

    fields = specific_iterator(data_sync.table.field_set.all().order_by("id"))
    text_field = fields[1]

    row_handler = RowHandler()
    rows = row_handler.create_rows(
        user=user,
        table=data_sync.table,
        rows_values=[
            {
                f"field_{text_field.id}": "text",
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

    # Rename the table, so that the rows_created call will fail.
    with connection.cursor() as cursor:
        cursor.execute(
            f"ALTER TABLE {create_postgresql_test_table} RENAME TO {create_postgresql_test_table}_tmp;"
        )

    mock_task_context = Mock()
    mock_task_context.request.retries = 3
    mock_task_context.retry = Mock()

    two_way_sync_strategy.rows_created(mock_task_context, serialized_rows, data_sync)

    all_notifications = list(Notification.objects.all().order_by("id"))
    assert len(all_notifications) == 2
    recipient_ids = [r.id for r in all_notifications[1].recipients.all()]
    assert recipient_ids == [user.id]
    assert all_notifications[1].type == TwoWaySyncDeactivatedNotificationType.type
    assert all_notifications[1].broadcast is False
    assert all_notifications[1].workspace_id == data_sync.table.database.workspace_id
    assert all_notifications[1].sender is None
    assert all_notifications[1].data == {
        "data_sync_id": data_sync.id,
        "table_name": data_sync.table.name,
        "table_id": data_sync.table.id,
        "database_id": data_sync.table.database_id,
        "deactivation_reason": DEACTIVATION_REASON_FAILURE,
    }

    mock_task_context.retry.assert_not_called()

    data_sync.refresh_from_db()
    assert data_sync.two_way_sync_consecutive_failures == 9
    assert data_sync.two_way_sync is False

    # Should be equal to one because we created one independant writable field.
    assert Field.objects.filter(read_only=False).count() == 1

    response = api_client.patch(
        reverse(
            "api:database:rows:item",
            kwargs={"table_id": data_sync.table_id, "row_id": rows[0].id},
        ),
        {f"field_{text_field.id}": "edited"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["detail"][f"field_{text_field.id}"][0]["code"] == "read_only"

    # Change the table name back, so that it will properly be deleted when this test
    # finishes.
    with connection.cursor() as cursor:
        cursor.execute(
            f"ALTER TABLE {create_postgresql_test_table}_tmp RENAME TO {create_postgresql_test_table};"
        )


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_two_way_sync_failures_reset_on_success_keeps_concurrent_turn_off(
    enterprise_data_fixture, create_postgresql_test_table, api_client, synced_roles
):
    enterprise_data_fixture.enable_enterprise()
    default_database = settings.DATABASES["default"]
    user = enterprise_data_fixture.create_user()

    database = enterprise_data_fixture.create_database_application(user=user)

    # Create a field unrelated to the data sync that is writeable to make sure that
    # one is not set to read_only after the data sync is deactivated.
    enterprise_data_fixture.create_text_field(read_only=False)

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

    data_sync.two_way_sync_consecutive_failures = 3
    data_sync.save()

    fields = specific_iterator(data_sync.table.field_set.all().order_by("id"))
    text_field = fields[1]

    row_handler = RowHandler()
    rows = row_handler.create_rows(
        user=user,
        table=data_sync.table,
        rows_values=[
            {
                f"field_{text_field.id}": "text",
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

    mock_task_context = Mock()
    mock_task_context.request.retries = 0
    mock_task_context.retry = Mock()

    DataSync.objects.filter(pk=data_sync.pk).update(two_way_sync=False)
    two_way_sync_strategy.rows_created(mock_task_context, serialized_rows, data_sync)

    data_sync.refresh_from_db()
    assert data_sync.two_way_sync_consecutive_failures == 0
    assert data_sync.two_way_sync is False


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_two_way_sync_is_deactivated_by_the_periodic_check_when_license_is_gone(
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
        synced_properties=["id", "text_col", "char_col", "int_col"],
        postgresql_host=default_database["HOST"],
        postgresql_username=default_database["USER"],
        postgresql_password=default_database["PASSWORD"],
        postgresql_port=default_database["PORT"],
        postgresql_database=default_database["NAME"],
        postgresql_table=create_postgresql_test_table,
        postgresql_sslmode=default_database["OPTIONS"].get("sslmode", "prefer"),
    )
    handler.sync_data_sync_table(user=user, data_sync=data_sync)
    _, text_field, char_field, int_field = specific_iterator(
        data_sync.table.field_set.all().order_by("id")
    )
    restricted_view = enterprise_data_fixture.create_grid_view(
        user, table=data_sync.table, ownership_type=RestrictedViewOwnershipType.type
    )
    GridViewFieldOptions.objects.update_or_create(
        grid_view=restricted_view, field=char_field, defaults={"hidden": True}
    )
    note_field = enterprise_data_fixture.create_text_field(table=data_sync.table)

    call_periodic_data_sync_syncs_that_are_due()

    assert DataSync.objects.get(id=data_sync.id).two_way_sync is True

    enterprise_data_fixture.delete_all_licenses()
    TrashHandler.trash(user, database.workspace, database, data_sync.table)
    call_periodic_data_sync_syncs_that_are_due()

    assert DataSync.objects.get(id=data_sync.id).two_way_sync is True
    TrashHandler.restore_item(user, "table", data_sync.table_id)
    FieldHandler().delete_field(user, int_field)

    with patch("baserow.ws.registries.broadcast_to_channel_group") as broadcast:
        call_periodic_data_sync_syncs_that_are_due()
    TrashHandler.restore_item(user, "field", int_field.id)
    int_field.refresh_from_db()
    assert int_field.read_only is True
    handler.sync_data_sync_table(user=user, data_sync=data_sync)

    assert sorted(
        (c.args[0], f["id"], f["read_only"])
        for c in broadcast.delay.call_args_list
        if c.args[1]["type"] == "field_updated"
        for f in [c.args[1]["field"], *c.args[1]["related_fields"]]
    ) == sorted(
        [
            (f"table-{data_sync.table_id}", text_field.id, True),
            (f"table-{data_sync.table_id}", char_field.id, True),
            (f"restricted-view-{restricted_view.id}", text_field.id, True),
        ]
    )
    data_sync.refresh_from_db()
    assert data_sync.two_way_sync is False
    text_field.refresh_from_db()
    note_field.refresh_from_db()
    assert text_field.read_only is True
    assert note_field.read_only is False

    notification = Notification.objects.get(
        type=TwoWaySyncDeactivatedNotificationType.type
    )
    assert [r.id for r in notification.recipients.all()] == [user.id]
    assert (
        notification.data["deactivation_reason"]
        == DEACTIVATION_REASON_LICENSE_UNAVAILABLE
    )

    enterprise_data_fixture.enable_enterprise()
    call_periodic_data_sync_syncs_that_are_due()

    data_sync.refresh_from_db()
    assert data_sync.two_way_sync is False


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
@pytest.mark.parametrize("push", ["rows_created", "rows_updated", "rows_deleted"])
def test_two_way_sync_update_without_valid_license(
    enterprise_data_fixture,
    create_postgresql_test_table,
    api_client,
    push,
    synced_roles,
):
    enterprise_data_fixture.enable_enterprise()
    default_database = settings.DATABASES["default"]
    user = enterprise_data_fixture.create_user()

    database = enterprise_data_fixture.create_database_application(user=user)

    # Create a field unrelated to the data sync that is writeable to make sure that
    # one is not set to read_only after the data sync is deactivated.
    enterprise_data_fixture.create_text_field(read_only=False)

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

    enterprise_data_fixture.delete_all_licenses()

    fields = specific_iterator(data_sync.table.field_set.all().order_by("id"))
    text_field = fields[1]

    model = data_sync.table.get_model()
    serialized_rows = serialize_rows_for_response(
        list(model.objects.order_by("id")[:1]), model
    )
    serialized_rows[0][f"field_{text_field.id}"] = "edited"
    source_rows = _source_rows(create_postgresql_test_table)
    data_sync_type = data_sync_type_registry.get_by_model(data_sync)
    two_way_sync_strategy = two_way_sync_strategy_type_registry.get(
        data_sync_type.two_way_sync_strategy_type
    )

    mock_task_context = Mock()
    mock_task_context.request.retries = 0
    mock_task_context.retry = Mock()

    push_args = [[text_field.id]] if push == "rows_updated" else []
    for _ in range(2):
        getattr(two_way_sync_strategy, push)(
            mock_task_context, serialized_rows, data_sync, *push_args
        )

    assert _source_rows(create_postgresql_test_table) == source_rows
    data_sync.refresh_from_db()
    assert data_sync.two_way_sync is False
    text_field.refresh_from_db()
    assert text_field.read_only is True
    notifications = Notification.objects.filter(
        type=TwoWaySyncDeactivatedNotificationType.type
    )
    assert [n.data["deactivation_reason"] for n in notifications] == [
        DEACTIVATION_REASON_LICENSE_UNAVAILABLE
    ]

    enterprise_data_fixture.enable_enterprise()
    getattr(two_way_sync_strategy, push)(
        mock_task_context, serialized_rows, data_sync, *push_args
    )
    assert _source_rows(create_postgresql_test_table) == source_rows


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_two_way_sync_kept_row_can_be_deleted_and_updated_when_source_gone(
    enterprise_data_fixture, create_postgresql_test_table, api_client, synced_roles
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
        delete_unmatched_rows=False,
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
    id_field = fields[0]
    text_field = fields[1]
    model = data_sync.table.get_model()
    assert model.objects.count() == 2

    # Delete a row from the source. Because `delete_unmatched_rows` is disabled, the
    # corresponding row in the synced table must be kept after the next sync.
    with connection.cursor() as cursor:
        cursor.execute(f"DELETE FROM {create_postgresql_test_table} WHERE id = 2;")
    transaction.commit()

    handler.sync_data_sync_table(user=user, data_sync=data_sync)
    assert model.objects.count() == 2

    kept_row = model.objects.get(**{f"field_{id_field.id}": 2})
    serialized_rows = serialize_rows_for_response([kept_row], model)
    data_sync_type = data_sync_type_registry.get_by_model(data_sync)
    two_way_sync_strategy = two_way_sync_strategy_type_registry.get(
        data_sync_type.two_way_sync_strategy_type
    )

    mock_task_context = Mock()
    mock_task_context.request.retries = 0
    mock_task_context.retry = Mock()

    # Editing the kept row must be a no-op against the source, without error or retry.
    two_way_sync_strategy.rows_updated(
        mock_task_context, serialized_rows, data_sync, [text_field.id]
    )
    # Deleting the kept row must be a no-op against the source, without error or retry.
    two_way_sync_strategy.rows_deleted(mock_task_context, serialized_rows, data_sync)

    mock_task_context.retry.assert_not_called()
    data_sync.refresh_from_db()
    assert data_sync.two_way_sync is True
    assert data_sync.two_way_sync_consecutive_failures == 0
    assert (
        Notification.objects.filter(
            broadcast=False,
        ).count()
        == 0
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
@pytest.mark.parametrize(
    "method,source_method,extra_args,is_retried",
    [
        ("rows_created", "create_rows", [], False),
        ("rows_updated", "update_rows", [[]], True),
        ("rows_deleted", "delete_rows", [], True),
    ],
)
def test_push_that_runs_out_of_time_is_retried_or_notified(
    enterprise_data_fixture,
    synced_roles,
    method,
    source_method,
    extra_args,
    is_retried,
):
    enterprise_data_fixture.enable_enterprise()
    data_sync = enterprise_data_fixture.create_ical_data_sync(
        user=enterprise_data_fixture.create_user(), two_way_sync=True
    )
    data_sync_type = data_sync_type_registry.get_by_model(data_sync)
    strategy = two_way_sync_strategy_type_registry.get("realtime_push")
    task_context = Mock()
    task_context.request.retries = 0

    with patch.object(
        data_sync_type, source_method, side_effect=SoftTimeLimitExceeded()
    ):
        getattr(strategy, method)(task_context, [], data_sync, *extra_args)

    # A create can't be retried, the source may have added the rows already.
    assert task_context.retry.called is is_retried
    assert Notification.objects.exists() is not is_retried
