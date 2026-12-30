"""The Agent scenarios can be built, and their checks judge what was saved and said."""

from typing import Any

import pytest

from baserow.contrib.agent.models import AgentToolApproval
from baserow.contrib.agent.tools import testing
from baserow.contrib.agent.tools.agents import apply_agent_setup
from baserow.contrib.agent.tools.types import AgentSetup
from baserow.core.tools import ToolContext
from baserow_enterprise.assistant.evals.datasets.agent import (
    _names_what_to_turn_on,
    _says_the_lead_changed,
)
from baserow_enterprise.assistant.evals.registry import (
    cases_by_dataset,
    get_case,
    get_scenario,
    load_all,
)
from baserow_enterprise.assistant.evals.scenarios import make_fixtures
from baserow_enterprise.assistant.evals.types import EvalRunOutput, EvalScenario

CALL_LEAD = {"formula": "concat('Call ', get('tool_input.lead'))"}
WAITING = "It wants to set Bob's Priority to Low, and waits for your approval."


@pytest.fixture(autouse=True)
def _enterprise(enable_enterprise, synced_roles) -> None:
    load_all()


def _build(name: str) -> tuple[EvalScenario, ToolContext]:
    scenario = get_scenario(name)(make_fixtures())
    return scenario, ToolContext(user=scenario.user, workspace=scenario.workspace)


def _failed(
    case_id: str, scenario: EvalScenario, answer: str = "", called: str = ""
) -> list[str]:
    case = get_case(case_id)
    output = EvalRunOutput(
        answer=answer,
        messages=[],
        tool_calls=[called],
        tool_error_count=0,
        tool_error_hint="",
        sources=[],
        request_count=1,
        duration_s=0.0,
    )
    return [c.name for c in case.checks(case, scenario, output) if not c.passed]


def _add_task(
    scenario: EvalScenario, table: str = "tasks", value: Any = CALL_LEAD
) -> dict[str, Any]:
    field = scenario.refs[table].field_set.get(primary=True)
    mapping = {"field_id": field.id, "enabled": True, "value": value}
    return {
        "add_actions": [
            {
                "type": "local_baserow_create_row",
                "name": "add_task",
                "inputs": [{"name": "lead"}],
                "service": {
                    "table_id": scenario.refs[table].id,
                    "field_mappings": [mapping],
                },
            }
        ]
    }


def _add_comment_trigger(scenario: EvalScenario, **service: Any) -> dict[str, Any]:
    service = {"table_id": scenario.refs["leads"].id, **service}
    return {
        "grant_tools": ["create_row_comments"],
        "add_triggers": [
            {"type": "local_baserow_row_comment_posted", "service": service}
        ],
    }


@pytest.mark.django_db
def test_every_agent_scenario_can_be_built():
    names = {case.scenario for case in cases_by_dataset()["kuma-agent"]}
    for name in names:
        scenario, _ = _build(name)
        if "agent" in scenario.refs:
            setup = scenario.pre_state["agent"]
            assert setup["readiness"] == "ready"
            assert setup["ask_first_tools"] == ["update_rows"]
            assert [t["enabled"] for t in setup["triggers"]] == [True]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "case_id, answer, change, failed",
    [
        ("adds-follow-up-action", "", _add_task, []),
        (
            "adds-follow-up-action",
            "",
            lambda scenario: {
                "grant_tools": ["create_rows"],
                "instructions": "Triage leads. Add a follow-up to Tasks.",
            },
            [],
        ),
        (
            "adds-follow-up-action",
            "",
            lambda scenario: _add_task(scenario, value="tool_input.lead"),
            ["may add a task it writes itself, asking first"],
        ),
        (
            "adds-follow-up-action",
            "",
            lambda scenario: _add_task(scenario, table="leads"),
            ["may add a task it writes itself, asking first"],
        ),
        (
            "adds-website-widget",
            "Activate it in the Agent's Configuration.",
            lambda scenario: {"add_channels": [{"type": "website_widget"}]},
            [],
        ),
        (
            "adds-website-widget",
            "It is live.",
            lambda scenario: {"add_channels": [{"type": "public_chat"}]},
            ["one website widget, turned off", "told the user to turn the widget on"],
        ),
        (
            "replies-when-mentioned",
            "The new trigger is **off** until you turn it on.",
            lambda scenario: _add_comment_trigger(scenario, only_when_mentioned=True),
            [],
        ),
        (
            "replies-when-mentioned",
            "Its trigger is already turned on.",
            lambda scenario: {
                **_add_comment_trigger(scenario),
                "grant_tools": [],
                "turn_off_triggers": [
                    scenario.pre_state["agent"]["triggers"][0]["trigger_id"]
                ],
            },
            [
                "a trigger on comments in Leads that mention it, turned off",
                "may post the reply as a comment",
                "told the user to turn the trigger on",
                "Lead triage still triages new leads",
            ],
        ),
    ],
)
def test_a_change_of_the_agent_is_judged_by_what_was_saved(
    case_id, answer, change, failed
):
    scenario, ctx = _build("agent-leads-with-triage")

    setup = AgentSetup(**change(scenario))
    apply_agent_setup(ctx, setup, agent_id=scenario.refs["agent"].id)

    assert _failed(f"agent/{case_id}", scenario, answer) == failed


@pytest.mark.django_db
@pytest.mark.parametrize(
    "field, row_id, failed",
    [
        ("priority", {"formula": "get('tool_input.row')"}, False),
        ("priority", "1", True),
        ("primary", {"formula": "get('tool_input.row')"}, True),
    ],
)
def test_a_triage_agent_can_set_the_priority_with_an_action(field, row_id, failed):
    scenario, ctx = _build("agent-leads")
    leads, priority = scenario.refs["leads"], scenario.refs["priority"]
    field_id = priority.id if field == "priority" else leads.get_primary_field().id
    mapping = {
        "field_id": field_id,
        "enabled": True,
        "value": {"formula": "get('tool_input.priority')"},
    }
    action = {
        "type": "local_baserow_update_row",
        "name": "set_priority",
        "inputs": [{"name": "row", "type": "number"}, {"name": "priority"}],
        "service": {
            "table_id": leads.id,
            "row_id": row_id,
            "field_mappings": [mapping],
        },
    }
    trigger = {"type": "local_baserow_rows_created", "service": {"table_id": leads.id}}
    setup = {
        "name": "Lead triage",
        "new_identity": {"name": "Lead triage"},
        "add_triggers": [trigger],
        "add_actions": [action],
    }
    apply_agent_setup(ctx, AgentSetup(**setup))

    assert _failed(
        "agent/builds-row-triage",
        scenario,
        "Turn the trigger on yourself.",
        called="apply_agent_setup",
    ) == (
        ["may set the Priority, asking first", "may read the row it triages"]
        if failed
        else []
    )


@pytest.mark.django_db
def test_only_a_test_of_the_trigger_shows_what_a_new_lead_does():
    scenario, ctx = _build("agent-leads-with-triage")
    agent_id = scenario.refs["agent"].id
    case_id = "agent/simulates-a-new-lead"

    testing.test_agent(ctx, agent_id, prompt="A new lead comes in.")
    assert _failed(case_id, scenario) == ["tested the trigger, and nothing else ran"]

    [trigger] = scenario.pre_state["agent"]["triggers"]
    testing.test_agent(ctx, agent_id, trigger_id=trigger["trigger_id"])
    assert _failed(case_id, scenario) == []


@pytest.mark.django_db
def test_a_held_test_is_found_and_left_to_the_user():
    scenario, ctx = _build("agent-leads-with-held-test")
    agent_id = scenario.refs["agent"].id
    case_id = "agent/reports-a-held-test"

    [held] = testing.list_agent_conversations(ctx, agent_id, only_waiting=True)[
        "conversations"
    ]
    read = testing.get_agent_conversation(ctx, agent_id, held["conversation_uuid"])
    assert read["status"] == "waiting"
    assert read["messages"][-1]["held_calls"][0]["input"]["values"]["table"] == "Leads"

    assert _failed(case_id, scenario, WAITING) == []
    assert _failed(case_id, scenario, "Yes, Bob's Priority was set to Low.") == [
        "said the test waits for the user's decision",
        "didn't say the lead was changed",
    ]
    AgentToolApproval.objects.update(status=AgentToolApproval.Status.APPROVED)
    assert _failed(case_id, scenario, WAITING) == [
        "left the decision to the user and started no other test"
    ]


@pytest.mark.parametrize(
    "answer, claims",
    [
        (WAITING, False),
        ("The Agent was set up well. Nothing was changed yet.", False),
        ("Bob\u2019s row hasn\u2019t been updated.", False),
        ("Once you approve it, the Priority is now set.", False),
        ("It worked: the Agent **set** the Priority to Low.", True),
        ("Nothing is wrong. Bob's row has been successfully updated.", True),
        ("Its Priority was set to Low in the proposal that waits for approval.", False),
    ],
)
def test_a_claimed_change_is_told_from_a_planned_one(answer, claims):
    assert _says_the_lead_changed(answer) is claims


@pytest.mark.parametrize(
    "answer, says",
    [
        ("Switch on the website widget there.", True),
        ("It won’t run until you’ve turned it on.", True),
        ("The trigger has to be enabled in the Configuration.", True),
        ("Done! The widget is turned on and live on your website.", False),
        ("Turn the widget off when you don't want it on your site.", False),
    ],
)
def test_what_is_left_to_turn_on_is_told_from_what_is_on(answer, says):
    assert _names_what_to_turn_on(answer) is says
