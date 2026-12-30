import json
from unittest.mock import patch

import pytest

from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.webhooks.tasks import delivery_context
from baserow.core.encryption import decrypt


@pytest.mark.django_db(transaction=True)
@patch("baserow.contrib.database.webhooks.registries.call_webhook")
def test_signal_listener(mock_call_webhook, data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    webhook = data_fixture.create_table_webhook(
        user=user,
        table=table,
        url="http://localhost/",
        include_all_events=False,
        events=["rows.created"],
        headers={"Baserow-header-1": "Value 1"},
    )

    RowHandler().create_row(user=user, table=table, values={})

    mock_call_webhook.delay.assert_called_once()
    _, kwargs = mock_call_webhook.delay.call_args
    assert kwargs["webhook_id"] == webhook.id
    assert kwargs["event_type"] == "rows.created"
    assert kwargs["method"] is kwargs["url"] is kwargs["headers"] is None
    context = delivery_context(webhook.id, kwargs["event_id"], "rows.created")
    delivery = json.loads(decrypt(kwargs["delivery"], context))
    assert delivery["headers"]["Baserow-header-1"] == "Value 1"
    assert delivery["headers"]["Content-type"] == "application/json"
    assert delivery["headers"]["X-Baserow-Event"] == "rows.created"
    assert len(delivery["headers"]["X-Baserow-Delivery"]) > 1
    assert delivery["method"] == "POST"
    assert delivery["url"] == "http://localhost/"
    assert kwargs["payload"] == {
        "table_id": table.id,
        "database_id": table.database_id,
        "workspace_id": table.database.workspace_id,
        "webhook_id": webhook.id,
        "event_id": kwargs["payload"]["event_id"],
        "event_type": "rows.created",
        "items": [{"id": 1, "order": "1.00000000000000000000"}],
    }
