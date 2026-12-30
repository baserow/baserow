from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext

import pytest

from baserow.contrib.agent.models import AgentAllowedTool, AgentApplication
from baserow.contrib.agent.tools.agents import apply_agent_setup, get_agent, list_agents
from baserow.contrib.agent.tools.types import AgentSetup
from baserow.core.exceptions import PermissionException
from baserow.core.models import User, UserProfile
from baserow.core.tools.errors import ToolInputError

ACTION_TYPES = (
    "smtp_email",
    "http_request",
    "slack_write_message",
    "local_baserow_list_rows",
)


@pytest.fixture
def add_agent(agent_setup, configured_agent, data_fixture, channel_type):
    """Adds an Agent that has something of everything list_agents returns."""

    workspace = agent_setup.ctx.workspace

    def add():
        identity = data_fixture.create_identity(workspace=workspace, name="Helper")
        agent = configured_agent(
            workspace=workspace,
            run_as_subject_type="auth.User",
            run_as_subject_id=identity.id,
        )
        AgentAllowedTool.objects.create(agent=agent, name="list_tables")
        for enabled in (True, False):
            data_fixture.create_agent_trigger(agent=agent, enabled=enabled)
        for action_type in ACTION_TYPES:
            data_fixture.create_agent_action(agent=agent, action_type=action_type)
        data_fixture.create_agent_channel(agent=agent)
        return agent

    return add


@pytest.mark.django_db
def test_an_agent_is_listed_with_what_tells_it_apart(
    agent_setup, add_agent, data_fixture
):
    agent = add_agent()
    data_fixture.create_agent_trigger(agent=agent, trashed=True)
    data_fixture.create_agent_action(agent=agent, trashed=True)
    data_fixture.create_agent_channel(agent=agent, trashed=True)

    listed = {a["agent_id"]: a for a in list_agents(agent_setup.ctx)["agents"]}

    assert listed.keys() == {agent_setup.agent.id, agent.id}
    [channel] = agent.channels.all()
    assert listed[agent.id] == {
        "agent_id": agent.id,
        "name": agent.name,
        "readiness": "ready",
        "run_as": {
            "identity_id": agent.run_as_subject_id,
            "name": "Helper",
            "role": "MEMBER",
            "available": True,
        },
        "allowed_tools": ["list_tables"],
        "triggers": [
            {"trigger_id": trigger.id, "type": "periodic", "enabled": trigger.enabled}
            for trigger in agent.triggers.all()
        ],
        "actions": [action.name for action in agent.actions.all()],
        "channels": [{"channel_id": channel.id, "type": "base", "enabled": True}],
    }
    assert len(listed[agent.id]["actions"]) == len(ACTION_TYPES)


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["trashed", "deactivated", "gone", "unset"])
def test_an_identity_that_cant_be_used_is_listed_as_get_agent_shows_it(
    agent_setup, add_agent, state
):
    agent = add_agent()
    identity = User.objects_and_identities.filter(id=agent.run_as_subject_id)
    if state == "trashed":
        UserProfile.objects.filter(user__in=identity).update(trashed=True)
    elif state == "deactivated":
        identity.update(is_active=False)
    else:
        saved_id = 999999 if state == "gone" else None
        AgentApplication.objects.filter(id=agent.id).update(run_as_subject_id=saved_id)

    [_, listed] = list_agents(agent_setup.ctx)["agents"]

    shown = get_agent(agent_setup.ctx, agent.id)
    assert listed["run_as"] == shown["run_as"]
    assert listed["run_as"] is None or listed["run_as"]["available"] is False
    assert listed["allowed_tools"] == shown["allowed_tools"]


@pytest.mark.django_db
def test_listing_more_agents_takes_no_more_queries(agent_setup, add_agent):
    def count_queries() -> int:
        with CaptureQueriesContext(connection) as queries:
            list_agents(agent_setup.ctx)
        return len(queries)

    add_agent()
    # The first call also fills the content type cache.
    count_queries()
    with_one = count_queries()
    for _ in range(3):
        add_agent()

    assert count_queries() == with_one
    UserProfile.objects.filter(user_type="identity").update(trashed=True)
    assert count_queries() <= with_one


@pytest.mark.django_db
def test_a_change_whose_result_cant_be_read_is_not_saved(agent_setup, monkeypatch):
    before = agent_setup.read()

    def fail(*args: Any) -> None:
        raise PermissionException()

    monkeypatch.setattr("baserow.contrib.agent.tools.agents.get_revert", fail)
    with pytest.raises(ToolInputError, match="Nothing was changed"):
        agent_setup.apply(name="New")

    assert agent_setup.read() == before


@pytest.mark.django_db
def test_a_new_identity_can_do_what_the_actions_of_the_same_call_need(agent_setup):
    service = {"table_id": agent_setup.table.id}
    action = {"type": "local_baserow_create_row", "name": "add", "service": service}
    setup = AgentSetup(
        name="Orders", new_identity={"name": "Reader"}, add_actions=[action]
    )

    result = apply_agent_setup(agent_setup.ctx, setup)

    assert result["setup"]["run_as"]["role"] == "MEMBER"
    [added] = result["setup"]["actions"]
    assert (added["enabled"], added["missing"]) == (True, {})
