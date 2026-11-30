import queue
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.db import connection, transaction

import pytest
from celery import concurrency, signals
from celery.exceptions import SoftTimeLimitExceeded, TimeLimitExceeded

from baserow.config.celery import (
    ThreadsPool,
    _TaskRun,
    app,
    recover_from_open_db_transaction,
)


@pytest.mark.django_db
def test_celery_task_time_limits_are_configured():
    """
    Verify that Celery task time limits are correctly configured.

    Using the wrong names (e.g. without 'TASK_') causes the settings to be
    silently ignored.
    """

    # Both values would be None if the settings were not configured correctly
    assert app.conf.task_soft_time_limit > 0
    assert app.conf.task_time_limit > app.conf.task_soft_time_limit


class FakeTask:
    name = "baserow.example.leaky_task"

    def __init__(self, is_eager=False):
        self.request = SimpleNamespace(
            is_eager=is_eager, delivery_info={"routing_key": "export"}
        )


def _send_task_postrun(task):
    signals.task_postrun.send(sender=task, task_id="task-1", task=task, state="SUCCESS")


def _leak_atomic_block():
    """
    Enter an atomic block and never exit it, like a task that loses track of its
    transaction.
    """

    transaction.atomic().__enter__()


@pytest.mark.django_db(transaction=True)
@patch("baserow.core.telemetry.celery.task_open_transaction_counter")
@patch("sentry_sdk.capture_message")
def test_task_left_in_open_transaction_does_not_break_next_task(
    mock_capture_message, mock_counter, data_fixture
):
    _leak_atomic_block()
    data_fixture.create_user(email="uncommitted@example.com")

    _send_task_postrun(FakeTask())

    # The next task can use the database, and the leaked transaction was rolled
    # back instead of committed.
    assert not get_user_model().objects.filter(email="uncommitted@example.com").exists()
    assert not connection.in_atomic_block
    assert not connection.closed_in_transaction

    mock_capture_message.assert_called_once_with(
        "Celery task baserow.example.leaky_task finished with an open database "
        "transaction",
        level="error",
    )
    mock_counter.add.assert_called_once_with(
        1, {"task_name": "baserow.example.leaky_task", "queue": "export"}
    )


@pytest.fixture
def sentry_events():
    """
    Initialise Sentry with the Loguru integration, which production gets
    automatically, and collect the events instead of sending them.
    """

    import sentry_sdk
    from sentry_sdk.integrations.loguru import LoguruIntegration

    events = []

    def collect_event(event, hint):
        events.append(event)
        return None

    sentry_sdk.init(
        dsn="https://key@o0.ingest.sentry.io/0",
        default_integrations=False,
        integrations=[LoguruIntegration()],
        before_send=collect_event,
        # Dropped events are otherwise reported to the DSN when the client closes.
        send_client_reports=False,
    )
    try:
        yield events
    finally:
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(None)


@pytest.mark.django_db(transaction=True)
def test_task_left_in_open_transaction_sends_one_sentry_event(sentry_events):
    _leak_atomic_block()
    _leak_atomic_block()

    _send_task_postrun(FakeTask())

    assert len(sentry_events) == 1
    event = sentry_events[0]
    assert event["level"] == "error"
    assert event["fingerprint"] == [
        "celery-task-open-database-transaction",
        "baserow.example.leaky_task",
    ]
    assert event["tags"] == {
        "task_name": "baserow.example.leaky_task",
        "queue": "export",
    }
    # The open atomic blocks are described before the connection is reset.
    assert event["contexts"]["open_database_transaction"]["transactions"] == {
        "default": {
            "autocommit": False,
            "atomic_block_depth": 2,
            "atomic_blocks": [
                {"savepoint": True, "durable": False},
                {"savepoint": True, "durable": False},
            ],
            "needs_rollback": False,
            "rollback_exception": None,
            "closed_in_transaction": False,
        }
    }


@pytest.mark.django_db(transaction=True)
@patch("baserow.core.telemetry.celery.task_open_transaction_counter")
@patch("sentry_sdk.capture_message")
def test_task_left_with_autocommit_off_is_reported(mock_capture_message, mock_counter):
    connection.set_autocommit(False)
    with connection.cursor() as cursor:
        cursor.execute("CREATE TABLE uncommitted_table (id integer)")

    _send_task_postrun(FakeTask())

    assert "uncommitted_table" not in connection.introspection.table_names()
    assert connection.get_autocommit()
    mock_capture_message.assert_called_once()
    mock_counter.add.assert_called_once()


@pytest.mark.django_db(transaction=True)
@patch("sentry_sdk.capture_message")
def test_task_connection_closed_in_open_transaction_is_recovered(
    mock_capture_message,
):
    _leak_atomic_block()
    # Another receiver, such as Celery's Django fixup, may already have closed the
    # connection, leaving it flagged as closed in a transaction.
    connection.close()
    assert connection.closed_in_transaction

    _send_task_postrun(FakeTask())

    assert get_user_model().objects.count() == 0
    mock_capture_message.assert_called_once()


@pytest.mark.django_db(transaction=True)
@patch("sentry_sdk.capture_message")
def test_task_without_open_transaction_is_not_reported(mock_capture_message):
    with transaction.atomic():
        pass
    # A closed connection keeps the autocommit flag of its last session until it
    # reconnects, which doesn't mean a transaction is open.
    connection.set_autocommit(False)
    connection.close()

    recover_from_open_db_transaction(sender=FakeTask(is_eager=False))

    mock_capture_message.assert_not_called()


@pytest.mark.django_db
@patch("sentry_sdk.capture_message")
def test_eager_task_keeps_callers_transaction(mock_capture_message):
    # Eager tasks run inside the caller's transaction, like the test's own.
    assert connection.in_atomic_block

    recover_from_open_db_transaction(sender=FakeTask(is_eager=True))

    assert connection.in_atomic_block
    mock_capture_message.assert_not_called()


def test_threads_pool_runs_worker_process_init_handlers():
    received = []

    def handler(**kwargs):
        received.append(kwargs)

    signals.worker_process_init.connect(handler)
    try:
        pool_cls = concurrency.get_implementation("baserow.config.celery:ThreadsPool")
        pool = pool_cls(limit=1)
    finally:
        signals.worker_process_init.disconnect(handler)

    assert len(received) == 1
    pool.executor.shutdown()


ENTRYPOINT = Path(__file__).parents[3] / "docker" / "docker-entrypoint.sh"


def _task_queue(task_name: str) -> str:
    task = app.tasks[task_name]
    queue = getattr(task, "queue", None)
    options = {"queue": queue} if queue else {}
    return app.amqp.router.route(options, task_name)["queue"].name


def test_default_workers_consume_every_task_queue():
    # The minimal combined worker listens to the same queues as these two.
    worker_lines = [
        line
        for line in ENTRYPOINT.read_text().splitlines()
        if "start_celery_worker -Q" in line and "celery,export" not in line
    ]
    consumed = {
        queue
        for line in worker_lines
        for queue in re.search(r"-Q (\S+)", line).group(1).split(",")
    }
    app.loader.import_default_modules()
    task_queues = {
        name: _task_queue(name) for name in app.tasks if not name.startswith("celery.")
    }

    unconsumed = {name: q for name, q in task_queues.items() if q not in consumed}
    assert unconsumed == {}


def test_combined_worker_consumes_the_same_queues_as_the_default_workers():
    lists = re.findall(r"start_celery_worker -Q (\S+)", ENTRYPOINT.read_text())
    combined = [set(q.split(",")) for q in lists if "celery,realtime,export" in q]
    split = set().union(
        *(set(q.split(",")) for q in lists if "celery,realtime,export" not in q)
    )

    assert combined == [split]


@pytest.mark.parametrize(
    "task_name,queue",
    [
        ("baserow.ws.tasks.broadcast_to_users", "realtime"),
        (
            "baserow.core.notifications.tasks.send_queued_notifications_to_users",
            "realtime",
        ),
        ("baserow.core.user.tasks.flush_expired_tokens", "maintenance"),
        ("baserow.core.jobs.tasks.clean_up_jobs", "maintenance"),
        ("baserow.core.trash.tasks.permanently_delete_marked_trash", "maintenance"),
        ("baserow.core.jobs.tasks.run_async_job", "export"),
        ("baserow.contrib.database.webhooks.tasks.call_webhook", "export"),
        ("baserow.contrib.database.table.tasks.update_table_usage", "celery"),
    ],
)
def test_task_queues(task_name, queue):
    assert _task_queue(task_name) == queue


@pytest.fixture
def threads_pool(monkeypatch):
    monkeypatch.setattr("baserow.config.celery._TIME_LIMIT_CHECK_INTERVAL", 0.01)
    pool = ThreadsPool(limit=1)
    yield pool
    pool.on_stop()


def _apply(
    pool: ThreadsPool, fn, timeouts: list | None = None, **limits
) -> queue.Queue:
    results = queue.Queue()
    timeouts = [] if timeouts is None else timeouts
    pool.apply_async(
        fn,
        callback=results.put,
        timeout_callback=lambda soft, timeout: timeouts.append((soft, timeout)),
        **limits,
    )
    return results


def _wait_for_limit():
    try:
        while True:
            time.sleep(0.01)
    except SoftTimeLimitExceeded:
        return "soft"


def _ignore_soft_limit_until_hard_limit():
    while True:
        try:
            time.sleep(0.01)
        except SoftTimeLimitExceeded:
            continue
        except TimeLimitExceeded:
            return "hard"


def _ignore_every_limit_for_a_second():
    started = time.monotonic()
    while time.monotonic() - started < 1:
        try:
            time.sleep(0.01)
        except (SoftTimeLimitExceeded, TimeLimitExceeded):
            continue
    return "done"


def _sleep_half_a_second():
    for _ in range(50):
        time.sleep(0.01)
    return "done"


def test_threads_pool_raises_the_soft_time_limit_in_the_task(threads_pool):
    timeouts = []

    results = _apply(
        threads_pool, _wait_for_limit, timeouts, soft_timeout=0.1, timeout=5
    )

    assert results.get(timeout=5) == "soft"
    assert timeouts == [(True, 0.1)]


def test_threads_pool_raises_the_hard_time_limit_when_the_soft_one_is_caught(
    threads_pool,
):
    results = _apply(
        threads_pool,
        _ignore_soft_limit_until_hard_limit,
        soft_timeout=0.1,
        timeout=0.3,
    )

    assert results.get(timeout=5) == "hard"


@pytest.fixture
def limits_reached(monkeypatch):
    monkeypatch.setattr("baserow.config.celery._OVERDUE_AFTER_SECONDS", 0.1)
    counter, capture_message = Mock(), Mock()
    monkeypatch.setattr("baserow.config.celery.task_time_limit_counter", counter)
    monkeypatch.setattr("sentry_sdk.capture_message", capture_message)

    def reached() -> tuple[list[str], int]:
        limits = [call.args[1]["limit"] for call in counter.add.call_args_list]
        return limits, capture_message.call_count

    return reached


def test_threads_pool_reports_a_task_still_running_after_its_hard_limit(
    threads_pool, limits_reached
):
    results = _apply(
        threads_pool,
        _ignore_every_limit_for_a_second,
        soft_timeout=0.1,
        timeout=0.2,
    )

    assert results.get(timeout=5) == "done"
    assert limits_reached() == (["soft", "hard", "overdue"], 1)


def test_threads_pool_reports_no_task_that_stops_at_its_hard_limit(
    threads_pool, limits_reached
):
    results = _apply(
        threads_pool,
        _ignore_soft_limit_until_hard_limit,
        soft_timeout=0.1,
        timeout=0.2,
    )

    assert results.get(timeout=5) == "hard"
    time.sleep(0.3)
    assert limits_reached() == (["soft", "hard"], 0)


@pytest.mark.django_db(transaction=True)
def test_threads_pool_cancels_the_query_running_at_the_hard_limit(
    threads_pool, monkeypatch
):
    monkeypatch.setattr(_TaskRun, "interrupt", lambda run, exception_type: None)

    def run_long_query():
        started = time.monotonic()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_sleep(30)")
        except Exception:
            return time.monotonic() - started
        finally:
            connection.close()

    results = _apply(threads_pool, run_long_query, soft_timeout=0.1, timeout=0.2)

    assert results.get(timeout=10) < 5


def test_threads_pool_time_limits_start_no_thread_per_task(threads_pool):
    without_limits = _apply(threads_pool, threading.active_count)
    with_limits = _apply(
        threads_pool, threading.active_count, soft_timeout=10, timeout=20
    )

    assert without_limits.get(timeout=5) == with_limits.get(timeout=5)


def test_threads_pool_time_limits_of_a_finished_task_spare_the_next_one(
    threads_pool,
):
    first = _apply(threads_pool, lambda: "first", soft_timeout=0.1, timeout=0.2)
    assert first.get(timeout=5) == "first"

    second = _apply(threads_pool, _sleep_half_a_second)

    assert second.get(timeout=5) == "done"


def _wait_in_a_thread_for_the_run_to_end(act_on_run) -> str:
    """
    Raises time limits at a task's thread while it waits in a blocking call, which
    holds them back until the call returns, like at the moment a task ends.
    """

    runs, ended, outcome = queue.Queue(), threading.Event(), queue.Queue()

    def task_thread():
        runs.put(_TaskRun("test_task"))
        try:
            ended.wait()
            time.sleep(0.05)
            outcome.put("clean")
        except SoftTimeLimitExceeded:
            outcome.put("interrupted")

    threading.Thread(target=task_thread, daemon=True).start()
    act_on_run(runs.get(timeout=5))
    ended.set()
    return outcome.get(timeout=5)


def test_task_run_end_drops_a_time_limit_not_received_yet():
    def interrupt_then_end(run):
        run.interrupt(SoftTimeLimitExceeded)
        run.end()

    assert _wait_in_a_thread_for_the_run_to_end(interrupt_then_end) == "clean"


def test_task_run_time_limit_after_the_end_is_ignored():
    def end_then_interrupt(run):
        run.end()
        run.interrupt(SoftTimeLimitExceeded)

    assert _wait_in_a_thread_for_the_run_to_end(end_then_interrupt) == "clean"


def test_task_run_time_limit_reaches_a_running_task():
    def interrupt(run):
        run.interrupt(SoftTimeLimitExceeded)

    assert _wait_in_a_thread_for_the_run_to_end(interrupt) == "interrupted"
