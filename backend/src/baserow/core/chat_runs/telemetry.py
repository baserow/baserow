from datetime import datetime

from django.utils import timezone

from opentelemetry import metrics

from baserow.config.celery import get_worker_pool

from .models import ChatRun

meter = metrics.get_meter(__name__)

# Waits range from milliseconds to the one-hour not-started limit.
QUEUE_WAIT_BUCKETS_SECONDS = [0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 900, 3600]

runs_accepted = meter.create_counter(
    "baserow.chat_run.accepted",
    unit="1",
    description="New chat runs committed to the database.",
)
queue_wait = meter.create_histogram(
    "baserow.chat_run.queue_wait",
    unit="s",
    description="How long a chat run waited for a worker.",
    explicit_bucket_boundaries_advisory=QUEUE_WAIT_BUCKETS_SECONDS,
)
time_to_first_token = meter.create_histogram(
    "baserow.chat_run.time_to_first_token",
    unit="s",
    description="Time from creation to the first answer text published to Redis.",
    explicit_bucket_boundaries_advisory=QUEUE_WAIT_BUCKETS_SECONDS,
)
output_unavailable = meter.create_counter(
    "baserow.chat_run.output_unavailable",
    unit="1",
    description="Worker journals that stopped publishing live output.",
)
duration = meter.create_histogram(
    "baserow.chat_run.duration",
    unit="s",
    description="Time from creation to the terminal database update, including queueing.",
    explicit_bucket_boundaries_advisory=QUEUE_WAIT_BUCKETS_SECONDS,
)
runs_finished = meter.create_counter(
    "baserow.chat_run.finished",
    unit="1",
    description="Chat runs that ended, by run type, status and error code.",
)

# Successive sweeps can run on different workers. Sample once per sweep.
oldest_queued_age = meter.create_histogram(
    "baserow.chat_run.oldest_queued_age",
    unit="s",
    description="Age of the oldest queued run before recovery, zero when empty.",
    explicit_bucket_boundaries_advisory=QUEUE_WAIT_BUCKETS_SECONDS,
)
queued = meter.create_histogram(
    "baserow.chat_run.queued",
    unit="1",
    description="Number of queued chat runs before recovery.",
    explicit_bucket_boundaries_advisory=[0, 1, 2, 5, 10, 20, 50, 100, 500, 1000],
)
expired_leases = meter.create_histogram(
    "baserow.chat_run.expired_leases",
    unit="1",
    description="Running chat runs with an expired lease before recovery.",
    explicit_bucket_boundaries_advisory=[0, 1, 2, 5, 10, 20, 50, 100, 500, 1000],
)


def record_run_accepted(run_type: str) -> None:
    runs_accepted.add(1, {"run_type": run_type})


def record_run_claimed(run: ChatRun) -> None:
    waited = (run.started_on - run.created_on).total_seconds()
    queue_wait.record(
        max(0, waited), {"run_type": run.run_type, "worker_pool": get_worker_pool()}
    )


def record_first_token(run: ChatRun) -> None:
    elapsed = (timezone.now() - run.created_on).total_seconds()
    time_to_first_token.record(
        max(0, elapsed), {"run_type": run.run_type, "worker_pool": get_worker_pool()}
    )


def record_output_unavailable(run: ChatRun, reason: str) -> None:
    output_unavailable.add(
        1,
        {"run_type": run.run_type, "worker_pool": get_worker_pool(), "reason": reason},
    )


def record_run_finished(run: ChatRun, *, without_worker: bool = False) -> None:
    if without_worker:
        # The sweeper does not know which pool owned a lost run.
        worker_pool = "unclaimed" if run.started_on is None else "unknown"
    else:
        worker_pool = get_worker_pool()
    attributes = {
        "run_type": run.run_type,
        "worker_pool": worker_pool,
        "status": str(run.status),
    }
    runs_finished.add(1, {**attributes, "error_code": str(run.error_code)})
    duration.record(
        max(0, (run.finished_on - run.created_on).total_seconds()), attributes
    )


def record_backlog(
    now: datetime, oldest: datetime | None, waiting: int, expired: int
) -> None:
    age = (now - oldest).total_seconds() if oldest else 0
    oldest_queued_age.record(max(0, age))
    queued.record(waiting)
    expired_leases.record(expired)
