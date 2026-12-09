from unittest.mock import MagicMock

from django.test import override_settings

import pytest

from baserow.contrib.integrations.core.exceptions import (
    CoreInboundEmailTriggerServiceDoesNotExist,
)
from baserow.contrib.integrations.core.inbound_email import (
    InboundEmail,
    InboundEmailAddress,
)
from baserow.contrib.integrations.core.service_types import (
    CoreInboundEmailTriggerServiceType,
)
from baserow.core.registries import ImportExportConfig
from baserow.test_utils.pytest_conftest import fake_import_formula

TOKEN = "a" * 32


def make_email():
    return InboundEmail(
        from_=InboundEmailAddress(name="Ada", address="ada@example.com"),
        subject="Hello",
        body_text="Hi",
        message_id="<id@example.com>",
    )


@pytest.mark.django_db
def test_token_is_generated_on_creation(data_fixture):
    service = data_fixture.create_core_inbound_email_trigger_service()

    assert len(service.token) == 32
    assert service.token == service.token.lower()

    other_service = data_fixture.create_core_inbound_email_trigger_service()
    assert other_service.token != service.token


@pytest.mark.django_db
@override_settings(INBOUND_EMAIL_DOMAIN="inbound.test")
def test_email_address_property(data_fixture):
    service = data_fixture.create_core_inbound_email_trigger_service(token=TOKEN)

    assert service.email_address == f"{TOKEN}@inbound.test"
    assert service.test_email_address == f"test-{TOKEN}@inbound.test"

    with override_settings(INBOUND_EMAIL_DOMAIN=""):
        assert service.email_address is None
        assert service.test_email_address is None


@pytest.mark.django_db
def test_max_message_size_mb_property_mirrors_setting(data_fixture):
    service = data_fixture.create_core_inbound_email_trigger_service(token=TOKEN)

    with override_settings(INBOUND_EMAIL_MAX_MESSAGE_SIZE_MB=40):
        assert service.max_message_size_mb == 40


@pytest.mark.django_db
@override_settings(INBOUND_EMAIL_DOMAIN="inbound.test")
def test_serializer_exposes_address_and_size_limit_read_only(data_fixture):
    from baserow.api.services.serializers import ServiceSerializer
    from baserow.core.services.registries import service_type_registry

    service = data_fixture.create_core_inbound_email_trigger_service(token=TOKEN)

    with override_settings(INBOUND_EMAIL_MAX_MESSAGE_SIZE_MB=40):
        data = service_type_registry.get_serializer(service, ServiceSerializer).data

    assert data["email_address"] == f"{TOKEN}@inbound.test"
    assert data["test_email_address"] == f"test-{TOKEN}@inbound.test"
    assert data["max_message_size_mb"] == 40

    # Both values describe the instance, not the service, so they must not be
    # writable.
    request_serializer = service_type_registry.get_serializer(
        service, ServiceSerializer, request=True
    )
    request_data = request_serializer.data
    assert "email_address" not in request_data
    assert "test_email_address" not in request_data
    assert "max_message_size_mb" not in request_data
    # The token is the address's only secret and is_public is managed by
    # publishing, so neither can be set through the API either; the address is
    # only ever changed through the write-only `regenerate_token` flag.
    assert "token" not in request_serializer.fields
    assert "is_public" not in request_serializer.fields
    assert request_serializer.fields["regenerate_token"].write_only


@pytest.mark.django_db
def test_process_inbound_email_raises_if_unknown_token(data_fixture):
    with pytest.raises(CoreInboundEmailTriggerServiceDoesNotExist):
        CoreInboundEmailTriggerServiceType().process_inbound_email(TOKEN, make_email())


@pytest.mark.django_db
@pytest.mark.parametrize(
    "is_public,simulate",
    [
        (True, True),
        (False, False),
    ],
)
def test_process_inbound_email_raises_if_no_service_of_that_version(
    data_fixture, is_public, simulate
):
    # Like the HTTP trigger's `?test=true`: the `test-` address only reaches
    # the draft, the bare address only the published version.
    data_fixture.create_core_inbound_email_trigger_service(
        token=TOKEN, is_public=is_public
    )

    with pytest.raises(CoreInboundEmailTriggerServiceDoesNotExist):
        CoreInboundEmailTriggerServiceType().process_inbound_email(
            TOKEN, make_email(), simulate=simulate
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "is_public,simulate",
    [
        (True, False),
        (False, True),
    ],
)
def test_process_inbound_email_dispatches_only_the_targeted_version(
    data_fixture, is_public, simulate
):
    trigger_node = data_fixture.create_core_inbound_email_trigger_node(
        service_kwargs={"token": TOKEN},
    )
    draft_service = trigger_node.service.specific
    published_service = data_fixture.create_core_inbound_email_trigger_service(
        token=TOKEN, is_public=True
    )
    expected = published_service if is_public else draft_service

    service_type = CoreInboundEmailTriggerServiceType()
    service_type.on_event = MagicMock()

    service_type.process_inbound_email(TOKEN, make_email(), simulate=simulate)

    services, event_payload = service_type.on_event.call_args.args
    assert [service.id for service in services] == [expected.id]
    payload = event_payload(expected)
    assert payload["subject"] == "Hello"
    assert payload["from"] == {"name": "Ada", "address": "ada@example.com"}


@pytest.mark.django_db
def test_process_inbound_email_uses_the_latest_published_service(data_fixture):
    # Publishing can keep the previous published service around for a while;
    # both share the token, so the newest one must win.
    data_fixture.create_core_inbound_email_trigger_service(token=TOKEN, is_public=True)
    latest = data_fixture.create_core_inbound_email_trigger_service(
        token=TOKEN, is_public=True
    )

    service_type = CoreInboundEmailTriggerServiceType()
    service_type.on_event = MagicMock()

    service_type.process_inbound_email(TOKEN, make_email())

    services, _ = service_type.on_event.call_args.args
    assert [service.id for service in services] == [latest.id]


@pytest.mark.django_db
def test_prepare_values_regenerates_token(data_fixture):
    user = data_fixture.create_user()
    service_type = CoreInboundEmailTriggerServiceType()

    values = service_type.prepare_values({"regenerate_token": True}, user)
    assert len(values["token"]) == 32

    values = service_type.prepare_values({"regenerate_token": False}, user)
    assert "token" not in values

    values = service_type.prepare_values({}, user)
    assert "token" not in values


@pytest.mark.django_db
@pytest.mark.parametrize("is_publishing", [True, False])
@pytest.mark.parametrize("source_is_public", [True, False])
def test_import_serialized_keeps_the_trigger_private(
    data_fixture, is_publishing, source_is_public
):
    trigger_node = data_fixture.create_core_inbound_email_trigger_node(
        service_kwargs={"is_public": source_is_public}
    )
    service = trigger_node.service.specific

    service_type = CoreInboundEmailTriggerServiceType()

    serialized_service = service_type.export_serialized(service)
    assert serialized_service["is_public"] is source_is_public

    import_export_config = ImportExportConfig(
        include_permission_data=True,
        reduce_disk_space_usage=False,
        exclude_sensitive_data=False,
        is_publishing=is_publishing,
    )
    instance = service_type.import_serialized(
        None,
        serialized_service,
        {},
        import_export_config,
        import_formula=fake_import_formula,
    )

    assert instance.is_public is False
    if is_publishing:
        # Publishing must keep the same token so the address keeps working.
        assert instance.token == service.token
    else:
        # Any other import is a new trigger and gets its own address.
        assert instance.token != service.token


@pytest.mark.django_db
@pytest.mark.parametrize("is_duplicate", [True, False])
def test_import_serialized_regenerates_token_unless_publishing(
    data_fixture, is_duplicate
):
    """
    Duplicating, installing a template and importing an exported application
    must all produce a new address. Keeping the token would let an import of
    someone else's export take over their trigger's mail on the same instance,
    because the newest published service with a token is the one dispatched.
    """

    trigger_node = data_fixture.create_core_inbound_email_trigger_node()
    service = trigger_node.service.specific

    service_type = CoreInboundEmailTriggerServiceType()
    serialized_service = service_type.export_serialized(service)

    import_export_config = ImportExportConfig(
        include_permission_data=True,
        reduce_disk_space_usage=False,
        exclude_sensitive_data=False,
        is_duplicate=is_duplicate,
    )
    instance = service_type.import_serialized(
        None,
        serialized_service,
        {},
        import_export_config,
        import_formula=fake_import_formula,
    )

    assert len(instance.token) == 32
    assert instance.token != service.token


@pytest.mark.django_db
def test_generate_schema(data_fixture):
    trigger_node = data_fixture.create_core_inbound_email_trigger_node()
    service = trigger_node.service.specific

    schema = CoreInboundEmailTriggerServiceType().generate_schema(service)

    assert schema["title"] == f"EmailTrigger{service.id}Schema"
    assert schema["type"] == "object"
    properties = schema["properties"]
    assert set(properties.keys()) == {
        "from",
        "to",
        "cc",
        "reply_to",
        "rcpt_to",
        "recipient_tag",
        "subject",
        "body_text",
        "body_html",
        "body_html_truncated",
        "body_text_truncated",
        "message_id",
        "in_reply_to",
        "received_at",
        "attachments",
        "sender_validated",
        "dkim_verified_domains",
        "remote_ip",
    }
    assert properties["from"]["type"] == "object"
    assert properties["to"]["type"] == "array"
    assert properties["attachments"]["items"]["properties"]["filename"] == {
        "type": "string",
        "title": "Filename",
    }


@pytest.mark.django_db
def test_generate_schema_with_allowed_fields(data_fixture):
    trigger_node = data_fixture.create_core_inbound_email_trigger_node()
    service = trigger_node.service.specific

    schema = CoreInboundEmailTriggerServiceType().generate_schema(
        service, allowed_fields=["subject", "body_text"]
    )

    assert set(schema["properties"].keys()) == {"subject", "body_text"}


@pytest.mark.django_db
@override_settings(INBOUND_EMAIL_DOMAIN="inbound.test")
def test_dispatch_data_returns_sample_payload_without_event(data_fixture):
    trigger_node = data_fixture.create_core_inbound_email_trigger_node(
        service_kwargs={"token": TOKEN},
    )
    service = trigger_node.service.specific

    dispatch_context = MagicMock()
    dispatch_context.event_payload = None

    payload = CoreInboundEmailTriggerServiceType().dispatch_data(
        service, {}, dispatch_context
    )

    assert payload["subject"] == "Sample email subject"
    assert payload["to"] == [{"name": "", "address": f"{TOKEN}@inbound.test"}]


@pytest.mark.django_db
def test_dispatch_data_returns_event_payload(data_fixture):
    trigger_node = data_fixture.create_core_inbound_email_trigger_node()
    service = trigger_node.service.specific

    dispatch_context = MagicMock()
    dispatch_context.event_payload = {"subject": "real email"}

    payload = CoreInboundEmailTriggerServiceType().dispatch_data(
        service, {}, dispatch_context
    )

    assert payload == {"subject": "real email"}
