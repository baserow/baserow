"""The Agent a tool call is about."""

from baserow.contrib.agent.application_types import AgentApplicationType
from baserow.contrib.agent.models import AgentApplication
from baserow.core.tools import ToolContext
from baserow.core.tools.applications import visible_applications
from baserow.core.tools.errors import ToolInputError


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
