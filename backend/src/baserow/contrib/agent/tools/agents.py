"""Agent tools shared by the clients that act for a user."""

from collections.abc import Iterable
from typing import Annotated, Any

from django.contrib.auth.models import AbstractUser
from django.db import transaction

from pydantic import Field

from baserow.contrib.agent.application_types import AgentApplicationType
from baserow.contrib.agent.handler import AgentHandler
from baserow.contrib.agent.models import AgentApplication
from baserow.contrib.agent.operations import ReadAgentConfigurationOperationType
from baserow.contrib.agent.service import AgentService
from baserow.core.ai_provider.resolution import get_ai_provider_state
from baserow.core.handler import CoreHandler
from baserow.core.identities.handler import IdentityHandler
from baserow.core.models import Workspace
from baserow.core.operations import UpdateApplicationOperationType
from baserow.core.tools import ToolContext, tool_execution
from baserow.core.tools.applications import visible_applications
from baserow.core.types import PermissionCheck

from .errors import readable_errors
from .live_limits import check_live_limits
from .lookup import get_visible_agent
from .revert import get_revert, get_turned_off
from .setup import (
    apply_setup,
    check_setup,
    lowest_role,
    read_run_as,
    read_setup,
    role_warning,
)
from .types import AgentSetup


def _read_identities(
    workspace: Workspace, agents: Iterable[AgentApplication]
) -> dict[int, dict[str, Any]]:
    """
    :param workspace: The workspace of the Agents.
    :param agents: The Agents whose identities are read.
    :return: The identities they act as, by id, as get_agent shows them.
    """

    ids = {agent.run_as_subject_id for agent in agents if agent.run_as_subject_id}
    active = {
        id: identity
        for id, identity in IdentityHandler()
        .get_queryset(workspace, include_trash=True)
        .in_bulk(ids)
        .items()
        if identity.is_active
    }
    members = {
        id: IdentityHandler.get_workspace_user(identity)
        for id, identity in active.items()
        if not identity.profile.trashed
    }
    roles = CoreHandler().get_workspace_user_role_uids(list(members.values()))
    return {
        id: read_run_as(
            id,
            active[id].first_name if id in active else None,
            roles[members[id].id] if id in members else None,
        )
        for id in ids
    }


def summarize_agents(
    user: AbstractUser, workspace: Workspace, agent_ids: list[int]
) -> list[dict[str, Any]]:
    """
    :param user: The user the tool acts for.
    :param workspace: The workspace of the Agents.
    :param agent_ids: The Agents the user can see.
    :return: What tells the Agents apart, in the same order and without their
        instructions. Only the ID and name of an Agent the user may talk to but
        whose setup they can't read.
    """

    by_id = (
        AgentApplication.objects.select_related("workspace")
        .prefetch_related("allowed_tools", "triggers__service", "actions")
        .in_bulk(agent_ids)
    )
    agents = [by_id[id] for id in agent_ids if id in by_id]
    checks = {
        agent.id: PermissionCheck(user, ReadAgentConfigurationOperationType.type, agent)
        for agent in agents
    }
    allowed = CoreHandler().check_multiple_permissions(
        list(checks.values()), workspace=workspace
    )
    readable = {id for id, check in checks.items() if allowed[check]}
    identities = _read_identities(workspace, [a for a in agents if a.id in readable])
    handler = AgentHandler()
    locked_tools = handler.get_deactivated_tools(workspace)
    provider_state = get_ai_provider_state(workspace)

    summaries = []
    for agent in agents:
        summary = {"agent_id": agent.id, "name": agent.name}
        if agent.id in readable:
            readiness, _ = handler.get_configuration_readiness(agent, provider_state)
            tools = handler.get_tool_configuration(agent, locked_tools)
            summary |= {
                "readiness": str(readiness),
                "run_as": identities.get(agent.run_as_subject_id),
                "allowed_tools": tools["allowed_tools"],
                "triggers": [
                    {
                        "trigger_id": trigger.id,
                        "type": trigger.service.get_type().type,
                        "enabled": trigger.enabled,
                    }
                    for trigger in agent.triggers.all()
                ],
                "actions": [action.name for action in agent.actions.all()],
            }
        summaries.append(summary)
    return summaries


@tool_execution
def list_agents(ctx: ToolContext) -> dict[str, Any]:
    """
    List the Agents in the workspace: a summary of each, without instructions. Use
    get_agent to read the full setup of one.
    """

    visible = visible_applications(ctx, [AgentApplicationType.type])
    agent_ids = [agent.id for agent in visible]
    return {"agents": summarize_agents(ctx.user, ctx.workspace, agent_ids)}


@tool_execution
def get_agent(
    ctx: ToolContext,
    agent_id: Annotated[int, Field(description="The Agent's ID from list_agents.")],
) -> dict[str, Any]:
    """
    Read one Agent's full setup: instructions, model, suggested messages, identity,
    tools, triggers and actions. Read it before changing an Agent with
    apply_agent_setup, whose update_triggers takes the values of a trigger as they are
    shown here, with its type and enabled left out, and update_actions those of an
    action, with its type, ask_first and missing left out.

    What an action still needs is in its missing, by field. A value that may be a
    credential is shown as ••••••••: it is kept as long as you leave it out, or send
    it back exactly where and as it is shown.

    The URL of a webhook trigger and the address of an email trigger start the Agent,
    so they aren't in the result: the user copies them from the Agent's Configuration
    in Baserow.
    """

    agent = get_visible_agent(ctx, agent_id)
    with readable_errors():
        return read_setup(ctx.user, agent)


@tool_execution
def apply_agent_setup(
    ctx: ToolContext,
    setup: Annotated[AgentSetup, Field(description="The setup, or what to change.")],
    agent_id: Annotated[
        int | None,
        Field(description="The Agent to edit, or null to create a new Agent."),
    ] = None,
) -> dict[str, Any]:
    """
    Create an Agent, or change one, in one all-or-nothing call. To take a change back,
    call this again with its revert.setup, without what an error names when that is
    refused; revert.cannot_undo lists what stays.

    First read list_agent_options, with the trigger and action types you add or change
    in describe, and get_agent before changing an Agent. An Agent with tools needs an
    identity: run_as_identity_id, or new_identity when the user can create one.

    Only a person, in the Agent's Configuration in Baserow, turns a trigger on, stops a
    tool or action from asking first, turns web fetch on, and enters a password or API
    key. Never ask for a secret: the integration you pick with integration_id holds it.

    Triggers are added turned off, and turned off when their values really change:
    triggers_turned_off lists them. An action is added on when nothing is missing, and
    off otherwise. A tool or action that changes data asks first once added or changed:
    the Agent waits until a person approves the call.

    While a trigger is on, another identity is refused. So are new instructions, web
    search, and adding, turning on or rewording an action when the Agent opens web
    pages, changes data or uses a connected app without asking. Tell the user why, and
    ask whether to turn the trigger off in the same call.

    While an action keeps a hidden value, its address and integration can't change.

    Returns the setup before (no instructions) and after, and warnings for the user.
    """

    user = ctx.user
    agent = get_visible_agent(ctx, agent_id) if agent_id is not None else None
    with readable_errors(), transaction.atomic():
        current = None
        if agent is not None:
            # Locked so the checks see what is saved, and a rename saves no old row.
            agent = AgentService().get_authorized_agent(
                user,
                agent.id,
                UpdateApplicationOperationType.type,
                ReadAgentConfigurationOperationType.type,
                for_update=True,
            )
            current = read_setup(user, agent)
        checked = check_setup(ctx, agent, current, setup)
        check_live_limits(current, setup, checked)
        agent = apply_setup(ctx, agent, current, setup, checked)
        # The actions saved another copy, so this one still has the old identity.
        agent.refresh_from_db()
        after = read_setup(user, agent)
        revert = get_revert(current, after, setup, checked)
    allowed_before = (current or {}).get("allowed_tools") or []
    needed = lowest_role(
        ctx.workspace, after["allowed_tools"], [a["type"] for a in after["actions"]]
    )
    warning = role_warning(after["run_as"], needed)
    # Instructions can be long, and the revert has them when they changed.
    previous = current and {n: v for n, v in current.items() if n != "instructions"}
    return {
        # A hidden value that was replaced reads the same.
        "changed": after != current
        or any("service" in values for values in checked.action_changes.values()),
        "created": current is None,
        "previous_setup": previous,
        "setup": after,
        "tools_turned_on": [
            {"name": name, "asks_first": name in after["ask_first_tools"]}
            for name in after["allowed_tools"]
            if name not in allowed_before and name not in setup.grant_tools
        ],
        **{
            f"{kind}s_turned_off": [
                {
                    f"{kind}_id": item[f"{kind}_id"],
                    "type": item["type"],
                    "name": item["name"],
                }
                for item in get_turned_off(
                    (current or {}).get(f"{kind}s", []),
                    after[f"{kind}s"],
                    f"{kind}_id",
                )
            ]
            for kind in ("trigger", "action")
        },
        "revert": revert,
        "warnings": [warning] if warning else [],
    }
