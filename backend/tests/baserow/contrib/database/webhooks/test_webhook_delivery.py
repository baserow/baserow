import json
from unittest.mock import patch

from django.db import transaction
from django.test import override_settings

import pytest
import responses

from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.webhooks.models import TableWebhook, TableWebhookCall
from baserow.contrib.database.webhooks.registries import webhook_event_type_registry
from baserow.contrib.database.webhooks.tasks import call_webhook
from baserow.test_utils.helpers import unreadable_secret

pytestmark = pytest.mark.django_db(transaction=True)

KEY = "a" * 40
NEW_KEY = "b" * 40
URL = "https://example.com/secret-endpoint"
TOKEN = "Bearer secret-token"


@pytest.fixture(autouse=True)
def webhook_settings(settings):
    settings.BASEROW_ENCRYPTION_KEY = KEY
    settings.BASEROW_WEBHOOKS_ALLOW_PRIVATE_ADDRESS = True


@pytest.fixture
def scheduled(data_fixture):
    user = data_fixture.create_user()
    webhook = data_fixture.create_table_webhook(
        user=user, url=URL, headers={"Authorization": TOKEN}
    )
    with patch(
        "baserow.contrib.database.webhooks.registries.call_webhook.delay"
    ) as delay:
        RowHandler().create_row(user=user, table=webhook.table, values={})
    delay.assert_called_once()
    wire = json.dumps(delay.call_args.kwargs)
    assert TOKEN not in wire
    assert URL not in wire
    assert all(delay.call_args.kwargs[k] is None for k in ("method", "url", "headers"))
    return webhook, json.loads(wire)


@responses.activate
def test_encrypted_call_survives_rotation(scheduled):
    webhook, call = scheduled
    responses.add(responses.POST, URL, json={})
    with override_settings(
        BASEROW_ENCRYPTION_KEY=NEW_KEY,
        BASEROW_ENCRYPTION_KEY_FALLBACKS=[KEY],
    ):
        call_webhook.run(**call)

    sent = responses.calls[0].request
    assert sent.headers["Authorization"] == TOKEN
    assert sent.headers["X-Baserow-Delivery"] == call["event_id"]
    assert json.loads(sent.body) == call["payload"]
    assert TOKEN not in TableWebhookCall.objects.get(webhook=webhook).request


@pytest.mark.parametrize(
    "reason", ["key", "event_id", "event_type", "webhook_id", "damaged"]
)
@responses.activate
def test_encrypted_delivery_fails_closed(scheduled, reason, settings, data_fixture):
    webhook, call = scheduled
    if reason == "key":
        settings.BASEROW_ENCRYPTION_KEY = NEW_KEY
    elif reason == "event_id":
        call["event_id"] = "00000000-0000-0000-0000-000000000001"
    elif reason == "event_type":
        call["event_type"] = "rows.updated"
    elif reason == "webhook_id":
        webhook = data_fixture.create_table_webhook(url=URL)
        call["webhook_id"] = webhook.id
    else:
        call["delivery"] = "broken"

    with patch(
        "baserow.contrib.database.webhooks.tasks.schedule_next_task_in_queue"
    ) as advance:
        call_webhook.run(**call)
    advance.assert_called_once_with(webhook.id)
    assert not responses.calls
    webhook.refresh_from_db()
    assert webhook.active and webhook.failed_triggers == 0
    failed = TableWebhookCall.objects.get(webhook=webhook)
    assert "can't be decrypted" in failed.error
    assert TOKEN not in failed.error and URL not in failed.error
    assert failed.request is None


@pytest.mark.parametrize("encrypted", [False, True])
@pytest.mark.parametrize(
    "changes", [{"url": "https://other.example.com/"}, {"request_method": "PUT"}]
)
@responses.activate
def test_pending_call_keeps_its_scheduled_destination(scheduled, encrypted, changes):
    webhook, call = scheduled
    if not encrypted:
        del call["delivery"]
        call.update(method="POST", url=URL, headers={"Authorization": TOKEN})
    TableWebhook.objects.filter(pk=webhook.pk).update(**changes)
    responses.add(responses.POST, URL, json={})
    with patch(
        "baserow.contrib.database.webhooks.tasks.schedule_next_task_in_queue"
    ) as advance:
        call_webhook.run(**call, retries=1)
    advance.assert_called_once_with(webhook.id)
    sent = responses.calls[0].request
    assert (sent.method, sent.url) == ("POST", URL)
    assert sent.headers["Authorization"] == TOKEN
    logged = TableWebhookCall.objects.get(webhook=webhook)
    assert logged.called_url == URL
    assert logged.response_status == 200


@responses.activate
def test_retry_preserves_encrypted_delivery(scheduled):
    webhook, call = scheduled
    responses.add(responses.POST, URL, status=503)
    with patch.object(call_webhook, "retry") as retry:
        call_webhook(**call)

    retry.assert_called_once_with(countdown=1, kwargs={**call, "retries": 1})
    webhook.headers.update(value="replacement")
    responses.add(responses.POST, URL, json={})
    call_webhook.run(**retry.call_args.kwargs["kwargs"])
    assert responses.calls[1].request.headers["Authorization"] == TOKEN


@pytest.mark.django_db(transaction=True, databases=["default", "default-copy"])
def test_locked_delivery_stays_encrypted(scheduled):
    webhook, call = scheduled
    with (
        transaction.atomic(using="default-copy"),
        patch(
            "baserow.contrib.database.webhooks.tasks.enqueue_webhook_task"
        ) as enqueue,
    ):
        TableWebhook.objects.using("default-copy").select_for_update().get(
            pk=webhook.pk
        )
        call_webhook(**call, retries=2)
    enqueue.assert_called_once_with(
        webhook.id, call["event_id"], (), {**call, "retries": 2}
    )


@responses.activate
def test_next_page_preserves_encrypted_delivery(scheduled):
    webhook, call = scheduled
    responses.add(responses.POST, URL, json={})
    event = webhook_event_type_registry.get(call["event_type"])
    remaining = {"batch_id": 2}
    with (
        patch.object(
            event, "paginate_payload", return_value=({"batch_id": 1}, remaining)
        ),
        patch(
            "baserow.contrib.database.webhooks.tasks.enqueue_webhook_task"
        ) as enqueue,
        patch("baserow.contrib.database.webhooks.tasks.schedule_next_task_in_queue"),
    ):
        call_webhook.run(**call)
    args, kwargs = enqueue.call_args.args[2:]
    assert args == ()
    assert kwargs == {**call, "payload": remaining, "retries": 0}
    webhook.url = "https://new.example.com/"
    webhook.save()
    call_webhook.run(**kwargs)
    assert [c.request.url for c in responses.calls] == [URL, URL]


@responses.activate
def test_next_release_can_leave_out_the_legacy_arguments(scheduled):
    _, call = scheduled
    responses.add(responses.POST, URL, json={})
    for name in ("method", "url", "headers"):
        del call[name]
    call_webhook.run(**call)
    assert responses.calls[0].request.headers["Authorization"] == TOKEN


def test_unreadable_headers_are_never_serialized(data_fixture):
    user = data_fixture.create_user()
    webhook = data_fixture.create_table_webhook(
        user=user, url=URL, headers={"Authorization": unreadable_secret()}
    )
    next_webhook = data_fixture.create_table_webhook(
        user=user, table=webhook.table, headers={"Authorization": TOKEN}
    )
    with patch(
        "baserow.contrib.database.webhooks.registries.call_webhook.delay"
    ) as delay:
        RowHandler().create_row(user=user, table=webhook.table, values={})
    delay.assert_called_once()
    assert delay.call_args.kwargs["webhook_id"] == next_webhook.id
    failed = TableWebhookCall.objects.get(webhook=webhook)
    assert "can't be decrypted" in failed.error
    assert failed.called_url == URL
    assert failed.request is None
    webhook.refresh_from_db()
    assert webhook.active and webhook.failed_triggers == 0
