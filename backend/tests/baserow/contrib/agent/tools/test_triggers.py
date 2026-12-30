import pytest

from baserow.contrib.agent.models import AgentTrigger
from baserow.contrib.agent.tools.agents import list_agents
from baserow.contrib.agent.triggers.registries import (
    AgentTriggerType,
    agent_trigger_type_registry,
)
from baserow.contrib.integrations.core.models import CorePeriodicService
from baserow.core.tools.errors import ToolInputError
from baserow.core.trash.handler import TrashHandler


@pytest.mark.django_db
@pytest.mark.parametrize("real_change", [False, True])
def test_new_instructions_wait_until_no_trigger_starts_an_agent_that_opens_pages(
    agent_setup, real_change
):
    trigger = agent_setup.add_live_trigger(interval="DAY", hour=9)
    type(agent_setup.agent).objects.filter(id=agent_setup.agent.id).update(
        web_fetch_enabled=True
    )
    setup = {
        "instructions": "Read the news.",
        "update_triggers": [
            {"trigger_id": trigger.id, "service": {"hour": 10 if real_change else 9}}
        ],
    }

    if real_change:
        agent_setup.apply(**setup)
    else:
        with pytest.raises(ToolInputError, match="change its instructions"):
            agent_setup.apply(**setup)

    after = agent_setup.read()
    assert (after["instructions"] == "Read the news.") is real_change
    assert after["triggers"][0]["enabled"] is not real_change


@pytest.mark.django_db
def test_a_revert_is_refused_for_what_is_gone_and_applies_without_it(
    agent_setup, data_fixture
):
    gone = data_fixture.create_database_table(database=agent_setup.table.database)
    trigger = agent_setup.add_live_trigger(
        "local_baserow_rows_created", table_id=gone.id
    )
    ctx = agent_setup.ctx
    TrashHandler.trash(ctx.user, ctx.workspace, gone.database, gone)

    revert = agent_setup.apply(
        update_triggers=[
            {
                "trigger_id": trigger.id,
                "name": "New",
                "service": {"table_id": agent_setup.table.id},
            }
        ]
    )["revert"]

    with pytest.raises(ToolInputError, match="table"):
        agent_setup.apply(**revert["setup"])
    [change] = revert["setup"]["update_triggers"]
    del change["service"]
    agent_setup.apply(**revert["setup"])
    assert agent_setup.read()["triggers"][0]["name"] == ""


@pytest.mark.django_db
def test_a_trigger_cant_lose_the_value_it_starts_by(agent_setup):
    trigger = agent_setup.add_live_trigger(interval="DAY")
    empty = {"trigger_id": trigger.id, "service": {"interval": None}}

    with pytest.raises(ToolInputError, match="needs interval"):
        agent_setup.apply(update_triggers=[empty])

    CorePeriodicService.objects.update(interval=None)
    assert agent_setup.apply(update_triggers=[empty])["changed"] is False


@pytest.mark.django_db
def test_a_trigger_of_a_type_agents_dont_offer_is_read_without_its_values(
    agent_setup, data_fixture
):
    trigger = data_fixture.create_agent_trigger(
        agent=agent_setup.agent, service=data_fixture.create_core_http_request_service()
    )

    [listed] = list_agents(agent_setup.ctx)["agents"]
    assert [t["trigger_id"] for t in listed["triggers"]] == [trigger.id]
    assert agent_setup.read()["triggers"][0]["service"] == {}
    agent_setup.apply(remove_triggers=[trigger.id])
    assert AgentTrigger.objects.filter(agent=agent_setup.agent).count() == 0


@pytest.mark.django_db
def test_a_table_of_another_workspace_is_answered_as_not_found(
    agent_setup, data_fixture
):
    table = data_fixture.create_database_table()

    with pytest.raises(ToolInputError, match="Not found"):
        agent_setup.apply(
            add_triggers=[
                {
                    "type": "local_baserow_rows_created",
                    "service": {"table_id": table.id},
                }
            ]
        )


@pytest.mark.django_db
def test_a_trigger_type_names_the_fields_it_cant_start_without(
    agent_setup, monkeypatch
):
    class FieldsUpdatedTriggerType(AgentTriggerType):
        type = "local_baserow_fields_updated"
        needed_service_fields = ("field_ids",)

    monkeypatch.setattr(
        "baserow.contrib.agent.tools.options.AGENT_TRIGGER_TYPES_ENABLED",
        [FieldsUpdatedTriggerType.type],
    )
    monkeypatch.setitem(
        agent_trigger_type_registry.registry,
        FieldsUpdatedTriggerType.type,
        FieldsUpdatedTriggerType(),
    )
    service = {"table_id": agent_setup.table.id, "field_ids": None}

    with pytest.raises(ToolInputError, match="needs field_ids"):
        agent_setup.apply(
            add_triggers=[{"type": FieldsUpdatedTriggerType.type, "service": service}]
        )
