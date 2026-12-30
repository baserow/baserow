from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from functools import partial
from typing import Any

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import transaction
from django.dispatch import receiver
from django.utils import timezone

from baserow.contrib.integrations.mcp.toolset import RESERVED_MODEL_TOOL_NAME
from baserow.core.chat_runs.constants import ChatRunStepStatus
from baserow.core.chat_runs.models import ChatRun
from baserow.core.generative_ai.usage import AIUsage, AIUsageScope, ai_request_completed
from baserow.core.posthog import capture_event_without_person, capture_user_event

from .action_tools.handler import AgentActionHandler
from .channels.registries import agent_channel_type_registry
from .constants import AGENT_RUN_TYPE, AGENT_USAGE_FEATURE
from .handler import AgentHandler
from .models import (
    AgentAction,
    AgentApplication,
    AgentConversation,
    AgentMessage,
    AgentReplyStatus,
    AgentTrigger,
)
from .signals import agent_reply_finished

AGENT_RUN_FINISHED_EVENT = "agent_run_finished"
AGENT_TRIGGER_SKIPPED_EVENT = "agent_trigger_skipped"
SKIP_EPISODE_GAP = timedelta(hours=1)
AI_GENERATION_EVENT = "$ai_generation"
AI_GENERATION_RECEIVER_UID = "posthog_agent_ai_generation"
# PostHog prices these providers' cache tokens apart from their input tokens.
EXCLUSIVE_CACHE_PROVIDERS = frozenset({"anthropic"})
MCP_TOOL_LABEL = "mcp"
OTHER_TOOL_LABEL = "other"


class RunSource(StrEnum):
    """Why a run happened."""

    CHAT = "chat"
    TRIGGER = "trigger"
    CHANNEL = "channel"
    TEST = "test"


@dataclass(frozen=True)
class AgentToolLabels:
    """
    Names an Agent's tools in analytics without what people wrote: an action by its
    type, an MCP tool by its kind and an unknown tool as `other`.
    """

    action_types: dict[str, str]
    """The type of each of the Agent's actions, by the tool name it has."""
    enabled_actions: frozenset[str]
    """The tool names of the Agent's switched-on actions."""
    built_in_tools: frozenset[str]
    """The names of the tools Baserow itself offers to a reply."""

    @classmethod
    def for_agent(cls, agent_id: int) -> "AgentToolLabels":
        """
        :param agent_id: The id of the Agent.
        :return: The labels of its tools.
        """

        # A trashed action's call can still be pending; live ones win a shared name.
        actions = list(
            AgentAction.objects_and_trash.filter(agent_id=agent_id)
            .select_related("service")
            .order_by("-trashed")
        )
        return cls(
            {action.name: action.get_type_name() for action in actions},
            frozenset(
                action.name
                for action in actions
                if action.enabled and not action.trashed
            ),
            frozenset(AgentActionHandler.reserved_names()),
        )

    def label(self, tool_name: str) -> str:
        """
        :param tool_name: A tool's name as the model calls it.
        :return: The tool's label.
        """

        if tool_name in self.action_types:
            return f"action:{self.action_types[tool_name]}"
        if RESERVED_MODEL_TOOL_NAME.match(tool_name):
            return MCP_TOOL_LABEL
        if tool_name in self.built_in_tools:
            return tool_name
        return OTHER_TOOL_LABEL

    def label_unique(self, tool_names: Iterable[str]) -> list[str]:
        """
        :param tool_names: Tool names as the model calls them.
        :return: Their labels, each once and sorted.
        """

        return sorted({self.label(name) for name in tool_names})


def capture_agent_event(
    agent: AgentApplication,
    user: AbstractUser | None,
    event: str,
    properties: dict,
) -> None:
    """
    Capture an Agent's event as the member behind it, or without a person when a
    trigger or a visitor caused it.

    :param agent: The Agent.
    :param user: The member, or None.
    :param event: The event type name.
    :param properties: The event's own properties.
    """

    properties = {
        **properties,
        "agent_id": agent.id,
        "workspace_id": agent.workspace_id,
    }
    if user is None:
        capture_event_without_person(f"agent_{agent.id}", event, properties)
    else:
        capture_user_event(user, event, properties)


def get_run_source(conversation: AgentConversation, reply: AgentMessage) -> RunSource:
    """
    :param conversation: The conversation of the reply.
    :param reply: The reply the run wrote.
    :return: Why the run happened. A member continuing a trigger's conversation
        chats.
    """

    if conversation.is_test:
        return RunSource.TEST
    if not reply.unattended:
        return RunSource.CHAT
    if conversation.started_by_channel:
        return RunSource.CHANNEL
    return RunSource.TRIGGER


def get_trigger_type(conversation: AgentConversation) -> str | None:
    """
    :param conversation: A conversation, with its trigger and the trigger's service.
    :return: The service type of the trigger that started it, or None.
    """

    trigger = conversation.trigger
    return None if trigger is None else trigger.service.get_type().type


def get_channel_type(conversation: AgentConversation) -> str | None:
    """
    :param conversation: A conversation, with its channel.
    :return: The type of the channel that started it, or None when it has none.
    """

    channel = conversation.channel
    if channel is None:
        return None
    return agent_channel_type_registry.get_by_model(channel.specific_class).type


def get_enabled_tool_labels(
    agent: AgentApplication, labels: AgentToolLabels
) -> list[str]:
    """
    :param agent: The Agent.
    :param labels: The labels of its tools.
    :return: The labels of the tools it may call, sorted.
    """

    names = [
        *agent.allowed_tools.values_list("name", flat=True),
        *labels.enabled_actions,
    ]
    enabled = set(labels.label_unique(names))
    if AgentHandler().has_mcp_tools(agent):
        enabled.add(MCP_TOOL_LABEL)
    return sorted(enabled)


def seconds_between(start: datetime | None, end: datetime | None) -> float | None:
    """
    :param start: When it began, or None.
    :param end: When it ended, or None.
    :return: The seconds from start to end, or None when either is missing.
    """

    if start is None or end is None:
        return None
    return round((end - start).total_seconds(), 3)


@receiver(agent_reply_finished)
def report_run_finished(sender: Any, reply: AgentMessage, **kwargs: Any) -> None:
    """
    Receives `agent_reply_finished` and sends `agent_run_finished` once the end of
    the reply commits, also when it failed before a run started.

    :param sender: Unused.
    :param reply: The reply that ended or paused.
    """

    if settings.POSTHOG_ENABLED:
        transaction.on_commit(partial(capture_run_finished, reply.id), robust=True)


def get_run_properties(run: ChatRun | None) -> dict:
    """
    :param run: The latest run of a reply, or None when it failed before one.
    :return: The run's own error code and timings.
    """

    if run is None:
        return {"error_code": None, "queue_seconds": None, "run_seconds": None}
    return {
        "error_code": run.error_code or None,
        "queue_seconds": seconds_between(run.created_on, run.started_on),
        "run_seconds": seconds_between(
            run.started_on, run.finished_on or timezone.now()
        ),
    }


def capture_run_finished(reply_id: int) -> None:
    """
    Send `agent_run_finished` for the reply's latest run. The reply's tools are only
    sent with its final run, so that a reply paused for approvals counts them once.

    :param reply_id: The id of the reply.
    """

    reply = (
        AgentMessage.objects.select_related(
            "conversation__agent",
            "conversation__trigger__service",
            "conversation__channel",
            "conversation__owner_user",
            "sender",
        )
        .filter(id=reply_id)
        .first()
    )
    if reply is None:
        return
    conversation = reply.conversation
    agent = conversation.agent
    labels = AgentToolLabels.for_agent(agent.id)
    source = get_run_source(conversation, reply)
    steps = [] if reply.status == AgentReplyStatus.WAITING else reply.steps or []
    run = get_run_properties(
        ChatRun.objects.filter(
            run_type=AGENT_RUN_TYPE,
            chat_id=conversation.id,
            context__reply_id=reply.id,
        )
        .order_by("-created_on")
        .first()
    )
    properties = {
        **run,
        "conversation_id": conversation.id,
        "reply_id": reply.id,
        "source": source,
        "trigger_type": (
            get_trigger_type(conversation) if source == RunSource.TRIGGER else None
        ),
        "channel_type": (
            get_channel_type(conversation) if source == RunSource.CHANNEL else None
        ),
        "status": reply.status,
        "error_code": run["error_code"] or reply.error_code or None,
        "provider": agent.provider_type,
        "model": agent.model_identifier,
        "reasoning_effort": agent.reasoning_effort or None,
        "web_search_enabled": agent.web_search_enabled,
        "web_fetch_enabled": agent.web_fetch_enabled,
        "tools_enabled": get_enabled_tool_labels(agent, labels),
        "tools_called": labels.label_unique(step["tool"] for step in steps),
        "tools_failed": labels.label_unique(
            step["tool"] for step in steps if step["status"] == ChatRunStepStatus.FAILED
        ),
        "tool_call_count": len(steps),
    }
    user = {
        RunSource.CHAT: reply.sender,
        RunSource.TEST: conversation.owner_user,
    }.get(source)
    capture_agent_event(agent, user, AGENT_RUN_FINISHED_EVENT, properties)


def starts_skip_episode(trigger: AgentTrigger, reason: str, at: datetime) -> bool:
    """
    :param trigger: The trigger, with its previous skip not yet overwritten.
    :param reason: Why this firing was skipped.
    :param at: When it was skipped.
    :return: Whether the previous skip had another reason, was over an hour ago or
        fell on another UTC day.
    """

    previous = trigger.last_skipped_on
    return (
        previous is None
        or trigger.last_skipped_reason != reason
        or at - previous > SKIP_EPISODE_GAP
        or previous.astimezone(UTC).date() != at.astimezone(UTC).date()
    )


def report_trigger_skip(trigger: AgentTrigger, reason: str, at: datetime) -> None:
    """
    Send `agent_trigger_skipped` once the skip commits, only when it starts an
    episode (a new reason, an hour's gap or a new UTC day), so a burst of skipped
    firings sends one event. Call it before the skip is saved on the trigger.

    :param trigger: The skipped trigger.
    :param reason: Why it was skipped.
    :param at: When it was skipped.
    """

    if settings.POSTHOG_ENABLED and starts_skip_episode(trigger, reason, at):
        transaction.on_commit(
            partial(capture_trigger_skipped, trigger.id, reason), robust=True
        )


def capture_trigger_skipped(trigger_id: int, reason: str) -> None:
    """
    :param trigger_id: The id of the skipped trigger.
    :param reason: Why it was skipped.
    """

    trigger = (
        AgentTrigger.objects_and_trash.select_related("agent", "service")
        .filter(id=trigger_id)
        .first()
    )
    if trigger is None:
        return
    capture_agent_event(
        trigger.agent,
        None,
        AGENT_TRIGGER_SKIPPED_EVENT,
        {
            "trigger_id": trigger.id,
            "trigger_type": trigger.service.get_type().type,
            "reason": reason,
        },
    )


def get_ai_generation_properties(scope: AIUsageScope, usage: AIUsage) -> dict:
    """
    The properties of a model request as PostHog's LLM analytics prices it, without
    the prompt or the response.

    :param scope: Who prompted which model, for what.
    :param usage: The tokens the request used, cache tokens included in the input.
    :return: The event's properties.
    """

    input_tokens = usage.input_tokens
    if scope.provider_type in EXCLUSIVE_CACHE_PROVIDERS:
        input_tokens -= usage.cache_read_tokens + usage.cache_write_tokens
    properties = {
        "$ai_provider": scope.provider_type,
        "$ai_model": scope.model,
        "$ai_input_tokens": input_tokens,
        "$ai_output_tokens": usage.output_tokens,
        "$ai_cache_read_input_tokens": usage.cache_read_tokens,
        "$ai_cache_creation_input_tokens": usage.cache_write_tokens,
        "feature": scope.feature,
        "paid_by": "instance" if scope.uses_shared_key else "workspace",
        "workspace_id": scope.workspace.id,
    }
    if scope.reference_type and scope.reference_id:
        properties["$ai_trace_id"] = f"{scope.reference_type}:{scope.reference_id}"
    return properties


def capture_ai_generation(
    sender: Any, scope: AIUsageScope, usage: AIUsage, **kwargs: Any
) -> None:
    """
    Receives `ai_request_completed` and captures the Agent's requests only. Never
    queries the database: requests can come from threads that must not.

    :param sender: Unused.
    :param scope: Who prompted which model, for what.
    :param usage: The tokens the request used.
    """

    if scope.feature != AGENT_USAGE_FEATURE or scope.workspace is None:
        return
    capture_event_without_person(
        f"workspace_{scope.workspace.id}",
        AI_GENERATION_EVENT,
        get_ai_generation_properties(scope, usage),
    )


def connect_ai_generation_capture() -> None:
    """
    Capture the Agent's model requests when PostHog is enabled. Without PostHog no
    receiver is connected, because any receiver makes each request hop to a thread.
    """

    if settings.POSTHOG_ENABLED:
        ai_request_completed.connect(
            capture_ai_generation, dispatch_uid=AI_GENERATION_RECEIVER_UID
        )
