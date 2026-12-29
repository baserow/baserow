"""What a tool can't change while a trigger of the Agent is on."""

from typing import Any

import pytest

from baserow.contrib.agent.models import AgentAction, AgentApplication, AgentTrigger
from baserow.contrib.integrations.mcp.models import MCPServerTool
from baserow.core.tools.errors import ToolInputError
from baserow.core.trash.handler import TrashHandler

TRIGGER = "A trigger starts this Agent by itself"
FREE = {"enabled": True, "ask_first": False}
ROW_READS = ["list_tables", "list_table_rows"]
NEW_ACTION = {"type": "http_request", "name": "new"}


@pytest.fixture
def busy_agent(agent_setup, data_fixture):
    """An Agent with a tool, actions and a connected app, and nothing live yet."""

    agent_setup.apply(grant_tools=["list_databases", "list_tables"])
    agent_setup.add_server(free=FREE)
    agent_setup.reads = agent_setup.add_action(
        "local_baserow_list_rows",
        name="find",
        service={"table_id": agent_setup.table.id},
    )
    agent_setup.asks = agent_setup.add_action(
        "http_request", name="send", service={"url": "https://api.example.com"}
    )
    # It is on, but can't be called until it has an address.
    agent_setup.incomplete = agent_setup.add_action("http_request", name="call")
    incomplete = AgentAction.objects.filter(id=agent_setup.incomplete["action_id"])
    incomplete.update(enabled=True)
    agent_setup.other_table = data_fixture.create_database_table(
        database=agent_setup.table.database
    )
    agent_setup.other_identity = data_fixture.create_identity(
        workspace=agent_setup.ctx.workspace
    )
    assert agent_setup.reads["enabled"] is True
    assert agent_setup.asks["enabled"] is True
    return agent_setup


def _change_action(action: dict[str, Any], **change: Any) -> dict[str, Any]:
    return {"update_actions": [{"action_id": action["action_id"], **change}]}


def _read_other_table(tools: Any, **change: Any) -> dict[str, Any]:
    service = {"table_id": tools.other_table.id}
    return _change_action(tools.reads, service=service, **change)


def _turn_action_on(tools: Any) -> dict[str, Any]:
    AgentAction.objects.filter(id=tools.reads["action_id"]).update(enabled=False)
    return _change_action(tools.reads, enabled=True)


def _complete(tools: Any, **change: Any) -> dict[str, Any]:
    service = {"url": "https://api.example.com"}
    return _change_action(tools.incomplete, service=service, **change)


# What the model reads of an action steers it as its instructions do.
ACTION_TEXTS = [
    ('add the action "new"', lambda tools: {"add_actions": [NEW_ACTION]}),
    ('turn on the action "find"', _turn_action_on),
    *(
        (
            'change the name, description or inputs of the action "send"',
            lambda tools, change=change: _change_action(tools.asks, **change),
        )
        for change in (
            {"name": "post"},
            {"description": "New"},
            {"inputs": [{"name": "body", "description": "New"}]},
        )
    ),
]
UNWATCHED = [
    ("another identity", lambda t: {"run_as_identity_id": t.other_identity.id}),
    ('new identity "Bot"', lambda tools: {"new_identity": {"name": "Bot"}}),
    ("change its instructions", lambda tools: {"instructions": "New"}),
    ("search the web", lambda tools: {"web_search_enabled": True}),
]


@pytest.mark.django_db
@pytest.mark.parametrize("refusal, get_change", UNWATCHED)
def test_a_live_trigger_refuses_what_nobody_would_check(
    busy_agent, refusal, get_change
):
    change = get_change(busy_agent)
    trigger = busy_agent.add_live_trigger(interval="DAY")
    before = busy_agent.read()

    with pytest.raises(ToolInputError, match=f"{TRIGGER}.*{refusal}") as refused:
        busy_agent.apply(**change)

    assert "turn_off_triggers" in refused.value.hint
    assert busy_agent.read() == before
    result = busy_agent.apply(**change, turn_off_triggers=[trigger.id])
    assert [t["trigger_id"] for t in result["triggers_turned_off"]] == [trigger.id]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "get_change",
    [
        lambda tools: {"grant_tools": ROW_READS},
        _complete,
        _read_other_table,
        lambda tools: {"name": "New"},
        lambda tools: {"suggested_messages": ["Hi"]},
    ],
)
def test_a_live_trigger_only_refuses_what_steers_the_agent(busy_agent, get_change):
    change = get_change(busy_agent)
    busy_agent.add_live_trigger(interval="DAY")

    result = busy_agent.apply(**change)

    assert (result["changed"], result["triggers_turned_off"]) == (True, [])


@pytest.mark.django_db
@pytest.mark.parametrize("refusal, get_change", ACTION_TEXTS)
def test_a_live_trigger_refuses_other_action_texts_as_other_instructions(
    busy_agent, refusal, get_change
):
    change = get_change(busy_agent)
    trigger = busy_agent.add_live_trigger(interval="DAY")

    with pytest.raises(ToolInputError, match=f"{TRIGGER}.*{refusal}, as it"):
        busy_agent.apply(**change)

    # Without it, the Agent does nothing unasked.
    MCPServerTool.objects.update(enabled=False)
    result = busy_agent.apply(**change)
    assert (result["changed"], result["triggers_turned_off"]) == (True, [])
    trigger.refresh_from_db()
    assert trigger.enabled is True


@pytest.mark.django_db
def test_an_action_that_ends_up_off_can_get_other_texts(busy_agent):
    busy_agent.add_live_trigger(interval="DAY")

    added = busy_agent.add_action("http_request", name="new", enabled=False)
    changed = busy_agent.change_action(
        busy_agent.asks, description="New", enabled=False
    )

    assert added["enabled"] is False
    assert (changed["changed"], changed["triggers_turned_off"]) == (True, [])


@pytest.mark.django_db
def test_a_deleted_item_is_no_longer_live(busy_agent):
    item = busy_agent.add_live_trigger(interval="DAY")

    identity_id = busy_agent.other_identity.id
    busy_agent.apply(run_as_identity_id=identity_id, remove_triggers=[item.id])

    agent = AgentApplication.objects.get(id=busy_agent.agent.id)
    assert agent.run_as_subject_id == identity_id


@pytest.mark.django_db
@pytest.mark.parametrize(
    "change, message",
    [
        ({"grant_tools": ["list_tables", "nope"]}, "don't exist: nope"),
        ({"add_actions": [{"type": "nope", "name": "x"}]}, "no action type named nope"),
        ({"run_as_identity_id": 999999}, "identity to run as does not exist"),
    ],
)
def test_what_doesnt_exist_is_said_before_the_refusal(busy_agent, change, message):
    busy_agent.add_live_trigger(interval="DAY")

    with pytest.raises(ToolInputError, match=message):
        busy_agent.apply(**change)

    assert AgentTrigger.objects.get().enabled is True


@pytest.mark.django_db
@pytest.mark.parametrize("kind", ["trigger", "action"])
def test_a_live_item_that_is_deleted_comes_back_turned_off(busy_agent, kind):
    item = {
        "trigger": lambda: busy_agent.add_live_trigger(interval="DAY"),
        "action": busy_agent.add_free_action,
    }[kind]()
    type(item).objects.filter(id=item.id).update(enabled=True)

    result = busy_agent.apply(**{f"remove_{kind}s": [item.id]})

    [stays] = result["revert"]["cannot_undo"]
    assert "it comes back turned off" in stays
    TrashHandler.restore_item(busy_agent.ctx.user, f"agent_{kind}", item.id)
    item.refresh_from_db()
    assert (item.trashed, item.enabled) == (False, False)
