import contextlib
import ctypes
import threading
import time
from typing import Any, Callable

from django.db import connections

from celery import Celery, signals
from celery.concurrency import thread
from celery.concurrency.base import apply_target
from celery.exceptions import SoftTimeLimitExceeded, TimeLimitExceeded
from loguru import logger
from opentelemetry import metrics

from baserow.config.helpers import check_lazy_loaded_libraries
from baserow.core.telemetry.tasks import BaserowTelemetryTask

app = Celery("baserow")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.Task = BaserowTelemetryTask

# Like the prefork pool's timeout handler, a limit acts up to this late.
_TIME_LIMIT_CHECK_INTERVAL = 1.0
# A task still running this long after its hard limit holds its thread for good.
_OVERDUE_AFTER_SECONDS = 60

task_time_limit_counter = metrics.get_meter("baserow.celery").create_counter(
    name="baserow.celery.task.time_limit",
    description="Time limits reached by Baserow Celery tasks in a threads pool",
    unit="1",
)


class _TaskRun:
    """
    A task running in a pool thread. Its time limits raise an exception in that
    thread, like the prefork pool's signals do in its child process, but only while
    the task runs, so that a limit never reaches the next task of the thread.
    """

    def __init__(self, task_name: str) -> None:
        self._task_name = task_name
        self._thread_id = threading.get_ident()
        self._databases = connections.all(initialized_only=False)
        self._lock = threading.Lock()
        self._running = True
        self._limits: list[tuple[float, Callable[[], None]]] = []

    def set_time_limits(
        self,
        soft_timeout: float | None,
        timeout: float | None,
        timeout_callback: Callable[[bool, float], None] | None,
    ) -> None:
        """
        :param soft_timeout: Seconds after which `SoftTimeLimitExceeded` is raised.
        :param timeout: Seconds after which the task's running query is cancelled
            and `TimeLimitExceeded` is raised, when later than the soft limit. A
            thread can't be killed, so a task still running a while later is
            reported instead.
        :param timeout_callback: Celery's callback, which logs the soft limit.
        """

        def on_soft_timeout() -> None:
            self._count("soft")
            if timeout_callback:
                timeout_callback(True, soft_timeout)
            self.interrupt(SoftTimeLimitExceeded)

        def on_timeout() -> None:
            self._count("hard")
            logger.error(
                f"Hard time limit ({timeout}s) exceeded for {self._task_name}."
            )
            self.cancel_queries()
            if not soft_timeout or timeout > soft_timeout:
                self.interrupt(TimeLimitExceeded)

        started = time.monotonic()
        if soft_timeout:
            self._limits.append((started + soft_timeout, on_soft_timeout))
        if timeout:
            self._limits.append((started + timeout, on_timeout))
            self._limits.append(
                (started + timeout + _OVERDUE_AFTER_SECONDS, self._report_overdue)
            )
        self._limits.sort(key=lambda limit: limit[0])

    def check_time_limits(self, now: float) -> None:
        """
        Acts on the limits reached by now, in order. Only the pool's watchdog thread
        calls it.
        """

        with self._lock:
            if not self._running:
                return
        while self._limits and self._limits[0][0] <= now:
            _, act = self._limits.pop(0)
            act()

    def interrupt(self, exception_type: type[BaseException]) -> None:
        """
        Raises the exception in the task's thread the next time it runs Python
        code, so a call that blocks, like a query, finishes first.
        """

        with self._lock:
            if self._running:
                ctypes.pythonapi.PyThreadState_SetAsyncExc(
                    ctypes.c_ulong(self._thread_id), ctypes.py_object(exception_type)
                )

    def cancel_queries(self) -> None:
        """
        Cancels the queries the task's thread is running, which the exception of a
        time limit can't interrupt.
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
            sentry_sdk.capture_message(message, level="error")

    def _count(self, limit: str) -> None:
        task_time_limit_counter.add(1, {"task_name": self._task_name, "limit": limit})

    def end(self) -> None:
        """
        Stops the time limits, and drops one that was raised but not received yet.
        """

        with self._lock:
            self._running = False
            ctypes.pythonapi.PyThreadState_SetAsyncExc(
                ctypes.c_ulong(self._thread_id), None
            )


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
    threads pool ignores. It also sends ``worker_process_init`` like the solo pool
    does, so the per-process setup (telemetry, lazy import checks) runs in the
    single worker process. Select it with ``-P custom`` and
    ``CELERY_CUSTOM_WORKER_POOL=baserow.config.celery:ThreadsPool``.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._watchdog = _TimeLimitWatchdog()
        signals.worker_process_init.send(sender=None)

    def on_stop(self) -> None:
        self._watchdog.stop()
        super().on_stop()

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
            soft_timeout,
            timeout,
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
            apply_target(target, args, kwargs, callback, accept_callback)
        finally:
            try:
                run.end()
            # A limit raised as the task returned arrives here instead of later.
            except (SoftTimeLimitExceeded, TimeLimitExceeded):
                run.end()
            self._watchdog.remove(run)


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
        scope.set_context(
            "open_database_transaction",
            {
                "task_id": kwargs.get("task_id"),
                "task_state": kwargs.get("state"),
                "transactions": open_transactions,
            },
        )
        sentry_sdk.capture_message(message, level="error")
    task_open_transaction_counter.add(1, {"task_name": sender.name, "queue": queue})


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
