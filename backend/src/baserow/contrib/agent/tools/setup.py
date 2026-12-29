"""
Read, check, apply and revert the setup of an Agent. No change makes an Agent run
by itself: triggers are added turned off and only a person turns one on, a tool
that changes data asks first until a person says otherwise in the Agent's
Configuration, and a new identity gets the lowest role that covers the Agent's
tools.
"""

import json
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.contrib.auth.models import AbstractUser

from baserow.contrib.agent.action_tools.actions import (
    CreateAgentActionActionType,
    DeleteAgentActionActionType,
)
from baserow.contrib.agent.action_tools.service import AgentActionService
from baserow.contrib.agent.actions import UpdateAgentConfigurationActionType
from baserow.contrib.agent.application_types import AgentApplicationType
from baserow.contrib.agent.exceptions import AgentToolRequirementsMissing
from baserow.contrib.agent.handler import AgentHandler
from baserow.contrib.agent.models import AgentApplication
from baserow.contrib.agent.registries import AgentToolNeeds, agent_tool_type_registry
from baserow.contrib.agent.service import AgentService
from baserow.contrib.agent.triggers.actions import (
    CreateAgentTriggerActionType,
    DeleteAgentTriggerActionType,
    UpdateAgentTriggerActionType,
)
from baserow.contrib.agent.triggers.service import AgentTriggerService
from baserow.contrib.integrations.mcp.models import MCPServerTool
from baserow.core.action.registries import action_type_registry
from baserow.core.datetime import get_timezones
from baserow.core.formula.literals import wrap_static_string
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

from .options import enabled_models, identity_options
from .types import SCHEDULE_TRIGGER, WEEKDAYS, AgentSetup, Schedule

ROLES_BY_REACH = ("VIEWER", "COMMENTER", "EDITOR", "BUILDER", "ADMIN")
# The lowest workspace role that covers what a tool says it needs.
ROLE_FOR_NEEDS = {
    AgentToolNeeds.READ: "VIEWER",
    AgentToolNeeds.COMMENT: "COMMENTER",
    AgentToolNeeds.CHANGE_ROWS: "EDITOR",
    AgentToolNeeds.BUILD: "BUILDER",
}
# Where roles need a licence the workspace lacks, members are builders.
ROLE_WITHOUT_ROLES = "MEMBER"


@dataclass(frozen=True)
class CheckedSetup:
    """The Agent's tools after a change that may be made."""

    tools: list[str] | None
    """Every allowed tool to save, or None to leave them as they are."""
    tools_after: list[str]
    """Every tool the Agent is allowed after the change."""
    ask_first: list[str] | None
    """The tools that ask first, or None for the handler's rule: a kept tool keeps
    its setting and a new one that changes data asks first."""


def schedule_values(service: Any) -> dict[str, Any] | None:
    """
    :param service: The specific service of a trigger.
    :return: The schedule in the form Schedule takes, or None without one.
    """

    if getattr(service, "interval", None) is None:
        return None
    values = {
        field: getattr(service, field)
        for field in ("interval", "hour", "minute", "timezone")
    }
    # A day is saved for every schedule, and only these two run by it.
    weekly, monthly = service.interval == "WEEK", service.interval == "MONTH"
    values["day_of_week"] = WEEKDAYS[service.day_of_week] if weekly else None
    values["day_of_month"] = service.day_of_month if monthly else None
    return values


def read_setup(user: AbstractUser, agent: AgentApplication) -> dict[str, Any]:
    """
    :param user: The user reading the Agent.
    :param agent: The Agent, with its workspace.
    :return: The Agent's current setup: what apply_agent_setup changes.
    """

    configuration = AgentService().get_configuration(user, agent.id)
    run_as = configuration.run_as
    identity = (
        IdentityHandler()
        .get_queryset(agent.workspace)
        .filter(id=run_as.subject_id)
        .first()
        if run_as.subject_id
        else None
    )
    triggers = AgentTriggerService().list_triggers(user, agent.id)
    actions = AgentActionService().list_actions(user, agent.id)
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
        "run_as": {
            "identity_id": run_as.subject_id,
            "name": run_as.name,
            "role": IdentityHandler.get_role_uid(identity) if identity else None,
            # False when it's trashed or gone, which refuses the Agent's tools.
            "available": identity is not None,
        }
        if run_as.subject_id
        else None,
        "allowed_tools": configuration.allowed_tools,
        "ask_first_tools": configuration.ask_first_tools,
        "web_search_enabled": configuration.web_search_enabled,
        "web_fetch_enabled": configuration.web_fetch_enabled,
        "triggers": [
            {
                "trigger_id": trigger.id,
                "type": trigger.service.get_type().type,
                "name": trigger.name,
                "enabled": trigger.enabled,
                "table_id": getattr(trigger.service.specific, "table_id", None),
                "schedule": schedule_values(trigger.service.specific),
            }
            for trigger in triggers
        ],
        "actions": [
            {
                "action_id": action.id,
                "type": action.get_type_name(),
                "name": action.name,
                "enabled": action.enabled,
                "ask_first": action.ask_first,
            }
            for action in actions
        ],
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


def lowest_role(workspace: Workspace, tools: list[str]) -> str:
    """
    :param workspace: The workspace the tool acts in.
    :param tools: The tools the Agent is allowed after the change.
    :return: The lowest workspace role that covers what each tool needs.
    """

    known = agent_tool_type_registry.get_types()
    wanted = max(
        (
            ROLES_BY_REACH.index(ROLE_FOR_NEEDS[agent_tool_type_registry.get(n).needs])
            for n in tools
            if n in known
        ),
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
    :param needed: The lowest role that covers the Agent's tools.
    :return: What to tell the user when the identity's role is below it.
    """

    role = (run_as or {}).get("role")
    if role not in ROLES_BY_REACH or needed not in ROLES_BY_REACH:
        return None
    if ROLES_BY_REACH.index(role) >= ROLES_BY_REACH.index(needed):
        return None
    return (
        f'The identity "{run_as["name"]}" has the {role} role, but the Agent\'s '
        f"tools need {needed}: its calls will be refused until an admin raises the "
        "role or the Agent acts as another identity."
    )


def runs_by_itself(current: dict[str, Any], setup: AgentSetup) -> bool:
    """
    :param current: The Agent's setup now.
    :param setup: The proposed change.
    :return: Whether a trigger still starts the Agent after the change.
    """

    off = {
        *setup.turn_off_triggers,
        *setup.remove_triggers,
        *(change.trigger_id for change in setup.change_schedules),
    }
    return any(
        trigger["enabled"] and trigger["trigger_id"] not in off
        for trigger in current["triggers"]
    )


def acts_without_asking(
    current: dict[str, Any], setup: AgentSetup, tools_after: list[str]
) -> bool:
    """
    :param current: The Agent's setup now.
    :param setup: The proposed change.
    :param tools_after: Every tool the Agent is allowed after the change.
    :return: Whether, after the change, the Agent can open web pages or has a
        tool, action or MCP tool that changes data without asking first.
    """

    if current["web_fetch_enabled"] and setup.web_fetch_enabled is not False:
        return True

    # A newly allowed tool asks first, so only the ones the user freed count.
    asking = set(current["ask_first_tools"])
    if any(
        changes_data(name) and name not in asking
        for name in tools_after
        if name in current["allowed_tools"]
    ):
        return True
    # Actions are added turned off, so only the Agent's current ones count.
    if any(a["enabled"] and not a["ask_first"] for a in current["actions"]):
        return True
    return MCPServerTool.objects.filter(
        integration__application_id=current["agent_id"],
        integration__trashed=False,
        enabled=True,
        removed=False,
        changes_data=True,
        ask_first=False,
    ).exists()


def unattended_changes(
    current: dict[str, Any] | None, setup: AgentSetup, tools_after: list[str]
) -> list[str]:
    """
    Nobody watches an Agent a trigger starts, so this refuses a change to who it
    acts as, or to what steers the web pages it opens and its unasked changes to
    data: its instructions and what it reads on the web.

    :param current: The Agent's setup now, or None for a new Agent.
    :param setup: The proposed change.
    :param tools_after: Every tool the Agent is allowed after the change.
    :return: In plain words, each part of the change that isn't made while a
        trigger starts the Agent. Empty when the whole change can be made.
    """

    if current is None or not runs_by_itself(current, setup):
        return []
    changes = []
    current_identity = (current["run_as"] or {}).get("identity_id")
    if setup.new_identity:
        changes.append(f'run it as a new identity "{setup.new_identity.name}"')
    elif setup.run_as_identity_id and setup.run_as_identity_id != current_identity:
        changes.append("run it as another identity")
    if (
        setup.web_search_enabled
        and not current["web_search_enabled"]
        and acts_without_asking(current, setup, tools_after)
    ):
        changes.append(
            "let it search the web, as it opens web pages or changes data without "
            "asking first"
        )
    if (
        setup.instructions is not None
        and setup.instructions != current["instructions"]
        and acts_without_asking(current, setup, tools_after)
    ):
        changes.append(
            "change its instructions, as it opens web pages or changes data "
            "without asking first"
        )
    return changes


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


def check_schedule(schedule: Schedule) -> None:
    """
    :param schedule: A periodic trigger's schedule, with its timezone.
    :raises ToolInputError: When the periodic trigger would refuse it.
    """

    minimum = settings.INTEGRATIONS_PERIODIC_MINUTE_MIN
    if schedule.interval == "MINUTE" and schedule.minute < minimum:
        raise ToolInputError(
            f"For a MINUTE schedule, minute must be {minimum} or more.",
            hint="For MINUTE, minute is every how many minutes the Agent runs.",
        )
    if schedule.timezone not in get_timezones():
        raise ToolInputError(
            f"{schedule.timezone!r} is not a timezone.",
            hint="Use an IANA timezone name, such as Europe/Amsterdam or "
            "America/Los_Angeles.",
        )


def with_schedule_timezones(setup: AgentSetup, timezone: str) -> AgentSetup:
    """
    Give each new periodic trigger a schedule in the user's timezone unless it
    names one, so the saved trigger runs at the time the user meant.

    :param setup: The proposed change.
    :param timezone: The user's timezone.
    :return: The change, with a schedule and timezone on every periodic trigger.
    :raises ToolInputError: When a schedule can't be saved.
    """

    triggers = []
    for spec in setup.add_triggers:
        if spec.type == SCHEDULE_TRIGGER:
            schedule: Schedule = spec.schedule
            if not schedule.timezone:
                schedule = schedule.model_copy(update={"timezone": timezone})
            check_schedule(schedule)
            spec = spec.model_copy(update={"schedule": schedule})
        triggers.append(spec)
    changes = []
    for change in setup.change_schedules:
        schedule = change.schedule
        if not schedule.timezone:
            schedule = schedule.model_copy(update={"timezone": timezone})
        check_schedule(schedule)
        changes.append(change.model_copy(update={"schedule": schedule}))
    return setup.model_copy(
        update={"add_triggers": triggers, "change_schedules": changes}
    )


def check_schedule_changes(current: dict[str, Any] | None, setup: AgentSetup) -> None:
    """
    :param current: The Agent's setup now, or None for a new Agent.
    :param setup: The proposed change.
    :raises ToolInputError: When a schedule is changed on something that isn't a
        periodic trigger of the Agent.
    """

    periodic = {
        trigger["trigger_id"]
        for trigger in (current or {}).get("triggers", [])
        if trigger["type"] == SCHEDULE_TRIGGER
    }
    unknown = [
        str(change.trigger_id)
        for change in setup.change_schedules
        if change.trigger_id not in periodic
    ]
    if unknown:
        raise ToolInputError(
            f"Not applied. {', '.join(unknown)} is not a periodic trigger of this "
            "Agent.",
            hint="Read the Agent's triggers with get_agent.",
        )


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
    :return: The Agent's tools after the change.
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
    check_schedule_changes(current, setup)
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
    refused = unattended_changes(current, setup, tools_after)
    if refused:
        raise ToolInputError(
            "Not applied. A trigger starts this Agent by itself, so this tool doesn't "
            + "; ".join(refused)
            + ".",
            hint="Ask the user whether to turn its triggers off in the same call "
            "with turn_off_triggers, which they turn back on in the Agent's "
            "Configuration, or to make the change there themselves.",
        )
    return CheckedSetup(tools=tools, tools_after=tools_after, ask_first=ask_first)


def apply_setup(
    ctx: ToolContext,
    agent: AgentApplication | None,
    setup: AgentSetup,
    checked: CheckedSetup,
) -> AgentApplication:
    """
    Apply the setup through the actions the Agent's Configuration uses.

    :param ctx: The user and workspace the tool acts for.
    :param agent: The Agent to change, or None to create one.
    :param setup: The change.
    :param checked: The Agent's tools after the change, from check_setup.
    :return: The Agent.
    """

    user, workspace = ctx.user, ctx.workspace
    run_as_id = setup.run_as_identity_id
    if setup.new_identity:
        identity = action_type_registry.get_by_type(CreateIdentityActionType).do(
            user,
            workspace,
            name=setup.new_identity.name,
            role_uid=lowest_role(workspace, checked.tools_after),
        )
        run_as_id = identity.id
    values: dict[str, Any] = {}
    for field in (
        "instructions",
        "provider_type",
        "model_identifier",
        "web_search_enabled",
        "web_fetch_enabled",
    ):
        value = getattr(setup, field)
        if value is not None:
            values[field] = value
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
        action_type_registry.get_by_type(UpdateAgentConfigurationActionType).do(
            user, agent.id, **values
        )
    for trigger_id in setup.remove_triggers:
        action_type_registry.get_by_type(DeleteAgentTriggerActionType).do(
            user, agent.id, trigger_id
        )
    for spec in setup.add_triggers:
        action_type_registry.get_by_type(CreateAgentTriggerActionType).do(
            user,
            agent.id,
            spec.type,
            message=wrap_static_string(spec.message) if spec.message else "",
            enabled=False,
            service=spec.service_values(),
        )
    for trigger_id in setup.turn_off_triggers:
        if trigger_id not in setup.remove_triggers:
            action_type_registry.get_by_type(UpdateAgentTriggerActionType).do(
                user, agent.id, trigger_id, enabled=False
            )
    for change in setup.change_schedules:
        action_type_registry.get_by_type(UpdateAgentTriggerActionType).do(
            user,
            agent.id,
            change.trigger_id,
            enabled=False,
            service=change.schedule.service_values(),
        )
    for action_id in setup.remove_actions:
        action_type_registry.get_by_type(DeleteAgentActionActionType).do(
            user, agent.id, action_id
        )
    for spec in setup.add_actions:
        action_type_registry.get_by_type(CreateAgentActionActionType).do(
            user,
            agent.id,
            spec.type,
            name=spec.name,
            description=spec.description,
            enabled=False,
        )
    return agent


def get_revert(
    previous: dict[str, Any] | None, after: dict[str, Any], setup: AgentSetup
) -> dict[str, Any]:
    """
    :param previous: The Agent's setup before the change, or None for a new Agent.
    :param after: The Agent's setup after the change.
    :param setup: The change that was applied.
    :return: The change that puts back what can be put back, in the form
        apply_agent_setup takes, and in plain words what stays.
    """

    stays = []
    if setup.new_identity:
        stays.append(f'the identity "{setup.new_identity.name}" stays in the workspace')
    if previous is None:
        stays.append(
            f'the Agent "{after["name"]}" itself: the user can delete it from the '
            "sidebar"
        )
        return {"setup": {}, "cannot_undo": stays}

    change: dict[str, Any] = {}
    for field in (
        "name",
        "instructions",
        "provider_type",
        "model_identifier",
        "web_search_enabled",
        "web_fetch_enabled",
    ):
        if previous[field] == after[field]:
            continue
        if field == "web_fetch_enabled" and previous[field]:
            stays.append(
                "web fetch stays off: the user turns it on in the Agent's Configuration"
            )
            continue
        if field in ("provider_type", "model_identifier") and not previous[field]:
            # Taking an Agent's model away would stop it from replying.
            if field == "provider_type":
                stays.append("the Agent keeps its model")
            continue
        change[field] = "" if previous[field] is None else previous[field]
    granted = [n for n in after["allowed_tools"] if n not in previous["allowed_tools"]]
    revoked = [n for n in previous["allowed_tools"] if n not in after["allowed_tools"]]
    if granted:
        change["revoke_tools"] = granted
    if revoked:
        change["grant_tools"] = revoked
        stays += [
            f"{name} asks first now: the user turns that off in the Agent's "
            "Configuration"
            for name in revoked
            if changes_data(name) and name not in previous["ask_first_tools"]
        ]
    if previous["run_as"] != after["run_as"]:
        if previous["run_as"]:
            change["run_as_identity_id"] = previous["run_as"]["identity_id"]
        else:
            stays.append(f'the Agent keeps running as "{after["run_as"]["name"]}"')
    enabled_before = {t["trigger_id"]: t["enabled"] for t in previous["triggers"]}
    kept = {t["trigger_id"] for t in after["triggers"]}
    stays += [
        f'the trigger "{trigger["name"]}" stays deleted: the user restores it from '
        "the trash"
        for trigger in previous["triggers"]
        if trigger["trigger_id"] not in kept
    ]
    schedules_before = {t["trigger_id"]: t["schedule"] for t in previous["triggers"]}
    for trigger in after["triggers"]:
        before = enabled_before.get(trigger["trigger_id"])
        if before is None:
            change.setdefault("remove_triggers", []).append(trigger["trigger_id"])
            continue
        if trigger["schedule"] != schedules_before[trigger["trigger_id"]]:
            change.setdefault("change_schedules", []).append(
                {
                    "trigger_id": trigger["trigger_id"],
                    "schedule": schedules_before[trigger["trigger_id"]],
                }
            )
        if before and not trigger["enabled"]:
            stays.append(
                f'the trigger "{trigger["name"]}" stays turned off: the user turns '
                "it on in the Agent's Configuration"
            )
    action_ids = {action["action_id"] for action in previous["actions"]}
    kept_actions = {action["action_id"] for action in after["actions"]}
    stays += [
        f'the action "{action["name"]}" stays deleted: the user restores it from '
        "the trash"
        for action in previous["actions"]
        if action["action_id"] not in kept_actions
    ]
    added_actions = [
        action["action_id"]
        for action in after["actions"]
        if action["action_id"] not in action_ids
    ]
    if added_actions:
        change["remove_actions"] = added_actions
    return {"setup": change, "cannot_undo": stays}
