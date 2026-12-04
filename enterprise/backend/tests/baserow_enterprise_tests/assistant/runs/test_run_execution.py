import asyncio
import threading
from unittest.mock import MagicMock

from django.db import DEFAULT_DB_ALIAS
from django.utils import translation

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from pydantic_ai.messages import (
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import DeltaToolCall
from pytest_mock import MockerFixture

from baserow.config.db_routers import get_db_alias
from baserow.core.action.context import get_action_source
from baserow.core.action.models import Action
from baserow.core.actions import CreateApplicationActionType
from baserow.core.chat_runs import runner as runner_module
from baserow.core.chat_runs.constants import (
    ChatRunErrorCode,
    ChatRunEventKind,
    ChatRunStopReason,
)
from baserow.core.chat_runs.handler import ChatRunHandler
from baserow.core.chat_runs.journal import ChatRunJournal
from baserow.core.chat_runs.models import ChatRun, ChatRunStatus
from baserow.core.chat_runs.tasks import execute_chat_run
from baserow.core.chat_runs.types import ChatRunOutcome
from baserow.core.models import WorkspaceUser
from baserow_enterprise.assistant.chat_run_type import AssistantChatRunType
from baserow_enterprise.assistant.exceptions import AssistantModelNotSupportedError
from baserow_enterprise.assistant.handler import AssistantHandler
from baserow_enterprise.assistant.history import unfinished_answer
from baserow_enterprise.assistant.models import (
    AssistantChat,
    AssistantChatPrediction,
    KnowledgeBaseChunk,
)
from baserow_enterprise.assistant.runs import (
    CHAT_TITLE_EVENT,
    ERROR_ACCESS_LOST,
    ERROR_MODEL_UNAVAILABLE,
)
from baserow_enterprise.assistant.telemetry import AssistantTraceOutcome
from baserow_enterprise.assistant.tools.core import helpers as core_helpers
from baserow_enterprise.assistant.types import (
    UIContext,
    UserUIContext,
    WorkspaceUIContext,
)
from baserow_enterprise_tests.assistant.runs.utils import (
    ai_message,
    create_a_database,
    history_texts,
    terminate_the_run_thread_connection,
    traces,
)


async def _cancel(run: ChatRun, journal: ChatRunJournal) -> None:
    await sync_to_async(ChatRunHandler().request_cancel)(run.id)
    await asyncio.sleep(10)


async def _time_out(run: ChatRun, journal: ChatRunJournal) -> None:
    journal.request_stop(ChatRunStopReason.TIMEOUT)
    await asyncio.sleep(10)


async def _crash(run: ChatRun, journal: ChatRunJournal) -> None:
    await asyncio.sleep(0.05)
    raise RuntimeError("The provider went away")


@pytest.mark.parametrize(
    "model, requested, expected",
    [
        ("anthropic:test", [], set()),
        ("anthropic:test", ["web_search", "web_fetch"], {"web_search", "web_fetch"}),
        ("anthropic:test", ["web_search"], {"web_search"}),
        ("google:gemini-2.5-flash", ["web_search", "web_fetch"], {"web_fetch"}),
        ("groq:test", ["web_search"], set()),
    ],
)
@pytest.mark.django_db(transaction=True)
def test_run_offers_only_requested_and_supported_web_tools(
    assistant_run, kuma_model, fast_journal, settings, model, requested, expected
):
    offered = []

    async def stream(messages, info):
        tools = {tool.name for tool in info.function_tools}
        tools.update(tool.kind for tool in info.model_request_parameters.native_tools)
        offered.append(tools & {"web_search", "web_fetch"})
        yield "Hello!"

    kuma_model(stream)
    run = assistant_run(content="Say hello", context={"web_tools": requested})
    settings.BASEROW_ENTERPRISE_ASSISTANT_LLM_MODEL = model
    execute_chat_run(str(run.id))
    run.refresh_from_db()
    assert run.status == ChatRunStatus.COMPLETED
    assert offered == [expected]
    assert run.outcome["content"] == "Hello!"


@pytest.mark.django_db(transaction=True)
def test_kuma_reads_a_public_page_with_the_shared_fetch_tool(
    assistant_run, kuma_model, mocker
):
    url = "https://example.com/guide"
    read_page = mocker.patch(
        "baserow.contrib.agent.web_fetch._read_page",
        return_value={
            "url": url,
            "title": "Guide",
            "content": "The release is Friday.",
        },
    )

    async def stream(messages, info):
        for part in messages[-1].parts:
            if isinstance(part, ToolReturnPart) and part.tool_name == "web_fetch":
                yield part.content["content"]
                return
        yield {
            0: DeltaToolCall(
                name="web_fetch",
                json_args='{"url":"https://example.com/guide"}',
                tool_call_id="fetch-1",
            )
        }

    kuma_model(stream)
    run = assistant_run(
        content=f"What does {url} say?", context={"web_tools": ["web_fetch"]}
    )
    execute_chat_run(str(run.id))
    run.refresh_from_db()
    read_page.assert_called_once_with(url)
    assert run.outcome["content"] == "The release is Friday."


@pytest.mark.django_db(transaction=True)
def test_the_first_background_reply_continues_existing_history_without_replaying_it(
    enterprise_data_fixture,
    assistant_test_model,
    kuma_model,
    output_events,
    fast_journal,
    posthog_client,
    mocker,
):
    user = enterprise_data_fixture.create_user()
    workspace = enterprise_data_fixture.create_workspace(user=user)
    history = ModelMessagesTypeAdapter.dump_json(
        [
            ModelRequest(parts=[UserPromptPart(content="Remember the name Orders")]),
            ModelResponse(parts=[TextPart(content="Remembered.")]),
        ]
    )
    chat = AssistantChat.objects.create(
        user=user, workspace=workspace, title="Orders", message_history=history
    )
    human = chat.messages.create(role="human", content="Remember the name Orders")
    answer = chat.messages.create(role="ai", content="Remembered.")
    prediction = AssistantChatPrediction.objects.create(
        human_message=human, ai_response=answer, human_sentiment=1
    )
    handler = AssistantHandler()
    snapshot = handler.get_chat_snapshot(chat)
    assert snapshot.active_run is snapshot.latest_run is None
    assert not ChatRun.objects.exists()
    assert [message.content for message in snapshot.messages] == [
        human.content,
        answer.content,
    ]

    received = []

    async def stream(messages, info):
        received.append(messages)
        assert messages[:2] == ModelMessagesTypeAdapter.validate_json(history)
        yield "Orders"

    kuma_model(stream)
    mocker.patch.object(ChatRunHandler, "_enqueue")
    run, _ = handler.send_message(
        user,
        workspace,
        chat.uuid,
        "What was the name?",
        UIContext(
            workspace=WorkspaceUIContext(id=workspace.id, name=workspace.name),
            user=UserUIContext.from_user(user),
        ),
        tab_id="",
    )
    execute_chat_run(str(run.id))
    execute_chat_run(str(run.id))

    run.refresh_from_db()
    assert run.status == ChatRunStatus.COMPLETED
    assert len(received) == ChatRun.objects.count() == 1
    assert history_texts(run) == [
        human.content,
        answer.content,
        "What was the name?",
        "Orders",
    ]
    assert chat.messages.count() == 4
    prediction.refresh_from_db()
    assert prediction.human_sentiment == 1
    human.refresh_from_db()
    answer.refresh_from_db()
    assert human.artifacts == answer.artifacts == {}


@pytest.mark.django_db(transaction=True)
def test_a_run_streams_its_answer_and_saves_it_with_a_title(
    assistant_run, kuma_model, posthog_client, fast_journal, output_events
):
    async def stream(messages, info):
        yield "Hello"
        yield " world"

    def title(messages, info) -> ModelResponse:
        return ModelResponse(parts=[TextPart(content="Greeting")])

    kuma_model(stream, function=title)
    run = assistant_run(content="Say hello", context={"generate_title": True})

    execute_chat_run(str(run.id))

    run.refresh_from_db()
    assert run.status == ChatRunStatus.COMPLETED
    assert run.outcome["content"] == "Hello world"
    kinds = [event["kind"] for event in output_events]
    assert kinds.index(CHAT_TITLE_EVENT) < kinds.index(ChatRunEventKind.RUN_FINISHED)
    assert output_events[-1]["data"]["message"]["content"] == "Hello world"
    assert AssistantChat.objects.get(id=run.chat_id).title == "Greeting"
    assert history_texts(run) == ["Say hello", "Hello world"]
    assert [trace["assistant_outcome"] for trace in traces(posthog_client)] == [
        AssistantTraceOutcome.ANSWERED
    ]


@pytest.mark.parametrize(
    "interrupt, status, error_code, trace_outcome",
    [
        (_cancel, "cancelled", "", AssistantTraceOutcome.CANCELLED),
        (
            _time_out,
            "failed",
            ChatRunErrorCode.TIMEOUT,
            AssistantTraceOutcome.INTERRUPTED,
        ),
        (_crash, "failed", ChatRunErrorCode.FAILED, AssistantTraceOutcome.ERROR),
    ],
    ids=["stop", "deadline", "model_error"],
)
@pytest.mark.django_db(transaction=True)
def test_an_unfinished_run_keeps_what_the_user_saw_and_closes_the_turn(
    assistant_run,
    kuma_model,
    posthog_client,
    fast_journal,
    mocker,
    interrupt,
    status,
    error_code,
    trace_outcome,
):
    journal = mocker.spy(runner_module, "ChatRunJournal")
    run = assistant_run(content="Add rows")

    async def stream(messages, info):
        yield "Adding rows"
        await interrupt(run, journal.spy_return)
        yield " never"

    kuma_model(stream)

    execute_chat_run(str(run.id))

    run.refresh_from_db()
    message = ai_message(run)
    history = history_texts(run)
    assert (run.status, run.error_code) == (status, error_code)
    assert message.content == "Adding rows"
    assert message.artifacts["run"] == {"status": status, "error_code": error_code}
    assert (history[0], history[-1]) == ("Add rows", unfinished_answer("Adding rows"))
    assert [trace["assistant_outcome"] for trace in traces(posthog_client)] == [
        trace_outcome
    ]


def _break_the_model(run: ChatRun, mocker: MockerFixture) -> None:
    mocker.patch(
        "baserow_enterprise.assistant.chat_run_type.check_lm_ready_or_raise",
        side_effect=AssistantModelNotSupportedError("down"),
    )


def _remove_the_sender(run: ChatRun, mocker: MockerFixture) -> None:
    WorkspaceUser.objects.filter(workspace_id=run.workspace_id).delete()


@pytest.mark.parametrize(
    "cut_off, error_code",
    [
        (_break_the_model, ERROR_MODEL_UNAVAILABLE),
        (_remove_the_sender, ERROR_ACCESS_LOST),
    ],
    ids=["no_model", "no_access"],
)
@pytest.mark.django_db(transaction=True)
def test_a_run_that_cannot_use_kuma_fails_before_the_agent_starts(
    assistant_run, mocker, cut_off, error_code
):
    run = assistant_run()
    cut_off(run, mocker)
    assistant = mocker.patch(
        "baserow_enterprise.assistant.chat_run_type.BackgroundAssistant"
    )

    outcome = async_to_sync(AssistantChatRunType().execute)(run, MagicMock())

    assert outcome == ChatRunOutcome(status=ChatRunStatus.FAILED, error_code=error_code)
    assistant.assert_not_called()


@pytest.mark.django_db(transaction=True)
def test_tools_run_with_the_context_of_the_sending_request(
    assistant_run, kuma_model, mocker, fast_journal
):
    run = assistant_run(content="Create a database")
    chat = AssistantChat.objects.select_related("user__profile").get(id=run.chat_id)
    chat.user.profile.language = "fr"
    chat.user.profile.save()
    main_thread = threading.get_ident()
    seen = []
    find_builder = core_helpers.find_builder

    def record_context(ctx, builder_type, name):
        user = ctx.user
        seen.append(
            {
                "in_tool_thread": threading.get_ident() != main_thread,
                "db_alias": get_db_alias(),
                "language": translation.get_language(),
                "timezone": user.profile.timezone,
                "web_socket_id": getattr(user, "web_socket_id", "unset"),
                "source": get_action_source(user),
            }
        )
        return find_builder(ctx, builder_type, name)

    mocker.patch.object(core_helpers, "find_builder", side_effect=record_context)
    kuma_model(create_a_database)

    execute_chat_run(str(run.id))

    assert seen == [
        {
            "in_tool_thread": True,
            "db_alias": DEFAULT_DB_ALIAS,
            "language": "fr",
            "timezone": "Europe/Rome",
            "web_socket_id": None,
            "source": "assistant",
        }
    ]
    action = Action.objects.get(type=CreateApplicationActionType.type)
    assert action.session == run.context["client_session_id"]
    assert str(action.action_group) == run.context["action_group_id"]


@pytest.mark.django_db(transaction=True)
def test_the_docs_search_survives_a_dropped_run_connection(
    assistant_run, kuma_model, mocker
):
    handler = "baserow_enterprise.assistant.tools.search_user_docs.handler"
    mocker.patch(f"{handler}.KnowledgeBaseHandler.can_search", return_value=True)
    mocker.patch(
        f"{handler}.KnowledgeBaseHandler.search",
        side_effect=lambda question, limit: KnowledgeBaseChunk.objects.all(),
    )
    run = assistant_run(content="How do I create a view?")
    answers: list[str] = []

    async def ask_the_docs(messages, info):
        answers.extend(
            str(part.content)
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        )
        if answers:
            yield "The documentation has nothing on views."
            return
        await sync_to_async(terminate_the_run_thread_connection)()
        yield {
            0: DeltaToolCall(
                name="search_user_docs",
                json_args='{"question": "Views?", "thought": "Check the docs"}',
                tool_call_id="call-1",
            )
        }

    kuma_model(ask_the_docs)
    execute_chat_run(str(run.id))

    assert "Nothing found in the documentation." in answers[0]
