"""What a tool can't change while a trigger of the Agent is on."""

from typing import Any

from baserow.contrib.agent.action_tools.registries import agent_action_type_registry
from baserow.contrib.integrations.mcp.models import MCPServerTool
from baserow.core.tools.errors import ToolInputError

from .setup import CheckedSetup, changes_data
from .types import AgentSetup


def runs_by_itself(
    current: dict[str, Any], setup: AgentSetup, checked: CheckedSetup
) -> bool:
    """
    :param current: The Agent's setup now.
    :param setup: The proposed change.
    :param checked: What the change comes down to.
    :return: Whether a trigger still starts the Agent after the change, which turns
        off each trigger it really changes.
    """

    off = {
        *setup.turn_off_triggers,
        *setup.remove_triggers,
        *checked.trigger_changes,
    }
    return any(
        trigger["enabled"] and trigger["trigger_id"] not in off
        for trigger in current["triggers"]
    )


def acts_without_asking(
    current: dict[str, Any], setup: AgentSetup, checked: CheckedSetup
) -> bool:
    """
    :param current: The Agent's setup now.
    :param setup: The proposed change.
    :param checked: What the change comes down to.
    :return: Whether, after the change, the Agent can open web pages, has a tool or
        action that changes data without asking first, or a connected app's tool that
        doesn't ask first, as each of its calls reaches the app's server.
    """

    if current["web_fetch_enabled"] and setup.web_fetch_enabled is not False:
        return True

    # A newly allowed tool asks first, so only the ones the user freed count.
    asking = set(current["ask_first_tools"])
    if any(
        changes_data(name) and name not in asking
        for name in checked.tools_after
        if name in current["allowed_tools"]
    ):
        return True
    if any(
        action["enabled"]
        and not action["ask_first"]
        and action["action_id"] not in setup.remove_actions
        and agent_action_type_registry.get(action["type"]).changes_data
        for action in current["actions"]
    ):
        return True
    # A switched off app is only paused.
    return MCPServerTool.objects.filter(
        integration__application_id=current["agent_id"],
        integration__trashed=False,
        enabled=True,
        removed=False,
        ask_first=False,
    ).exists()


def _get_unwatched_changes(
    current: dict[str, Any], setup: AgentSetup, checked: CheckedSetup
) -> list[str]:
    """
    :param current: The Agent's setup now.
    :param setup: The proposed change.
    :param checked: What the change comes down to.
    :return: In plain words, each change to who the Agent acts as and to what steers
        what it does without asking.
    """

    changes = []
    current_identity = (current["run_as"] or {}).get("identity_id")
    if setup.new_identity:
        changes.append(f'run it as a new identity "{setup.new_identity.name}"')
    elif setup.run_as_identity_id and setup.run_as_identity_id != current_identity:
        changes.append("run it as another identity")
    steering = _get_steering(current, setup)
    if steering and acts_without_asking(current, setup, checked):
        because = (
            "as it opens web pages, changes data or uses a connected app without "
            "asking first"
        )
        changes += [f"{change}, {because}" for change in steering]
    return changes


def _get_steering(current: dict[str, Any], setup: AgentSetup) -> list[str]:
    """
    :param current: The Agent's setup now.
    :param setup: The proposed change.
    :return: In plain words, each change to what the model follows or reads.
    """

    changes = []
    if setup.web_search_enabled and not current["web_search_enabled"]:
        changes.append("let it search the web")
    if setup.instructions not in (None, current["instructions"]):
        changes.append("change its instructions")
    return changes


def check_live_limits(
    current: dict[str, Any] | None, setup: AgentSetup, checked: CheckedSetup
) -> None:
    """
    :param current: The Agent's setup now, or None for a new Agent.
    :param setup: The proposed change.
    :param checked: What the change comes down to.
    :raises ToolInputError: When a part of the change isn't made while a trigger is
        on.
    """

    if current is None or not runs_by_itself(current, setup, checked):
        return
    refused = _get_unwatched_changes(current, setup, checked)
    if not refused:
        return
    raise ToolInputError(
        "Not applied. A trigger starts this Agent by itself, so the change would take "
        "effect before anyone checked it. This can't be done while the trigger is on: "
        f"{'; '.join(refused)}.",
        hint="Tell the user why, and ask whether to turn off every trigger that is on "
        "in the same call, with turn_off_triggers. The user turns them back on in the "
        "Agent's Configuration, or makes the change there themselves.",
    )
