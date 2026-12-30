"""Tools that test an Agent, shared by the clients that act for a user."""

import re
from typing import Annotated, Any
from uuid import UUID, uuid4

from django.utils.translation import gettext as _

from pydantic import Field

from baserow.contrib.agent.actions import CreateAgentConversationActionType
from baserow.contrib.agent.models import AgentMessage, AgentReplyStatus
from baserow.contrib.agent.service import AgentService
from baserow.core.action.registries import action_type_registry
from baserow.core.tools import ToolContext, tool_execution

from .errors import readable_errors
from .lookup import get_visible_agent


def get_test_title(prompt: str) -> str:
    """
    :param prompt: The message a test opens with.
    :return: The test conversation's title, which says once that it is a test.
    """

    if re.match(r"\s*test\b", prompt, re.IGNORECASE):
        return prompt.strip()
    return _("Test: %(prompt)s") % {"prompt": prompt}


@tool_execution
def test_agent(
    ctx: ToolContext,
    agent_id: Annotated[int, Field(description="The Agent to test.")],
    prompt: Annotated[
        str,
        Field(
            description="The message the test opens with. To test a row trigger, "
            "give a row with its id, or say the row is a sample that isn't saved so "
            "the Agent says what it would do instead of looking it up."
        ),
    ],
) -> dict[str, Any]:
    """
    Start a test conversation with an Agent. Every tool that changes data, every
    tool of a connected app and every action asks first in it, so the test changes
    nothing until the user approves a call in Baserow.

    Returns the conversation's uuid and title. The Agent replies in the background:
    read the reply with get_agent_conversation.
    """

    agent = get_visible_agent(ctx, agent_id)
    with readable_errors():
        result = action_type_registry.get_by_type(CreateAgentConversationActionType).do(
            ctx.user,
            agent.id,
            uuid4(),
            uuid4(),
            prompt,
            is_test=True,
            title=get_test_title(prompt),
        )
    return {
        "agent_id": agent.id,
        "conversation_uuid": str(result.conversation.uuid),
        "conversation_title": result.conversation.title,
    }


@tool_execution
def get_agent_conversation(
    ctx: ToolContext,
    agent_id: Annotated[int, Field(description="The Agent of the conversation.")],
    conversation_uuid: Annotated[
        UUID, Field(description="The conversation_uuid test_agent returned.")
    ],
) -> dict[str, Any]:
    """
    Read the Agent's last reply in a conversation as it is now: its status, text, the
    tools it called and the calls waiting for the user's decision. While the status
    is queued or running the Agent is still replying: call this tool again later.

    No tool decides a call in waiting_for_approval: the user approves or rejects it in
    Baserow, in the conversation called conversation_title on the Agent's page.
    """

    agent = get_visible_agent(ctx, agent_id)
    with readable_errors():
        conversation, messages = AgentService().list_messages(
            ctx.user, agent.id, conversation_uuid
        )
    reply = messages.filter(role=AgentMessage.Role.ASSISTANT).order_by("-id").first()
    if reply is None:
        return {
            "status": AgentReplyStatus.QUEUED,
            "conversation_title": conversation.title,
        }
    return {
        "status": reply.status,
        "error_code": reply.error_code,
        "text": reply.content,
        "steps": [
            {
                key: step.get(key)
                for key in ("tool", "status", "input", "error_code", "error_message")
                if step.get(key) is not None
            }
            for step in (reply.steps or [])
            if isinstance(step, dict)
        ],
        "waiting_for_approval": [
            approval.tool_name
            for approval in reply.approvals.all()
            if approval.status == "pending"
        ],
        "is_test": conversation.is_test,
        "conversation_title": conversation.title,
    }
