import contextlib
import queue
import socket
import subprocess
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
from kombu.asynchronous import Hub

from baserow.config.celery import (
    ThreadsPool,
    _TaskRun,
    app,
    recover_from_open_db_transaction,
)
from baserow.core.models import Workspace
from baserow.core.task_limits import (
    task_checkpoint,
    task_deadline,
    task_timeout,
    use_task_deadline,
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
        1,
        {
            "task_name": "baserow.example.leaky_task",
            "queue": "export",
            "worker_pool": "unknown",
        },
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
        "worker_pool": "unknown",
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


def _worker_command(role, pool="", concurrency="", minimal=""):
    # Stub the image bootstrap and capture the command the entrypoint would execute.
    result = subprocess.run(  # noqa: S603
        [
            "/bin/bash",
            "-c",
            """
            source() { :; }
            startup_plugin_setup() { :; }
            exec() { echo "${CELERY_CUSTOM_WORKER_POOL:-prefork} $*" >&3; }
            builtin source "$@" 3>&1 >/dev/null
            """,
            "bash",
            str(ENTRYPOINT),
            role,
        ],
        env={
            "BASEROW_CELERY_POOL": pool,
            "BASEROW_AMOUNT_OF_WORKERS": concurrency,
            "BASEROW_RUN_MINIMAL": minimal,
            "HOSTNAME": "test-worker",
        },
        check=True,
        text=True,
        capture_output=True,
        timeout=5,
    )
    return result.stdout.split()


def _queues(command):
    return set(command[command.index("-Q") + 1].split(","))


@pytest.mark.parametrize(
    "pool,concurrency,minimal,combined",
    [
        ("", "2", "", False),
        ("prefork", "1", "yes", True),
        ("prefork", "2", "yes", False),
        ("threads", "2", "", False),
        ("threads", "1", "yes", True),
        ("threads", "2", "yes", False),
    ],
)
def test_worker_pool_and_subscriptions(pool, concurrency, minimal, combined):
    worker = _worker_command("celery-worker", pool, concurrency, minimal)
    export = _worker_command("celery-exportworker", pool, concurrency, minimal)
    assert ("--disable-prefetch" in worker) == (pool == "threads")
    regular_queues = {"celery", "automation_workflow"}
    export_queues = {"export", "chat_run"}
    probe = _worker_command(
        "celery-exportworker-healthcheck", pool, concurrency, minimal
    )
    if combined:
        assert probe == []
        assert _queues(worker) == regular_queues | export_queues
        assert export[1:] == ["tail", "-f", "/dev/null"]
    else:
        assert _queues(worker) == regular_queues
        assert "export-worker@test-worker" in probe
        assert _queues(export) == export_queues
        assert "--disable-prefetch" in export
    for cmd in [worker] if combined else [worker, export]:
        assert cmd[cmd.index("--concurrency") + 1] == concurrency
        if pool == "threads":
            assert cmd[0] == "baserow.config.celery:ThreadsPool"
            assert cmd[cmd.index("-P") + 1] == "custom"
        else:
            assert cmd[0] == "prefork"
            assert "-P" not in cmd


@pytest.mark.parametrize("role", ["celery-worker", "celery-exportworker"])
def test_worker_rejects_unknown_pool_even_in_minimal_mode(role):
    with pytest.raises(subprocess.CalledProcessError) as error:
        _worker_command(role, pool="gevent", concurrency="1", minimal="yes")
    assert "BASEROW_CELERY_POOL must be prefork or threads" in error.value.stderr


@pytest.fixture
def threads_pool(monkeypatch):
    monkeypatch.setattr("baserow.config.celery._TIME_LIMIT_CHECK_INTERVAL", 0.01)
    pool = ThreadsPool(limit=1)
    yield pool
    pool.on_stop()


def _apply(
    pool: ThreadsPool,
    fn,
    timeouts: list | None = None,
    callback=None,
    **limits,
) -> queue.Queue:
    results = queue.Queue()
    timeouts = [] if timeouts is None else timeouts

    def put_result(result):
        if callback:
            callback()
        results.put(result)

    pool.apply_async(
        _closing_connections(fn),
        callback=put_result,
        timeout_callback=lambda soft, timeout: timeouts.append((soft, timeout)),
        **limits,
    )
    return results


def _closing_connections(fn):
    def run():
        try:
            return fn()
        finally:
            connection.close()

    return run


def _query():
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")


def _query_until_the_soft_limit_then_clean_up():
    deadline = time.monotonic() + 3
    try:
        while time.monotonic() < deadline:
            _query()
            time.sleep(0.01)
    except SoftTimeLimitExceeded:
        _query()
        return "soft"
    return "no soft limit"


def _query_ignoring_the_soft_limit_until_the_hard_limit():
    started = time.monotonic()
    while time.monotonic() - started < 3:
        try:
            _query()
            time.sleep(0.01)
        except SoftTimeLimitExceeded:
            continue
        except TimeLimitExceeded:
            return "hard"
    return "no hard limit"


def _query_for(seconds: float):
    def run():
        started = time.monotonic()
        while time.monotonic() - started < seconds:
            _query()
            time.sleep(0.01)
        return "done"

    return run


def _query_ignoring_every_limit_for(seconds: float):
    def run():
        started = time.monotonic()
        while time.monotonic() - started < seconds:
            try:
                _query()
                time.sleep(0.01)
            except (SoftTimeLimitExceeded, TimeLimitExceeded):
                continue
        return "done"

    return run


@pytest.mark.django_db(transaction=True)
def test_threads_pool_raises_the_soft_time_limit_once_at_the_next_query(threads_pool):
    timeouts = []

    results = _apply(
        threads_pool,
        _query_until_the_soft_limit_then_clean_up,
        timeouts,
        soft_timeout=0.1,
        timeout=5,
    )

    assert results.get(timeout=5) == "soft"
    assert timeouts == [(True, 0.1)]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("soft_timeout", [0.1, 0.2, 0.4])
def test_threads_pool_raises_the_hard_time_limit_whatever_the_soft_one(
    threads_pool, soft_timeout
):
    results = _apply(
        threads_pool,
        _query_ignoring_the_soft_limit_until_the_hard_limit,
        soft_timeout=soft_timeout,
        timeout=0.2,
    )

    assert results.get(timeout=5) == "hard"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "defaults,task,expected",
    [
        ({"soft_timeout": 0.1}, _query_until_the_soft_limit_then_clean_up, "soft"),
        ({"timeout": 0.1}, _query_ignoring_the_soft_limit_until_the_hard_limit, "hard"),
    ],
)
def test_threads_pool_applies_the_worker_default_time_limits(
    monkeypatch, defaults, task, expected
):
    monkeypatch.setattr("baserow.config.celery._TIME_LIMIT_CHECK_INTERVAL", 0.01)
    pool = ThreadsPool(limit=1, **defaults)
    try:
        results = _apply(pool, task)

        assert results.get(timeout=5) == expected
    finally:
        pool.on_stop()


@pytest.mark.django_db(transaction=True)
def test_threads_pool_cancels_the_query_running_at_the_hard_limit(threads_pool):
    def run_long_query():
        started = time.monotonic()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_sleep(30)")
        except TimeLimitExceeded:
            return time.monotonic() - started

    results = _apply(threads_pool, run_long_query, soft_timeout=0.1, timeout=0.2)

    assert results.get(timeout=10) < 5


def test_threads_pool_reports_a_query_free_task_without_interrupting_it(
    threads_pool, monkeypatch
):
    reported = threading.Event()
    monkeypatch.setattr("baserow.config.celery._OVERDUE_AFTER_SECONDS", 0.01)
    monkeypatch.setattr("sentry_sdk.capture_message", lambda *a, **kw: reported.set())

    results = _apply(
        threads_pool, lambda: reported.wait(3), soft_timeout=0.1, timeout=0.2
    )

    assert results.get(timeout=5) is True


@pytest.mark.django_db(transaction=True)
def test_pending_soft_limit_allows_a_nested_transaction_to_roll_back():
    run = _TaskRun("nested_transaction")
    run.set_time_limits(1, None, None)

    def task():
        with transaction.atomic():
            Workspace.objects.create(name="kept")
            try:
                with transaction.atomic():
                    Workspace.objects.create(name="rolled back")
                    run.check_time_limits(float("inf"))
                    raise ValueError("abort the inner transaction")
            except (ValueError, SoftTimeLimitExceeded):
                pass

    run.call(task)

    names = Workspace.objects.filter(name__in=["kept", "rolled back"]).values_list(
        "name", flat=True
    )
    assert list(names) == ["kept"]


@pytest.mark.django_db(transaction=True)
def test_threads_pool_time_limits_end_before_celerys_callback(
    threads_pool, limits_reached
):
    results = _apply(
        threads_pool,
        lambda: "done",
        callback=_closing_connections(lambda: (time.sleep(0.3), _query())),
        soft_timeout=0.1,
        timeout=0.2,
    )

    assert results.get(timeout=5) == "done"
    assert limits_reached() == ([], 0)


@pytest.mark.django_db(transaction=True)
def test_threads_pool_keeps_the_time_limits_while_it_stops(threads_pool):
    results = _apply(
        threads_pool,
        _query_ignoring_the_soft_limit_until_the_hard_limit,
        soft_timeout=0.1,
        timeout=0.2,
    )

    threads_pool.on_stop()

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


@pytest.mark.django_db(transaction=True)
def test_threads_pool_reports_a_task_still_running_after_its_hard_limit(
    threads_pool, limits_reached
):
    results = _apply(
        threads_pool,
        _query_ignoring_every_limit_for(1),
        soft_timeout=0.1,
        timeout=0.2,
    )

    assert results.get(timeout=5) == "done"
    assert limits_reached() == (["soft", "hard", "overdue"], 1)


@pytest.mark.django_db(transaction=True)
def test_threads_pool_reports_no_task_that_stops_at_its_hard_limit(
    threads_pool, limits_reached
):
    results = _apply(
        threads_pool,
        _query_ignoring_the_soft_limit_until_the_hard_limit,
        soft_timeout=0.1,
        timeout=0.2,
    )

    assert results.get(timeout=5) == "hard"
    time.sleep(0.3)
    assert limits_reached() == (["soft", "hard"], 0)


def test_threads_pool_time_limits_start_no_thread_per_task(threads_pool):
    without_limits = _apply(threads_pool, threading.active_count)
    with_limits = _apply(
        threads_pool, threading.active_count, soft_timeout=10, timeout=20
    )

    assert without_limits.get(timeout=5) == with_limits.get(timeout=5)


@pytest.mark.django_db(transaction=True)
def test_threads_pool_time_limits_of_a_finished_task_spare_the_next_one(
    threads_pool,
):
    first = _apply(threads_pool, lambda: "first", soft_timeout=0.1, timeout=0.2)
    assert first.get(timeout=5) == "first"

    second = _apply(threads_pool, _query_for(0.5))

    assert second.get(timeout=5) == "done"


def _slot_counts():
    from baserow.config.celery import _observe_worker_slots

    return {
        point.attributes["state"]: point.value for point in _observe_worker_slots(None)
    }


def test_thread_slots_recover_when_an_overdue_task_returns(threads_pool, monkeypatch):
    from baserow.config import celery

    monkeypatch.setattr(celery, "_worker", SimpleNamespace(pool=threads_pool))
    monkeypatch.setattr(celery, "_OVERDUE_AFTER_SECONDS", 0.02)
    monkeypatch.setattr("sentry_sdk.capture_message", Mock())
    assert celery.get_worker_pool() == "threads"
    assert _slot_counts() == {"available": 1, "running": 0, "overdue": 0}
    started, release = threading.Event(), threading.Event()

    def wait():
        started.set()
        release.wait(5)

    result = threads_pool.apply_async(wait, callback=lambda _: None, timeout=0.2)
    try:
        assert started.wait(2)
        assert _slot_counts() == {"available": 0, "running": 1, "overdue": 0}
        deadline = time.monotonic() + 2
        while not _slot_counts()["overdue"] and time.monotonic() < deadline:
            time.sleep(0.01)
        assert _slot_counts() == {"available": 0, "running": 0, "overdue": 1}
    finally:
        release.set()
        result.get(timeout=5)
    assert _slot_counts() == {"available": 1, "running": 0, "overdue": 0}


def test_prefork_child_reports_one_slot_and_ignores_nested_eager_tasks(monkeypatch):
    from baserow.config import celery

    monkeypatch.setattr(celery, "_worker", None)
    assert _slot_counts() == {}
    celery.remember_worker(
        SimpleNamespace(pool=concurrency.get_implementation("prefork")(limit=8))
    )
    assert celery.get_worker_pool() == "prefork"
    assert _slot_counts() == {"available": 1, "running": 0, "overdue": 0}
    task = FakeTask()
    signals.task_prerun.send(sender=task)
    try:
        _send_task_postrun(FakeTask(is_eager=True))
        assert _slot_counts() == {"available": 0, "running": 1, "overdue": 0}
    finally:
        _send_task_postrun(task)
    assert _slot_counts()["available"] == 1


def test_task_waits_keep_shorter_local_limits_and_share_one_budget():
    run = _TaskRun("budget")
    run.set_time_limits(10, 30, None)

    def task():
        deadline = task_checkpoint()
        with use_task_deadline(deadline + 5):
            assert task_checkpoint() == deadline
        with use_task_deadline(deadline - 5):
            assert task_checkpoint() == deadline - 5
        assert task_deadline(deadline + 5) == deadline
        assert task_deadline(deadline - 5) == deadline - 5
        assert task_timeout(1) == 1
        with patch(
            "baserow.core.task_limits.time.monotonic", return_value=deadline - 2
        ):
            assert task_timeout(10) == 2

    run.call(task)
    assert task_checkpoint() is None
    assert task_timeout(20) == 20


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_task_timeout_rejects_unbounded_or_invalid_waits(timeout):
    with pytest.raises(ValueError):
        task_timeout(timeout)


@pytest.mark.parametrize("deadline", [float("inf"), float("nan")])
def test_task_deadline_rejects_nonfinite_deadlines(deadline):
    with pytest.raises(ValueError):
        task_deadline(deadline)


@pytest.mark.django_db(transaction=True)
def test_checkpoint_and_watchdog_deliver_each_limit_once(limits_reached):
    run = _TaskRun("loop")
    callback = Mock()
    run.set_time_limits(10, 20, callback)

    def task():
        soft = task_checkpoint()
        with patch("baserow.core.task_limits.time.monotonic", return_value=soft):
            with pytest.raises(SoftTimeLimitExceeded):
                task_timeout(30)
        run.check_time_limits(soft)
        _query()
        assert task_checkpoint() == soft + 10
        run.check_time_limits(soft + 10)
        with pytest.raises(TimeLimitExceeded):
            task_checkpoint()
        _query()
        with pytest.raises(TimeLimitExceeded):
            task_timeout(1)

    run.call(task)
    callback.assert_called_once_with(True, 10)
    assert limits_reached() == (["soft", "hard"], 0)


def test_finished_task_wakes_the_event_loop(threads_pool):
    release = threading.Event()
    hub = Hub()
    reader, writer = socket.socketpair()
    with reader, writer, contextlib.closing(hub):
        hub.add_reader(reader, lambda: None)
        threads_pool.register_with_event_loop(hub)
        loop = hub.create_loop()
        results = _apply(threads_pool, release.wait)
        threading.Timer(0.1, release.set).start()
        started = time.monotonic()
        next(loop)
        # An idle loop only looks for new work after a second.
        assert time.monotonic() - started < 0.8
        assert results.get(timeout=1)


def test_two_slots_keep_independent_deadlines_and_clear_after_return():
    pool = ThreadsPool(limit=2)
    barrier = threading.Barrier(2, timeout=3)

    def wait():
        barrier.wait()
        return task_timeout(100)

    try:
        short = _apply(pool, wait, timeout=10)
        long = _apply(pool, wait, timeout=40)
        assert 0 < short.get(timeout=5) <= 10
        assert 30 < long.get(timeout=5) <= 40
        assert _apply(pool, task_checkpoint).get(timeout=5) is None
    finally:
        pool.on_stop()


def test_child_thread_receives_only_an_explicit_deadline(threads_pool):
    run = _TaskRun("parent")
    run.set_time_limits(10, 20, None)

    def parent():
        deadline = task_checkpoint()

        def child():
            assert task_checkpoint() is None
            with use_task_deadline(deadline):
                assert task_checkpoint() == deadline
                assert 0 < task_timeout(40) <= 10
            with pytest.raises(TimeoutError), use_task_deadline(time.monotonic() - 1):
                pytest.fail("Started work after the deadline")
            assert task_checkpoint() is None

        threads_pool.executor.submit(child).result(timeout=5)
        assert task_checkpoint() == deadline
        raise ValueError("aborted")

    with pytest.raises(ValueError, match="aborted"):
        run.call(parent)
    assert task_checkpoint() is None
