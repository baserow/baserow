import contextlib
import functools
import os
import threading
import time
from typing import Any, Callable

from django.core.exceptions import ImproperlyConfigured
from django.db import OperationalError, connections

from celery import Celery, signals
from celery.concurrency import prefork, thread
from celery.concurrency.base import apply_target
from celery.exceptions import SoftTimeLimitExceeded, TimeLimitExceeded
from kombu.asynchronous import Hub
from loguru import logger
from opentelemetry import metrics
from opentelemetry.metrics import CallbackOptions, Observation

from baserow.config.helpers import check_lazy_loaded_libraries
from baserow.core.encryption import get_key_ring
from baserow.core.psycopg import is_query_canceled_error, is_savepoint_sql
from baserow.core.task_limits import _bind_checkpoint
from baserow.core.telemetry.tasks import BaserowTelemetryTask

app = Celery("baserow")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.Task = BaserowTelemetryTask

# Like the prefork pool's timeout handler, a limit acts up to this late.
_TIME_LIMIT_CHECK_INTERVAL = 1.0
# Report tasks still holding their slot this long after the hard limit.
_OVERDUE_AFTER_SECONDS = 60

task_time_limit_counter = metrics.get_meter("baserow.celery").create_counter(
    name="baserow.celery.task.time_limit",
    description="Time limits reached by Baserow Celery tasks in a threads pool",
    unit="1",
)


class _TaskRun:
    """
    A task running in a pool thread. Its time limits are raised at the task's own
    queries or explicit checkpoints, never from another thread: an exception
    raised from outside can land after a lock is taken and before the code that
    releases it, which would block every thread of the worker.
    """

    def __init__(self, task_name: str) -> None:
        self._task_name = task_name
        self._thread = threading.current_thread()
        self._databases = connections.all(initialized_only=False)
        self._lock = threading.RLock()
        self._running = True
        self._overdue_at: float | None = None
        self._expired_timeout: float | None = None
        self._limits: list[tuple[float, Callable[[], None]]] = []
        self._reached_limit: SoftTimeLimitExceeded | TimeLimitExceeded | None = None

    def set_time_limits(
        self,
        soft_timeout: float | None,
        timeout: float | None,
        timeout_callback: Callable[[bool, float], None] | None,
    ) -> None:
        """
        :param soft_timeout: Seconds after which the next query or checkpoint raises
            `SoftTimeLimitExceeded`. Ignored unless earlier than the hard limit.
        :param timeout: Seconds after which the task's running query is cancelled
            and it, the next query or a checkpoint raises `TimeLimitExceeded`.
        :param timeout_callback: Celery's callback, which logs the soft limit.
        """

        def on_soft_timeout() -> None:
            self._count("soft")
            if timeout_callback:
                timeout_callback(True, soft_timeout)
            self._reached_limit = SoftTimeLimitExceeded()

        def on_timeout() -> None:
            self._count("hard")
            logger.error(
                f"Hard time limit ({timeout}s) exceeded for {self._task_name}."
            )
            self._expired_timeout = timeout
            self._reached_limit = TimeLimitExceeded(timeout)
            if threading.current_thread() is not self._thread:
                self.cancel_queries()

        started = time.monotonic()
        if soft_timeout and (not timeout or soft_timeout < timeout):
            self._limits.append((started + soft_timeout, on_soft_timeout))
        if timeout:
            self._limits.append((started + timeout, on_timeout))
            self._overdue_at = started + timeout + _OVERDUE_AFTER_SECONDS
            self._limits.append((self._overdue_at, self._report_overdue))
        self._limits.sort(key=lambda limit: limit[0])

    def is_overdue(self, now: float) -> bool:
        # Never wait for a database cancellation on the exporter thread.
        return (
            self._running and self._overdue_at is not None and now >= self._overdue_at
        )

    def check_time_limits(self, now: float) -> None:
        """
        Serialize the watchdog and explicit checkpoints so each limit fires once.
        """

        with self._lock:
            if not self._running:
                return
            while self._limits and self._limits[0][0] <= now:
                _, act = self._limits.pop(0)
                act()

    def checkpoint(self, now: float) -> float | None:
        with self._lock:
            self.check_time_limits(now)
            if limit := self._take_reached_limit():
                raise limit
            # Keep rejecting new waits even after a cleanup query consumed the limit.
            if self._expired_timeout is not None:
                raise TimeLimitExceeded(self._expired_timeout)
            return self._limits[0][0] if self._limits else None

    def call(self, target: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """
        Bind limits to this thread until the task returns, before Celery's callbacks.
        """

        try:
            with contextlib.ExitStack() as stack:
                stack.enter_context(_bind_checkpoint(self.checkpoint))
                for database in self._databases:
                    stack.enter_context(
                        database.execute_wrapper(self._raise_reached_limit)
                    )
                return target(*args, **kwargs)
        finally:
            self.end()

    def _raise_reached_limit(
        self,
        execute: Callable[..., Any],
        sql: Any,
        params: Any,
        many: bool,
        context: dict[str, Any],
    ) -> Any:
        """
        A `connection.execute_wrapper` that raises a reached limit once, before the
        query or instead of the error of the query the hard limit cancelled.
        Savepoint queries are left alone, so an atomic block exits whole.
        """

        if not is_savepoint_sql(sql) and (limit := self._take_reached_limit()):
            raise limit
        try:
            return execute(sql, params, many, context)
        except OperationalError as exc:
            if is_query_canceled_error(exc) and (limit := self._take_reached_limit()):
                raise limit from exc
            raise

    def _take_reached_limit(
        self,
    ) -> SoftTimeLimitExceeded | TimeLimitExceeded | None:
        with self._lock:
            limit, self._reached_limit = self._reached_limit, None
        return limit

    def cancel_queries(self) -> None:
        """
        Cancels the queries the task's thread is running, so the hard limit
        reaches a task waiting for one.
        """

        with self._lock:
            if not self._running:
                return
            for database in self._databases:
                if database.connection is None:
                    continue
                try:
                    database.connection.cancel()
                except Exception as exc:
                    logger.warning(
                        f"Could not cancel the query of {self._task_name}: {exc}"
                    )

    def _report_overdue(self) -> None:
        self._count("overdue")
        message = (
            f"Celery task {self._task_name} is still running "
            f"{_OVERDUE_AFTER_SECONDS}s after its hard time limit"
        )
        logger.warning(message)
        # Imported here so that sentry_sdk stays unloaded while Sentry is off.
        import sentry_sdk

        with sentry_sdk.new_scope() as scope:
            scope.fingerprint = ["celery-task-overdue", self._task_name]
            scope.set_tag("task_name", self._task_name)
            scope.set_tag("worker_pool", "threads")
            sentry_sdk.capture_message(message, level="error")

    def _count(self, limit: str) -> None:
        task_time_limit_counter.add(
            1, {"task_name": self._task_name, "limit": limit, "worker_pool": "threads"}
        )

    def end(self) -> None:
        """
        Stops the time limits, and drops one that wasn't raised yet.
        """

        with self._lock:
            self._running = False
            self._reached_limit = None


def _do_nothing() -> None:
    pass


class _TimeLimitWatchdog:
    """
    One thread that checks the time limits of every running task of a pool, like
    the prefork pool's timeout handler, so no task needs a timer thread of its own.
    """

    def __init__(self) -> None:
        self._runs: set[_TaskRun] = set()
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        threading.Thread(
            target=self._watch, name="time-limit-watchdog", daemon=True
        ).start()

    def add(self, run: _TaskRun) -> None:
        with self._lock:
            self._runs.add(run)

    def remove(self, run: _TaskRun) -> None:
        with self._lock:
            self._runs.discard(run)

    def stop(self) -> None:
        self._stopped.set()

    def occupancy(self) -> tuple[int, int]:
        """Return occupied slots and the subset still running past the grace period."""
        with self._lock:
            now = time.monotonic()
            return len(self._runs), sum(run.is_overdue(now) for run in self._runs)

    def _watch(self) -> None:
        while not self._stopped.wait(_TIME_LIMIT_CHECK_INTERVAL):
            with self._lock:
                runs = list(self._runs)
            now = time.monotonic()
            for run in runs:
                try:
                    run.check_time_limits(now)
                except Exception as exc:
                    logger.opt(exception=exc).error("Could not check a time limit.")


class ThreadsPool(thread.TaskPool):
    """
    Celery's threads pool, with the soft and hard time limits that Celery's own
    threads pool ignores, raised at queries and task checkpoints. It also sends
    ``worker_process_init`` like the solo pool does, so the per-process setup
    (telemetry, lazy import checks) runs in the single worker process. Select it
    with ``-P custom`` and
    ``CELERY_CUSTOM_WORKER_POOL=baserow.config.celery:ThreadsPool``.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._watchdog = _TimeLimitWatchdog()
        self._hub: Hub | None = None
        signals.worker_process_init.send(sender=None)

    def register_with_event_loop(self, loop: Hub) -> None:
        self._hub = loop

    def on_stop(self) -> None:
        # Stopped last, so the limits still reach the tasks it waits for.
        super().on_stop()
        self._watchdog.stop()

    def on_apply(
        self,
        target: Callable[..., Any],
        args: tuple[Any, ...] | None = None,
        kwargs: dict[str, Any] | None = None,
        callback: Callable[..., Any] | None = None,
        accept_callback: Callable[..., Any] | None = None,
        soft_timeout: float | None = None,
        timeout: float | None = None,
        timeout_callback: Callable[[bool, float], None] | None = None,
        **_: Any,
    ) -> thread.ApplyResult:
        future = self.executor.submit(
            self._run_with_time_limits,
            target,
            args,
            kwargs,
            callback,
            accept_callback,
            soft_timeout or self.options.get("soft_timeout"),
            timeout or self.options.get("timeout"),
            timeout_callback,
        )
        return thread.ApplyResult(future)

    def _run_with_time_limits(
        self,
        target: Callable[..., Any],
        args: tuple[Any, ...] | None,
        kwargs: dict[str, Any] | None,
        callback: Callable[..., Any] | None,
        accept_callback: Callable[..., Any] | None,
        soft_timeout: float | None,
        timeout: float | None,
        timeout_callback: Callable[[bool, float], None] | None,
    ) -> None:
        # Celery passes the task name as the first argument of its trace function.
        run = _TaskRun(args[0] if args else getattr(target, "__name__", "unknown"))
        run.set_time_limits(soft_timeout, timeout, timeout_callback)
        self._watchdog.add(run)
        try:
            apply_target(
                functools.partial(run.call, target),
                args,
                kwargs,
                callback,
                accept_callback,
            )
        finally:
            self._watchdog.remove(run)
            self._wake_event_loop()

    def _wake_event_loop(self) -> None:
        # Without prefetch, an idle loop refills a freed slot up to a second late.
        if self._hub is not None:
            self._hub.call_soon(_do_nothing)


_worker = None
_prefork_busy = False


@signals.worker_init.connect
def stop_worker_without_encryption_key(**kwargs: Any) -> None:
    """
    Celery logs an exception of a signal handler and carries on, so only exiting
    stops the worker.

    :raises SystemExit: When the encryption key is missing or not valid.
    """

    try:
        get_key_ring()
    except ImproperlyConfigured as exc:
        raise SystemExit(str(exc)) from exc


@signals.worker_init.connect
def remember_worker(sender, **kwargs):
    # Celery attaches the actual pool after worker_init and before forking.
    global _worker
    _worker = sender


def get_worker_pool() -> str:
    """Identify the executing pool even when the worker was started without Docker."""
    pool = getattr(_worker, "pool", None)
    if isinstance(pool, ThreadsPool):
        return "threads"
    if isinstance(pool, prefork.TaskPool):
        return "prefork"
    return "unknown"


@signals.task_prerun.connect
def _prefork_task_started(sender, **kwargs):
    global _prefork_busy
    if get_worker_pool() == "prefork" and not sender.request.is_eager:
        _prefork_busy = True


@signals.task_postrun.connect
def _prefork_task_finished(sender, **kwargs):
    global _prefork_busy
    if get_worker_pool() == "prefork" and not sender.request.is_eager:
        _prefork_busy = False


def _observe_worker_slots(options: CallbackOptions) -> list[Observation]:
    pool = get_worker_pool()
    if pool == "threads":
        capacity = _worker.pool.limit
        active, overdue = _worker.pool._watchdog.occupancy()
    elif pool == "prefork":
        # Each instrumented child owns one slot, regardless of parent concurrency.
        capacity, active, overdue = 1, int(_prefork_busy), 0
    else:
        return []

    counts = {
        "available": capacity - active,
        "running": active - overdue,
        "overdue": overdue,
    }
    return [
        Observation(
            count, {"worker_pool": pool, "state": state, "process.pid": os.getpid()}
        )
        for state, count in counts.items()
    ]


metrics.get_meter("baserow.celery").create_observable_gauge(
    "baserow.celery.worker.slots",
    callbacks=[_observe_worker_slots],
    unit="1",
    description="Worker slots by mutually exclusive state, sampled at export.",
)


def clear_local(*args, **kwargs):
    """
    Clear the thread-local cache before and after each Celery task to prevent
    data leakage between tasks running on the same worker thread. It also clears the
    db_state, so that if there is a read-only replica, it will use that until a write
    query is executed.
    """

    from baserow.config.db_routers import clear_db_state
    from baserow.core.cache import local_cache

    local_cache.clear()
    clear_db_state()


def close_old_db_connections(sender, **kwargs):
    """
    Close old or unusable database connections around each Celery task.

    Calling `close_old_connections()` on both `task_prerun` and `task_postrun`
    ensures Django's own connection lifecycle is applied to Celery tasks, matching the
    documented recommendation for long-running processes.

    Eager tasks (used in tests) are skipped because they run inside the
    caller's process and share its database connection/transaction.
    """

    if getattr(sender.request, "is_eager", False):
        return

    from django.db import close_old_connections

    close_old_connections()


def _has_open_transaction(connection) -> bool:
    """
    Whether the connection is still in a transaction: inside an atomic block, or
    left with autocommit turned off. The cached autocommit flag is read rather than
    `get_autocommit()`, which would open a connection just to check it.
    """

    if connection.in_atomic_block:
        return True
    return (
        connection.connection is not None
        and connection.autocommit != connection.settings_dict["AUTOCOMMIT"]
    )


def _describe_open_transaction(connection):
    """
    Describe the transaction a connection is still in, including its atomic blocks,
    to help find the code that left it open. Must be called before the state is
    reset.
    """

    rollback_exc = connection.rollback_exc if connection.needs_rollback else None
    return {
        "autocommit": connection.autocommit,
        "atomic_block_depth": len(connection.atomic_blocks),
        "atomic_blocks": [
            {"savepoint": block.savepoint, "durable": block.durable}
            for block in connection.atomic_blocks
        ],
        "needs_rollback": connection.needs_rollback,
        "rollback_exception": type(rollback_exc).__name__ if rollback_exc else None,
        "closed_in_transaction": connection.closed_in_transaction,
    }


def _discard_connection_in_open_transaction(connection):
    """
    Drop a database connection that is still inside a transaction, so the next
    task gets a fresh one.

    Closing the connection while `in_atomic_block` is set would make Django keep
    the closed connection and flag it `closed_in_transaction`, after which every
    query fails with `InterfaceError: connection already closed` until the process
    exits. The atomic state is therefore reset first, so that `close()` releases
    the connection and the next query opens a new one. Closing it also makes
    PostgreSQL roll back the open transaction and release its locks.
    """

    connection.in_atomic_block = False
    connection.closed_in_transaction = False
    connection.needs_rollback = False
    connection.savepoint_ids = []
    connection.atomic_blocks = []
    connection.run_on_commit = []
    # `close()` releases the connection even if closing it fails, which is all
    # that is needed here.
    with contextlib.suppress(Exception):
        connection.close()


def recover_from_open_db_transaction(sender, **kwargs):
    """
    A task must never finish inside a database transaction. Inside an atomic block,
    the connection would be unusable for every later task that runs in this worker
    process. With autocommit turned off, the task's writes would be lost without a
    trace. Either way, the connection is discarded so the process stays healthy,
    and the occurrence is reported to Sentry and counted, because it is always a
    bug in the task.

    Connected before `close_old_db_connections` on `task_postrun`, so the connection
    is discarded before it can be flagged `closed_in_transaction`. It also recovers
    a connection that was already flagged.
    """

    if getattr(sender.request, "is_eager", False):
        return

    from django.db import connections

    open_transactions = {
        connection.alias: _describe_open_transaction(connection)
        for connection in connections.all(initialized_only=True)
        if _has_open_transaction(connection)
    }
    if not open_transactions:
        return

    for alias in open_transactions:
        _discard_connection_in_open_transaction(connections[alias])

    import sentry_sdk
    from loguru import logger

    from baserow.core.telemetry.celery import (
        _get_task_queue,
        task_open_transaction_counter,
    )

    queue = _get_task_queue(sender)
    message = f"Celery task {sender.name} finished with an open database transaction"
    # A warning, because Sentry's Loguru integration would capture an error as a
    # second, ungrouped event. The error-level event is captured below.
    logger.warning(f"{message} on {', '.join(open_transactions)}.")
    with sentry_sdk.new_scope() as scope:
        scope.fingerprint = ["celery-task-open-database-transaction", sender.name]
        scope.set_tag("task_name", sender.name)
        scope.set_tag("queue", queue)
        scope.set_tag("worker_pool", get_worker_pool())
        scope.set_context(
            "open_database_transaction",
            {
                "task_id": kwargs.get("task_id"),
                "task_state": kwargs.get("state"),
                "transactions": open_transactions,
            },
        )
        sentry_sdk.capture_message(message, level="error")
    task_open_transaction_counter.add(
        1, {"task_name": sender.name, "queue": queue, "worker_pool": get_worker_pool()}
    )


signals.task_prerun.connect(clear_local)
signals.task_prerun.connect(close_old_db_connections)
signals.task_postrun.connect(clear_local)
signals.task_postrun.connect(recover_from_open_db_transaction)
signals.task_postrun.connect(close_old_db_connections)


@signals.worker_process_init.connect
def on_worker_init(**kwargs):
    # Check that libraries meant to be lazy-loaded haven't been imported at startup.
    # This runs after Django is fully loaded, so it catches imports from all apps.
    check_lazy_loaded_libraries()
