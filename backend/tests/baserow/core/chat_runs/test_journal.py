import asyncio
import threading
from contextlib import suppress
from types import SimpleNamespace

from django.utils import timezone

import pytest

from baserow.core.chat_runs import journal as journal_module
from baserow.core.chat_runs.constants import ChatRunStopReason
from baserow.core.chat_runs.journal import ChatRunJournal, coalesce_events
from baserow.core.chat_runs.models import ChatRun


def _run():
    return ChatRun(run_type="fake", created_on=timezone.now())


@pytest.mark.asyncio
async def test_progress_extends_work_only_until_the_absolute_deadline(mocker):
    clock = mocker.patch.object(journal_module, "monotonic", return_value=100)
    journal = ChatRunJournal(_run())
    journal.record_progress()
    assert journal._time_left() == 15 * 60

    for minute, deadline in [(14, 19), (18, 23), (22, 27), (26, 30), (29, 30)]:
        clock.return_value = 100 + minute * 60
        await asyncio.to_thread(journal.record_progress)
        assert journal._time_left() == (deadline - minute) * 60

    clock.return_value = 100 + 30 * 60
    journal.record_progress()
    await asyncio.wait_for(journal.watch_deadline(), 1)
    assert journal.stop_reason == ChatRunStopReason.TIMEOUT


@pytest.mark.asyncio
async def test_status_lease_and_late_work_cannot_revive_a_stalled_run(mocker):
    clock = mocker.patch.object(journal_module, "monotonic", return_value=0)
    journal = ChatRunJournal(_run())
    mocker.patch.object(journal, "_renew_and_observe", return_value=True)
    clock.return_value = 14 * 60
    journal.emit("progress", {"text": "Still waiting"})
    journal.emit("run.heartbeat")
    await journal.raise_if_stopping()
    clock.return_value = 15 * 60
    journal.record_progress()
    with pytest.raises(asyncio.CancelledError):
        await journal.raise_if_stopping()
    assert journal.stop_reason == ChatRunStopReason.TIMEOUT


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason", [ChatRunStopReason.CANCELLED, ChatRunStopReason.LOST]
)
async def test_stop_wins_over_progress_and_timeout(reason, mocker):
    clock = mocker.patch.object(journal_module, "monotonic", return_value=0)
    journal = ChatRunJournal(_run())
    clock.return_value = 14 * 60
    journal.request_stop(reason)
    journal.record_progress()
    clock.return_value = 15 * 60
    await asyncio.wait_for(journal.watch_deadline(), 1)
    assert await journal.wait_for_stop() == reason


def test_coalescing_preserves_rewrites_and_product_event_order():
    events = [
        ("progress", {"text": "Reading"}),
        ("text.delta", {"segment": 0, "text": "Hel"}),
        ("progress", {"text": "Writing"}),
        ("text.delta", {"segment": 0, "text": "lo"}),
        ("navigation", {"location": "table"}),
        ("text.delta", {"segment": 1, "text": "New"}),
    ]
    assert coalesce_events(events) == [
        ("text.delta", {"segment": 0, "text": "Hello"}),
        ("progress", {"text": "Writing"}),
        ("navigation", {"location": "table"}),
        ("text.delta", {"segment": 1, "text": "New"}),
    ]


@pytest.mark.asyncio
async def test_text_rewrites_are_new_segments_and_nuls_are_removed(output_buffer):
    journal = ChatRunJournal(_run())
    for text in ["Hel", "Hello", "Hello", "Bye\x00", "By", "By now"]:
        journal.emit_text(text)
    await journal.flush()
    assert output_buffer.append.await_args.args[0] == [
        ("text.delta", {"segment": 0, "text": "Hello"}),
        ("text.delta", {"segment": 1, "text": "Bye"}),
        ("text.delta", {"segment": 2, "text": "By now"}),
    ]


@pytest.mark.asyncio
async def test_output_after_a_quiet_moment_is_written_at_once_then_batched(
    output_buffer, monkeypatch
):
    monkeypatch.setattr(journal_module, "FLUSH_INTERVAL_SECONDS", 60)
    appending, release = asyncio.Event(), asyncio.Event()

    async def slow_append(batch):
        appending.set()
        await release.wait()

    output_buffer.append.side_effect = slow_append
    journal = ChatRunJournal(_run())
    flusher = asyncio.create_task(journal.keep_flushing())
    journal.emit_text("Hel")
    await asyncio.wait_for(appending.wait(), 1)
    journal.emit_text("Hello")
    released_at = asyncio.get_running_loop().time()
    release.set()
    await asyncio.sleep(0.05)
    output_buffer.append.assert_awaited_once_with(
        [("text.delta", {"segment": 0, "text": "Hel"})]
    )
    assert journal._pending == [("text.delta", {"segment": 0, "text": "lo"})]
    assert journal._flushed_at >= released_at
    flusher.cancel()
    with suppress(asyncio.CancelledError):
        await flusher


@pytest.mark.asyncio
async def test_output_failure_drops_bounded_queue_without_stopping_or_retrying(
    output_buffer,
):
    output_buffer.append.side_effect = TimeoutError()
    journal = ChatRunJournal(_run())
    journal.emit_text("answer")
    await journal.flush()
    journal.emit_text("answer continues")
    journal.emit("navigation", {"location": "table"})
    await journal.flush()
    await journal.publish_finished(
        {"status": "completed", "message": {"content": "final answer"}}
    )
    assert journal.output_unavailable
    assert not journal.stop_requested.is_set()
    assert journal._pending == []
    assert journal._text == ""
    output_buffer.append.assert_awaited_once()
    output_buffer.invalidate.assert_awaited_once()


@pytest.mark.asyncio
async def test_pending_output_limits_do_not_limit_execution(
    output_buffer, monkeypatch, mocker
):
    record = mocker.patch.object(journal_module, "record_output_unavailable")
    monkeypatch.setattr(journal_module, "MAX_PENDING_BYTES", 50)
    journal = ChatRunJournal(_run())
    journal.emit_text("x" * 100)
    await journal.flush()
    assert journal.output_unavailable
    assert not journal.stop_requested.is_set()
    output_buffer.append.assert_not_awaited()
    record.assert_called_once_with(journal.run, "buffer_limit")


@pytest.mark.asyncio
async def test_tool_thread_callback_backlog_is_bounded(output_buffer, monkeypatch):
    monkeypatch.setattr(journal_module, "MAX_PENDING_EVENTS", 3)
    journal = ChatRunJournal(_run())

    def flood():
        for index in range(100):
            journal.emit("progress", {"index": index})

    thread = threading.Thread(target=flood)
    thread.start()
    thread.join()
    assert len(journal._thread_pending) <= 3
    await asyncio.sleep(0)
    assert journal.output_unavailable
    assert not journal.stop_requested.is_set()


@pytest.mark.asyncio
async def test_lease_stop_polling_proceeds_while_output_append_waits(
    output_buffer, monkeypatch
):
    monkeypatch.setattr(journal_module, "LEASE_RENEW_INTERVAL_SECONDS", 0.005)
    waiting = asyncio.Event()

    async def stalled_append(*args):
        waiting.set()
        await asyncio.Event().wait()

    output_buffer.append.side_effect = stalled_append
    journal = ChatRunJournal(_run())
    monkeypatch.setattr(
        journal,
        "_renew_lease",
        lambda: SimpleNamespace(alive=True, cancel_requested=True),
    )
    journal.emit_text("partial")
    flush = asyncio.create_task(journal.flush())
    keeper = asyncio.create_task(journal.keep_alive())
    await waiting.wait()
    assert (
        await asyncio.wait_for(journal.wait_for_stop(), 0.5)
        == ChatRunStopReason.CANCELLED
    )
    for task in [flush, keeper]:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_finished_publishes_committed_snapshot(output_buffer):
    journal = ChatRunJournal(_run())
    snapshot = {"status": "completed", "message": {"id": 3}}
    await journal.publish_finished(snapshot)
    output_buffer.append.assert_awaited_once_with([("run.finished", snapshot)])


@pytest.mark.asyncio
async def test_overflow_marks_healthy_redis_replay_unavailable(monkeypatch):
    from baserow.core.chat_runs.buffer import ChatRunBuffer, ReplayUnavailable

    run = _run()
    journal = ChatRunJournal(run)
    journal.emit("run.started")
    journal.emit_text("prefix")
    await journal.flush()
    monkeypatch.setattr(journal_module, "MAX_PENDING_BYTES", 20)
    journal.emit_text("prefix" + "x" * 100)
    await journal.flush()
    with pytest.raises(ReplayUnavailable, match="unavailable"):
        await ChatRunBuffer(run.id).read()
    assert not journal.stop_requested.is_set()


@pytest.mark.asyncio
async def test_first_answer_requires_a_successful_nonempty_text_append(
    output_buffer, mocker
):
    record = mocker.patch.object(journal_module, "record_first_token")
    run = _run()
    journal = ChatRunJournal(run, answer_variant="ai/message")
    journal.emit("progress", {"text": "reading"})
    journal.emit_text("thinking", variant="ai/reasoning")
    journal.emit_text("", variant="ai/message")
    await journal.flush()
    record.assert_not_called()

    journal.emit_text("Hi", variant="ai/message")
    await journal.flush()
    journal.emit_text("Hi again", variant="ai/message")
    await journal.flush()
    record.assert_called_once_with(run)

    record.reset_mock()
    output_buffer.append.side_effect = TimeoutError()
    journal = ChatRunJournal(run)
    journal.emit_text("never confirmed")
    await journal.flush()
    record.assert_not_called()
