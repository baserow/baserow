import json
import socket
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from baserow.contrib.agent.action_tools.exceptions import AgentActionDoesNotExist
from baserow.contrib.agent.action_tools.registries import agent_action_type_registry
from baserow.contrib.agent.channels.exceptions import (
    AgentChannelDoesNotExist,
    AgentChannelTypeNotAvailable,
)
from baserow.contrib.agent.constants import HIDDEN_VALUE
from baserow.contrib.agent.exceptions import (
    AgentConversationDoesNotExist,
    AgentConversationWaitingForApproval,
    AgentNotReady,
    AgentTestEventNotMatching,
    AgentTestNoAccess,
)
from baserow.contrib.agent.handler import AgentHandler
from baserow.contrib.agent.models import AgentConversation, AgentMessage
from baserow.contrib.agent.operations import (
    CreateAgentConversationOperationType,
    ReadAgentConfigurationOperationType,
)
from baserow.contrib.agent.tools import testing
from baserow.contrib.agent.tools.errors import readable_errors
from baserow.contrib.agent.triggers.exceptions import (
    AgentTriggerDoesNotExist,
    AgentTriggerNoAccess,
    AgentTriggerTypeNotAvailable,
)
from baserow.core.chat_runs.exceptions import ChatRunAlreadyActive, ChatRunLimitReached
from baserow.core.chat_runs.models import ChatRun
from baserow.core.services.exceptions import SampleEventUnavailable
from baserow.core.services.handler import ServiceHandler
from baserow.core.tools.errors import ToolInputError

from ..test_replies import respond, tool_call
from ..test_testing import deny
from ..utils import run_reply
from .test_action_setup import HTTP_ACTION


@pytest.fixture
def row_agent(agent_setup) -> SimpleNamespace:
    """An Agent that may add rows without asking, with a trigger on a row's table."""

    # The fixture's instance doesn't have the identity it was given.
    agent_setup.agent.refresh_from_db()
    AgentHandler().update_configuration(
        agent_setup.agent, allowed_tools=["create_rows"], ask_first_tools=[]
    )
    service = {"table_id": agent_setup.table.id}
    result = agent_setup.apply(
        add_triggers=[{"type": "local_baserow_rows_created", "service": service}]
    )
    rows = agent_setup.table.get_model().objects
    rows.create()
    return SimpleNamespace(
        setup=agent_setup,
        trigger_id=result["setup"]["triggers"][0]["trigger_id"],
        rows=rows,
    )


@pytest.fixture
def no_effects(mocker) -> None:
    """Fails whatever would send something or run an action."""

    refused = AssertionError("A preview reached outside.")
    mocker.patch.object(ServiceHandler, "dispatch_service", side_effect=refused)
    mocker.patch.object(socket, "getaddrinfo", side_effect=refused)


def start(setup, **arguments: Any) -> dict[str, Any]:
    return testing.test_agent(setup.ctx, setup.agent.id, **arguments)


def read(setup, uuid: str, **arguments: Any) -> dict[str, Any]:
    return testing.get_agent_conversation(
        setup.ctx, setup.agent.id, UUID(uuid), **arguments
    )


def answer(started: dict[str, Any]) -> None:
    conversation = AgentConversation.objects.get(uuid=started["conversation_uuid"])
    run_reply(ChatRun.objects.get(chat_id=conversation.id, status="queued"))


@pytest.mark.django_db
@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"prompt": "Hi", "trigger_id": 1},
        {"channel_id": 1, "conversation_uuid": uuid4(), "prompt": "Hi"},
        {"event": {}, "prompt": "Hi"},
    ],
)
def test_a_test_starts_from_one_thing(agent_setup, arguments):
    with pytest.raises(ToolInputError, match="Give"):
        start(agent_setup, **arguments)


@pytest.mark.django_db
def test_a_held_call_is_shown_in_full_and_nothing_ran(row_agent, mocker):
    name = "x" * 5_000
    call = tool_call(
        "create_rows",
        "call_write",
        table_id=row_agent.setup.table.id,
        rows=[{"Name": name}],
    )
    respond(mocker, ({0: call},))

    started = start(row_agent.setup, trigger_id=row_agent.trigger_id)
    assert read(row_agent.setup, started["conversation_uuid"])["status"] == "running"
    answer(started)

    result = read(row_agent.setup, started["conversation_uuid"])
    assert (result["status"], result["origin"], result["is_test"]) == (
        "waiting",
        "trigger",
        True,
    )
    opening, reply = result["messages"]
    assert opening == {"role": "trigger", "text": started["message"]}
    [held] = reply["held_calls"]
    assert (held["tool"], held["held_by_test"]) == ("create_rows", True)
    assert name in json.dumps(held["input"])
    assert reply["steps"] == [{"tool": "create_rows", "status": "waiting"}]
    assert row_agent.rows.count() == 1


@pytest.mark.django_db
def test_a_held_action_keeps_its_fixed_values_hidden(agent_setup, mocker):
    action = agent_setup.add_action(**HTTP_ACTION)
    respond(mocker, ({0: tool_call(action["name"], "call", company="Acme")},))

    started = start(agent_setup, prompt="Find Acme")
    answer(started)

    result = read(agent_setup, started["conversation_uuid"])
    [held] = result["messages"][-1]["held_calls"]
    assert held["input"]["values"]["headers"] == {
        "Authorization": HIDDEN_VALUE,
        "X-Company": "Acme",
    }
    assert "CANARY" not in json.dumps(result)


@pytest.mark.django_db
def test_a_channel_test_is_continued_as_its_visitor(
    agent_setup, data_fixture, channel_type
):
    channel = data_fixture.create_agent_channel(agent=agent_setup.agent)
    started = start(agent_setup, channel_id=channel.id, prompt="Hi")
    answer(started)
    uuid = UUID(started["conversation_uuid"])

    continued = start(agent_setup, conversation_uuid=uuid, prompt="And now?")
    answer(continued)

    result = read(agent_setup, started["conversation_uuid"], limit=3)
    assert (result["origin"], result["title"]) == ("channel", "Test: Hi")
    assert [message["role"] for message in result["messages"]] == [
        "assistant",
        "visitor",
        "assistant",
    ]
    assert result["messages"][1]["text"] == continued["message"] == "And now?"
    assert result["has_more"] is True


@pytest.mark.django_db
def test_a_long_conversation_is_cut_and_says_so(agent_setup, data_fixture):
    conversation = data_fixture.create_agent_conversation(
        user=agent_setup.ctx.user, agent=agent_setup.agent
    )
    step = {"id": "1", "tool": "list_rows", "status": "done"}
    inputs = {"values": {"table": "Orders", "query": "q" * 5_000}}
    for _ in range(10):
        data_fixture.create_agent_message(
            conversation=conversation,
            role=AgentMessage.Role.ASSISTANT,
            status="completed",
            content="a" * 20_000,
            steps=[{**step, "input": inputs}] * 30,
        )

    result = read(agent_setup, str(conversation.uuid))

    assert len(json.dumps(result, ensure_ascii=False)) < 60_000
    assert result["has_more"] is True
    newest = result["messages"][-1]
    assert newest["truncated"] is True
    assert newest["text"].endswith("a…")
    assert newest["steps"][-1]["input"]["truncated"] is True
    assert newest["steps"][-1]["input"]["values"]["table"] == "Orders"


@pytest.mark.django_db
@pytest.mark.parametrize("text", ["Done.", '"' * 9_900])
def test_a_reply_full_of_errors_keeps_its_newest_steps(agent_setup, data_fixture, text):
    conversation = data_fixture.create_agent_conversation(
        user=agent_setup.ctx.user, agent=agent_setup.agent
    )
    error = {"item": 1, "code": "failed", "message": '"' * 1_000}
    step = {"tool": "update_rows", "status": "done", "item_errors": [error] * 20}
    data_fixture.create_agent_message(
        conversation=conversation,
        role=AgentMessage.Role.ASSISTANT,
        status="completed",
        content=text,
        steps=[
            *[{**step, "id": str(i), "error_message": '"' * 1_000} for i in range(14)],
            {**step, "id": "14", "item_errors": [{**error, "message": "No row 1"}]},
        ],
    )

    result = read(agent_setup, str(conversation.uuid))

    [reply] = result["messages"]
    assert (reply["truncated"], result["has_more"]) == (True, False)
    assert 1 < len(reply["steps"]) < 15
    assert reply["steps"][-1]["item_errors"] == [{**error, "message": "No row 1"}]
    assert reply["steps"][-2]["truncated"] is True
    assert len(json.dumps(result, ensure_ascii=False)) < 50_000


@pytest.mark.django_db
def test_a_step_shows_its_error_or_what_was_decided(agent_setup, data_fixture):
    error = {"error_code": "permission_denied", "error_message": "Not allowed."}
    failed = {"tool": "update_rows", "status": "failed", **error}
    reply = data_fixture.create_agent_message(
        user=agent_setup.ctx.user,
        agent=agent_setup.agent,
        role=AgentMessage.Role.ASSISTANT,
        status="waiting",
        steps=[
            {"id": "0", **failed, "facts": {}},
            *(
                {"id": id, "tool": "send", "status": "waiting", "input": {"values": {}}}
                for id in ("1", "2")
            ),
        ],
    )
    for id, status in (("1", "approved"), ("2", "pending")):
        data_fixture.create_agent_tool_approval(
            reply=reply, step_id=id, status=status, tool_name="send"
        )

    [message] = read(agent_setup, str(reply.conversation.uuid))["messages"]

    assert message["steps"] == [
        failed,
        {"tool": "send", "status": "approved", "input": {"values": {}}},
        {"tool": "send", "status": "waiting"},
    ]
    assert len(message["held_calls"]) == 1


@pytest.mark.django_db
def test_conversations_are_listed_by_origin_and_only_if_visible(
    agent_setup, data_fixture, channel_type
):
    agent, user = agent_setup.agent, agent_setup.ctx.user
    other = data_fixture.create_user(workspace=agent.workspace, first_name="Zelda")
    own = data_fixture.create_agent_conversation(user=user, agent=agent, pinned=True)
    data_fixture.create_agent_conversation(user=other, agent=agent)
    fired = data_fixture.create_shared_agent_conversation(agent=agent)
    channel = data_fixture.create_agent_channel(agent=agent)
    visited = data_fixture.create_channel_conversation(channel=channel)
    shared = data_fixture.create_agent_conversation(
        user=other, agent=agent, shared=True
    )
    data_fixture.create_agent_tool_approval(conversation=fired)

    def listed(**filters: Any) -> list[str]:
        result = testing.list_agent_conversations(agent_setup.ctx, agent.id, **filters)
        assert "Zelda" not in json.dumps(result)
        return [item["conversation_uuid"] for item in result["conversations"]]

    # Newest first, also when an older one is pinned.
    assert listed() == [str(c.uuid) for c in (shared, visited, fired, own)]
    assert listed(origin="person") == [str(shared.uuid), str(own.uuid)]
    assert listed(origin="trigger") == [str(fired.uuid)]
    assert listed(origin="channel") == [str(visited.uuid)]
    assert listed(only_waiting=True) == [str(fired.uuid)]

    page = testing.list_agent_conversations(agent_setup.ctx, agent.id, limit=3)
    assert page["has_more"] is True
    assert page["conversations"][2] == {
        "conversation_uuid": str(fired.uuid),
        "title": fired.title,
        "origin": "trigger",
        "is_test": False,
        "updated_on": fired.updated_on.isoformat(),
        "waiting_for_approval": True,
    }


# --- Previews -----------------------------------------------------------------


def preview(setup, action: dict[str, Any], **inputs: Any) -> dict[str, Any]:
    return testing.preview_agent_action(
        setup.ctx, setup.agent.id, action["action_id"], inputs
    )


@pytest.mark.django_db
def test_a_preview_hides_fixed_values(agent_setup, no_effects):
    action = agent_setup.add_action(**HTTP_ACTION)

    result = preview(agent_setup, action, company="Acme")

    assert result["missing"] == {}
    assert result["values"]["headers"]["X-Company"] == "Acme"
    assert "CANARY" not in json.dumps(result)
    assert "secret-path" not in json.dumps(result)


# The inputs of a call of each type, and a part of what its preview shows.
PREVIEWS = {
    "smtp_email": (
        {"to_email": "ada@example.com", "subject": "Hi", "body": "Hello"},
        {"to_emails": ["ada@example.com"], "subject": "Hi", "body": "Hello"},
    ),
    "http_request": ({"body": "{}"}, {"http_method": "POST", "body_content": "{}"}),
    "slack_write_message": ({"text": "Hello"}, {"text": "Hello"}),
    "local_baserow_create_row": ({}, {"table": "Orders", "fields": {}}),
    "local_baserow_update_row": ({"row_id": 1}, {"row_id": 1}),
    "local_baserow_delete_row": ({"row_id": 1}, {"row_id": [1]}),
    "local_baserow_get_row": ({"row_id": 1}, {"row_id": 1}),
    "local_baserow_list_rows": ({"search": "Ada"}, {"inputs": {"search": "Ada"}}),
    "local_baserow_aggregate_rows": ({}, {"aggregation_type": "count"}),
}


@pytest.fixture
def ready_values(agent_setup, data_fixture, settings) -> dict[str, dict[str, Any]]:
    """What an action of each type needs to be ready, by type."""

    settings.EMAIL_SMTP = "smtp.example.com"
    smtp = data_fixture.create_smtp_integration(application=agent_setup.agent)
    bot = data_fixture.create_slack_bot_integration(application=agent_setup.agent)
    table = {"table_id": agent_setup.table.id}
    field_id = agent_setup.table.field_set.first().id
    return {
        **{name: {"service": table} for name in PREVIEWS if "baserow" in name},
        "local_baserow_aggregate_rows": {
            "service": {**table, "field_id": field_id, "aggregation_type": "count"}
        },
        "http_request": {"service": {"url": "https://api.example.com"}},
        "slack_write_message": {
            "integration_id": bot.id,
            "service": {"channel": "general"},
        },
        "smtp_email": {
            "integration_id": smtp.id,
            "service": {
                "use_instance_smtp_settings": False,
                "from_email": "sender@example.com",
            },
        },
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "type_name",
    # Semantic search needs a vector database: its own tests preview it.
    sorted(
        {*agent_action_type_registry.get_types()} - {"local_baserow_semantic_search"}
    ),
)
def test_a_preview_of_any_type_does_nothing(
    agent_setup, no_effects, mailoutbox, ready_values, type_name
):
    inputs, shown = PREVIEWS[type_name]
    rows = agent_setup.table.get_model().objects
    row = rows.create()
    action = agent_setup.add_action(type_name, **ready_values[type_name])
    assert action["missing"] == {}

    result = preview(agent_setup, action, **inputs)

    assert {name: result["values"][name] for name in shown} == shown
    assert mailoutbox == []
    assert list(rows.values_list("id", flat=True)) == [row.id]


@pytest.mark.django_db
def test_a_preview_of_an_incomplete_action_says_what_is_missing(agent_setup):
    action = agent_setup.add_action("http_request")
    assert preview(agent_setup, action, body="{}") == {
        "values": {},
        "missing": {"url": "required"},
    }


@pytest.mark.django_db
def test_a_long_preview_is_cut_and_says_so(agent_setup):
    action = agent_setup.add_action(**HTTP_ACTION)
    result = preview(agent_setup, action, company="a" * 50_000)
    assert result["truncated"] is True
    assert len(json.dumps(result)) < 25_000


@pytest.mark.django_db
@pytest.mark.parametrize(
    "inputs, match",
    [
        ({"firm": "Acme"}, "keys here are: company"),
        ({"company": "a\nb"}, "line break"),
    ],
)
def test_a_preview_refuses_inputs_a_call_would(agent_setup, inputs, match):
    action = agent_setup.add_action(**HTTP_ACTION)
    with pytest.raises(ToolInputError, match=match):
        preview(agent_setup, action, **inputs)


@pytest.mark.django_db
def test_a_preview_explains_a_formula_that_cannot_be_resolved(agent_setup):
    day = {"formula": "day(get('tool_input.company'))"}
    service = {**HTTP_ACTION["service"], "headers": [{"key": "X-Day", "value": day}]}
    action = agent_setup.add_action(**{**HTTP_ACTION, "service": service})
    with pytest.raises(ToolInputError, match="action inputs are invalid"):
        preview(agent_setup, action, company="Acme")


@pytest.mark.django_db
def test_a_refusal_names_the_lowest_role_that_may_do_it(row_agent, mocker):
    setup = row_agent.setup
    action = setup.add_action(**HTTP_ACTION)
    deny(mocker, ReadAgentConfigurationOperationType)
    with pytest.raises(ToolInputError, match="Refused.*Builder role"):
        preview(setup, action, company="Acme")
    with pytest.raises(ToolInputError, match="Refused.*Builder role"):
        start(setup, trigger_id=row_agent.trigger_id)

    deny(mocker, CreateAgentConversationOperationType)
    with pytest.raises(ToolInputError, match="Refused.*Editor role"):
        start(setup, prompt="Hi")


# --- Refusals -----------------------------------------------------------------


@pytest.mark.parametrize(
    "refusal, says",
    [
        (AgentTestEventNotMatching(), "wouldn't start the trigger"),
        (AgentTestNoAccess(), "The user can't read"),
        (AgentTriggerNoAccess(), "The Agent's identity can't read"),
        (SampleEventUnavailable("The table has no rows yet."), "has no rows yet"),
        (AgentConversationDoesNotExist(), "no such conversation"),
        (AgentConversationWaitingForApproval(), "waits for a decision"),
        (AgentChannelTypeNotAvailable(), "type of channel"),
        (AgentTriggerTypeNotAvailable("periodic"), "can't use.* periodic"),
        (type("Subclass", (AgentNotReady,), {})(), "isn't ready"),
        (AgentTriggerDoesNotExist(), "no such trigger"),
        (AgentChannelDoesNotExist(), "no such channel"),
        (AgentActionDoesNotExist(), "no such action"),
        (ChatRunAlreadyActive(uuid4()), "still replying"),
        (ChatRunLimitReached(), "as many replies"),
    ],
)
def test_a_refusal_says_what_to_do(refusal, says):
    with pytest.raises(ToolInputError, match=says) as refused:
        with readable_errors():
            raise refusal
    assert refused.value.hint


@pytest.mark.django_db
def test_an_unknown_event_field_names_the_ones_there_are(row_agent):
    with pytest.raises(ToolInputError, match="rows.*row_ids") as refused:
        start(row_agent.setup, trigger_id=row_agent.trigger_id, event={"rows": [1]})
    assert "documentation" not in str(refused.value)
    assert not row_agent.setup.agent.conversations.exists()
