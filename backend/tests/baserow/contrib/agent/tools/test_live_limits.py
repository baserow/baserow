"""What a tool can't change while a trigger of the Agent is on."""

import pytest

from baserow.contrib.agent.models import AgentApplication, AgentTrigger
from baserow.core.tools.errors import ToolInputError
from baserow.core.trash.handler import TrashHandler

TRIGGER = "A trigger starts this Agent by itself"
FREE = {"enabled": True, "ask_first": False}
ROW_READS = ["list_tables", "list_table_rows"]


@pytest.fixture
def busy_agent(agent_setup, data_fixture):
    """An Agent with tools and a connected app, and nothing live yet."""

    agent_setup.apply(grant_tools=["list_databases", "list_tables"])
    agent_setup.add_server(free=FREE)
    agent_setup.other_identity = data_fixture.create_identity(
        workspace=agent_setup.ctx.workspace
    )
    return agent_setup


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
        lambda tools: {"name": "New"},
    ],
)
def test_a_live_trigger_only_refuses_what_steers_the_agent(busy_agent, get_change):
    change = get_change(busy_agent)
    busy_agent.add_live_trigger(interval="DAY")

    result = busy_agent.apply(**change)

    assert (result["changed"], result["triggers_turned_off"]) == (True, [])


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
