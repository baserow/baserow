"""What a tool can't change while a trigger or a channel of the Agent is on."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from baserow.contrib.agent.action_tools.registries import agent_action_type_registry
from baserow.core.tools.errors import ToolInputError

from .connected_apps import show_tool_names
from .setup import CheckedSetup, changes_data, quote_name
from .types import AgentSetup

# What the model reads of an action, next to the Agent's instructions.
_READ_BY_THE_MODEL = {"name", "description", "inputs"}


@dataclass(frozen=True)
class LiveOrigins:
    """What lets an Agent reply with nobody of the workspace watching."""

    triggers: bool
    """Whether a trigger that starts the Agent is on."""
    channels: bool
    """Whether visitors from outside the workspace can talk to the Agent."""


def get_live_origins(
    current: dict[str, Any], setup: AgentSetup, checked: CheckedSetup
) -> LiveOrigins:
    """
    :param current: The Agent's setup now.
    :param setup: The proposed change.
    :param checked: What the change comes down to.
    :return: What is still live after the change, which turns off each trigger and
        channel it really changes.
    """

    off_triggers = {
        *setup.turn_off_triggers,
        *setup.remove_triggers,
        *checked.trigger_changes,
    }
    off_channels = {
        *setup.turn_off_channels,
        *setup.remove_channels,
        *checked.channel_changes,
    }
    return LiveOrigins(
        triggers=any(
            trigger["enabled"] and trigger["trigger_id"] not in off_triggers
            for trigger in current["triggers"]
        ),
        # One without its licence counts too: it's back as soon as the licence is.
        channels=any(
            channel["enabled"] and channel["channel_id"] not in off_channels
            for channel in current["channels"]
        ),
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
    # An action that is added or changed asks first too.
    asking_or_gone = {*checked.action_changes, *setup.remove_actions}
    if any(
        action["enabled"]
        and not action["ask_first"]
        and action["action_id"] not in asking_or_gone
        and agent_action_type_registry.get(action["type"]).changes_data
        for action in current["actions"]
    ):
        return True
    # So does a connected tool that is turned on. A switched off app is only paused.
    switched = {
        (server_id, tool["name"])
        for server_id, tools in checked.tool_changes.items()
        for tool in tools
    }
    return any(
        tool["enabled"]
        and not tool["ask_first"]
        and (app["server_id"], tool["name"]) not in switched
        for app in current["connected_apps"]
        for tool in app["tools"]
    )


def _get_unwatched_changes(
    current: dict[str, Any],
    setup: AgentSetup,
    checked: CheckedSetup,
    live: LiveOrigins,
) -> list[str]:
    """
    :param current: The Agent's setup now.
    :param setup: The proposed change.
    :param checked: What the change comes down to.
    :param live: What is live after the change.
    :return: In plain words, each change to who the Agent acts as and, while no
        channel is on, to what steers what it does without asking.
    """

    changes = []
    current_identity = (current["run_as"] or {}).get("identity_id")
    if setup.new_identity:
        changes.append(f'run it as a new identity "{setup.new_identity.name}"')
    elif setup.run_as_identity_id and setup.run_as_identity_id != current_identity:
        changes.append("run it as another identity")
    # A channel refuses these whatever the Agent may do: `_get_visitor_changes`.
    if live.channels:
        return changes
    steering = _get_steering(current, setup)
    added = [action.name for action in setup.add_actions if action.enabled]
    steering += [f'add the action "{name}"' for name in added]
    steering += _describe_action_changes(current, checked, _get_action_steering)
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
    :return: In plain words, each change to what the model follows or reads, next to
        its actions.
    """

    changes = []
    if setup.web_search_enabled and not current["web_search_enabled"]:
        changes.append("let it search the web")
    if setup.instructions not in (None, current["instructions"]):
        changes.append("change its instructions")
    return changes


def _describe_action_changes(
    current: dict[str, Any],
    checked: CheckedSetup,
    get_verb: Callable[[dict[str, Any], dict[str, Any]], str | None],
) -> list[str]:
    """
    :param current: The Agent's setup now.
    :param checked: What the change comes down to.
    :param get_verb: Gives what a change does to an action, from the action as it is
        read now and its values that really change, or None when it may be made.
    :return: In plain words, each change to an action that isn't made.
    """

    actions = {action["action_id"]: action for action in current["actions"]}
    return [
        f"{verb} the action {quote_name(actions[action_id])}"
        for action_id, values in checked.action_changes.items()
        if (verb := get_verb(actions[action_id], values))
    ]


def _get_action_steering(action: dict[str, Any], values: dict[str, Any]) -> str | None:
    """
    :param action: An action as it is read now.
    :param values: Its values that really change.
    :return: What the change does that gives the model another text to follow, or
        None.
    """

    if values.get("enabled"):
        return "turn on"
    if values.get("enabled", action["enabled"]) and values.keys() & _READ_BY_THE_MODEL:
        return "change the name, description or inputs of"
    return None


def _get_action_reach(action: dict[str, Any], values: dict[str, Any]) -> str | None:
    """
    :param action: An action as it is read now.
    :param values: Its values that really change.
    :return: What the change does that lets visitors reach more or gives the model
        another text to follow, or None.
    """

    stays_on = values.get("enabled", action["enabled"])
    completes = values.keys() & {"service", "integration_id", "inputs"}
    if stays_on and action["enabled"] and action["missing"] and completes:
        # It is on but can't be called yet.
        return "complete"
    if steering := _get_action_steering(action, values):
        return steering
    if not stays_on or not completes:
        return None
    # One that changes data asks first after any change.
    changes_data = agent_action_type_registry.get(action["type"]).changes_data
    return None if changes_data or action["ask_first"] else "change what is read by"


def _get_visitor_changes(
    current: dict[str, Any], setup: AgentSetup, checked: CheckedSetup
) -> list[str]:
    """
    A visitor reads the answers and can't approve a call: a tool that asks first would
    send requests from strangers to the Agent's owner.

    :param current: The Agent's setup now.
    :param setup: The proposed change.
    :param checked: What the change comes down to.
    :return: In plain words, each change to what visitors see or to what steers the
        answers they get, and each that lets them reach more through the Agent.
    """

    changes = _get_steering(current, setup)
    if setup.name not in (None, current["name"]):
        changes.append("rename it")
    if setup.suggested_messages not in (None, current["suggested_messages"]):
        changes.append("change its suggested messages")
    granted = [n for n in setup.grant_tools if n not in current["allowed_tools"]]
    if granted:
        changes.append(f"give it the tools {', '.join(granted)}")
    changes += [f'add the action "{action.name}"' for action in setup.add_actions]
    changes += _describe_action_changes(current, checked, _get_action_reach)
    app_names = {app["server_id"]: app["name"] for app in current["connected_apps"]}
    for server_id, tools in checked.tool_changes.items():
        if turned_on := [tool["name"] for tool in tools if tool["enabled"]]:
            changes.append(
                f"turn on {show_tool_names(turned_on)} of the connected app "
                f'"{app_names[server_id]}"'
            )
    return changes


def get_refused_changes(
    current: dict[str, Any],
    setup: AgentSetup,
    checked: CheckedSetup,
    live: LiveOrigins,
) -> list[str]:
    """
    :param current: The Agent's setup now.
    :param setup: The proposed change.
    :param checked: What the change comes down to.
    :param live: What is live after the change.
    :return: In plain words, each part of the change that isn't made while that is
        live. Empty when the whole change can be made.
    """

    changes = []
    if live.triggers or live.channels:
        changes += _get_unwatched_changes(current, setup, checked, live)
    if live.channels:
        changes += _get_visitor_changes(current, setup, checked)
    return changes


def check_live_limits(
    current: dict[str, Any] | None, setup: AgentSetup, checked: CheckedSetup
) -> None:
    """
    :param current: The Agent's setup now, or None for a new Agent.
    :param setup: The proposed change.
    :param checked: What the change comes down to.
    :raises ToolInputError: When a part of the change isn't made while a trigger or
        channel is on, naming only what has to be turned off for it.
    """

    if current is None:
        return
    live = get_live_origins(current, setup, checked)
    refused = get_refused_changes(current, setup, checked, live)
    if not refused:
        return
    only_triggers = LiveOrigins(triggers=live.triggers, channels=False)
    kinds = ["channel"] if live.channels else []
    if get_refused_changes(current, setup, checked, only_triggers):
        kinds.insert(0, "trigger")
    if len(kinds) == 2:
        why = (
            "A trigger starts this Agent by itself and visitors outside the workspace "
            "use it, so the change would take effect before anyone checked it. This "
            "can't be done while its trigger and channel are on"
        )
    elif "trigger" in kinds:
        why = (
            "A trigger starts this Agent by itself, so the change would take effect "
            "before anyone checked it. This can't be done while the trigger is on"
        )
    else:
        why = (
            "Visitors outside the workspace use this Agent, so the change would reach "
            "them before anyone checked it. This can't be done while its channel is on"
        )
    raise ToolInputError(
        f"Not applied. {why}: {'; '.join(refused)}.",
        hint="Tell the user why, and ask whether to turn off every "
        f"{' and '.join(kinds)} that is on in the same call, with "
        f"{' and '.join(f'turn_off_{k}s' for k in kinds)}. The user turns them back on "
        "in the Agent's Configuration, or makes the change there themselves.",
    )
