import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from django.db import connections

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from baserow.contrib.database.models import Database
from baserow.core.chat_runs.constants import ChatRunErrorCode
from baserow.core.chat_runs.handler import ChatRunHandler
from baserow.core.chat_runs.journal import ChatRunJournal
from baserow.core.chat_runs.models import ChatRunStatus
from baserow.core.chat_runs.tasks import execute_chat_run
from baserow.core.models import Workspace
from baserow_enterprise.assistant.assistant import BackgroundAssistant
from baserow_enterprise.assistant.deps import ToolHelpers
from baserow_enterprise.assistant.retrying_model import RetryingModel
from baserow_enterprise_tests.assistant.runs.utils import (
    create_a_database,
    terminate_the_run_thread_connection,
)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("second_minute", [18, 19])
def test_a_tool_finishing_at_minute_14_allows_work_until_minute_19(
    assistant_run, kuma_model, mocker, second_minute
):
    run = assistant_run(content="Create two databases")
    clock = mocker.patch("baserow.core.chat_runs.journal.monotonic", return_value=0)
    minutes = iter([14, second_minute])

    async def stream(messages, info):
        minute = next(minutes, None)
        if minute is None:
            yield "Created both."
            return
        clock.return_value = minute * 60
        yield {
            0: DeltaToolCall(
                name="create_database",
                json_args=f'{{"name": "DB {minute}", "thought": "Create it"}}',
                tool_call_id=f"call-{minute}",
            )
        }

    kuma_model(stream)
    execute_chat_run(str(run.id))

    run.refresh_from_db()
    names = set(
        Database.objects.filter(workspace=run.workspace).values_list("name", flat=True)
    )
    if second_minute == 18:
        assert names == {"DB 14", "DB 18"}
        assert run.status == ChatRunStatus.COMPLETED
    else:
        assert names == {"DB 14"}
        assert (run.status, run.error_code) == (
            ChatRunStatus.FAILED,
            ChatRunErrorCode.TIMEOUT,
        )


@pytest.mark.django_db(transaction=True)
def test_a_stopped_run_finishes_only_after_its_running_tool_ends(
    assistant_run, kuma_model, mocker, fast_journal
):
    run = assistant_run(content="Create a database")
    order: list[str] = []
    cancelled = threading.Event()

    def stop_while_finding(ctx, builder_type, name) -> None:
        ChatRunHandler().request_cancel(run.id)
        cancelled.wait(5)
        # A drain that skipped this tool would finish the run meanwhile.
        time.sleep(0.1)
        order.append("tool finished")
        return None

    mocker.patch(
        "baserow_enterprise.assistant.tools.core.helpers.find_builder",
        side_effect=stop_while_finding,
    )
    finish_run = ChatRunHandler.finish_run

    def record_finish(handler: ChatRunHandler, *args: Any, **kwargs: Any) -> bool:
        order.append("run finished")
        return finish_run(handler, *args, **kwargs)

    mocker.patch.object(ChatRunHandler, "finish_run", record_finish)
    cancel = ToolHelpers.cancel

    def record_cancel(helpers: ToolHelpers) -> None:
        cancel(helpers)
        cancelled.set()

    mocker.patch.object(ToolHelpers, "cancel", record_cancel)
    kuma_model(create_a_database)

    execute_chat_run(str(run.id))

    run.refresh_from_db()
    assert run.status == ChatRunStatus.CANCELLED
    assert order == ["tool finished", "run finished"]
    assert not Database.objects.filter(name="Kuma DB").exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("user_stopped", [False, True], ids=["deadline", "stop"])
def test_expired_drain_releases_the_chat_but_keeps_the_task_until_the_tool_exits(
    assistant_run, kuma_model, mocker, monkeypatch, fast_journal, user_stopped
):
    run = assistant_run(content="Create a database")
    release, published = threading.Event(), threading.Event()

    def slow_tool(ctx, builder_type, name):
        if user_stopped:
            ChatRunHandler().request_cancel(run.id)
        if release.wait(10):
            Workspace.objects.filter(pk=run.workspace_id).update(name=name)

    publish_finished = ChatRunJournal.publish_finished

    async def record_publication(journal, snapshot):
        await publish_finished(journal, snapshot)
        published.set()

    def run_task():
        try:
            execute_chat_run(str(run.id))
        finally:
            connections.close_all()

    mocker.patch.object(ChatRunJournal, "publish_finished", record_publication)
    mocker.patch(
        "baserow_enterprise.assistant.tools.core.helpers.find_builder",
        side_effect=slow_tool,
    )
    kuma_model(create_a_database)
    monkeypatch.setattr(
        "baserow.core.chat_runs.journal.RUN_INITIAL_SECONDS", 60 if user_stopped else 2
    )
    monkeypatch.setattr("baserow.core.chat_runs.journal.RUN_PROGRESS_WINDOW_SECONDS", 1)
    monkeypatch.setattr("baserow.core.chat_runs.runner.RUN_DRAIN_SECONDS", 0.1)
    with ThreadPoolExecutor(1) as worker:
        task = worker.submit(run_task)
        try:
            assert published.wait(6)
            run.refresh_from_db()
            expected = (
                (ChatRunStatus.CANCELLED, "")
                if user_stopped
                else (ChatRunStatus.FAILED, ChatRunErrorCode.TIMEOUT)
            )
            assert (run.status, run.error_code) == expected
            assert (run.outcome["run_status"], run.outcome["error_code"]) == expected
            next_run = ChatRunHandler().create_run(
                run.run_type, run.chat_id, run.workspace, run.created_by, run.context
            )
            assert next_run.status == ChatRunStatus.QUEUED
            with pytest.raises(TimeoutError):
                task.result(timeout=0.1)
        finally:
            release.set()
        task.result(timeout=5)

    run.workspace.refresh_from_db()
    assert run.workspace.name == "Kuma DB"


@pytest.mark.django_db(transaction=True)
def test_stop_accepted_before_tool_dispatch_prevents_the_write(
    assistant_run, kuma_model, monkeypatch
):
    monkeypatch.setattr(
        "baserow.core.chat_runs.journal.LEASE_RENEW_INTERVAL_SECONDS", 60
    )
    run = assistant_run(content="Create a database")

    async def stream(messages, info):
        await sync_to_async(ChatRunHandler().request_cancel)(run.id)
        async for part in create_a_database(messages, info):
            yield part

    kuma_model(stream)
    execute_chat_run(str(run.id))

    run.refresh_from_db()
    assert run.status == ChatRunStatus.CANCELLED
    assert not Database.objects.filter(workspace=run.workspace, name="Kuma DB").exists()


@pytest.mark.django_db(transaction=True)
def test_a_dropped_run_connection_does_not_fail_the_stop_check(
    assistant_run, kuma_model, monkeypatch
):
    monkeypatch.setattr(
        "baserow.core.chat_runs.journal.LEASE_RENEW_INTERVAL_SECONDS", 60
    )
    run = assistant_run(content="Create a database")
    terminated = []

    async def stream(messages, info):
        if not terminated:
            terminated.append(True)
            await sync_to_async(terminate_the_run_thread_connection)()
        async for part in create_a_database(messages, info):
            yield part

    kuma_model(stream)
    execute_chat_run(str(run.id))

    run.refresh_from_db()
    assert run.status == ChatRunStatus.COMPLETED
    assert Database.objects.filter(workspace=run.workspace, name="Kuma DB").exists()


@pytest.mark.django_db
def test_a_cancelled_run_starts_no_new_model_request(
    background_assistant: BackgroundAssistant,
):
    requests = []

    async def stream(messages, info):
        requests.append(messages)
        background_assistant._tool_helpers.cancel()
        # A printed tool call fails the final-answer check, so the agent asks again.
        yield '{"name": "create_rows", "arguments": {"rows": []}}'

    background_assistant._model = RetryingModel(FunctionModel(stream_function=stream))
    with pytest.raises(asyncio.CancelledError):
        async_to_sync(background_assistant._stream_agent_run)(
            "Add rows", None, asyncio.Queue()
        )

    assert len(requests) == 1
