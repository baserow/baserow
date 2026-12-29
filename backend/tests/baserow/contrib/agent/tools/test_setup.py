import json
from typing import Any

import pytest
from pydantic import ValidationError

from baserow.contrib.agent.models import AgentTrigger
from baserow.contrib.agent.tools.types import AgentSetup
from baserow.core.formula.types import BaserowFormulaObject
from baserow.core.tools.errors import ToolInputError


@pytest.fixture
def inbound_email(settings):
    settings.INBOUND_EMAIL_DOMAIN = "in.example.com"
    settings.INBOUND_EMAIL_WEBHOOK_SECRET = "secret"
    settings.INBOUND_EMAIL_RECEIVER_URL = "https://receiver.example.com"


def _without(item: dict[str, Any], *names: str) -> dict[str, Any]:
    return {name: value for name, value in item.items() if name not in names}


def _as_setup(read: dict[str, Any]) -> dict[str, Any]:
    """What get_agent returned, in the form apply_agent_setup takes."""

    only_read = ("agent_id", "readiness", "readiness_errors", "run_as")
    by_name = ("allowed_tools", "ask_first_tools", "triggers", "actions", "channels")
    told = ("type", "ask_first", "missing", "warnings")
    return {
        **_without(read, *only_read, *by_name, "connected_apps"),
        "update_triggers": [_without(t, "type", "enabled") for t in read["triggers"]],
        "update_actions": [_without(action, *told) for action in read["actions"]],
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "reasoning_effort, suggested_messages",
    [("default", []), ("low", ["What's new?", "Hi"])],
)
def test_a_whole_setup_is_sent_back_unchanged_and_put_back_by_a_revert(
    agent_setup, reasoning_effort, suggested_messages
):
    agent_setup.add_live_trigger(interval="DAY")
    agent_setup.add_action()
    configuration = {
        "reasoning_effort": reasoning_effort,
        "suggested_messages": suggested_messages,
    }
    agent_setup.apply(**configuration)
    before = agent_setup.read()
    assert configuration.items() <= before.items()

    assert agent_setup.apply(**_as_setup(before))["changed"] is False

    result = agent_setup.apply(
        name="New",
        instructions="New",
        reasoning_effort="high",
        suggested_messages=[" New "],
        web_search_enabled=True,
        update_triggers=[
            {"trigger_id": before["triggers"][0]["trigger_id"], "name": "New"}
        ],
        update_actions=[
            {"action_id": before["actions"][0]["action_id"], "description": "New"}
        ],
    )
    assert result["changed"] is True
    assert result["setup"]["reasoning_effort"] == "high"
    assert result["setup"]["suggested_messages"] == ["New"]
    # A client that cuts a long result short would lose the revert at its end.
    assert result["previous_setup"] == _without(before, "instructions")
    assert result["revert"]["setup"]["instructions"] == before["instructions"]
    agent_setup.apply(**result["revert"]["setup"])
    before["triggers"][0]["enabled"] = False
    assert agent_setup.read() == before


@pytest.mark.django_db
@pytest.mark.parametrize(
    "name, value",
    [
        ("reasoning_effort", "max"),
        ("suggested_messages", ["Hi"] * 5),
        ("suggested_messages", ["x" * 201]),
        ("suggested_messages", ["Hi", " "]),
        ("instructions", "Hi\x00"),
    ],
)
def test_a_configuration_value_the_api_refuses_is_refused(agent_setup, name, value):
    before = agent_setup.read()

    with pytest.raises((ValidationError, ToolInputError), match=name):
        agent_setup.apply(**{name: value})

    assert agent_setup.read() == before


@pytest.mark.django_db
def test_a_trigger_is_added_off_in_the_callers_timezone(agent_setup):
    agent_setup.ctx.timezone = "Europe/Rome"

    agent_setup.apply(
        add_triggers=[{"type": "periodic", "service": {"interval": "DAY", "hour": 9}}]
    )

    [trigger] = agent_setup.read()["triggers"]
    assert trigger["enabled"] is False
    assert trigger["service"]["timezone"] == "Europe/Rome"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "type_name, service",
    [
        ("periodic", {"interval": "WEEK", "day_of_week": 2, "hour": 9}),
        ("http_trigger", {"exclude_get": False}),
        ("email_trigger", {}),
        ("local_baserow_rows_created", {"table_id": None}),
    ],
)
def test_every_trigger_type_sent_back_as_it_was_read_stays_on(
    agent_setup, inbound_email, type_name, service
):
    if "table_id" in service:
        service = {"table_id": agent_setup.table.id}
    trigger = agent_setup.add_live_trigger(type_name, **service)
    [read] = agent_setup.read()["triggers"]
    assert service.items() <= read["service"].items()

    result = agent_setup.apply(update_triggers=[_without(read, "type", "enabled")])

    assert result["changed"] is False
    assert result["triggers_turned_off"] == []
    trigger.refresh_from_db()
    assert trigger.enabled is True


@pytest.mark.django_db
@pytest.mark.parametrize(
    "change, changed",
    [
        ({"service": {"hour": 9, "minute": None}}, False),
        ({"service": {"day_of_week": 3}}, False),
        # The same values as other JSON types.
        ({"service": {"hour": "9"}}, False),
        ({"batch_size": "20", "may_ask_person": "true"}, False),
        ({"service": {"hour": 10}}, True),
        ({"may_ask_person": False}, True),
        ({"message": "Start"}, True),
    ],
)
def test_only_a_real_change_turns_a_trigger_off(agent_setup, change, changed):
    trigger = agent_setup.add_live_trigger(interval="DAY", hour=9)
    [before] = agent_setup.read()["triggers"]

    result = agent_setup.apply(update_triggers=[{"trigger_id": trigger.id, **change}])

    trigger.refresh_from_db()
    assert trigger.enabled is not changed
    assert [t["trigger_id"] for t in result["triggers_turned_off"]] == (
        [trigger.id] if changed else []
    )
    agent_setup.apply(**result["revert"]["setup"])
    [after] = agent_setup.read()["triggers"]
    assert _without(after, "enabled") == _without(before, "enabled")


@pytest.mark.django_db
def test_a_schedule_only_shows_and_needs_the_day_it_runs_by(agent_setup):
    trigger = agent_setup.add_live_trigger(interval="WEEK", day_of_week=0)

    def change(**service: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        result = agent_setup.apply(
            update_triggers=[{"trigger_id": trigger.id, "service": service}]
        )
        [read] = result["setup"]["triggers"]
        return result["revert"]["setup"], read["service"]

    to_weekly, daily = change(interval="DAY")
    assert (daily["day_of_week"], daily["day_of_month"]) == (None, None)
    with pytest.raises(ToolInputError, match="day_of_week"):
        change(interval="WEEK")

    agent_setup.apply(**to_weekly)
    assert agent_setup.read()["triggers"][0]["service"]["day_of_week"] == 0


@pytest.mark.django_db
def test_a_message_reads_the_event_or_is_literal_text(agent_setup):
    formula = {"formula": "get('trigger.fired_at')"}
    agent_setup.apply(
        add_triggers=[
            {"type": "periodic", "service": {"interval": "DAY"}, "message": text}
            for text in ("Start", formula)
        ]
    )

    assert [t["message"] for t in agent_setup.read()["triggers"]] == ["Start", formula]


@pytest.mark.django_db
def test_a_message_that_cant_be_stored_any_more_is_kept_until_it_is_replaced(
    agent_setup,
):
    trigger = agent_setup.add_live_trigger(interval="DAY")
    AgentTrigger.objects.filter(id=trigger.id).update(
        message=BaserowFormulaObject.create("get('gone.value')")
    )
    [read] = agent_setup.read()["triggers"]
    change = {"trigger_id": trigger.id, "message": read["message"]}

    assert agent_setup.apply(update_triggers=[change])["changed"] is False

    agent_setup.apply(update_triggers=[{**change, "message": "New"}])
    assert agent_setup.read()["triggers"][0]["message"] == "New"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "trigger, message",
    [
        ({"type": "periodic", "service": {"interval": "WEEK"}}, "day_of_week"),
        (
            {"type": "periodic", "service": {"interval": "DAY", "timezone": "X"}},
            "timezone",
        ),
        ({"type": "periodic"}, "interval"),
        (
            {"type": "local_baserow_rows_created", "service": {"table_id": 0}},
            "does not exist",
        ),
        ({"type": "http_trigger", "message": {"formula": "get('nope.x')"}}, "nope"),
        ({"type": "http_trigger", "service": {"uid": "CANARY"}}, "uid"),
    ],
)
def test_a_trigger_that_cant_be_saved_is_refused(agent_setup, trigger, message):
    with pytest.raises(ToolInputError, match=message):
        agent_setup.apply(add_triggers=[trigger])

    assert agent_setup.read()["triggers"] == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "setup, item",
    [
        ({"update_triggers": [{"trigger_id": 0, "name": "New"}]}, "trigger"),
        ({"turn_off_triggers": [0]}, "trigger"),
        ({"remove_triggers": [0]}, "trigger"),
        ({"update_actions": [{"action_id": 0}]}, "action"),
        ({"update_channels": [{"channel_id": 0, "values": {}}]}, "channel"),
        ({"connected_tools": [{"server_id": 0}]}, "connected app"),
    ],
)
def test_an_item_the_agent_doesnt_have_is_refused(agent_setup, setup, item):
    with pytest.raises(ToolInputError, match=f"no {item} 0"):
        agent_setup.apply(**setup)


@pytest.mark.django_db
def test_the_addresses_of_a_trigger_never_pass_through_a_tool(
    agent_setup, inbound_email
):
    webhook = agent_setup.add_live_trigger("http_trigger").service.specific
    email = agent_setup.add_live_trigger("email_trigger").service.specific
    triggers = agent_setup.read()["triggers"]

    shown = [
        triggers,
        agent_setup.apply(
            update_triggers=[
                {"trigger_id": trigger["trigger_id"], "name": "New"}
                for trigger in triggers
            ]
        ),
    ]

    assert email.token in email.email_address
    for secret in (str(webhook.uid), webhook.uid.hex, email.token):
        assert secret not in json.dumps(shown)


@pytest.mark.parametrize(
    "setup",
    [
        {"update_triggers": [{"trigger_id": 1}], "remove_triggers": [1]},
        {"update_actions": [{"action_id": 1}], "remove_actions": [1]},
        {
            "update_channels": [{"channel_id": 1, "values": {}}],
            "remove_channels": [1],
        },
        {"connected_tools": [{"server_id": 1}, {"server_id": 1}]},
        {
            "connected_tools": [
                {"server_id": 5, "turn_on": ["search"], "turn_off": ["search"]}
            ]
        },
    ],
)
def test_an_item_is_changed_once_and_not_also_removed(setup):
    with pytest.raises(
        ValidationError, match="(trigger|action|channel|app) 1|search is in"
    ):
        AgentSetup(**setup)


@pytest.mark.parametrize(
    "setup, who",
    [
        ({"add_triggers": [{"type": "x", "enabled": True}]}, "turns a trigger on"),
        ({"update_triggers": [{"trigger_id": 1, "enabled": True}]}, "a trigger on"),
        ({"add_actions": [{"type": "x", "ask_first": False}]}, "changes ask_first"),
        ({"update_actions": [{"action_id": 1, "ask_first": False}]}, "ask_first"),
        ({"add_channels": [{"type": "x", "enabled": True}]}, "turns a channel on"),
        ({"update_channels": [{"channel_id": 1, "enabled": True}]}, "a channel on"),
    ],
)
def test_what_only_a_person_sets_is_refused_saying_so(setup, who):
    with pytest.raises(ValidationError, match=f"Only a person .*{who}.*Configuration"):
        AgentSetup(**setup)


def test_every_field_of_the_setup_is_described_to_a_client():
    schema = AgentSetup.model_json_schema()
    models = {"AgentSetup": schema, **schema["$defs"]}

    assert [
        f"{name}.{field}"
        for name, model in models.items()
        for field, definition in model.get("properties", {}).items()
        if not definition.get("description")
    ] == []
