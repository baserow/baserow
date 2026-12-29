"""Agent tools shared by the clients that act for a user."""

from typing import Annotated, Any

from django.contrib.auth.models import AbstractUser
from django.db import transaction

from pydantic import Field

from baserow.contrib.agent.application_types import AgentApplicationType
from baserow.contrib.agent.models import AgentApplication
from baserow.contrib.agent.operations import ReadAgentConfigurationOperationType
from baserow.contrib.agent.service import AgentService
from baserow.core.exceptions import PermissionException
from baserow.core.operations import UpdateApplicationOperationType
from baserow.core.tools import ToolContext, tool_execution
from baserow.core.tools.applications import visible_applications
from baserow.core.tools.errors import ToolInputError

from .errors import readable_errors
from .setup import (
    apply_setup,
    check_setup,
    get_revert,
    lowest_role,
    read_setup,
    role_warning,
    with_schedule_timezones,
)
from .types import AgentSetup


def get_visible_agent(ctx: ToolContext, agent_id: int) -> AgentApplication:
    """
    :param ctx: The user and workspace the tool acts for.
    :param agent_id: The Agent to get.
    :return: The Agent.
    :raises ToolInputError: When the Agent is missing, trashed, in another workspace
        or hidden from the user.
    """

    agent = (
        visible_applications(ctx, [AgentApplicationType.type])
        .filter(id=agent_id)
        .first()
    )
    if agent is None:
        raise ToolInputError(
            f"Agent {agent_id} does not exist in this workspace.",
            hint="Call list_agents to read the Agent IDs.",
        )
    return agent.specific


def summarize_agent(user: AbstractUser, agent: AgentApplication) -> dict[str, Any]:
    """
    :param user: The user the tool acts for.
    :param agent: An Agent the user can see.
    :return: What tells Agents apart, without their instructions. Only the ID
        and name when the user may talk to the Agent but not read its setup.
    """

    try:
        setup = read_setup(user, agent)
    except PermissionException:
        return {"agent_id": agent.id, "name": agent.name}
    return {
        "agent_id": agent.id,
        "name": agent.name,
        "readiness": setup["readiness"],
        "run_as": setup["run_as"],
        "allowed_tools": setup["allowed_tools"],
        "triggers": [
            {key: trigger[key] for key in ("trigger_id", "type", "enabled")}
            for trigger in setup["triggers"]
        ],
        "actions": [action["name"] for action in setup["actions"]],
    }


@tool_execution
def list_agents(ctx: ToolContext) -> dict[str, Any]:
    """
    List the Agents in the workspace: a summary of each, without instructions. Use
    get_agent to read the full setup of one.
    """

    return {
        "agents": [
            summarize_agent(ctx.user, agent.specific)
            for agent in visible_applications(ctx, [AgentApplicationType.type])
        ]
    }


@tool_execution
def get_agent(
    ctx: ToolContext,
    agent_id: Annotated[int, Field(description="The Agent's ID from list_agents.")],
) -> dict[str, Any]:
    """
    Read one Agent's full setup: instructions, model, identity, tools, triggers and
    actions. Read it before changing an Agent with apply_agent_setup.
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
    Create an Agent, or change one, in one all-or-nothing call.

    Read list_agent_options first, and get_agent before changing an Agent. An Agent
    with tools needs an identity: run_as_identity_id, or new_identity when the user
    can create one.

    Triggers and actions are added turned off, and a granted tool that changes data
    asks first: the Agent waits until a person approves the call in Baserow. Only a
    person turns a trigger or action on, stops a tool from asking first or turns web
    fetch on, in the Agent's Configuration in Baserow. While a trigger is on, a
    change to the Agent's identity is refused. So are new instructions and turning
    web search on when the Agent opens web pages or changes data without asking.

    Returns the setup before and after the change, and warnings for the user. To
    undo the change, call this tool with revert.setup; revert.cannot_undo lists what
    stays.
    """

    user = ctx.user
    agent = get_visible_agent(ctx, agent_id) if agent_id is not None else None
    setup = with_schedule_timezones(setup, ctx.timezone or "UTC")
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
        agent = apply_setup(ctx, agent, setup, checked)
    after = read_setup(user, agent)
    allowed_before = (current or {}).get("allowed_tools") or []
    warning = role_warning(
        after["run_as"], lowest_role(ctx.workspace, after["allowed_tools"])
    )
    return {
        "changed": after != current,
        "created": current is None,
        "previous_setup": current,
        "setup": after,
        "tools_turned_on": [
            {"name": name, "asks_first": name in after["ask_first_tools"]}
            for name in after["allowed_tools"]
            if name not in allowed_before and name not in setup.grant_tools
        ],
        "revert": get_revert(current, after, setup),
        "warnings": [warning] if warning else [],
    }
