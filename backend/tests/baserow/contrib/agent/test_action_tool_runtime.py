import json
import re
import socket
from smtplib import SMTPAuthenticationError, SMTPNotSupportedError
from uuid import uuid4

from django.core.validators import validate_email

import pytest
from loguru import logger

from baserow.contrib.agent.action_tools.errors import (
    EMAIL_AUTH_ERROR,
    EMAIL_CONNECTION_ERROR,
    EMAIL_DELIVERY_UNCONFIRMED,
    EMAIL_UNSUPPORTED_ERROR,
    SMTP_DNS_DIAGNOSIS,
    SMTP_REFUSED_DIAGNOSIS,
    SMTP_TIMEOUT_DIAGNOSIS,
)
from baserow.contrib.agent.action_tools.registries import (
    AgentActionType,
    agent_action_type_registry,
)
from baserow.contrib.agent.action_tools.service import AgentActionService
from baserow.contrib.agent.constants import (
    DISALLOWED_TOOL_CALL_NOTE,
    RUN_AS_LOST_TOOL_CALL_NOTE,
    TOOL_CHANGED_CALL_NOTE,
)
from baserow.contrib.agent.handler import AgentHandler
from baserow.contrib.agent.previews import StepPreview
from baserow.contrib.agent.service import AgentService
from baserow.core.chat_runs.journal import ChatRunJournal
from baserow.core.chat_runs.models import ChatRun
from baserow.core.identities.handler import IdentityHandler
from baserow.core.services.types import DispatchResult
from baserow.core.tools.errors import INTERNAL_ERROR_MESSAGE
from baserow.core.trash.handler import TrashHandler

from .test_replies import decide, pause, respond, tool_call
from .utils import agent_url, run_reply


def email_call(name, call_id="email_call", **changes):
    return tool_call(
        name,
        call_id,
        **{
            "to_email": "alice@example.com",
            "subject": "Hello Alice",
            "body": "The report is ready.",
            **changes,
        },
    )


@pytest.mark.django_db
def test_email_runs_without_workspace_access_and_uses_shared_activity(
    email_action, mocker, mailoutbox
):
    user, agent, action, _, connection = email_action
    assert agent.run_as_subject_id is None
    respond(mocker, ({0: email_call(action.name)},))

    reply = pause(user, agent)

    assert reply.status == "completed"
    assert len(mailoutbox) == 1
    assert mailoutbox[0].to == ["alice@example.com"]
    assert mailoutbox[0].subject == "Hello Alice"
    assert mailoutbox[0].body == "The report is ready."
    assert connection.call_args.kwargs["password"] == "SMTP_SECRET_CANARY"
    step = reply.steps[0]
    assert (step["tool"], step["presentation_type"], step["status"]) == (
        action.name,
        "smtp_email",
        "done",
    )
    assert "alice@example.com" in json.dumps(step["input"])
    assert "SMTP_SECRET_CANARY" not in json.dumps(reply.transcript.model_messages)
    assert "SMTP_SECRET_CANARY" not in json.dumps(reply.steps)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "failure,public_error,diagnosis",
    [
        (socket.gaierror("private"), EMAIL_CONNECTION_ERROR, SMTP_DNS_DIAGNOSIS),
        (
            ConnectionRefusedError("private"),
            EMAIL_CONNECTION_ERROR,
            SMTP_REFUSED_DIAGNOSIS,
        ),
        (SMTPAuthenticationError(535, b"SMTP_SECRET_CANARY"), EMAIL_AUTH_ERROR, None),
        (SMTPNotSupportedError("private"), EMAIL_UNSUPPORTED_ERROR, None),
        (TimeoutError("private"), EMAIL_DELIVERY_UNCONFIRMED, SMTP_TIMEOUT_DIAGNOSIS),
        (RuntimeError("SMTP_SECRET_CANARY"), None, None),
    ],
)
def test_approved_smtp_failure_is_private_to_the_builder_history(
    email_action, mocker, api_client, logs, failure, public_error, diagnosis
):
    user, agent, action, _, connection = email_action
    integration = action.service.integration.specific
    integration.host, integration.port = "private-smtp.example", 25879
    integration.save()
    log_error = mocker.spy(logger, "error")
    action.ask_first = True
    action.save()
    received = respond(mocker, ({0: email_call(action.name)},))
    journal = mocker.spy(ChatRunJournal, "emit")
    reply = pause(user, agent)
    step_id = reply.steps[0]["id"]
    mocker.patch.object(
        connection.return_value,
        "send_messages",
        side_effect=failure,
    )
    run = decide(user, reply, approved=True)
    run_reply(run)
    reply.refresh_from_db()
    run.refresh_from_db()
    assert run.outcome["has_tool_errors"] == bool(reply.tool_errors)
    assert "tool_errors" not in run.outcome

    step = reply.steps[0]
    if public_error:
        assert (step["error_code"], step["error_message"]) == (
            public_error.code,
            public_error.message,
        )
        assert public_error.message in repr(received[-1])
        log_error.assert_not_called()
    else:
        diagnosis = reply.tool_errors[step_id]
        reference = re.fullmatch(
            r"RuntimeError \(log reference ([0-9a-f]{32})\)", diagnosis
        )
        assert reference and any(reference[1] in log for log in logs)
        assert step["error_message"] == INTERNAL_ERROR_MESSAGE
    expected_private = {step_id: diagnosis} if diagnosis else {}
    assert (reply.tool_errors or {}) == expected_private
    public = repr(
        (
            journal.call_args_list,
            received[-1],
            reply.transcript.model_messages,
            reply.steps,
        )
    )
    for private in (
        "SMTP_SECRET_CANARY",
        integration.host,
        diagnosis,
    ):
        if private:
            assert private not in public
    # Port digits inside a longer number (such as timestamp microseconds) are
    # not a disclosure of the configured port.
    assert not re.search(rf"(?<![0-9]){integration.port}(?![0-9])", public)
    api_client.force_authenticate(user)
    response = api_client.get(
        agent_url(agent, "messages", conversation_uuid=reply.conversation.uuid)
    )
    assert response.status_code == 200
    saved = next(
        message
        for message in response.json()["results"]
        if message["uuid"] == str(reply.uuid)
    )
    assert (saved.get("tool_errors") or {}) == expected_private
    assert "SMTP_SECRET_CANARY" not in response.content.decode()


@pytest.mark.django_db
def test_only_configured_enabled_actions_are_available(email_action):
    _, agent, action, _, _ = email_action
    handler = AgentHandler()
    assert [tool.type for tool in handler.get_action_tools(agent)] == [action.name]

    action.enabled = False
    action.save()
    assert handler.get_action_tools(agent) == []

    action.enabled = True
    action.ask_first = True
    action.save()
    assert len(handler.get_action_tools(agent)) == 1

    action.service.integration = None
    action.service.save()
    assert handler.get_action_tools(agent) == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "mutation", ["rename", "edit_service", "edit_inputs", "edit_integration"]
)
def test_an_approved_email_does_not_send_when_its_action_changed(
    email_action, mocker, mailoutbox, mutation
):
    user, agent, action, integration, connection = email_action
    action.ask_first = True
    action.save()
    received = respond(mocker, ({0: email_call(action.name)},))
    reply = pause(user, agent)
    assert reply.status == "waiting"
    assert "alice@example.com" in json.dumps(reply.steps[0]["input"])

    changes = {
        "rename": {"name": "renamed_email"},
        "edit_service": {"service_values": {"body_type": "html"}},
        "edit_inputs": {
            "inputs": [
                {**action.inputs[0], "description": "Changed"},
                *action.inputs[1:],
            ]
        },
    }.get(mutation)
    if mutation == "edit_integration":
        integration.host = "smtp.other.example"
        integration.save()
    else:
        AgentActionService().update_action(user, agent.id, action.id, **changes)
    run_reply(decide(user, reply, approved=True))

    reply.refresh_from_db()
    assert mailoutbox == []
    connection.assert_not_called()
    assert [step["status"] for step in reply.steps] == ["failed"]
    expected = (
        DISALLOWED_TOOL_CALL_NOTE if mutation == "rename" else TOOL_CHANGED_CALL_NOTE
    )
    assert [
        (part.tool_call_id, part.outcome, part.content)
        for part in received[-1][-1].parts
    ] == [("email_call", "denied", expected)]


@pytest.mark.django_db
def test_an_approved_email_sends_after_its_integration_was_renamed_and_moved(
    email_action, mocker, mailoutbox
):
    user, agent, action, integration, _ = email_action
    action.ask_first = True
    action.save()
    respond(mocker, ({0: email_call(action.name)},))
    reply = pause(user, agent)

    integration.name = "Renamed"
    integration.order += 1
    integration.save()
    run_reply(decide(user, reply, approved=True))

    assert [email.to for email in mailoutbox] == [["alice@example.com"]]


@pytest.mark.django_db
@pytest.mark.parametrize("ask_first", [False, True])
def test_a_call_sends_the_values_its_step_shows(
    email_action, mocker, mailoutbox, ask_first
):
    user, agent, action, _, _ = email_action
    AgentActionService().update_action(
        user,
        agent.id,
        action.id,
        ask_first=ask_first,
        service_values={
            "body": {"formula": "concat('Code ', generate_uuid())", "mode": "advanced"}
        },
    )
    respond(mocker, ({0: email_call(action.name)},))

    reply = pause(user, agent)
    shown = reply.steps[0]["input"]["values"]["body"]
    if ask_first:
        assert mailoutbox == []
        run_reply(decide(user, reply, approved=True))
        reply.refresh_from_db()

    assert reply.steps[0]["input"]["values"]["body"] == shown
    assert [email.body for email in mailoutbox] == [shown]


@pytest.mark.django_db
def test_an_approval_shows_every_recipient_and_the_whole_body(
    email_action, mocker, mailoutbox
):
    user, agent, action, _, _ = email_action
    recipients = [f"person{number}@example.com" for number in range(15)]
    AgentActionService().update_action(
        user,
        agent.id,
        action.id,
        ask_first=True,
        service_values={
            "to_emails": {"formula": f"'{','.join(recipients)}'", "mode": "advanced"}
        },
    )
    body = "A long line of the report. " * 60
    respond(mocker, ({0: email_call(action.name, body=body)},))

    reply = pause(user, agent)

    step_input = reply.steps[0]["input"]
    assert "truncated" not in step_input
    assert step_input["values"]["to_emails"] == recipients
    assert step_input["values"]["body"] == body
    run_reply(decide(user, reply, approved=True))
    assert [(email.to, email.body) for email in mailoutbox] == [(recipients, body)]


@pytest.mark.django_db
def test_an_approved_call_without_its_approved_values_does_not_send(
    email_action, mocker, mailoutbox
):
    user, agent, action, _, connection = email_action
    action.ask_first = True
    action.save()
    respond(mocker, ({0: email_call(action.name)},))
    reply = pause(user, agent)
    transcript = reply.transcript
    assert transcript.paused_conversation["deferred_tool_requests"]["metadata"]
    transcript.paused_conversation["deferred_tool_requests"]["metadata"] = {}
    transcript.save()

    run_reply(decide(user, reply, approved=True))

    reply.refresh_from_db()
    assert reply.steps[0]["status"] == "failed"
    assert mailoutbox == []
    connection.assert_not_called()


@pytest.mark.django_db
def test_inputs_named_like_the_tool_context_and_whole_numbers_are_sent_as_given(
    email_action, mocker, mailoutbox
):
    user, agent, action, _, _ = email_action
    quantity = str(uuid4())
    inputs = [
        *action.inputs[:2],
        {**action.inputs[2], "name": "run_ctx"},
        {
            "id": quantity,
            "name": "quantity",
            "type": "number",
            "description": "",
            "required": True,
        },
    ]
    AgentActionService().update_action(
        user,
        agent.id,
        action.id,
        inputs=inputs,
        service_values={
            "subject": {
                "formula": f"concat('Qty: ', get('tool_input.{quantity}'))",
                "mode": "advanced",
            }
        },
    )
    respond(
        mocker,
        (
            {
                0: tool_call(
                    action.name,
                    "call",
                    to_email="alice@example.com",
                    subject="Ignored",
                    run_ctx="The body",
                    quantity=5,
                )
            },
        ),
    )

    reply = pause(user, agent)

    assert reply.status == "completed"
    assert [(email.subject, email.body) for email in mailoutbox] == [
        ("Qty: 5", "The body")
    ]


@pytest.mark.django_db
def test_each_held_email_keeps_its_own_payload(email_action, mocker, mailoutbox):
    user, agent, action, _, _ = email_action
    action.ask_first = True
    action.save()
    respond(
        mocker,
        (
            {
                0: email_call(action.name, "first"),
                1: email_call(
                    action.name, "second", to_email="bob@example.com", body="Second"
                ),
            },
        ),
    )
    reply = pause(user, agent)
    assert reply.status == "waiting"
    result = AgentService().decide_approvals(
        user,
        agent.id,
        reply.conversation.uuid,
        [{"id": approval.id, "approved": True} for approval in reply.approvals.all()],
    )
    run_reply(ChatRun.objects.get(id=result.run_id))

    assert [(email.to, email.body) for email in mailoutbox] == [
        (["alice@example.com"], "The report is ready."),
        (["bob@example.com"], "Second"),
    ]


@pytest.mark.django_db
def test_always_allow_follows_action_identity_not_reused_name(
    email_action, data_fixture, mocker, mailoutbox
):
    user, agent, action, _, _ = email_action
    action.ask_first = True
    action.save()
    old_name = action.name
    respond(mocker, ({0: email_call(old_name)},))
    reply = pause(user, agent)
    action.service.delete()
    replacement = data_fixture.create_agent_action(
        agent=agent, name=old_name, ask_first=True
    )

    result = AgentService().decide_approvals(
        user,
        agent.id,
        reply.conversation.uuid,
        [{"id": reply.approvals.get().id, "approved": True}],
        always_allow=True,
    )
    run_reply(ChatRun.objects.get(id=result.run_id))

    replacement.refresh_from_db()
    assert replacement.ask_first is True
    assert result.always_allowed_tools == []
    assert mailoutbox == []


@pytest.mark.django_db
def test_always_allow_stops_the_approved_action_asking_first(
    email_action, mocker, mailoutbox
):
    user, agent, action, _, _ = email_action
    action.ask_first = True
    action.save()
    respond(mocker, ({0: email_call(action.name)},))
    reply = pause(user, agent)

    result = AgentService().decide_approvals(
        user,
        agent.id,
        reply.conversation.uuid,
        [{"id": reply.approvals.get().id, "approved": True}],
        always_allow=True,
    )
    run_reply(ChatRun.objects.get(id=result.run_id))

    action.refresh_from_db()
    assert action.ask_first is False
    assert result.always_allowed_tools == [action.name]
    assert len(mailoutbox) == 1


@pytest.mark.django_db
def test_always_allow_tells_every_session_that_ask_first_is_off(
    email_action, mocker, mailoutbox, django_capture_on_commit_callbacks
):
    user, agent, action, _, _ = email_action
    user.web_socket_id = "approver-session"
    action.ask_first = True
    action.save()
    respond(mocker, ({0: email_call(action.name)},))
    reply = pause(user, agent)
    broadcast = mocker.patch(
        "baserow.contrib.agent.ws.signals.broadcast_to_permitted_users.delay"
    )

    with django_capture_on_commit_callbacks(execute=True):
        AgentService().decide_approvals(
            user,
            agent.id,
            reply.conversation.uuid,
            [{"id": reply.approvals.get().id, "approved": True}],
            always_allow=True,
        )

    # The approver's own Actions section is open beside the chat and must learn it.
    [(args, kwargs)] = [
        call
        for call in broadcast.call_args_list
        if call.args[4]["type"] == "agent_action_updated"
    ]
    assert args[4]["action"]["ask_first"] is False
    assert kwargs["ignore_web_socket_id"] is None


@pytest.mark.django_db
def test_pending_email_does_not_send_once_its_integration_is_trashed(
    email_action, mocker, mailoutbox
):
    user, agent, action, integration, connection = email_action
    action.ask_first = True
    action.save()
    respond(mocker, ({0: email_call(action.name)},))
    reply = pause(user, agent)
    TrashHandler.trash(user, agent.workspace, agent, integration)

    run_reply(decide(user, reply, approved=True))

    reply.refresh_from_db()
    assert reply.steps[0]["status"] == "failed"
    assert mailoutbox == []
    connection.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize("ask_first", [False, True])
def test_invalid_resolved_recipient_explains_the_input_error_without_sending(
    email_action, mocker, mailoutbox, ask_first
):
    user, agent, action, _, connection = email_action
    action.inputs[0]["type"] = "string"
    action.ask_first = ask_first
    action.save()
    respond(mocker, ({0: email_call(action.name, to_email="not-an-email")},))

    reply = pause(user, agent)

    assert reply.status == "completed"
    assert not reply.approvals.exists()
    assert reply.steps[0]["status"] == "failed"
    assert reply.steps[0]["error_code"] == "invalid_input"
    assert reply.steps[0]["error_message"] == validate_email.message
    assert mailoutbox == []
    connection.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "changes", [{"to_email": "not-an-email"}, {"subject": 42}, {"unknown": True}]
)
def test_invalid_action_arguments_neither_send_nor_wait_for_approval(
    email_action, mocker, mailoutbox, changes
):
    user, agent, action, _, connection = email_action
    action.ask_first = True
    action.save()
    respond(mocker, ({0: email_call(action.name, **changes)},))

    reply = pause(user, agent)

    assert reply.status == "completed"
    assert not reply.approvals.exists()
    assert reply.steps[0]["status"] == "failed"
    assert reply.steps[0]["error_code"] == "invalid_input"
    assert mailoutbox == []
    connection.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize("ask_first", [False, True])
def test_runtime_shows_the_adapter_preview_and_dispatches_the_arguments(
    email_action, mocker, monkeypatch, ask_first
):
    user, agent, action, _, connection = email_action
    action.inputs = [
        {
            "id": str(uuid4()),
            "name": "payload",
            "type": "string",
            "description": "The payload for the destination.",
            "required": True,
        }
    ]
    action.ask_first = ask_first
    action.save()
    preview = StepPreview(names={"target": "#reports"}).to_input()
    dispatched = []

    class GenericActionType(AgentActionType):
        # Reuse a service row while replacing only the small action adapter.
        type = "smtp_email"

        def get_defaults(self):
            return {}

        def get_preview_values(self, service, resolved_values):
            return {}

        def get_configuration_errors(self, action, identity=None):
            return {}

        def prepare(self, action, arguments):
            return {"payload": arguments["payload"]}

        def get_preview(self, action, resolved_values, arguments):
            return preview

        def dispatch(self, action, resolved_values, identity=None, arguments=None):
            dispatched.append(resolved_values)
            return DispatchResult(data={"queued": True})

    monkeypatch.setitem(
        agent_action_type_registry.registry, "smtp_email", GenericActionType()
    )
    respond(mocker, ({0: tool_call(action.name, "generic_call", payload="Hi")},))

    reply = pause(user, agent)

    if ask_first:
        assert reply.status == "waiting"
        assert reply.steps[0]["input"] == preview
        assert dispatched == []
        run_reply(decide(user, reply, approved=True))
        reply.refresh_from_db()

    assert reply.status == "completed"
    assert dispatched == [{"payload": "Hi"}]
    assert reply.steps[0]["input"] == preview
    connection.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize("change", ["keep_the_identity", "switch_the_identity"])
def test_an_action_acting_as_the_identity_runs_only_for_a_run_held_as_it(
    email_action, mocker, monkeypatch, change
):
    user, agent, action, _, connection = email_action
    identity = IdentityHandler().create_identity(workspace=agent.workspace, name="Ops")
    AgentHandler().update_configuration(
        agent, run_as_subject_type="auth.User", run_as_subject_id=identity.id
    )
    action.inputs = [
        {
            "id": str(uuid4()),
            "name": "payload",
            "type": "string",
            "description": "The payload.",
            "required": True,
        }
    ]
    action.ask_first = True
    action.save()
    dispatched_as = []

    class IdentityActionType(AgentActionType):
        type = "smtp_email"
        acts_as_run_identity = True

        def get_defaults(self):
            return {}

        def get_preview_values(self, service, resolved_values):
            return {}

        def get_configuration_errors(self, action, identity=None):
            return {} if identity else {"run_as": "required"}

        def prepare(self, action, arguments):
            return {"payload": arguments["payload"]}

        def dispatch(self, action, resolved_values, identity=None, arguments=None):
            dispatched_as.append(identity.pk)
            return DispatchResult(data={"done": True})

    monkeypatch.setitem(
        agent_action_type_registry.registry, "smtp_email", IdentityActionType()
    )
    received = respond(mocker, ({0: tool_call(action.name, "held", payload="Hi")},))
    reply = pause(user, agent)
    if change == "switch_the_identity":
        other = IdentityHandler().create_identity(
            workspace=agent.workspace, name="Admin"
        )
        AgentHandler().update_configuration(
            agent, run_as_subject_type="auth.User", run_as_subject_id=other.id
        )

    run_reply(decide(user, reply, approved=True))

    reply.refresh_from_db()
    assert reply.status == "completed"
    if change == "keep_the_identity":
        assert dispatched_as == [identity.id]
    else:
        assert dispatched_as == []
        assert [part.content for part in received[-1][-1].parts] == [
            RUN_AS_LOST_TOOL_CALL_NOTE
        ]
    connection.assert_not_called()
