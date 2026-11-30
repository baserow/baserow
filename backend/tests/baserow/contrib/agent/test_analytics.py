from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import ANY, call, patch
from uuid import uuid4

from django.test import override_settings

import pytest
from asgiref.sync import async_to_sync
from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from baserow.contrib.agent.actions import CreateAgentConversationActionType
from baserow.contrib.agent.analytics import (
    AI_GENERATION_RECEIVER_UID,
    AgentToolLabels,
    capture_ai_generation,
    capture_run_finished,
    connect_ai_generation_capture,
    get_run_source,
    report_run_finished,
    report_trigger_skip,
)
from baserow.contrib.agent.chat_run_type import AgentChatRunType
from baserow.contrib.agent.constants import AGENT_RUN_LIMIT_REACHED
from baserow.contrib.agent.handler import AgentHandler
from baserow.contrib.agent.models import (
    AgentAllowedTool,
    AgentChannel,
    AgentConversation,
    AgentMessage,
    AgentReplyStatus,
    AgentTrigger,
)
from baserow.contrib.agent.triggers.dispatcher import AgentTriggerDispatcher
from baserow.contrib.agent.types import AgentReplyResult
from baserow.core.action.registries import action_type_registry
from baserow.core.chat_runs.constants import ChatRunErrorCode
from baserow.core.chat_runs.handler import ChatRunHandler
from baserow.core.chat_runs.models import ChatRun, ChatRunStatus
from baserow.core.chat_runs.runner import _finish
from baserow.core.chat_runs.types import ChatRunOutcome
from baserow.core.generative_ai.usage import (
    AIUsage,
    AIUsageScope,
    UsageReportingModel,
    ai_request_completed,
)
from baserow.core.models import Workspace

USAGE = AIUsage(
    input_tokens=170, output_tokens=10, cache_read_tokens=50, cache_write_tokens=20
)


def step(tool: str, status: str) -> dict:
    return {
        "id": str(uuid4()),
        "tool": tool,
        "status": status,
        "changes_data": False,
        "input": {},
        "facts": {},
    }


def agent_scope(feature: str = "agent", **kwargs) -> AIUsageScope:
    return AIUsageScope(
        kwargs.pop("provider_type", "openai"),
        "gpt-test",
        kwargs.pop("uses_shared_key", True),
        feature=feature,
        workspace=Workspace(id=7),
        **kwargs,
    )


@pytest.fixture
def capture_events(settings, django_capture_on_commit_callbacks):
    """Sends PostHog events to mocks once the work inside the block commits."""

    settings.POSTHOG_ENABLED = True

    @contextmanager
    def capturing():
        with (
            patch("baserow.contrib.agent.analytics.capture_user_event") as member,
            patch(
                "baserow.contrib.agent.analytics.capture_event_without_person"
            ) as without_person,
            django_capture_on_commit_callbacks(execute=True),
        ):
            yield SimpleNamespace(member=member, without_person=without_person)

    return capturing


@pytest.fixture
def chat_run(data_fixture, configured_agent) -> ChatRun:
    user = data_fixture.create_user()
    agent = configured_agent(user=user)
    created = action_type_registry.get_by_type(CreateAgentConversationActionType).do(
        user, agent.id, uuid4(), uuid4(), "Hi"
    )
    run = ChatRun.objects.get(run_type="agent", chat_id=created.conversation.id)
    run.started_on = run.created_on + timedelta(seconds=2)
    run.save(update_fields=["started_on"])
    return run


@pytest.mark.django_db
def test_tool_labels_leave_out_what_people_wrote(data_fixture):
    action = data_fixture.create_agent_action(name="Email the boss")
    trashed = data_fixture.create_agent_action(agent=action.agent, name="Old action")
    trashed.trashed = True
    trashed.save(update_fields=["trashed"])
    labels = AgentToolLabels.for_agent(action.agent_id)

    names = [
        "Email the boss",
        "Old action",
        "mcp12_create_issue",
        "create_rows",
        "web_search",
        "ask_person",
        "Renamed action",
    ]
    assert [labels.label(name) for name in names] == [
        "action:smtp_email",
        "action:smtp_email",
        "mcp",
        "create_rows",
        "web_search",
        "ask_person",
        "other",
    ]


@pytest.mark.parametrize(
    "conversation, reply, source",
    [
        ({"is_test": True}, {}, "test"),
        ({}, {}, "chat"),
        ({"started_by_trigger": True}, {}, "chat"),
        ({"started_by_trigger": True}, {"unattended": True}, "trigger"),
        ({"started_by_channel": True}, {"unattended": True}, "channel"),
    ],
)
def test_a_run_source_is_why_the_reply_was_asked(conversation, reply, source):
    assert (
        get_run_source(AgentConversation(**conversation), AgentMessage(**reply))
        == source
    )


@pytest.mark.django_db
def test_a_finished_chat_run_is_sent_as_the_member_with_the_reply_tools(
    chat_run, data_fixture, capture_events
):
    conversation = AgentConversation.objects.get(id=chat_run.chat_id)
    agent = conversation.agent
    data_fixture.create_agent_action(agent=agent, name="Email the boss")
    AgentAllowedTool.objects.create(agent=agent, name="create_rows")
    result = AgentReplyResult(
        text="Done",
        steps=[step("create_rows", "done"), step("Email the boss", "failed")],
    )

    with capture_events() as events:
        AgentChatRunType().persist_outcome(
            chat_run, ChatRunOutcome(ChatRunStatus.COMPLETED, result=result)
        )

    events.member.assert_called_once_with(
        chat_run.created_by,
        "agent_run_finished",
        {
            "agent_id": agent.id,
            "workspace_id": agent.workspace_id,
            "conversation_id": conversation.id,
            "reply_id": chat_run.context["reply_id"],
            "source": "chat",
            "trigger_type": None,
            "channel_type": None,
            "status": "completed",
            "error_code": None,
            "queue_seconds": 2.0,
            "run_seconds": ANY,
            "provider": "openai",
            "model": "test-model",
            "reasoning_effort": None,
            "web_search_enabled": False,
            "web_fetch_enabled": False,
            "tools_enabled": ["action:smtp_email", "create_rows"],
            "tools_called": ["action:smtp_email", "create_rows"],
            "tools_failed": ["action:smtp_email"],
            "tool_call_count": 2,
        },
    )


@pytest.mark.django_db
def test_a_waiting_run_leaves_the_reply_tools_to_its_final_run(
    chat_run, capture_events
):
    AgentMessage.objects.filter(id=chat_run.context["reply_id"]).update(
        status=AgentReplyStatus.WAITING, steps=[step("create_rows", "waiting")]
    )

    with capture_events() as events:
        capture_run_finished(chat_run.context["reply_id"])

    properties = events.member.call_args.args[2]
    assert (
        properties["status"],
        properties["tools_called"],
        properties["tool_call_count"],
    ) == ("waiting", [], 0)


@pytest.mark.django_db
def test_a_resumed_reply_is_sent_to_the_member_who_asked_not_the_approver(
    chat_run, data_fixture, capture_events
):
    asker = AgentMessage.objects.get(id=chat_run.context["reply_id"]).sender
    approver = data_fixture.create_user()
    ChatRun.objects.filter(id=chat_run.id).update(created_by=approver)
    chat_run.refresh_from_db()

    with capture_events() as events:
        capture_run_finished(chat_run.context["reply_id"])

    assert asker is not None and asker != approver
    assert events.member.call_args.args[0] == asker


@pytest.mark.django_db
@pytest.mark.parametrize("started_by", ["trigger", "channel"])
def test_trigger_and_channel_runs_are_sent_without_a_person(
    data_fixture, capture_events, started_by
):
    agent = data_fixture.create_agent_application()
    if started_by == "trigger":
        conversation = data_fixture.create_shared_agent_conversation(agent=agent)
    else:
        conversation = data_fixture.create_channel_conversation(
            channel=data_fixture.create_agent_channel(agent=agent)
        )
    reply = data_fixture.create_agent_message(
        conversation=conversation,
        role=AgentMessage.Role.ASSISTANT,
        status=AgentReplyStatus.FAILED,
        error_code="agent_not_ready",
        unattended=True,
    )
    run = ChatRun.objects.create(
        run_type="agent",
        chat_id=conversation.id,
        workspace=agent.workspace,
        context={"reply_id": reply.id},
    )

    with (
        capture_events() as events,
        patch(
            "baserow.contrib.agent.analytics.agent_channel_type_registry.get_by_model"
        ) as channel_type,
    ):
        channel_type.return_value.type = "public_chat"
        capture_run_finished(reply.id)

    distinct_id, event, properties = events.without_person.call_args.args
    assert (distinct_id, event) == (f"agent_{agent.id}", "agent_run_finished")
    keys = ("source", "trigger_type", "channel_type", "status", "error_code")
    assert {key: properties[key] for key in keys} == {
        "source": started_by,
        "trigger_type": "periodic" if started_by == "trigger" else None,
        "channel_type": "public_chat" if started_by == "channel" else None,
        "status": "failed",
        "error_code": "agent_not_ready",
    }
    assert properties["queue_seconds"] is None
    expected_calls = [call(AgentChannel)] if started_by == "channel" else []
    assert channel_type.call_args_list == expected_calls


@pytest.mark.django_db
def test_a_run_whose_outcome_cannot_be_saved_still_sends_its_failure(
    chat_run, capture_events
):
    claimed = ChatRunHandler().claim_run(chat_run.id)
    outcome = ChatRunOutcome(ChatRunStatus.COMPLETED, result=AgentReplyResult(text=""))

    with (
        patch.object(AgentChatRunType, "persist_outcome", side_effect=Exception),
        capture_events() as events,
    ):
        _finish(AgentChatRunType(), claimed, outcome)

    events.member.assert_called_once()
    properties = events.member.call_args.args[2]
    assert (properties["status"], properties["error_code"]) == (
        "failed",
        ChatRunErrorCode.PERSIST_FAILED,
    )


@pytest.mark.django_db
def test_a_reply_that_fails_before_a_run_still_sends_its_failure(
    data_fixture, capture_events
):
    agent = data_fixture.create_agent_application()
    conversation = data_fixture.create_shared_agent_conversation(agent=agent)
    reply = data_fixture.create_agent_message(
        conversation=conversation,
        role=AgentMessage.Role.ASSISTANT,
        status=AgentReplyStatus.RUNNING,
        unattended=True,
    )

    with capture_events() as events:
        AgentHandler().finish_reply(
            reply.id, ChatRunStatus.FAILED, AGENT_RUN_LIMIT_REACHED, None
        )

    properties = events.without_person.call_args.args[2]
    keys = ("source", "status", "error_code", "queue_seconds", "run_seconds")
    assert {key: properties[key] for key in keys} == {
        "source": "trigger",
        "status": "failed",
        "error_code": AGENT_RUN_LIMIT_REACHED,
        "queue_seconds": None,
        "run_seconds": None,
    }


@pytest.mark.django_db
@pytest.mark.parametrize("hook", ["on_run_lost", "on_run_not_started"])
def test_a_lost_or_not_started_run_sends_its_end(chat_run, capture_events, hook):
    chat_run.status = ChatRunStatus.FAILED
    chat_run.error_code = ChatRunErrorCode.NOT_STARTED
    args = [[]] if hook == "on_run_lost" else []

    with capture_events() as events:
        getattr(AgentChatRunType(), hook)(chat_run, *args)

    properties = events.member.call_args.args[2]
    assert (properties["status"], properties["error_code"]) == (
        "failed",
        ChatRunErrorCode.NOT_STARTED,
    )


@pytest.mark.django_db
def test_a_burst_of_skips_sends_one_event_per_episode(data_fixture, capture_events):
    trigger = data_fixture.create_agent_trigger()
    start = datetime(2026, 11, 27, 23, tzinfo=UTC)
    skips = [
        (AgentTrigger.SkipReason.RATE_LIMITED, start),
        (AgentTrigger.SkipReason.RATE_LIMITED, start + timedelta(minutes=5)),
        (AgentTrigger.SkipReason.QUEUE_FULL, start + timedelta(minutes=6)),
        (AgentTrigger.SkipReason.QUEUE_FULL, start + timedelta(minutes=61)),
        (AgentTrigger.SkipReason.QUEUE_FULL, start + timedelta(minutes=150)),
    ]

    with capture_events() as events:
        for reason, at in skips:
            AgentTriggerDispatcher()._record_skip(trigger, reason, at)

    assert [c.args[0] for c in events.without_person.call_args_list] == [
        f"agent_{trigger.agent_id}"
    ] * 4
    assert [c.args[2] for c in events.without_person.call_args_list] == [
        {
            "agent_id": trigger.agent_id,
            "workspace_id": trigger.agent.workspace_id,
            "trigger_id": trigger.id,
            "trigger_type": "periodic",
            "reason": reason,
        }
        for reason in ("rate_limited", "queue_full", "queue_full", "queue_full")
    ]


@pytest.mark.django_db
@override_settings(POSTHOG_ENABLED=False)
def test_nothing_is_scheduled_without_posthog(
    chat_run, data_fixture, django_capture_on_commit_callbacks
):
    trigger = data_fixture.create_agent_trigger()

    reply = AgentMessage.objects.get(id=chat_run.context["reply_id"])

    with django_capture_on_commit_callbacks() as callbacks:
        report_run_finished(None, reply=reply)
        report_trigger_skip(
            trigger, AgentTrigger.SkipReason.RATE_LIMITED, datetime.now(UTC)
        )

    assert callbacks == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "provider_type, uses_shared_key, input_tokens, paid_by",
    [("openai", True, 170, "instance"), ("anthropic", False, 100, "workspace")],
)
def test_a_generation_has_no_content_and_prices_cache_tokens_per_provider(
    provider_type, uses_shared_key, input_tokens, paid_by, django_assert_num_queries
):
    scope = agent_scope(
        provider_type=provider_type,
        uses_shared_key=uses_shared_key,
        reference_type="agent_message",
        reference_id="42",
    )

    with (
        patch(
            "baserow.contrib.agent.analytics.capture_event_without_person"
        ) as capture,
        django_assert_num_queries(0),
    ):
        capture_ai_generation(None, scope=scope, usage=USAGE)

    assert capture.call_args.args == (
        "workspace_7",
        "$ai_generation",
        {
            "$ai_provider": provider_type,
            "$ai_model": "gpt-test",
            "$ai_input_tokens": input_tokens,
            "$ai_output_tokens": 10,
            "$ai_cache_read_input_tokens": 50,
            "$ai_cache_creation_input_tokens": 20,
            "$ai_trace_id": "agent_message:42",
            "feature": "agent",
            "paid_by": paid_by,
            "workspace_id": 7,
        },
    )


@pytest.mark.parametrize("enabled", [True, False])
def test_the_generation_capture_is_only_connected_with_posthog(enabled):
    with override_settings(POSTHOG_ENABLED=enabled):
        connect_ai_generation_capture()

    assert (
        ai_request_completed.disconnect(dispatch_uid=AI_GENERATION_RECEIVER_UID)
        is enabled
    )


@pytest.mark.django_db
@pytest.mark.parametrize("feature, captured", [("agent", 1), ("ai_field", 0)])
def test_only_agent_requests_are_captured_as_generations(feature, captured):
    def respond(messages, info):
        return ModelResponse(parts=[TextPart(content="Hello")])

    model = UsageReportingModel(FunctionModel(respond), agent_scope(feature))

    async def run():
        async with model:
            await Agent(model).run("Hi")

    with override_settings(POSTHOG_ENABLED=True):
        connect_ai_generation_capture()
    try:
        with (
            patch(
                "baserow.contrib.agent.analytics.capture_event_without_person"
            ) as capture,
        ):
            async_to_sync(run)()
    finally:
        ai_request_completed.disconnect(dispatch_uid=AI_GENERATION_RECEIVER_UID)

    assert [c.args[:2] for c in capture.call_args_list] == [
        ("workspace_7", "$ai_generation")
    ] * captured
