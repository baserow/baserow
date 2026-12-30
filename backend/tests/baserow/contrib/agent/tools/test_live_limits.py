"""What a tool can't change while a trigger or a channel of the Agent is on."""

from typing import Any

import pytest

from baserow.contrib.agent.models import AgentAction, AgentApplication, AgentChannel
from baserow.core.tools.errors import ToolInputError
from baserow.core.trash.handler import TrashHandler

VISITORS = "Visitors outside the workspace use this Agent"
TRIGGER = "A trigger starts this Agent by itself"
FREE = {"enabled": True, "ask_first": False}
ROW_READS = ["list_tables", "list_table_rows"]
NEW_ACTION = {"type": "http_request", "name": "new"}


@pytest.fixture
def busy_agent(agent_setup, data_fixture, channel_type):
    """An Agent with a tool, actions and a connected app, and nothing live yet."""

    agent_setup.apply(grant_tools=["list_databases", "list_tables"])
    agent_setup.server = agent_setup.add_server(search={}, free=FREE)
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


def _switch(tools: Any, **switches: list[str]) -> dict[str, Any]:
    return {"connected_tools": [{"server_id": tools.server.id, **switches}]}


def _complete(tools: Any, **change: Any) -> dict[str, Any]:
    service = {"url": "https://api.example.com"}
    return _change_action(tools.incomplete, service=service, **change)


NEW_REACH = [
    ("tools list_table_rows", lambda tools: {"grant_tools": ROW_READS}),
    ('complete the action "call"', _complete),
    ('change what is read by the action "find"', _read_other_table),
    (
        'turn on search, free of the connected app "Docs"',
        lambda tools: _switch(tools, turn_on=["search", "free"]),
    ),
]
SHOWN_TO_VISITORS = [
    ("rename it", lambda tools: {"name": "New"}),
    ("change its suggested messages", lambda t: {"suggested_messages": ["Hi"]}),
]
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
@pytest.mark.parametrize(
    "refusal, get_change",
    [*NEW_REACH, *SHOWN_TO_VISITORS, *ACTION_TEXTS, *UNWATCHED],
)
def test_a_live_channel_refuses_what_would_reach_its_visitors(
    busy_agent, refusal, get_change
):
    change = get_change(busy_agent)
    # Without it, the Agent does nothing unasked, which doesn't matter here.
    busy_agent.apply(**_switch(busy_agent, turn_off=["free"]))
    channel = busy_agent.add_live_channel()
    before = busy_agent.read()

    with pytest.raises(ToolInputError, match=f"{VISITORS}.*{refusal}") as refused:
        busy_agent.apply(**change)

    assert "turn_off_channels" in refused.value.hint
    assert TRIGGER not in str(refused.value)
    assert "turn_off_triggers" not in refused.value.hint
    assert busy_agent.read() == before
    result = busy_agent.apply(**change, turn_off_channels=[channel.id])
    assert [c["channel_id"] for c in result["channels_turned_off"]] == [channel.id]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "get_change", [change for _, change in [*NEW_REACH, *SHOWN_TO_VISITORS]]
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
    busy_agent.apply(**_switch(busy_agent, turn_off=["free"]))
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
def test_a_live_channel_lets_through_what_gives_its_visitors_no_more(busy_agent):
    busy_agent.add_live_channel()
    read = busy_agent.read()

    unchanged = busy_agent.apply(
        grant_tools=read["allowed_tools"],
        run_as_identity_id=read["run_as"]["identity_id"],
        instructions=read["instructions"],
        name=read["name"],
        suggested_messages=read["suggested_messages"],
        **_change_action(busy_agent.reads, service=read["actions"][0]["service"]),
        **_switch(busy_agent, turn_off=["search"]),
    )
    assert unchanged["changed"] is False

    for change in (
        {"reasoning_effort": "low", "web_search_enabled": False},
        {"revoke_tools": ["list_tables"]},
        _change_action(busy_agent.asks, service={"http_method": "PUT"}),
        _complete(busy_agent, enabled=False),
        _change_action(busy_agent.reads, description="New", enabled=False),
        _read_other_table(busy_agent, enabled=False),
        {"remove_actions": [busy_agent.reads["action_id"]]},
    ):
        result = busy_agent.apply(**change)
        assert (result["changed"], result["channels_turned_off"]) == (True, [])


@pytest.mark.django_db
def test_a_read_only_action_that_asks_first_can_read_something_else(busy_agent):
    AgentAction.objects.filter(id=busy_agent.reads["action_id"]).update(ask_first=True)
    busy_agent.add_live_channel()

    reads = busy_agent.apply(**_read_other_table(busy_agent))["setup"]["actions"][0]

    assert reads["ask_first"] is True
    assert reads["service"]["table_id"] == busy_agent.other_table.id


@pytest.mark.django_db
def test_an_error_names_only_what_has_to_be_turned_off(busy_agent):
    trigger = busy_agent.add_live_trigger(interval="DAY")
    channel = busy_agent.add_live_channel()
    change = {"run_as_identity_id": busy_agent.other_identity.id}
    off = {"turn_off_triggers": [trigger.id], "turn_off_channels": [channel.id]}

    def refuse(**setup: Any) -> tuple[bool, ...]:
        with pytest.raises(ToolInputError) as refused:
            busy_agent.apply(**setup)
        message, hint = str(refused.value), refused.value.hint
        assert message.count("Not applied") == 1
        in_message = (TRIGGER in message, "isitors outside the workspace" in message)
        assert in_message == tuple(name in hint for name in off)
        return in_message

    assert refuse(**change) == (True, True)
    assert refuse(**change, turn_off_triggers=[trigger.id]) == (False, True)
    assert refuse(**change, turn_off_channels=[channel.id]) == (True, False)
    assert refuse(grant_tools=["list_table_rows"]) == (False, True)
    assert busy_agent.apply(**change, **off)["changed"] is True


@pytest.mark.django_db
@pytest.mark.parametrize("way_out", ["remove_channels", "remove_triggers"])
def test_a_deleted_item_is_no_longer_live(busy_agent, way_out):
    if way_out == "remove_channels":
        item = busy_agent.add_live_channel()
    else:
        item = busy_agent.add_live_trigger(interval="DAY")

    identity_id = busy_agent.other_identity.id
    busy_agent.apply(run_as_identity_id=identity_id, **{way_out: [item.id]})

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
    busy_agent.add_live_channel()

    with pytest.raises(ToolInputError, match=message):
        busy_agent.apply(**change)

    assert AgentChannel.objects.get().enabled is True


@pytest.mark.django_db
@pytest.mark.parametrize("kind", ["trigger", "action", "channel"])
def test_a_live_item_that_is_deleted_comes_back_turned_off(busy_agent, kind):
    item = {
        "trigger": lambda: busy_agent.add_live_trigger(interval="DAY"),
        "action": busy_agent.add_free_action,
        "channel": busy_agent.add_live_channel,
    }[kind]()
    type(item).objects.filter(id=item.id).update(enabled=True)

    result = busy_agent.apply(**{f"remove_{kind}s": [item.id]})

    [stays] = result["revert"]["cannot_undo"]
    assert "it comes back turned off" in stays
    TrashHandler.restore_item(busy_agent.ctx.user, f"agent_{kind}", item.id)
    item.refresh_from_db()
    assert (item.trashed, item.enabled) == (False, False)
