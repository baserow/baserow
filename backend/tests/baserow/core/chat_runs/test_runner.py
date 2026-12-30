import asyncio
from unittest.mock import Mock

from django.db import OperationalError, connection

import pytest
from asgiref.sync import async_to_sync

from baserow.core.chat_runs.constants import ChatRunErrorCode, ChatRunStopReason
from baserow.core.chat_runs.handler import ChatRunHandler
from baserow.core.chat_runs.models import ChatRun, ChatRunStatus
from baserow.core.chat_runs.runner import _finish, run_chat_run
from baserow.core.chat_runs.tasks import execute_chat_run
from baserow.core.chat_runs.types import ChatRunOutcome
from baserow.core.models import Workspace

pytestmark = pytest.mark.django_db


def test_chat_task_reserves_time_to_drain_and_save_after_the_longest_run():
    assert execute_chat_run.soft_time_limit == execute_chat_run.time_limit == 32 * 60


def test_progress_extends_the_running_timer_even_when_output_fails(
    create_run, fake_run_type, output_buffer, monkeypatch
):
    run = create_run(claim=True)
    # The timer still sleeps in real time, but only this clock ends the run.
    clock = Mock(return_value=0)
    monkeypatch.setattr("baserow.core.chat_runs.journal.monotonic", clock)
    monkeypatch.setattr("baserow.core.chat_runs.journal.RUN_INITIAL_SECONDS", 0.05)
    monkeypatch.setattr(
        "baserow.core.chat_runs.journal.RUN_PROGRESS_WINDOW_SECONDS", 0.3
    )
    output_buffer.append.side_effect = ConnectionError()
    reasons = []

    async def execute(run, journal):
        await journal.flush()
        assert journal.output_unavailable
        journal.record_progress()
        clock.return_value = 0.1
        await asyncio.sleep(0.15)
        reasons.append(journal.stop_reason)
        clock.return_value = 0.4
        reasons.append(await asyncio.wait_for(journal.wait_for_stop(), 5))
        return ChatRunOutcome(ChatRunStatus.FAILED, ChatRunErrorCode.TIMEOUT)

    fake_run_type.execute = execute
    async_to_sync(run_chat_run)(run, fake_run_type)
    assert reasons == [None, ChatRunStopReason.TIMEOUT]
    run.refresh_from_db()
    assert run.error_code == ChatRunErrorCode.TIMEOUT


def test_task_claims_once_and_persists_only_final_output(
    create_run, fake_run_type, output_buffer
):
    run = create_run()
    execute_chat_run(str(run.id))
    execute_chat_run(str(run.id))
    run.refresh_from_db()
    assert fake_run_type.executed == 1
    assert run.status == "completed"
    assert run.outcome["content"] == "Hello"
    assert len(fake_run_type.persisted) == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("conn_max_age", [0, None])
@pytest.mark.parametrize("failed_query", [False, True])
def test_outcome_survives_a_connection_lost_during_generation(
    create_run, fake_run_type, monkeypatch, conn_max_age, failed_query
):
    monkeypatch.setitem(connection.settings_dict, "CONN_MAX_AGE", conn_max_age)
    run = create_run(claim=True)
    outcome = ChatRunOutcome(ChatRunStatus.COMPLETED, result="Completed answer")
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        pid = cursor.fetchone()[0]

    # Terminate only this test's worker connection, through a separate connection
    # to the same isolated database, as a disconnect during a model wait would.
    control_connection = connection.copy()
    try:
        with control_connection.cursor() as cursor:
            cursor.execute("SELECT pg_terminate_backend(%s)", [pid])
            assert cursor.fetchone()[0]
    finally:
        control_connection.close()

    if failed_query:
        # A tool may already have caught a database error before final persistence.
        with pytest.raises(OperationalError):
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")

    assert _finish(fake_run_type, run, outcome)
    run.refresh_from_db()
    assert run.status == ChatRunStatus.COMPLETED
    assert run.outcome["content"] == "Completed answer"
    assert fake_run_type.persisted == [outcome]


def test_redis_failure_does_not_prevent_durable_completion(
    create_run, fake_run_type, output_buffer
):
    output_buffer.append.side_effect = ConnectionError("output buffer down")
    run = create_run()
    execute_chat_run(str(run.id))
    run.refresh_from_db()
    assert run.status == "completed"
    assert run.outcome["content"] == "Hello"
    assert fake_run_type.executed == 1


@pytest.mark.django_db(transaction=True)
def test_completion_is_published_only_after_final_database_commit(
    create_run, fake_run_type, output_buffer, mocker
):
    run = create_run(claim=True)
    observed = []

    async def published(snapshot):
        # This hook runs after _finish returns from its transaction.
        from asgiref.sync import sync_to_async

        def read():
            assert not connection.in_atomic_block
            return ChatRun.objects.get(id=run.id).outcome

        observed.append(await sync_to_async(read)())

    mocker.patch(
        "baserow.core.chat_runs.journal.ChatRunJournal.publish_finished",
        side_effect=published,
    )
    async_to_sync(run_chat_run)(run, fake_run_type)
    assert observed == [{"id": 17, "type": "ai/message", "content": "Hello"}]


def test_failed_product_persistence_rolls_back_and_preserves_started_warning(
    create_run, fake_run_type, output_buffer
):
    run = create_run(claim=True)
    name = run.workspace.name

    def fail(run, outcome):
        Workspace.objects.filter(id=run.workspace_id).update(name="wrong")
        raise RuntimeError("cannot save answer")

    warnings = []
    fake_run_type.persist_outcome = fail
    fake_run_type.ensure_interruption_warning = lambda run: (
        warnings.append(run.started_on) or True
    )
    async_to_sync(run_chat_run)(run, fake_run_type)
    run.refresh_from_db()
    assert (run.status, run.error_code, run.outcome) == (
        "failed",
        "persist_failed",
        None,
    )
    assert warnings == [run.started_on]
    assert Workspace.objects.get(id=run.workspace_id).name == name


def test_stale_worker_cannot_save_over_sweeper_winner(
    create_run, fake_run_type, output_buffer
):
    run = create_run(claim=True)
    ChatRunHandler().finish_run(run.id, "failed", "interrupted", {"content": "lost"})
    async_to_sync(run_chat_run)(run, fake_run_type)
    run.refresh_from_db()
    assert run.outcome == {"content": "lost"}
    assert fake_run_type.persisted == []


@pytest.mark.django_db(transaction=True)
def test_stop_polling_continues_while_redis_append_blocks(
    create_run, fake_run_type, output_buffer, monkeypatch
):
    run = create_run(claim=True)
    monkeypatch.setattr(
        "baserow.core.chat_runs.journal.LEASE_RENEW_INTERVAL_SECONDS", 0.01
    )
    entered = asyncio.Event()

    async def append(*args):
        entered.set()
        await asyncio.sleep(0.1)
        raise ConnectionError()

    output_buffer.append.side_effect = append

    async def execute(run, journal):
        journal.emit_text("working")
        journal.emit("progress", {"text": "working"}, flush_now=True)
        from asgiref.sync import sync_to_async

        await entered.wait()
        await sync_to_async(ChatRunHandler().request_cancel)(run.id)
        reason = await asyncio.wait_for(journal.wait_for_stop(), 1)
        assert reason == ChatRunStopReason.CANCELLED
        return ChatRunOutcome(ChatRunStatus.CANCELLED, result="partial")

    fake_run_type.execute = execute
    async_to_sync(run_chat_run)(run, fake_run_type)
    run.refresh_from_db()
    assert run.status == "cancelled"
    assert run.outcome["content"] == "partial"


def test_a_serialization_error_after_saving_logs_only_its_class(
    create_run, fake_run_type, output_buffer, mocker, logs
):
    run = create_run(claim=True)
    mocker.patch.object(
        fake_run_type, "serialize_outcome", side_effect=RuntimeError("private-canary")
    )
    async_to_sync(run_chat_run)(run, fake_run_type)
    run.refresh_from_db()
    assert run.status == "completed"
    assert "RuntimeError" in "".join(logs)
    assert "private-canary" not in "".join(logs)


def test_the_deadline_asks_the_run_to_stop(
    create_run, fake_run_type, output_buffer, monkeypatch
):
    run = create_run(claim=True)
    monkeypatch.setattr("baserow.core.chat_runs.journal.RUN_INITIAL_SECONDS", 0.01)
    reasons = []

    async def execute(run, journal):
        reasons.append(await asyncio.wait_for(journal.wait_for_stop(), 1))
        return ChatRunOutcome(ChatRunStatus.FAILED)

    fake_run_type.execute = execute
    async_to_sync(run_chat_run)(run, fake_run_type)
    assert reasons == [ChatRunStopReason.TIMEOUT]


def test_a_run_that_ignores_the_deadline_ends_as_timed_out(
    create_run, fake_run_type, output_buffer, monkeypatch
):
    run = create_run(claim=True)
    monkeypatch.setattr("baserow.core.chat_runs.journal.RUN_INITIAL_SECONDS", 0.01)
    monkeypatch.setattr("baserow.core.chat_runs.runner.RUN_DRAIN_SECONDS", 0.05)

    async def execute(run, journal):
        await asyncio.Event().wait()

    async def run_with_guard():
        await asyncio.wait_for(run_chat_run(run, fake_run_type), 5)

    fake_run_type.execute = execute
    async_to_sync(run_with_guard)()
    run.refresh_from_db()
    assert (run.status, run.error_code) == (
        ChatRunStatus.FAILED,
        ChatRunErrorCode.TIMEOUT,
    )
