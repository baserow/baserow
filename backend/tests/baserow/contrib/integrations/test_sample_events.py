from collections.abc import Callable
from datetime import date
from typing import Any

from django.contrib.auth import get_user_model
from django.db.models import Model
from django.test import TestCase, override_settings
from django.urls import reverse

import pytest
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.integrations.core.constants import PERIODIC_INTERVAL_DAY
from baserow.contrib.integrations.core.inbound_email import InboundEmail
from baserow.core.services.exceptions import SampleEventUnavailable
from baserow.core.services.models import Service
from baserow.core.services.registries import service_type_registry
from baserow.core.services.serializers import SampleEventSerializer

pytestmark = pytest.mark.django_db


def sample_event(service: Service, sample: dict[str, Any]) -> dict[str, Any]:
    service_type = service.get_type()
    values = service_type.sample_event_serializer_class(data=sample)
    values.is_valid(raise_exception=True)
    return service_type.get_sample_event_payload(
        service, values.validated_data, user=get_user_model()(), subject=None
    )


def real_event(service: Service, happen: Callable[[], Any]) -> dict[str, Any]:
    """The payload the service's listeners receive for what `happen` does."""

    payloads = []

    def listen(services, payload, **kwargs):
        for watching in services:
            payloads.append(payload(watching) if callable(payload) else payload)

    service.get_type().start_listening(listen)
    try:
        with TestCase.captureOnCommitCallbacks(execute=True):
            happen()
    finally:
        service.get_type().stop_listening(listen)
    [payload] = payloads
    return payload


@pytest.mark.parametrize(
    "type_name", ["rows_created", "rows_updated", "rows_deleted", "fields_updated"]
)
def test_a_sample_rows_event_equals_a_real_one(data_fixture, type_name):
    user = data_fixture.create_user()
    table, [name, _], [row] = data_fixture.build_table(
        user=user, columns=[("Name", "text"), ("Done", "boolean")], rows=[["A", True]]
    )
    model_class = service_type_registry.get(f"local_baserow_{type_name}").model_class
    service = model_class.objects.create(table=table)
    if type_name == "fields_updated":
        service.fields.set([name])
    before = sample_event(service, {})
    changed = {"id": row.id, name.db_column: "B"}
    happen = {
        "rows_created": lambda: RowHandler().create_rows(user, table, [{}]),
        "rows_deleted": lambda: RowHandler().delete_rows(user, table, [row.id]),
    }.get(type_name, lambda: RowHandler().update_rows(user, table, [changed]))

    real = real_event(service, happen)

    # A deleted row can only be sampled while it still exists.
    assert real == (
        before if type_name == "rows_deleted" else sample_event(service, {})
    )


def test_sample_rows_are_the_named_ones_or_the_newest(data_fixture):
    table = data_fixture.create_database_table()
    service = data_fixture.create_local_baserow_rows_created_service(table=table)
    with pytest.raises(SampleEventUnavailable, match="no rows"):
        sample_event(service, {})
    first, last = (table.get_model().objects.create().id for _ in range(2))

    def ids(sample):
        return [row["id"] for row in sample_event(service, sample)["results"]]

    assert ids({}) == [last]
    assert ids({"row_ids": [first]}) == [first]
    with pytest.raises(SampleEventUnavailable, match="999"):
        ids({"row_ids": [first, 999]})
    for unknown in ({"row_ids": "1"}, {"row_ids": [1] * 201}, {"rows": [1]}):
        with pytest.raises(ValidationError):
            ids(unknown)
    for trashed in (table, table.database):
        trashed.trashed = True
        with pytest.raises(SampleEventUnavailable, match="trashed"):
            ids({})
        trashed.trashed = False
    service.table = None
    with pytest.raises(SampleEventUnavailable, match="watches no table"):
        ids({})


def create_periodic(data_fixture) -> tuple[Model, Callable]:
    service = data_fixture.create_core_periodic_service(interval=PERIODIC_INTERVAL_DAY)
    return service, service.get_type().call_periodic_services_that_are_due


def create_webhook(data_fixture, api_client) -> tuple[Model, Callable]:
    service = data_fixture.create_core_http_trigger_service(is_public=True)
    url = reverse("api:http_trigger", kwargs={"webhook_uid": service.uid})
    return service, lambda: api_client.post(url)


def create_inbound_email(data_fixture) -> tuple[Model, Callable]:
    service = data_fixture.create_core_inbound_email_trigger_service(is_public=True)
    return service, lambda: service.get_type().process_inbound_email(
        service.token, InboundEmail()
    )


@override_settings(INBOUND_EMAIL_DOMAIN="inbound.test")
@pytest.mark.parametrize("type_name", ["periodic", "http_trigger", "email_trigger"])
def test_a_default_sample_has_the_keys_of_a_real_event(
    data_fixture, api_client, type_name
):
    service, happen = {
        "periodic": lambda: create_periodic(data_fixture),
        "http_trigger": lambda: create_webhook(data_fixture, api_client),
        "email_trigger": lambda: create_inbound_email(data_fixture),
    }[type_name]()

    sample = sample_event(service, {})

    assert sample.keys() == real_event(service, happen).keys()
    if secret_name := {"http_trigger": "uid", "email_trigger": "token"}.get(type_name):
        assert str(getattr(service, secret_name)) not in str(sample)


def test_a_sample_webhook_request_reads_like_a_sent_one(data_fixture, api_client):
    service, _ = create_webhook(data_fixture, api_client)
    service.exclude_get = True
    service.save()
    url = reverse("api:http_trigger", kwargs={"webhook_uid": service.uid})
    sent = real_event(
        service,
        lambda: api_client.generic(
            "PUT",
            f"{url}?page=2",
            data='{"name": "Zoë"}',
            content_type="application/json",
            headers={"x-event-name": "ping", "authorization": "Basic secret"},
        ),
    )

    sample = sample_event(
        service,
        {
            "method": "PUT",
            "body": {"name": "Zoë"},
            "query_params": {"page": "2"},
            "headers": {
                "x_event_name": "ping",
                "authorization": "Basic secret",
                "content-type": "application/json",
            },
        },
    )

    for key in ("method", "body", "raw_body", "query_params", "user_agent"):
        assert sample[key] == sent[key]
    assert sample["headers"].items() <= sent["headers"].items()
    assert sample["headers"].keys() == {"X-Event-Name", "Content-Type"}
    assert sample_event(service, {})["raw_body"] == ""
    with pytest.raises(SampleEventUnavailable, match="GET"):
        sample_event(service, {"method": "GET"})


@pytest.mark.parametrize("text", ["x\x00y", "\ud800"])
@pytest.mark.parametrize(
    "sample",
    [
        lambda text: {"body": [{"a": text}]},
        lambda text: {"body": {"a": {text: 1}}},
        lambda text: {"query_params": {text: "a"}},
        lambda text: {"headers": {text: "a"}},
    ],
)
def test_a_sample_webhook_request_refuses_text_that_cant_be_stored(
    data_fixture, sample, text
):
    service = data_fixture.create_core_http_trigger_service()
    with pytest.raises(ValidationError):
        sample_event(service, sample(text))


def test_an_unknown_value_is_refused_with_the_ones_there_are(data_fixture):
    webhook = data_fixture.create_core_http_trigger_service()
    with pytest.raises(ValidationError, match="payload.*method, body, query_params"):
        sample_event(webhook, {"payload": {}})
    with pytest.raises(ValidationError, match="There are none"):
        sample_event(data_fixture.create_core_periodic_service(), {"at": "now"})


@override_settings(AUTOMATION_HTTP_TRIGGER_MAX_BODY_SIZE_BYTES=1000)
def test_a_sample_is_no_larger_than_an_event(data_fixture):
    webhook = data_fixture.create_core_http_trigger_service()
    sample_event(webhook, {"body": "x" * 800})
    # Counted in bytes, as a request is.
    for sample in ({"body": "é" * 800}, {"headers": {"a": "x" * 1000}}):
        with pytest.raises(ValidationError, match="1000 bytes"):
            sample_event(webhook, sample)

    email = data_fixture.create_core_inbound_email_trigger_service()
    sample_event(email, {"text": "x" * 1000})
    with pytest.raises(ValidationError, match="1048576 bytes"):
        sample_event(email, {"text": "x" * 1024 * 1024})


def test_the_size_of_a_sample_with_a_date_can_be_checked():
    class DatedSampleSerializer(SampleEventSerializer):
        day = serializers.DateField()

    values = DatedSampleSerializer(data={"day": "2026-01-02"})

    assert values.is_valid()
    assert values.validated_data == {"day": date(2026, 1, 2)}


def test_a_sample_email_has_the_given_sender_and_text(data_fixture):
    service, _ = create_inbound_email(data_fixture)
    payload = sample_event(
        service,
        {
            "from_name": "Ada",
            "from_address": "ada@example.com",
            "subject": "Offer",
            "text": "1 < 2",
        },
    )
    assert payload["from"] == {"name": "Ada", "address": "ada@example.com"}
    assert (payload["subject"], payload["body_text"]) == ("Offer", "1 < 2")
    assert payload["body_html"] == "<p>1 &lt; 2</p>"


def test_a_trigger_type_without_samples_says_so(data_fixture):
    with pytest.raises(SampleEventUnavailable, match="can't be tried out"):
        sample_event(data_fixture.create_core_manual_trigger_service(), {})
