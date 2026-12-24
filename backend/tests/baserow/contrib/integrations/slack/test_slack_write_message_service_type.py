import json
import time
from pathlib import Path
from unittest.mock import ANY, Mock, patch

from django.db.models import Value
from django.test import override_settings
from django.utils import timezone

import pytest
from celery.exceptions import TimeLimitExceeded
from requests import exceptions as request_exceptions
from rest_framework.exceptions import ValidationError as DRFValidationError

import baserow.contrib.integrations.slack.service_types as service_types_module
from advocate.exceptions import UnacceptableAddressException
from baserow.contrib.automation.automation_dispatch_context import (
    AutomationDispatchContext,
)
from baserow.contrib.automation.formula_importer import import_formula
from baserow.contrib.automation.history.handler import AutomationHistoryHandler
from baserow.contrib.integrations.slack.models import (
    SlackBotIntegration,
    SlackWriteMessageService,
)
from baserow.contrib.integrations.slack.service_types import (
    SlackWriteMessageServiceType,
)
from baserow.core.encryption import encrypt
from baserow.core.integrations.registries import integration_type_registry
from baserow.core.integrations.service import IntegrationService
from baserow.core.services.exceptions import (
    AddressNotAllowedDispatchException,
    RemoteBusyDispatchException,
    RemoteRefusedDispatchException,
    ResponseTooLargeDispatchException,
    RuntimeDispatchException,
    ServiceImproperlyConfiguredDispatchException,
    UnexpectedDispatchException,
)
from baserow.core.services.handler import ServiceHandler
from baserow.test_utils.helpers import AnyInt
from baserow.test_utils.pytest_conftest import FakeDispatchContext


@pytest.mark.django_db
def test_dispatch_slack_write_message_basic(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_automation_application(user=user)

    integration = IntegrationService().create_integration(
        user,
        integration_type_registry.get("slack_bot"),
        application=application,
        token="xoxb-test-token-12345",
    )

    service = ServiceHandler().create_service(
        SlackWriteMessageServiceType(),
        integration=integration,
        channel="general",
        text="'Hello from Baserow!'",
    )

    service_type = service.get_type()
    dispatch_context = FakeDispatchContext()

    # Mock the HTTP request
    mock_response = Mock()
    mock_response.json.return_value = {
        "ok": True,
        "channel": "C123456",
        "ts": "1503435956.000247",
        "message": {"text": "Hello from Baserow!", "username": "baserow_bot"},
    }

    mock_request = Mock(return_value=mock_response)

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=mock_request,
    ):
        started = time.monotonic()
        dispatch_data = service_type.dispatch(service, dispatch_context)
        finished = time.monotonic()

        mock_request.assert_called_once_with(
            method="POST",
            url="https://slack.com/api/chat.postMessage",
            headers={"Authorization": "Bearer xoxb-test-token-12345"},
            data={
                "channel": "#general",
                "text": "Hello from Baserow!",
            },
            deadline=ANY,
            operation_timeout=10,
            allow_redirects=False,
        )

    # Ten seconds for the whole request.
    deadline = mock_request.call_args.kwargs["deadline"]
    assert started + 10 <= deadline <= finished + 10

    # Unwrapped like the HTTP and email services, so `ok`, `channel` and
    # `ts` sit where the schema says a later step can read them.
    assert dispatch_data.data["data"]["ok"] is True
    assert dispatch_data.data["data"]["channel"] == "C123456"
    assert dispatch_data.data["data"]["ts"] == "1503435956.000247"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "error_code,expected_message",
    [
        ("no_text", "The message text is missing."),
        ("invalid_auth", "Invalid bot user token."),
        ("channel_not_found", "The channel #general was not found."),
        ("not_in_channel", "Your app has not been invited to channel #general."),
        (
            "rate_limited",
            "Your app has sent too many requests in a short period of time.",
        ),
        (
            "some_unknown_error",
            "An unknown error occurred while sending the message, the error code was: some_unknown_error",
        ),
    ],
)
def test_dispatch_slack_write_message_api_errors(
    data_fixture, error_code, expected_message
):
    user = data_fixture.create_user()
    application = data_fixture.create_automation_application(user=user)

    integration = IntegrationService().create_integration(
        user,
        integration_type_registry.get("slack_bot"),
        application=application,
        token="xoxb-test-token-12345",
    )

    service = ServiceHandler().create_service(
        SlackWriteMessageServiceType(),
        integration=integration,
        channel="general",
        text="'Hello from Baserow!'",
    )

    service_type = service.get_type()
    dispatch_context = FakeDispatchContext()

    mock_response = Mock()
    mock_response.json.return_value = {
        "ok": False,
        "error": error_code,
    }

    mock_request = Mock(return_value=mock_response)

    with pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc_info:
        with patch(
            "baserow.contrib.integrations.slack.service_types.send_http_request",
            new=mock_request,
        ):
            service_type.dispatch(service, dispatch_context)

    assert str(exc_info.value) == expected_message


@pytest.mark.django_db
def test_dispatch_slack_write_message_with_formulas(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_automation_application(user=user)
    workflow = data_fixture.create_automation_workflow(automation=application)
    workflow_history = AutomationHistoryHandler().create_workflow_history(
        workflow,
        workflow,
        timezone.now(),
        False,
    )

    trigger = workflow.get_trigger()
    trigger_node_history = AutomationHistoryHandler().create_node_history(
        workflow_history=workflow_history,
        node=trigger,
        started_on=timezone.now(),
    )
    AutomationHistoryHandler().create_node_result(
        node_history=trigger_node_history,
        result={"results": [{"name": "John"}]},
    )

    integration = IntegrationService().create_integration(
        user,
        integration_type_registry.get("slack_bot"),
        application=application,
        token="xoxb-test-token-12345",
    )

    service = ServiceHandler().create_service(
        SlackWriteMessageServiceType(),
        integration=integration,
        channel="general",
        text=f"concat('User ', get('previous_node.{trigger.id}.0.name'), ' has joined!')",
    )

    service_type = service.get_type()
    dispatch_context = AutomationDispatchContext(
        workflow,
        workflow_history,
    )

    mock_response = Mock()
    mock_response.json.return_value = {
        "ok": True,
        "channel": "C123456",
        "ts": "1503435956.000247",
    }
    mock_request = Mock(return_value=mock_response)

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=mock_request,
    ):
        service_type.dispatch(service, dispatch_context)

        mock_request.assert_called_once_with(
            method="POST",
            url="https://slack.com/api/chat.postMessage",
            headers={"Authorization": "Bearer xoxb-test-token-12345"},
            data={
                "channel": "#general",
                "text": "User John has joined!",
            },
            deadline=ANY,
            operation_timeout=10,
            allow_redirects=False,
        )


@pytest.mark.django_db
def test_slack_write_message_create(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_automation_application(user=user)

    integration = IntegrationService().create_integration(
        user,
        integration_type_registry.get("slack_bot"),
        application=application,
        token="xoxb-test-token-12345",
    )

    service = ServiceHandler().create_service(
        SlackWriteMessageServiceType(),
        integration=integration,
        channel="general",
        text="'Hello Slack!'",
    )

    assert service.channel == "general"
    assert service.text["formula"] == "'Hello Slack!'"
    assert service.integration.specific.token == "xoxb-test-token-12345"


@pytest.mark.django_db
def test_slack_write_message_update(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_automation_application(user=user)

    integration = IntegrationService().create_integration(
        user,
        integration_type_registry.get("slack_bot"),
        application=application,
        token="xoxb-test-token-12345",
    )

    service = ServiceHandler().create_service(
        SlackWriteMessageServiceType(),
        integration=integration,
        channel="general",
        text="'Hello Slack!'",
    )

    service_type = service.get_type()

    ServiceHandler().update_service(
        service_type,
        service,
        channel="announcements",
        text="'Updated message!'",
    )

    service.refresh_from_db()

    assert service.channel == "announcements"
    assert service.text["formula"] == "'Updated message!'"


@pytest.mark.django_db
def test_slack_write_message_formula_generator(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_automation_application(user=user)

    integration = IntegrationService().create_integration(
        user,
        integration_type_registry.get("slack_bot"),
        application=application,
        token="xoxb-test-token-12345",
    )

    service = ServiceHandler().create_service(
        SlackWriteMessageServiceType(),
        integration=integration,
        channel="general",
        text="'Hello Slack!'",
    )

    service_type = service.get_type()

    formulas = list(service_type.formula_generator(service))
    assert formulas == [
        {"mode": "simple", "version": "0.1", "formula": "'Hello Slack!'"},
    ]


@pytest.mark.django_db
def test_slack_write_message_export_import(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_automation_application(user=user)
    workflow = data_fixture.create_automation_workflow(automation=application)
    old_trigger = workflow.get_trigger()

    integration = IntegrationService().create_integration(
        user,
        integration_type_registry.get("slack_bot"),
        application=application,
        token="xoxb-test-token-12345",
    )

    service = ServiceHandler().create_service(
        SlackWriteMessageServiceType(),
        integration=integration,
        channel="general",
        text=f"get('previous_node.{old_trigger.id}.0.field_123')",
    )

    service_type = service.get_type()

    serialized = json.loads(json.dumps(service_type.export_serialized(service)))
    assert serialized == {
        "id": AnyInt(),
        "integration_id": integration.id,
        "sample_data": None,
        "type": "slack_write_message",
        "channel": "general",
        "text": {
            "formula": f"get('previous_node.{old_trigger.id}.0.field_123')",
            "version": "0.1",
            "mode": "simple",
        },
    }

    new_workflow = data_fixture.create_automation_workflow(automation=application)
    new_trigger = new_workflow.get_trigger()
    id_mapping = {"automation_workflow_nodes": {old_trigger.id: new_trigger.id}}
    new_service = service_type.import_serialized(
        None, serialized, id_mapping, import_formula
    )
    assert new_service.channel == "general"
    assert (
        new_service.text["formula"]
        == f"get('previous_node.{new_trigger.id}.0.field_123')"
    )


@pytest.mark.django_db
def test_slack_write_message_generate_schema(data_fixture):
    user = data_fixture.create_user()
    application = data_fixture.create_automation_application(user=user)
    integration = IntegrationService().create_integration(
        user,
        integration_type_registry.get("slack_bot"),
        application=application,
        token="xoxb-test-token-12345",
    )
    service = ServiceHandler().create_service(
        SlackWriteMessageServiceType(),
        integration=integration,
        channel="general",
        text="'Hello Slack!'",
    )
    schema = service.get_type().generate_schema(service)
    # Under `data`, which is where the dispatch puts the answer.
    assert schema == {
        "title": f"SlackWriteMessage{service.id}Schema",
        "type": "object",
        "properties": {
            "data": {
                "type": "object",
                "title": "Data",
                "properties": {
                    "ok": {
                        "type": "boolean",
                        "title": "OK",
                    },
                    "channel": {
                        "type": "string",
                        "title": "Channel",
                    },
                    "ts": {
                        "type": "string",
                        "title": "Message timestamp",
                    },
                },
            }
        },
    }


@pytest.mark.django_db
def test_slack_write_message_generate_schema_respects_allowed_fields(data_fixture):
    """
    `allowed_fields` holds first-level names, which `extract_properties` reads
    off `path[0]`. Every path into this answer starts at `data`, so that is
    the only name a caller can send, and filtering the names inside the
    wrapper would answer an empty schema to everyone.
    """

    service = data_fixture.create_slack_write_message_service()
    service_type = service.get_type()

    kept = service_type.generate_schema(service, allowed_fields=["data"])
    assert list(kept["properties"]["data"]["properties"]) == ["ok", "channel", "ts"]

    dropped = service_type.generate_schema(service, allowed_fields=["something_else"])
    assert dropped["properties"] == {}

    assert service_type.extract_properties(service, ["data", "ts"]) == ["data"]


@pytest.mark.django_db
def test_slack_write_message_waits_as_long_as_its_whole_request(data_fixture):
    """
    A lock held over the dispatch has to outlive the request, which is hung up
    at its ten second deadline, with room left for the hang-up itself.
    """

    service = data_fixture.create_slack_write_message_service()

    assert service.get_type().max_dispatch_seconds(service) == 20


@pytest.mark.django_db
def test_slack_write_message_keeps_the_message_out_of_the_url(data_fixture):
    """
    The channel and the resolved text are row data. In the query string they
    would reach the access log of every proxy between here and the configured
    API, and the URL travels further than the body does.
    """

    service = data_fixture.create_slack_write_message_service(
        channel="general", text="'Ada owes 42'"
    )
    mock_response = Mock()
    mock_response.json.return_value = {"ok": True, "channel": "C1", "ts": "1.0"}
    mock_request = Mock(return_value=mock_response)

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=mock_request,
    ):
        service.get_type().dispatch(service, FakeDispatchContext())

    kwargs = mock_request.call_args.kwargs
    assert kwargs["data"] == {"channel": "#general", "text": "Ada owes 42"}
    assert "params" not in kwargs
    assert "Ada owes 42" not in kwargs["url"]


@pytest.mark.django_db
def test_slack_write_message_does_not_follow_redirects(data_fixture):
    """
    `chat.postMessage` answers directly. Not following a redirect keeps the bot
    token going only to the address that was configured.
    """

    service = data_fixture.create_slack_write_message_service(
        channel="general", text="'Hello'"
    )
    mock_response = Mock()
    mock_response.json.return_value = {"ok": True, "channel": "C1", "ts": "1.0"}
    mock_request = Mock(return_value=mock_response)

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=mock_request,
    ):
        service.get_type().dispatch(service, FakeDispatchContext())

    assert mock_request.call_args.kwargs["allow_redirects"] is False


@pytest.mark.django_db
@override_settings(INTEGRATIONS_SLACK_API_URL="http://slack-stub:8080/api")
def test_slack_write_message_posts_to_the_configured_api(data_fixture):
    """
    The e2e stack has no way to reach slack.com, so it points the service at a
    stub of its own through this setting.
    """

    service = data_fixture.create_slack_write_message_service(
        integration=data_fixture.create_integration(
            SlackBotIntegration, token="xoxb-test"
        ),
        channel="general",
        text="'hi'",
    )
    mock_response = Mock()
    mock_response.json.return_value = {"ok": True, "channel": "C1", "ts": "1.2"}
    mock_request = Mock(return_value=mock_response)

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=mock_request,
    ):
        service.get_type().dispatch(service, FakeDispatchContext())

    assert mock_request.call_args.kwargs["url"] == (
        "http://slack-stub:8080/api/chat.postMessage"
    )


@pytest.mark.django_db
def test_slack_write_message_refusal_without_an_error_code(data_fixture):
    """
    The endpoint is configurable, so the body is not guaranteed to be Slack's.
    A refusal that names no code must still reach the clicker as a message
    rather than a 500.
    """

    service = data_fixture.create_slack_write_message_service(
        integration=data_fixture.create_integration(
            SlackBotIntegration, token="xoxb-test"
        ),
        channel="general",
        text="'hi'",
    )
    answered = Mock()
    answered.json.return_value = {"message": "forbidden"}

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=Mock(return_value=answered),
    ):
        with pytest.raises(ServiceImproperlyConfiguredDispatchException) as raised:
            service.get_type().dispatch(service, FakeDispatchContext())

    assert "xoxb-test" not in str(raised.value)


def test_slack_write_message_channel_cannot_outgrow_its_column():
    """
    The API validates through this field, so without a limit an over-long
    channel reaches the insert and answers 500 instead of 400.
    """

    field = SlackWriteMessageServiceType().serializer_field_overrides["channel"]
    column = SlackWriteMessageService._meta.get_field("channel")

    assert field.max_length == column.max_length

    with pytest.raises(DRFValidationError):
        field.run_validation("a" * (column.max_length + 1))


@pytest.mark.django_db
def test_slack_write_message_refused_address_is_not_charged(data_fixture):
    """
    Advocate refuses the address before anything is sent, so a caller
    counting outbound traffic must not count it. The HTTP service answers the
    same way.
    """

    service = data_fixture.create_slack_write_message_service(
        integration=data_fixture.create_integration(
            SlackBotIntegration, token="xoxb-test"
        ),
        channel="general",
        text="'hi'",
    )
    refuses = Mock(side_effect=UnacceptableAddressException("10.0.0.5"))

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=refuses,
    ):
        with pytest.raises(AddressNotAllowedDispatchException):
            service.get_type().dispatch(service, FakeDispatchContext())


@pytest.mark.django_db
def test_slack_write_message_without_a_token_is_not_sent(data_fixture):
    """
    An export strips the token, so an imported bot looks configured. Nothing
    goes out, and the exception says so: a caller counting outbound traffic
    does not count this one.
    """

    service = data_fixture.create_slack_write_message_service(
        integration=data_fixture.create_integration(SlackBotIntegration, token=""),
        channel="general",
        text="'hi'",
    )
    sends = Mock()

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=sends,
    ):
        with pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc:
            service.get_type().dispatch(service, FakeDispatchContext())

    assert "no token" in str(exc.value)
    sends.assert_not_called()


@pytest.mark.django_db
def test_slack_write_message_with_an_unreadable_token_is_not_sent(data_fixture):
    integration = data_fixture.create_integration(SlackBotIntegration, token="")
    with override_settings(BASEROW_ENCRYPTION_KEY="a" * 40):
        SlackBotIntegration.objects.filter(id=integration.id).update(
            token=Value(encrypt("xoxb-1", "integrations.slackbotintegration.token"))
        )
    service = data_fixture.create_slack_write_message_service(
        integration=integration, channel="general", text="'hi'"
    )
    sends = Mock()

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=sends,
    ):
        service.integration.refresh_from_db()
        with pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc:
            service.get_type().dispatch(service, FakeDispatchContext())

    assert "can't be read" in str(exc.value)
    sends.assert_not_called()
    integration.refresh_from_db()
    integration.save()
    with override_settings(BASEROW_ENCRYPTION_KEY="a" * 40):
        integration.refresh_from_db()
        assert integration.token == "xoxb-1"


@pytest.mark.django_db
def test_slack_write_message_with_an_integration_of_another_type(data_fixture):
    """
    `prepare_values` checks an integration's application but not its type, so
    a service can hold one with no token to post through. Refused like a
    missing token, rather than failing on the read.
    """

    service = data_fixture.create_slack_write_message_service(
        integration=data_fixture.create_local_baserow_integration(),
        channel="general",
        text="'hi'",
    )
    sends = Mock()

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=sends,
    ):
        with pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc:
            service.get_type().dispatch(service, FakeDispatchContext())

    assert "not a Slack bot" in str(exc.value)
    sends.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "body", [[], "forbidden", 12, {"ok": False, "error": {"code": "denied"}}]
)
def test_slack_write_message_answer_that_is_not_an_object(data_fixture, body):
    """
    The endpoint is configurable, so a proxy or a gateway can answer with
    valid JSON that is not Slack's. The clicker gets a message, not a 500.
    """

    service = data_fixture.create_slack_write_message_service(
        integration=data_fixture.create_integration(
            SlackBotIntegration, token="xoxb-test"
        ),
        channel="general",
        text="'hi'",
    )
    answered = Mock()
    answered.json.return_value = body

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=Mock(return_value=answered),
    ):
        with pytest.raises(ServiceImproperlyConfiguredDispatchException) as raised:
            service.get_type().dispatch(service, FakeDispatchContext())

    assert "xoxb-test" not in str(raised.value)


def test_slack_write_message_does_not_log_what_the_request_carried():
    """
    The dispatch frame holds the bot token, and loguru prints frame locals
    beside a traceback. The HTTP service refuses to log its own exception for
    the same reason.
    """

    source = Path(service_types_module.__file__).read_text()

    assert "logger.exception(" not in source


@pytest.mark.django_db
def test_slack_write_message_refuses_an_answer_past_the_ceiling(data_fixture):
    service = data_fixture.create_slack_write_message_service(
        integration=data_fixture.create_integration(
            SlackBotIntegration, token="xoxb-test"
        ),
        channel="general",
        text="'hi'",
    )

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        side_effect=ResponseTooLargeDispatchException("Too large."),
    ):
        with pytest.raises(ResponseTooLargeDispatchException):
            service.get_type().dispatch(service, FakeDispatchContext())


@pytest.mark.django_db
def test_slack_write_message_past_its_deadline_is_a_timeout(data_fixture):
    service = data_fixture.create_slack_write_message_service(
        integration=data_fixture.create_integration(
            SlackBotIntegration, token="xoxb-test"
        ),
        channel="general",
        text="'hi'",
    )

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        side_effect=request_exceptions.Timeout("The request did not finish."),
    ):
        with pytest.raises(UnexpectedDispatchException) as raised:
            service.get_type().dispatch(service, FakeDispatchContext())

    assert "Timeout" in str(raised.value)


@pytest.mark.django_db
def test_slack_write_message_answers_where_its_schema_says_it_does(data_fixture):
    """
    The schema is what the data explorer offers a later step, so every path it
    names has to resolve against what a dispatch actually returns.
    """

    user = data_fixture.create_user()
    application = data_fixture.create_automation_application(user=user)
    integration = IntegrationService().create_integration(
        user,
        integration_type_registry.get("slack_bot"),
        application=application,
        token="xoxb-test-token-12345",
    )
    service = ServiceHandler().create_service(
        SlackWriteMessageServiceType(),
        integration=integration,
        channel="general",
        text="'Hello'",
    )
    service_type = service.get_type()

    mock_response = Mock()
    mock_response.json.return_value = {
        "ok": True,
        "channel": "C123456",
        "ts": "1503435956.000247",
    }

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=Mock(return_value=mock_response),
    ):
        result = service_type.dispatch(service, FakeDispatchContext())

    schema = service_type.generate_schema(service)
    assert set(schema["properties"]) == {"data"}
    advertised = set(schema["properties"]["data"]["properties"])
    assert advertised <= set(result.data["data"])
    assert result.data["data"]["ts"] == "1503435956.000247"


@pytest.mark.django_db
def test_slack_write_message_replays_a_sample_in_the_shape_it_answers(data_fixture):
    """
    A simulated run replays the stored sample verbatim, so a sample an earlier
    version wrote has to be the shape a real run answers with.
    """

    user = data_fixture.create_user()
    application = data_fixture.create_automation_application(user=user)
    integration = IntegrationService().create_integration(
        user,
        integration_type_registry.get("slack_bot"),
        application=application,
        token="xoxb-test-token-12345",
    )
    service = ServiceHandler().create_service(
        SlackWriteMessageServiceType(),
        integration=integration,
        channel="general",
        text="'Hello'",
    )
    service.sample_data = {"data": {"data": {"ok": True, "ts": "1503435956.000247"}}}
    service.save()

    dispatch_context = FakeDispatchContext()
    dispatch_context.use_sample_data = True
    dispatch_context.update_sample_data_for = []

    result = service.get_type().dispatch(service, dispatch_context)

    # The shape every version has written, so nothing has to be migrated.
    assert result.data["data"]["ts"] == "1503435956.000247"


@pytest.mark.django_db
@override_settings(INTEGRATIONS_SLACK_API_URL="http://unreachable.invalid/api")
def test_slack_write_message_failure_does_not_repeat_the_request(data_fixture):
    """
    `requests` can build its message out of what was sent, and this request
    carries the resolved message in its body.
    """

    service = data_fixture.create_slack_write_message_service(
        channel="social", text="'a private message'"
    )
    failure = request_exceptions.ConnectionError(
        "HTTPConnectionPool(host='unreachable.invalid', port=80): Max retries "
        "exceeded with url: /api/chat.postMessage?channel=%23social&"
        "text=a+private+message"
    )

    # The request failed on the way, so the automation runner may retry it.
    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=Mock(side_effect=failure),
    ):
        with pytest.raises(RuntimeDispatchException) as raised:
            service.get_type().dispatch(service, FakeDispatchContext())

    assert "a private message" not in str(raised.value)
    assert "social" not in str(raised.value)
    assert "ConnectionError" in str(raised.value)


@pytest.mark.django_db
def test_slack_write_message_rate_limit_is_retryable(data_fixture):
    """
    Slack asks for the message to be sent again later. The refusal keeps its
    message, which is written for whoever sent it, and the automation runner
    may retry it.
    """

    service = data_fixture.create_slack_write_message_service(
        channel="general", text="'hi'"
    )
    answer = Mock()
    answer.json.return_value = {"ok": False, "error": "rate_limited"}

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=Mock(return_value=answer),
    ):
        with pytest.raises(RemoteBusyDispatchException) as raised:
            service.get_type().dispatch(service, FakeDispatchContext())

    assert isinstance(raised.value, RemoteRefusedDispatchException)
    assert isinstance(raised.value, UnexpectedDispatchException)
    assert (
        str(raised.value)
        == "Your app has sent too many requests in a short period of time."
    )


@pytest.mark.django_db
def test_slack_write_message_other_refusals_are_not_retryable(data_fixture):
    service = data_fixture.create_slack_write_message_service(
        channel="general", text="'hi'"
    )
    answer = Mock()
    answer.json.return_value = {"ok": False, "error": "invalid_auth"}

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=Mock(return_value=answer),
    ):
        with pytest.raises(RemoteRefusedDispatchException) as raised:
            service.get_type().dispatch(service, FakeDispatchContext())

    assert not isinstance(raised.value, RuntimeDispatchException)
    assert str(raised.value) == "Invalid bot user token."


@pytest.mark.django_db
def test_slack_write_message_answer_that_is_not_json(data_fixture):
    """
    The endpoint is configurable, so a proxy can answer with its own HTML or
    a redirect body rather than anything Slack would send.
    """

    service = data_fixture.create_slack_write_message_service(
        channel="general", text="'Hello'"
    )
    response = Mock()
    response.json.side_effect = ValueError("Expecting value: line 1 column 1")

    with patch(
        "baserow.contrib.integrations.slack.service_types.send_http_request",
        new=Mock(return_value=response),
    ):
        with pytest.raises(RemoteRefusedDispatchException) as raised:
            service.get_type().dispatch(service, FakeDispatchContext())

    assert "shape Slack replies with" in str(raised.value)


@pytest.mark.django_db
def test_slack_propagates_task_limit_without_repeating_the_write(data_fixture):
    service = data_fixture.create_slack_write_message_service(
        integration=data_fixture.create_integration(SlackBotIntegration, token="test"),
        channel="general",
        text="'hi'",
    )
    with patch.object(
        service_types_module, "send_http_request", side_effect=TimeLimitExceeded(1)
    ) as send:
        with pytest.raises(TimeLimitExceeded):
            service.get_type().dispatch(service, FakeDispatchContext())
    send.assert_called_once()
