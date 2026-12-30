"""Tools that test an Agent, shared by the clients that act for a user."""

from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from pydantic import Field, ValidationError

from baserow.contrib.agent.action_tools.errors import classify_action_failure
from baserow.contrib.agent.action_tools.handler import AgentActionHandler
from baserow.contrib.agent.action_tools.inputs import build_input_model
from baserow.contrib.agent.action_tools.registries import agent_action_type_registry
from baserow.contrib.agent.action_tools.service import AgentActionService
from baserow.contrib.agent.actions import (
    CreateAgentConversationActionType,
    TestAgentActionType,
)
from baserow.contrib.agent.handler import AgentHandler
from baserow.contrib.agent.models import (
    AgentConversation,
    AgentMessage,
    AgentToolApproval,
)
from baserow.contrib.agent.service import AgentService
from baserow.core.action.registries import action_type_registry
from baserow.core.chat_runs.constants import ChatRunStepStatus
from baserow.core.chat_runs.tool_input import shorten_text
from baserow.core.services.exceptions import DispatchException
from baserow.core.tools import ToolContext, tool_execution
from baserow.core.tools.applications import MAX_PAGE_SIZE
from baserow.core.tools.errors import (
    INTERNAL_ERROR_MESSAGE,
    ToolInputError,
    format_validation_error,
)
from baserow.core.tools.results import fit_result, fit_values, json_length

from .errors import readable_errors
from .lookup import get_visible_agent

# A text and its steps fit in a conversation together, however they are escaped.
MAX_CONVERSATION_CHARACTERS = 50_000
MAX_TEXT_CHARACTERS = 8_000
MAX_STEPS_CHARACTERS = 33_000
MAX_STEP_INPUT_CHARACTERS = 1_000
MAX_ITEM_ERRORS_CHARACTERS = 2_000
MAX_PREVIEW_CHARACTERS = 20_000
MAX_STEPS = 15

Origin = Literal["person", "trigger", "channel"]
_ORIGIN_FILTERS: dict[Origin | None, dict[str, bool]] = {
    None: {},
    "person": {"started_by_trigger": False, "started_by_channel": False},
    "trigger": {"started_by_trigger": True},
    "channel": {"started_by_channel": True},
}

TestedAgentId = Annotated[int, Field(description="The Agent, from list_agents.")]
TestPrompt = Annotated[
    str | None,
    Field(
        description="The message to send: as a visitor in the test of a channel, "
        "else as the user."
    ),
]
TestedTriggerId = Annotated[
    int | None,
    Field(description="The trigger to test as if an event started it, from get_agent."),
]
SampleEvent = Annotated[
    dict[str, Any] | None,
    Field(
        description="The event to test the trigger with. The "
        "sample_event of the trigger's type, from list_agent_options with the type in "
        "describe, lists its fields. Leave it out to test a trigger on rows or "
        "comments with the table's newest row, and a schedule, webhook or email "
        "trigger with a made-up event."
    ),
]
TestedChannelId = Annotated[
    int | None,
    Field(description="The channel to test as a visitor of it, from get_agent."),
]
ContinuedConversationUuid = Annotated[
    UUID | None,
    Field(description="The test to continue, which the user started."),
]
ConversationUuid = Annotated[
    UUID,
    Field(
        description="The conversation_uuid from test_agent or list_agent_conversations."
    ),
]
OriginFilter = Annotated[
    Origin | None,
    Field(
        description="Only the conversations a person, a trigger or a visitor of a "
        "channel started, tests included. All of them when left out."
    ),
]
OnlyWaiting = Annotated[
    bool,
    Field(description="Only the conversations with a call waiting for a decision."),
]
ConversationsLimit = Annotated[
    int, Field(ge=1, le=MAX_PAGE_SIZE, description="The most conversations to list.")
]
MessagesLimit = Annotated[
    int, Field(ge=1, le=MAX_PAGE_SIZE, description="The most messages to read.")
]
PreviewedActionId = Annotated[
    int, Field(description="The action to preview, from get_agent.")
]
PreviewInputs = Annotated[
    dict[str, Any],
    Field(description="A value for each of the action's inputs, by name."),
]


def _check_one_target(
    prompt: str | None,
    trigger_id: int | None,
    event: dict[str, Any] | None,
    channel_id: int | None,
    conversation_uuid: UUID | None,
) -> None:
    """
    :raises ToolInputError: When the arguments of `test_agent` don't name exactly one
        way to test.
    """

    targets = (trigger_id, channel_id, conversation_uuid)
    given = sum(target is not None for target in targets)
    takes_prompt = trigger_id is None
    if (
        given > 1
        or takes_prompt != (prompt is not None)
        or (event is not None and trigger_id is None)
    ):
        raise ToolInputError(
            "Give one thing to test: prompt alone, trigger_id with an optional event, "
            "channel_id with prompt, or conversation_uuid with prompt."
        )


def _get_origin(conversation: AgentConversation) -> Origin:
    """
    :param conversation: A conversation.
    :return: What started it. A test counts as what it tests.
    """

    if conversation.started_by_trigger:
        return "trigger"
    return "channel" if conversation.started_by_channel else "person"


@tool_execution
def test_agent(
    ctx: ToolContext,
    agent_id: TestedAgentId,
    prompt: TestPrompt = None,
    trigger_id: TestedTriggerId = None,
    event: SampleEvent = None,
    channel_id: TestedChannelId = None,
    conversation_uuid: ContinuedConversationUuid = None,
) -> dict[str, Any]:
    """
    Test an Agent with a prompt, or test one of its triggers or channels, in a
    conversation only the user sees. Every tool that changes data, every tool of a
    connected app, every action and every web page to open asks first in it, so the
    test changes nothing until the user approves a call in Baserow. The trigger or
    channel may be off, and stays as it is.

    Give one of: prompt alone, trigger_id with an optional event, channel_id with
    prompt, or conversation_uuid with prompt to continue a test.

    Returns the conversation's uuid and title, and message, which the Agent replies to.
    It replies in the background: read the reply with get_agent_conversation.
    """

    _check_one_target(prompt, trigger_id, event, channel_id, conversation_uuid)
    agent = get_visible_agent(ctx, agent_id)
    needs_setup = trigger_id is not None or channel_id is not None
    with readable_errors(role="Builder" if needs_setup else "Editor"):
        if trigger_id is None and channel_id is None and conversation_uuid is None:
            created = action_type_registry.get_by_type(
                CreateAgentConversationActionType
            ).do(ctx.user, agent.id, uuid4(), uuid4(), prompt, is_test=True)
        else:
            created = action_type_registry.get_by_type(TestAgentActionType).do(
                ctx.user,
                agent.id,
                content=prompt,
                trigger_id=trigger_id,
                sample=event,
                channel_id=channel_id,
                conversation_uuid=conversation_uuid,
            )
    content = created.message.content
    message = shorten_text(content, MAX_TEXT_CHARACTERS)
    return {
        "agent_id": agent.id,
        "conversation_uuid": str(created.conversation.uuid),
        "conversation_title": created.conversation.title,
        "message": message,
        **({} if message == content else {"truncated": True}),
    }


@tool_execution
def list_agent_conversations(
    ctx: ToolContext,
    agent_id: TestedAgentId,
    origin: OriginFilter = None,
    only_waiting: OnlyWaiting = False,
    limit: ConversationsLimit = 20,
) -> dict[str, Any]:
    """
    List the conversations of an Agent that the user can read, newest activity first:
    their own private ones and the shared ones, such as those a trigger or a visitor
    started. Use it to see what the Agent did, or which calls wait for a decision.

    origin says who or what started a conversation, and is_test that it is a test.
    has_more is true when there are more than limit. Read one with
    get_agent_conversation.
    """

    agent = get_visible_agent(ctx, agent_id)
    with readable_errors(role="Viewer"):
        conversations = AgentService().list_conversations(
            ctx.user,
            agent.id,
            has_pending_approvals=only_waiting or None,
            **_ORIGIN_FILTERS[origin],
        )
    listed = list(conversations.order_by("-updated_on", "-id")[: limit + 1])
    page = listed[:limit]
    waiting = AgentHandler().get_conversation_pending_approval_counts(
        [conversation.id for conversation in page]
    )
    return {
        "conversations": [
            {
                "conversation_uuid": str(conversation.uuid),
                "title": conversation.title,
                "origin": _get_origin(conversation),
                "is_test": conversation.is_test,
                "updated_on": conversation.updated_on.isoformat(),
                "waiting_for_approval": bool(waiting.get(conversation.id)),
            }
            for conversation in page
        ],
        "has_more": len(listed) > limit,
    }


def _cut_longest_values(values: dict[str, Any], max_length: int) -> dict[str, Any]:
    """
    :param values: An object that takes more than ``max_length`` characters as JSON.
    :param max_length: The characters it may take.
    :return: The object in the same order, with its short values whole.
    """

    by_length = dict(sorted(values.items(), key=lambda item: json_length(item[1])))
    fitted = fit_values(by_length, max_length) or {}
    return {name: fitted[name] for name in values if name in fitted}


def _fit_step_input(step_input: dict[str, Any]) -> dict[str, Any]:
    """
    :param step_input: What a call's step shows of its request.
    :return: The same, with its longest values cut when it's long, marked truncated.
    """

    values = step_input.get("values")
    if not isinstance(values, dict) or json_length(step_input) <= (
        MAX_STEP_INPUT_CHARACTERS
    ):
        return fit_result(step_input, MAX_STEP_INPUT_CHARACTERS)
    return {
        "values": _cut_longest_values(values, MAX_STEP_INPUT_CHARACTERS),
        "truncated": True,
    }


def _read_step(step: dict[str, Any], decision: str | None) -> dict[str, Any]:
    """
    :param step: A saved step of a reply.
    :param decision: The status of its approval, or None for a call that had none.
    :return: What a client reads of it. The input of a call that waits for a decision
        is in held_calls. One decided while others wait has its decision as status.
    """

    read = {
        key: step[key]
        for key in ("tool", "status", "input", "error_code", "error_message")
        if step.get(key)
    }
    if step.get("status") == ChatRunStepStatus.WAITING and decision:
        if decision == AgentToolApproval.Status.PENDING:
            read.pop("input", None)
        else:
            read["status"] = decision
    if "input" in read:
        read["input"] = _fit_step_input(read["input"])
    if step.get("item_errors"):
        errors = fit_result(
            {"results": step["item_errors"]}, MAX_ITEM_ERRORS_CHARACTERS
        )
        read["item_errors"] = errors["results"]
        if "truncated" in errors:
            read["truncated"] = True
    return read


def _read_message(message: AgentMessage) -> dict[str, Any]:
    """
    :param message: A message of a conversation.
    :return: What a client reads of it, without naming who sent it. `truncated` says
        that its text or steps were cut.
    """

    text = shorten_text(message.content, MAX_TEXT_CHARACTERS)
    read = {"role": message.role, "text": text}
    truncated = text != message.content
    if message.role == AgentMessage.Role.ASSISTANT:
        decisions = {item.step_id: item.status for item in message.approvals.all()}
        saved = [step for step in message.steps or [] if isinstance(step, dict)]
        steps = [
            _read_step(step, decisions.get(step.get("id")))
            for step in saved[-MAX_STEPS:]
        ]
        while json_length(steps) > MAX_STEPS_CHARACTERS:
            steps.pop(0)
        truncated = truncated or len(steps) < len(saved)
        read |= {
            "status": message.status,
            "error_code": message.error_code,
            "steps": steps,
        }
    return {**read, "truncated": True} if truncated else read


def _read_held_calls(reply: AgentMessage) -> list[dict[str, Any]]:
    """
    :param reply: A reply, with its approvals.
    :return: Its calls that wait for a decision, with the whole request the person
        deciding reads. What a step hides, such as an API key, stays hidden.
    """

    inputs = {
        step.get("id"): step.get("input") or {}
        for step in reply.steps or []
        if isinstance(step, dict)
    }
    return [
        {
            "tool": approval.tool_name,
            "held_by_test": approval.held_by_test,
            "input": inputs.get(approval.step_id, {}),
        }
        for approval in reply.approvals.all()
        if approval.status == AgentToolApproval.Status.PENDING
    ]


@tool_execution
def get_agent_conversation(
    ctx: ToolContext,
    agent_id: TestedAgentId,
    conversation_uuid: ConversationUuid,
    limit: MessagesLimit = 20,
) -> dict[str, Any]:
    """
    Read the last messages of a conversation with an Agent, oldest first. A reply of
    the Agent has role assistant, with its status, the tools it called in steps, and
    the calls that wait for a decision in held_calls. A step that is done can still
    have item_errors: the items of the call that failed.

    status is that of the last reply. While it is queued or running the Agent is still
    replying: call this tool again later. When it is waiting, no tool decides a call in
    held_calls: the user does in Baserow, in the conversation with this title on the
    Agent's page. A call with held_by_test asks only because this is a test. Outside a
    test it runs without approval.

    has_more says that older messages were left out, and truncated that a text or some
    steps were cut. The input of a held call is whole up to 256 KB, and says truncated
    above that.
    """

    agent = get_visible_agent(ctx, agent_id)
    with readable_errors(role="Viewer"):
        conversation, messages = AgentService().list_messages(
            ctx.user, agent.id, conversation_uuid
        )
    newest = list(messages[: limit + 1])
    fitted = fit_result(
        {"results": [_read_message(message) for message in newest[:limit]]},
        MAX_CONVERSATION_CHARACTERS,
    )["results"]
    for message, read in zip(newest, fitted):
        if message.role == AgentMessage.Role.ASSISTANT:
            read["held_calls"] = _read_held_calls(message)
    return {
        "conversation_uuid": str(conversation.uuid),
        "title": conversation.title,
        "origin": _get_origin(conversation),
        "is_test": conversation.is_test,
        "status": next((read["status"] for read in fitted if "status" in read), None),
        "messages": fitted[::-1],
        "has_more": len(newest) > len(fitted),
    }


@tool_execution
def preview_agent_action(
    ctx: ToolContext,
    agent_id: TestedAgentId,
    action_id: PreviewedActionId,
    inputs: PreviewInputs,
) -> dict[str, Any]:
    """
    Show what an Agent's action would send for some inputs. Nothing is run or sent, so
    it doesn't show whether the call would succeed.

    values is the request as the person approving a call reads it, where a value that
    may be a credential is shown as ••••••••. When the action isn't complete, missing
    says what it needs, by field, and values is empty. truncated says that a long value
    was cut.
    """

    agent = get_visible_agent(ctx, agent_id)
    with readable_errors():
        action = AgentActionService().get_action(ctx.user, agent.id, action_id)
        missing = AgentActionHandler().get_configuration_errors(action)
        if missing:
            return {"values": {}, "missing": missing}
        action_type = agent_action_type_registry.get(action.get_type_name())
        try:
            resolved_values = action_type.prepare(action, inputs)
            values = action_type.get_preview(action, resolved_values, inputs)["values"]
        except ValidationError as exc:
            raise ToolInputError(
                format_validation_error(exc, build_input_model(action.inputs))
            ) from exc
        except DispatchException as exc:
            error, _ = classify_action_failure(action_type.type, exc)
            raise ToolInputError(error.message or INTERNAL_ERROR_MESSAGE) from exc
    if json_length(values) <= MAX_PREVIEW_CHARACTERS:
        return {"values": values, "missing": {}}
    return {
        "values": _cut_longest_values(values, MAX_PREVIEW_CHARACTERS),
        "missing": {},
        "truncated": True,
    }
