from datetime import timedelta
from enum import StrEnum


class ChatRunEventKind(StrEnum):
    """Kinds of the output events the engine emits. Run types may add their own."""

    RUN_CREATED = "run.created"
    RUN_STARTED = "run.started"
    TEXT_DELTA = "text.delta"
    PROGRESS = "progress"
    STEP = "step"
    RUN_CANCEL_REQUESTED = "run.cancel_requested"
    RUN_FINISHED = "run.finished"
    RUN_HEARTBEAT = "run.heartbeat"


class ChatRunStepStatus(StrEnum):
    """How a tool call progressed, independently of its enclosing run."""

    RUNNING = "running"
    WAITING = "waiting"
    DONE = "done"
    FAILED = "failed"
    REJECTED = "rejected"
    STOPPED = "stopped"
    # Changed nothing and failed nothing, so clients don't show it.
    SKIPPED = "skipped"


MAX_STEP_ITEM_ERRORS = 20
MAX_STEP_MESSAGE_LENGTH = 1000


class ChatRunErrorCode(StrEnum):
    """Engine values of ``ChatRun.error_code``. Run types may add their own."""

    FAILED = "failed"
    TIMEOUT = "timeout"
    INTERRUPTED = "interrupted"
    NOT_STARTED = "not_started"
    PERSIST_FAILED = "persist_failed"


class ChatRunStopReason(StrEnum):
    """Why the journal asks a running ``execute`` to stop."""

    CANCELLED = "cancelled"
    TIMEOUT = "timeout"
    LOST = "lost"


# Worker loop: output flushing, lease renewal and the run deadline.
FLUSH_INTERVAL_SECONDS = 0.25
LEASE_RENEW_INTERVAL_SECONDS = 2.0
LEASE_DURATION = timedelta(seconds=60)
RUN_INITIAL_SECONDS = 15 * 60
RUN_PROGRESS_WINDOW_SECONDS = 5 * 60
RUN_MAX_SECONDS = 30 * 60
# Grace for started tools after the worker observes Stop or reaches its deadline.
RUN_DRAIN_SECONDS = 60
# Room to save the outcome after the drain.
RUN_TIME_LIMIT_SECONDS = RUN_MAX_SECONDS + RUN_DRAIN_SECONDS + 60

# Bounds the channel layer send that tells followers a run changed.
PUSH_TIMEOUT_SECONDS = 2.0

# Periodic sweep and prune tasks.
SWEEP_INTERVAL = timedelta(seconds=30)
SWEEP_BATCH_SIZE = 100
WAITING_WARNING_AFTER = timedelta(minutes=5)
# Lets a one-slot worker finish three of the longest runs first.
NOT_STARTED_AFTER = timedelta(seconds=3 * RUN_TIME_LIMIT_SECONDS)
PRUNE_INTERVAL = timedelta(hours=1)
RUN_RETENTION = timedelta(days=7)

# Run creation.
MAX_ACTIVE_RUNS_PER_USER = 2
# Keys pg_advisory_xact_lock(namespace, id); the two-key form has its own space.
USER_RUNS_LOCK_NAMESPACE = 6346
WORKSPACE_RUNS_LOCK_NAMESPACE = 6347

# Consumed by the export worker: keep in sync with docker-entrypoint.sh.
CHAT_RUN_QUEUE = "chat_run"
