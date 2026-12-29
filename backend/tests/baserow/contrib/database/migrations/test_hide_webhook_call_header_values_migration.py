from importlib import import_module

from django.db import connection

import pytest

OLD_REQUEST = (
    "POST https://example.com/hook?key=a:b\r\n"
    "User-Agent: python-requests/2.32.5\r\n"
    "Accept: */*\r\n"
    "Authorization: Bearer secret\r\n"
    "Accept-Token: token\r\n"
    "Content-type: application/json\r\n"
    "X-Baserow-Event: rows.created\r\n"
    "\r\n"
    '{"note": "Authorization: kept"}'
)
HIDDEN_REQUEST = (
    "POST https://example.com/hook?key=a:b\r\n"
    "User-Agent: python-requests/2.32.5\r\n"
    "Accept: */*\r\n"
    "Authorization: [hidden]\r\n"
    "Accept-Token: [hidden]\r\n"
    "Content-type: application/json\r\n"
    "X-Baserow-Event: rows.created\r\n"
    "\r\n"
    '{"note": "Authorization: kept"}'
)
INVALID_HEADER_ERROR = (
    "Invalid leading whitespace, reserved character(s), or return character(s) in "
    "header value: ' Bearer secret'"
)
HIDDEN_ERROR = "The call wasn't made because the value of a header is invalid."


@pytest.mark.once_per_day_in_ci
def test_old_webhook_call_logs_hide_header_values(migrator, monkeypatch):
    migration = import_module(
        "baserow.contrib.database.migrations.0235_hide_webhook_call_header_values"
    )
    monkeypatch.setattr(migration, "BATCH_SIZE", 1)
    old_state = migrator.migrate([("database", "0234_encrypt_stored_secrets")])

    ContentType = old_state.apps.get_model("contenttypes", "ContentType")
    Workspace = old_state.apps.get_model("core", "Workspace")
    Database = old_state.apps.get_model("database", "Database")
    Table = old_state.apps.get_model("database", "Table")
    TableWebhook = old_state.apps.get_model("database", "TableWebhook")
    TableWebhookCall = old_state.apps.get_model("database", "TableWebhookCall")

    workspace = Workspace.objects.create(name="workspace")
    database = Database.objects.create(
        content_type=ContentType.objects.get_for_model(Database),
        order=1,
        name="database",
        workspace_id=workspace.id,
        trashed=False,
    )
    table = Table.objects.create(
        database_id=database.id, name="table", order=1, trashed=False
    )
    webhook = TableWebhook.objects.create(
        table_id=table.id, name="hook", url="https://example.com/hook"
    )
    calls = [
        TableWebhookCall.objects.create(
            webhook_id=webhook.id,
            event_type="rows.created",
            called_url="https://example.com/hook",
            request=request,
            error=error,
        )
        for request, error in [
            (OLD_REQUEST, "Connection refused"),
            (HIDDEN_REQUEST, None),
            (None, INVALID_HEADER_ERROR),
        ]
    ]
    unchanged_version = row_version(calls[1].id)

    new_state = migrator.migrate(
        [("database", "0235_hide_webhook_call_header_values")]
    )
    TableWebhookCall = new_state.apps.get_model("database", "TableWebhookCall")

    assert [TableWebhookCall.objects.get(id=call.id).request for call in calls] == [
        HIDDEN_REQUEST,
        HIDDEN_REQUEST,
        None,
    ]
    assert [TableWebhookCall.objects.get(id=call.id).error for call in calls] == [
        "Connection refused",
        None,
        HIDDEN_ERROR,
    ]
    assert row_version(calls[1].id) == unchanged_version


def row_version(call_id: int) -> str:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT xmin::text FROM database_tablewebhookcall WHERE id = %s",
            [call_id],
        )
        return cursor.fetchone()[0]
