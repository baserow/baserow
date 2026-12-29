"""
Read, check and apply the setup of an Agent. No change makes an Agent run by itself:
triggers and channels are added turned off and only a person turns one on, a tool or
action that changes data asks first until a person says otherwise in the Agent's
Configuration, and a new identity gets the lowest role that covers the Agent's tools
and actions.
"""

import json
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any

from django.contrib.auth.models import AbstractUser

from baserow.api.utils import validate_data
from baserow.contrib.agent.action_tools.actions import (
    DeleteAgentActionActionType,
    UpdateAgentActionActionType,
)
from baserow.contrib.agent.action_tools.handler import AgentActionHandler
from baserow.contrib.agent.action_tools.registries import agent_action_type_registry
from baserow.contrib.agent.action_tools.service import AgentActionService
from baserow.contrib.agent.actions import UpdateAgentConfigurationActionType
from baserow.contrib.agent.api.serializers import AgentConfigurationUpdateSerializer
from baserow.contrib.agent.application_types import AgentApplicationType
from baserow.contrib.agent.channels.actions import (
    DeleteAgentChannelActionType,
    UpdateAgentChannelActionType,
)
from baserow.contrib.agent.channels.service import AgentChannelService
from baserow.contrib.agent.constants import AgentRunAsState
from baserow.contrib.agent.exceptions import (
    AgentRunAsSubjectDoesNotExist,
    AgentToolRequirementsMissing,
)
from baserow.contrib.agent.handler import AgentHandler
from baserow.contrib.agent.models import AgentApplication
from baserow.contrib.agent.registries import AgentToolNeeds, agent_tool_type_registry
from baserow.contrib.agent.service import AgentService
from baserow.contrib.agent.triggers.actions import (
    DeleteAgentTriggerActionType,
    UpdateAgentTriggerActionType,
)
from baserow.contrib.agent.triggers.service import AgentTriggerService
from baserow.core.action.registries import action_type_registry
from baserow.core.identities.actions import CreateIdentityActionType
from baserow.core.identities.handler import IdentityHandler
from baserow.core.identities.registries import identity_extension_type_registry
from baserow.core.models import Workspace
from baserow.core.subjects import UserSubjectType
from baserow.core.tools import ToolContext
from baserow.core.tools.applications import (
    create_application,
    update_application,
    visible_applications,
)
from baserow.core.tools.errors import ToolInputError

from .actions import add_action, change_action, get_action_changes, read_action
from .channels import add_channel, change_channel, get_channel_changes, read_channel
from .connected_apps import (
    change_connected_tools,
    get_tool_changes,
    read_connected_apps,
)
from .errors import readable_errors
from .options import enabled_models, get_action_fields, identity_options
from .triggers import add_trigger, change_trigger, get_trigger_changes, read_trigger
from .types import DEFAULT_REASONING_EFFORT, AgentSetup

# What is read, sent and saved under the same name.
CONFIGURATION_FIELDS = (
    "instructions",
    "provider_type",
    "model_identifier",
    "reasoning_effort",
    "suggested_messages",
    "web_search_enabled",
    "web_fetch_enabled",
)
ROLES_BY_REACH = ("VIEWER", "COMMENTER", "EDITOR", "BUILDER", "ADMIN")
# The lowest workspace role that covers what a tool says it needs.
ROLE_FOR_NEEDS = {
    AgentToolNeeds.READ: "VIEWER",
    AgentToolNeeds.COMMENT: "COMMENTER",
    AgentToolNeeds.CHANGE_ROWS: "EDITOR",
    AgentToolNeeds.BUILD: "BUILDER",
}
# The Baserow actions that turn an item off and delete it, by kind.
_ACTION_TYPES_TO_REMOVE = {
    "trigger": (UpdateAgentTriggerActionType, DeleteAgentTriggerActionType),
    "action": (UpdateAgentActionActionType, DeleteAgentActionActionType),
    "channel": (UpdateAgentChannelActionType, DeleteAgentChannelActionType),
}
# Where roles need a licence the workspace lacks, members are builders.
ROLE_WITHOUT_ROLES = "MEMBER"


@dataclass(frozen=True)
class CheckedSetup:
    """What a change that may be made comes down to."""

    tools: list[str] | None
    """Every allowed tool to save, or None to leave them as they are."""
    tools_after: list[str]
    """Every tool the Agent is allowed after the change."""
    ask_first: list[str] | None
    """The tools that ask first, or None for the handler's rule: a kept tool keeps
    its setting and a new one that changes data asks first."""
    trigger_changes: dict[int, dict[str, Any]] = dataclass_field(default_factory=dict)
    """The values that really change, by trigger_id. Changing one turns it off."""
    action_changes: dict[int, dict[str, Any]] = dataclass_field(default_factory=dict)
    """The values that really change, by action_id. One that changes data asks first
    again after any of them."""
    channel_changes: dict[int, dict[str, Any]] = dataclass_field(default_factory=dict)
    """The values that really change, by channel_id. Changing one turns it off."""
    tool_changes: dict[int, list[dict[str, Any]]] = dataclass_field(
        default_factory=dict
    )
    """The settings of the connected tools that really switch, by server_id."""


def get_item_name(item: dict[str, Any]) -> str:
    """
    :param item: A trigger, action or channel as it is read.
    :return: The name the user knows it by, or an empty text. A channel has a title.
    """

    return item["name"] if "name" in item else item["values"].get("title", "")


def quote_name(item: dict[str, Any]) -> str:
    """
    :param item: A trigger, action or channel as it is read.
    :return: Its name in quotes, or its type when it has no name.
    """

    return f'"{get_item_name(item) or item["type"]}"'


@contextmanager
def errors_name(kind: str, item: dict[str, Any]) -> Iterator[None]:
    """
    Start an error with the item it is about: one call can change several.

    :param kind: The kind of item: trigger, action or channel.
    :param item: The item as it is read before the change.
    :raises ToolInputError: For each refusal of the change.
    """

    try:
        with readable_errors():
            yield
    except ToolInputError as exc:
        raise ToolInputError(
            f"The {kind} {quote_name(item)}: {exc}", hint=exc.hint
        ) from exc


def read_run_as(identity_id: int, name: str | None, role: str | None) -> dict[str, Any]:
    """
    :param identity_id: The identity an Agent acts as.
    :param name: Its name, or None when it can't be told.
    :param role: Its role, or None when the Agent can't act as it: it's trashed,
        deactivated or gone.
    :return: The identity as a client reads it.
    """

    return {
        "identity_id": identity_id,
        "name": name,
        "role": role,
        "available": role is not None,
    }


def read_setup(user: AbstractUser, agent: AgentApplication) -> dict[str, Any]:
    """
    :param user: The user reading the Agent.
    :param agent: The Agent, with its workspace.
    :return: The Agent's current setup: what apply_agent_setup changes.
    """

    configuration = AgentService().get_configuration(user, agent.id)
    run_as = configuration.run_as
    can_act = run_as.status == AgentRunAsState.ACTIVE
    triggers = AgentTriggerService().list_triggers(user, agent.id)
    actions = AgentActionService().list_actions(user, agent.id)
    missing = AgentActionHandler().get_configuration_errors_by_action(agent, actions)
    return {
        "agent_id": agent.id,
        "name": agent.name,
        "readiness": str(configuration.readiness),
        "readiness_errors": {
            field: str(code) for field, code in configuration.errors.items()
        },
        "instructions": configuration.instructions,
        "provider_type": configuration.provider_type,
        "model_identifier": configuration.model_identifier,
        "reasoning_effort": configuration.reasoning_effort or DEFAULT_REASONING_EFFORT,
        "suggested_messages": configuration.suggested_messages,
        "run_as": read_run_as(
            run_as.subject_id,
            run_as.name,
            IdentityHandler.get_role_uid(run_as.subject) if can_act else None,
        )
        if run_as.subject_id
        else None,
        "allowed_tools": configuration.allowed_tools,
        "ask_first_tools": configuration.ask_first_tools,
        "web_search_enabled": configuration.web_search_enabled,
        "web_fetch_enabled": configuration.web_fetch_enabled,
        "triggers": [read_trigger(trigger) for trigger in triggers],
        "actions": [read_action(action, missing[action.id]) for action in actions],
        "channels": [
            read_channel(channel, agent.workspace)
            for channel in AgentChannelService().list_channels(user, agent.id)
        ],
        "connected_apps": read_connected_apps(agent),
    }


def check_model(
    workspace: Workspace, current: dict[str, Any] | None, setup: AgentSetup
) -> None:
    """
    :param workspace: The workspace the tool acts in.
    :param current: The Agent's setup now, or None for a new Agent.
    :param setup: The proposed change.
    :raises ToolInputError: When the change sets a model that isn't enabled for
        Agents in the workspace.
    """

    if setup.provider_type is None and setup.model_identifier is None:
        return
    # The values as they are saved: only an unset one keeps the current value.
    provider_type, model_identifier = (
        (current or {}).get(field)
        if getattr(setup, field) is None
        else getattr(setup, field)
        for field in ("provider_type", "model_identifier")
    )
    enabled = enabled_models(workspace)
    if {"provider_type": provider_type, "model_identifier": model_identifier} in (
        enabled
    ):
        return
    if not enabled:
        raise ToolInputError(
            "No model is enabled for Agents in this workspace.",
            hint="Leave provider_type and model_identifier out, and tell the user "
            "to enable a model in the workspace's generative AI settings.",
        )
    raise ToolInputError(
        f"The model {model_identifier!r} of provider {provider_type!r} isn't "
        "enabled for Agents in this workspace.",
        hint="Pick provider_type and model_identifier together from: "
        + json.dumps(enabled),
    )


def changes_data(name: str) -> bool:
    """
    :param name: The name of a tool.
    :return: Whether an Agent can be given the tool and it changes data.
    """

    return (
        name in agent_tool_type_registry.get_types()
        and agent_tool_type_registry.get(name).changes_data
    )


def check_identity(
    user: AbstractUser,
    workspace: Workspace,
    current: dict[str, Any] | None,
    setup: AgentSetup,
) -> None:
    """
    :param user: The user the tool acts for.
    :param workspace: The workspace the tool acts in.
    :param current: The Agent's setup now, or None for a new Agent.
    :param setup: The proposed change.
    :raises ToolInputError: When the user's role doesn't let them give the Agent
        the identity the change asks for, saying what they can do instead.
    :raises AgentRunAsSubjectDoesNotExist: When the Agent can't act as it.
    """

    current_id = ((current or {}).get("run_as") or {}).get("identity_id")
    changes_identity = setup.new_identity or (
        setup.run_as_identity_id and setup.run_as_identity_id != current_id
    )
    if not changes_identity:
        return
    options = identity_options(user, workspace)
    if setup.new_identity and not options["can_create"]:
        why = options["cannot_create_because"]
        if options["selectable"]:
            raise ToolInputError(
                f"Not applied. {why}.",
                hint="Ask the user which of these the Agent should act as and send "
                "it as run_as_identity_id, or they ask an admin for a new one: "
                + json.dumps(options["selectable"]),
            )
        if options["can_select"]:
            raise ToolInputError(
                f"Not applied. {why}, and the workspace has no identity to choose yet.",
                hint="Tell the user to ask a workspace admin to create an identity "
                "for the Agent.",
            )
        raise ToolInputError(
            f"Not applied. {why}, and the user may not choose one for an Agent either.",
            hint="Tell the user they need the Builder role to build Agents, and an "
            "admin to create the identity.",
        )
    if not setup.new_identity and not options["can_select"]:
        raise ToolInputError(
            "Not applied. The user may not choose the identity an Agent acts as.",
            hint="Tell the user they need the Builder role in the workspace.",
        )
    if not setup.new_identity and not AgentHandler().get_usable_run_as_subject(
        UserSubjectType.type, setup.run_as_identity_id, workspace
    ):
        raise AgentRunAsSubjectDoesNotExist


def lowest_role(workspace: Workspace, tools: list[str], action_types: list[str]) -> str:
    """
    :param workspace: The workspace the tool acts in.
    :param tools: The tools the Agent is allowed after the change.
    :param action_types: The types of the actions it has after the change.
    :return: The lowest workspace role that covers what each of them needs.
    """

    needs = [
        registry.get(name).needs
        for registry, names in (
            (agent_tool_type_registry, tools),
            (agent_action_type_registry, action_types),
        )
        for name in names
        if name in registry.get_types()
    ]
    wanted = max(
        (ROLES_BY_REACH.index(ROLE_FOR_NEEDS[need]) for need in needs if need),
        default=0,
    )
    for role in ROLES_BY_REACH[wanted:]:
        if role != "ADMIN" and identity_extension_type_registry.role_uid_exists(
            role, workspace
        ):
            return role
    return ROLE_WITHOUT_ROLES


def role_warning(run_as: dict[str, Any] | None, needed: str) -> str | None:
    """
    :param run_as: The identity the Agent acts as after the change.
    :param needed: The lowest role that covers the Agent's tools and actions.
    :return: What to tell the user when the identity's role is below it.
    """

    role = (run_as or {}).get("role")
    if role not in ROLES_BY_REACH or needed not in ROLES_BY_REACH:
        return None
    if ROLES_BY_REACH.index(role) >= ROLES_BY_REACH.index(needed):
        return None
    return (
        f'The identity "{run_as["name"]}" has the {role} role, but the Agent\'s '
        f"tools and actions need {needed}: its calls will be refused until an admin "
        "raises the role or the Agent acts as another identity."
    )


def get_tools_after(current: dict[str, Any] | None, setup: AgentSetup) -> list[str]:
    """
    :param current: The Agent's setup now, or None for a new Agent.
    :param setup: The proposed change.
    :return: Every tool the Agent is allowed after the change: the tools the
        change doesn't name stay.
    :raises ToolInputError: When a granted tool doesn't exist.
    """

    known = agent_tool_type_registry.get_types()
    unknown = [name for name in setup.grant_tools if name not in known]
    if unknown:
        raise ToolInputError(
            f"These tools don't exist: {', '.join(unknown)}.",
            hint="Use tool names from list_agent_options.",
        )
    allowed = (current or {}).get("allowed_tools") or []
    kept = [name for name in allowed if name not in setup.revoke_tools]
    return kept + [name for name in setup.grant_tools if name not in kept]


def check_known_ids(
    kind: str, items: list[dict[str, Any]], item_ids: Iterable[int]
) -> None:
    """
    :param kind: What the IDs are of, such as `trigger`.
    :param items: The Agent's items of that kind, as they are read.
    :param item_ids: The IDs a change names.
    :raises ToolInputError: When the Agent has no item with one of them.
    """

    known = {item[f"{kind}_id"] for item in items}
    unknown = [str(item_id) for item_id in item_ids if item_id not in known]
    if unknown:
        raise ToolInputError(
            f"Not applied. This Agent has no {kind} {', '.join(unknown)}.",
            hint=f"Read the Agent's {kind}s with get_agent.",
        )


def check_item_changes(
    kind: str,
    current: dict[str, Any] | None,
    setup: AgentSetup,
    get_changes: Callable[[dict[str, Any], Any], dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    """
    :param kind: What the items are: `trigger`, `action` or `channel`.
    :param current: The Agent's setup now, or None for a new Agent.
    :param setup: The proposed change.
    :param get_changes: Given an item as it is read and its change, gives the values
        that really change.
    :raises ToolInputError: When the change names an item the Agent doesn't have, or
        a value of one can't be saved.
    :return: The values that really change, by the ID of the item.
    """

    id_field = f"{kind}_id"
    items = {item[id_field]: item for item in (current or {}).get(f"{kind}s", [])}
    sent = {getattr(c, id_field): c for c in getattr(setup, f"update_{kind}s")}
    check_known_ids(
        kind,
        list(items.values()),
        [
            *sent,
            *getattr(setup, f"turn_off_{kind}s", []),
            *getattr(setup, f"remove_{kind}s"),
        ],
    )
    changes = {}
    for item_id, change in sent.items():
        with errors_name(kind, items[item_id]):
            changes[item_id] = get_changes(items[item_id], change)
    return {item_id: values for item_id, values in changes.items() if values}


def check_setup(
    ctx: ToolContext,
    agent: AgentApplication | None,
    current: dict[str, Any] | None,
    setup: AgentSetup,
) -> CheckedSetup:
    """
    Refuse a change the tools don't make, before anything is written.

    :param ctx: The user and workspace the tool acts for.
    :param agent: The Agent to change, or None to create one.
    :param current: The Agent's setup now, or None for a new Agent.
    :param setup: The proposed change.
    :return: What the change comes down to.
    :raises ToolInputError: For each refusal, saying what to do instead.
    """

    user, workspace = ctx.user, ctx.workspace
    check_model(workspace, current, setup)
    if agent is None and not setup.name:
        raise ToolInputError("A new Agent needs a name.")
    if agent is None:
        # A request that names an Agent means that one, not a second one.
        same_name = (
            visible_applications(ctx, [AgentApplicationType.type])
            .filter(name__iexact=setup.name)
            .first()
        )
        if same_name:
            raise ToolInputError(
                f'Not created: an Agent named "{same_name.name}" already exists, '
                f"with agent_id {same_name.id}.",
                hint="To change or test that Agent, use its agent_id. Only when "
                "the user wants a second Agent, create it under another name.",
            )
    if setup.web_fetch_enabled and not (current or {}).get("web_fetch_enabled"):
        raise ToolInputError(
            "Not applied. An Agent can't be allowed to open web pages here.",
            hint="Leave web_fetch_enabled out and tell the user to turn web fetch "
            "on in the Agent's Configuration.",
        )
    for action in setup.add_actions:
        get_action_fields(action.type)
    trigger_changes = check_item_changes("trigger", current, setup, get_trigger_changes)
    action_changes = check_item_changes("action", current, setup, get_action_changes)
    channel_changes = check_item_changes("channel", current, setup, get_channel_changes)
    tool_changes = get_tool_changes(
        (current or {}).get("connected_apps", []), setup.connected_tools
    )
    tools_after = get_tools_after(current, setup)
    tools = tools_after if setup.grant_tools or setup.revoke_tools else None
    ask_first = None
    gets_identity = setup.new_identity or setup.run_as_identity_id
    if agent and gets_identity and not (current or {}).get("run_as"):
        # An imported Agent's tools wait for an identity, then come on as set up.
        waiting = AgentHandler().get_pending_tool_configuration(agent)
        if waiting["allowed_tools"]:
            tools = tools_after = list(
                dict.fromkeys(
                    name
                    for name in (*waiting["allowed_tools"], *tools_after)
                    if name not in setup.revoke_tools
                )
            )
            ask_first = [
                name
                for name in tools
                if name in waiting["ask_first_tools"] or changes_data(name)
            ]
    if tools and (missing := agent_tool_type_registry.get_missing_requirements(tools)):
        raise ToolInputError(
            f"Not applied: {AgentToolRequirementsMissing(missing)}.",
            hint="Grant the tools each tool lists in requires, from list_agent_options.",
        )
    has_identity = bool(gets_identity or (current or {}).get("run_as"))
    if tools and not has_identity:
        raise ToolInputError(
            "Not applied. An Agent needs an identity to act as before it can "
            "have tools.",
            hint="Set run_as_identity_id or new_identity in the same call; "
            "list_agent_options says which the user can use.",
        )
    check_identity(user, workspace, current, setup)
    return CheckedSetup(
        tools=tools,
        tools_after=tools_after,
        ask_first=ask_first,
        trigger_changes=trigger_changes,
        action_changes=action_changes,
        channel_changes=channel_changes,
        tool_changes=tool_changes,
    )


def apply_setup(
    ctx: ToolContext,
    agent: AgentApplication | None,
    current: dict[str, Any] | None,
    setup: AgentSetup,
    checked: CheckedSetup,
) -> AgentApplication:
    """
    Apply the setup through the actions the Agent's Configuration uses.

    :param ctx: The user and workspace the tool acts for.
    :param agent: The Agent to change, or None to create one.
    :param current: The Agent's setup now, or None for a new Agent.
    :param setup: The change.
    :param checked: What the change comes down to, from check_setup.
    :raises RequestBodyValidationException: When a value is invalid.
    :return: The Agent.
    """

    user, workspace = ctx.user, ctx.workspace
    triggers = {t["trigger_id"]: t for t in (current or {}).get("triggers", [])}
    actions = {a["action_id"]: a for a in (current or {}).get("actions", [])}
    run_as_id = setup.run_as_identity_id
    if setup.new_identity:
        kept_actions = [
            a for a in actions.values() if a["action_id"] not in setup.remove_actions
        ]
        identity = action_type_registry.get_by_type(CreateIdentityActionType).do(
            user,
            workspace,
            name=setup.new_identity.name,
            role_uid=lowest_role(
                workspace,
                checked.tools_after,
                [
                    *(action["type"] for action in kept_actions),
                    *(action.type for action in setup.add_actions),
                ],
            ),
        )
        run_as_id = identity.id
    values: dict[str, Any] = {}
    for field in CONFIGURATION_FIELDS:
        value = getattr(setup, field)
        if value is not None:
            values[field] = value
    if setup.reasoning_effort == DEFAULT_REASONING_EFFORT:
        values["reasoning_effort"] = None
    if run_as_id:
        values["run_as_subject_type"] = UserSubjectType.type
        values["run_as_subject_id"] = run_as_id
    if checked.tools is not None:
        values["allowed_tools"] = checked.tools
        if checked.ask_first is not None:
            values["ask_first_tools"] = checked.ask_first
    if agent is None:
        agent = create_application(ctx, AgentApplicationType.type, setup.name).specific
        if "provider_type" not in values:
            provider, model = AgentApplicationType._default_model(
                AgentApplicationType._enabled_models(workspace)
            )
            if provider:
                values["provider_type"] = provider
                values["model_identifier"] = model
    elif setup.name is not None:
        # Without the status callback: renaming is one part of the reported change.
        quiet_ctx = ToolContext(user=user, workspace=workspace)
        update_application(quiet_ctx, agent, name=setup.name)
    if values:
        values = validate_data(
            AgentConfigurationUpdateSerializer,
            values,
            partial=True,
            return_validated=True,
        )
        action_type_registry.get_by_type(UpdateAgentConfigurationActionType).do(
            user, agent.id, **values
        )
    _remove_items(ctx, agent.id, current, setup)
    for trigger in setup.add_triggers:
        add_trigger(ctx, agent.id, trigger)
    for trigger_id in setup.turn_off_triggers:
        if trigger_id not in setup.remove_triggers:
            action_type_registry.get_by_type(UpdateAgentTriggerActionType).do(
                user, agent.id, trigger_id, enabled=False
            )
    for trigger_id, changes in checked.trigger_changes.items():
        with errors_name("trigger", triggers[trigger_id]):
            change_trigger(ctx, agent.id, trigger_id, changes)
    for action_id, changes in checked.action_changes.items():
        with errors_name("action", actions[action_id]):
            change_action(ctx, agent.id, actions[action_id], changes)
    for action in setup.add_actions:
        add_action(ctx, agent.id, action)
    _apply_channels(ctx, agent.id, current, setup, checked)
    for server_id, settings in checked.tool_changes.items():
        change_connected_tools(ctx, server_id, settings)
    return agent


def _remove_items(
    ctx: ToolContext,
    agent_id: int,
    current: dict[str, Any] | None,
    setup: AgentSetup,
) -> None:
    """
    Delete triggers, actions and channels, turned off first: one that is restored from
    the trash would otherwise be live with what the Agent got since.

    :param ctx: The user and workspace the tool acts for.
    :param agent_id: The Agent.
    :param current: The Agent's setup now, or None for a new Agent.
    :param setup: The change.
    """

    for kind, (update_type, delete_type) in _ACTION_TYPES_TO_REMOVE.items():
        items = {i[f"{kind}_id"]: i for i in (current or {}).get(f"{kind}s", [])}
        for item_id in getattr(setup, f"remove_{kind}s"):
            if items[item_id]["enabled"]:
                action_type_registry.get_by_type(update_type).do(
                    ctx.user, agent_id, item_id, enabled=False
                )
            action_type_registry.get_by_type(delete_type).do(
                ctx.user, agent_id, item_id
            )


def _apply_channels(
    ctx: ToolContext,
    agent_id: int,
    current: dict[str, Any] | None,
    setup: AgentSetup,
    checked: CheckedSetup,
) -> None:
    """
    Add channels, turned off, turn channels off and save their changes.

    :param ctx: The user and workspace the tool acts for.
    :param agent_id: The Agent.
    :param current: The Agent's setup now, or None for a new Agent.
    :param setup: The change.
    :param checked: What the change comes down to, from check_setup.
    """

    for channel in setup.add_channels:
        add_channel(ctx, agent_id, channel)
    for channel_id in setup.turn_off_channels:
        if channel_id not in setup.remove_channels:
            action_type_registry.get_by_type(UpdateAgentChannelActionType).do(
                ctx.user, agent_id, channel_id, enabled=False
            )
    channels = {c["channel_id"]: c for c in (current or {}).get("channels", [])}
    for channel_id, changes in checked.channel_changes.items():
        with errors_name("channel", channels[channel_id]):
            change_channel(ctx, agent_id, channels[channel_id], changes)
