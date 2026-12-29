# Writing Celery tasks for threaded workers

On a threaded Celery worker, several tasks share one Python process.
Celery cannot safely stop a single thread at its hard time limit. A task
blocked on a network call can keep its slot long after the deadline.

When writing or reviewing a task, follow it through its handlers and
clients. Give each blocking call a timeout, check the task deadline
between batches, and keep mutable state local to each invocation.
Before retrying a write, check whether it already took effect.

See [ADR 018](../decisions/018-celery-threads-and-task-time-limits.md)
for how time limits differ between threads and prefork.

## A missing result can occupy a slot forever

If a producer crashes, `results.get()` can wait forever. The task never
reaches another query or checkpoint. Give the wait its own limit and
check the task again before accepting the result.

```python
from queue import Empty

from baserow.core.task_limits import task_checkpoint, task_timeout


def next_result(results):
    try:
        result = results.get(timeout=task_timeout(5))
    except Empty:
        task_checkpoint()
        raise TimeoutError("No result within five seconds") from None
    task_checkpoint()
    return result
```

With two seconds left in the task, `task_timeout(5)` gives the queue at
most two seconds. If the task expires, `task_checkpoint()` raises the
Celery limit even if the result just arrived. Otherwise an empty queue
raises the local timeout. Retrying this wait forever would defeat the cap.

## What the worker enforces

With `BASEROW_CELERY_POOL=threads`, Baserow's `ThreadsPool` starts the timer
when the task starts executing. Time waiting in Redis is separate. A watchdog
checks limits about once a second. A cooperative check reads the same limits
immediately, even between watchdog ticks.

* At the soft limit, the next checkpoint or ordinary Django query raises
  `SoftTimeLimitExceeded`. Stop scheduling work and use the remaining time
  for cleanup. If the soft limit is at or after the hard limit it is ignored.
* At the hard limit, the watchdog also requests cancellation of a running
  query on the task thread's Django connections. A cancelled query, the next
  ordinary query or a checkpoint raises `TimeLimitExceeded`. The worker
  cannot kill a Python thread safely.
* A pending exception is delivered once so rollback and cleanup queries can
  run. Savepoint management statements are exempt. Explicit checkpoints keep
  rejecting new work after the hard limit. A thread still running 60 seconds
  after that limit counts as overdue and triggers a Sentry report.

A thread blocked inside a library can miss both limits. A ping can succeed
while every execution slot is blocked. Check the [worker metrics](../installation/monitoring.md#chat-run-and-worker-metrics)
for available and overdue slots.

The helpers in `baserow.core.task_limits` use seconds and `time.monotonic()`.
They see the current task's deadline automatically. Outside a timed
threaded task only the local limits apply.

| Helper | Use |
| --- | --- |
| `task_checkpoint()` | Stop at a safe boundary. Returns the next absolute task deadline or `None` if there is none. |
| `task_timeout(seconds)` | Cap a positive finite wait at the remaining task time. Recompute just before each wait. |
| `task_deadline(deadline)` | Take the earlier of a local absolute deadline and the next task limit. |
| `use_task_deadline(deadline)` | Install a parent's timestamp in a child thread for the duration of a `with` block. Expiry raises `TimeoutError` there. |

## Common pitfalls and fixes

These fragments use the `task_checkpoint` and `task_timeout` imports from
the [queue example](#a-missing-result-can-occupy-a-slot-forever).
Replace the example operations with your task's own code.

### Two tasks can overwrite each other's credentials

A Celery task instance can serve two workspaces at once. If both calls
assign `self.token`, the second can replace the first one's credentials
before the request goes out. Keep credentials local to the call.

```python
def fetch_contacts(client, token):
    headers = {"Authorization": f"Bearer {token}"}
    return client.get("/contacts", headers=headers, timeout=task_timeout(5))
```

Each invocation builds its own headers. Share the client only if it supports
concurrent use without storing caller-specific state. Threads also get reused.
Baserow clears `local_cache` between tasks. Restore any thread-local state
you add in a context manager or `finally`, including on failure.

### A slow response can outlive a socket timeout

With `requests.get(url, timeout=5)`, one byte every second can keep a read
alive indefinitely. Starting a fresh timeout for each page also lets the
total wait grow with the number of pages.

```python
import time

from baserow.contrib.integrations.utils import send_http_request

deadline = time.monotonic() + 30
for page in pages:
    response = send_http_request(
        "GET", url, params={"page": page}, deadline=deadline,
        operation_timeout=5, refuse_private_addresses=True,
        send_netrc_credentials=False,
    )
    response.raise_for_status()
    process_page(response.json())
```

All pages and redirects share 30 seconds, capped by the task deadline.
The HTTP watchdog can shut down a trickling socket. DNS can still block
before a socket exists. Bound page counts, retries and backoff too.

Keep the feature's address, proxy and credential policies when choosing a helper.

| Caller | Helper and limits |
| --- | --- |
| GitHub and HubSpot | `request_provider_page` buffers a page from a fixed provider URL. `timeout` caps each connect or read, and the remaining task time caps the request. |
| GitLab, iCal and Jira | `get_data_sync_request_function()` or `get_data_sync_session()` validates direct connections on each redirect. An allowed proxy must enforce its own address restrictions. The same limits as above apply. Use one session per caller. |
| Other SDKs | Pass `task_timeout(10)` if the client accepts seconds. Check whether it applies per read or to the whole call. Test internal retries against a slow server. |

### A partial download can look complete

A socket closed at the deadline can look like normal end-of-file.
Reading `response.content` also puts the entire decoded file in the
worker's memory. Stream to a temporary file and publish only on success.

```python
import time
from tempfile import TemporaryFile

from advocate import AddrValidator
from baserow.core.http_client import stream_http_request

with TemporaryFile() as output:
    with stream_http_request(
        "GET", url, deadline=time.monotonic() + 30, validator=AddrValidator()
    ) as response:
        response.raise_for_status()
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if output.tell() + len(chunk) > max_bytes:
                raise ValueError("Download too large")
            output.write(chunk)
    output.seek(0)
    publish(output)
```

The inner context checks the deadline on exit, before `publish` can run.
The outer context discards partial data on failure. Count decoded bytes
because compressed responses can exceed their advertised size. Use the
feature's validator. Passing `None` allows private addresses.

Airtable uses this pattern for attachments. It caps each read at 180
seconds and each request at the remaining task time, so a large file that
keeps arriving is not cut off. The initial share page and JSON parser
fallback can still consume memory proportional to the response.

### A CPU-heavy loop can delay every other task

With CPython's global interpreter lock (GIL) enabled, threads take turns
running Python bytecode. Building one huge list also competes for memory
with every other task. Fetch and convert one bounded batch at a time.

```python
while True:
    task_checkpoint()
    batch = fetch_next_batch(limit=100, timeout=task_timeout(5))
    if not batch:
        break
    converted = [convert(row) for row in batch]
    task_checkpoint()
    save_batch(converted)
```

The first check stops new reads after expiry. The second catches expiry
during conversion before the write. Measure wide rows and split expensive
inner loops if needed. Airtable checks both row ID mapping and conversion.

Checkpoints do not free the slot. Limit concurrent heavy jobs. For longer
imports, save progress with each batch's writes and schedule the next batch
after commit. Make replay safe and allow recovery if scheduling fails.

### A child thread can keep working after its parent times out

`future.result(timeout=5)` stops the caller waiting. A running future
continues, and a raw executor does not inherit the task's deadline.

```python
from baserow.core.task_limits import use_task_deadline


def generate(row, deadline):
    with use_task_deadline(deadline):
        return generate_for_row(row, timeout=task_timeout(5))


future = executor.submit(generate, row, task_checkpoint())
```

Passing the absolute deadline at submission counts time spent waiting for
a free thread. The child's next checkpoint raises `TimeoutError` on expiry.
Keep transactions and writes in the parent. Call `task_checkpoint()`
before saving results.
Bound submissions and cancel queued futures on exit. See `AIValueGenerator`
in `premium/backend/src/baserow_premium/fields/job_types.py`.

For async work, pass the timestamp into the coroutine and use
`asyncio.timeout` with the remaining seconds. A synchronous call blocking
the event loop prevents cancellation. See `run_agent_with_model` in
`baserow.core.generative_ai.lifecycle`.

A native call holding the GIL can even stall the watchdog. A checkpoint
cannot interrupt a call already in progress. Use the library's cancellation
API or split the work into bounded calls. If a fixed stop time is essential,
the component performing the operation must enforce it.

### A Redis lease can expire while another task keeps waiting

In `cache.lock(key, timeout=30)`, 30 seconds limits ownership. Other
workers can repeatedly acquire the lock while this task waits indefinitely.

```python
from django.core.cache import cache

from baserow.core.cache import redis_lock

with redis_lock(cache.lock(key, timeout=30, blocking_timeout=2)):
    refresh_cache()
```

`blocking_timeout` limits the wait for ownership. `redis_lock` also checks
the task budget between attempts. Bound Redis connect and socket waits
separately. If the work can outlive the lease, guard against a previous
owner overwriting a newer result.

### A slow query can hold locks that other tasks need

Fetch remote data before taking a write lock. For an expensive statement,
ask PostgreSQL to enforce a limit inside a short transaction.

```python
from django.db import connection, transaction

from baserow.core.psycopg import tighten_statement_timeout

with transaction.atomic(), connection.cursor() as cursor:
    milliseconds = int(task_timeout(5) * 1000)
    if milliseconds < 1:
        raise TimeoutError("Insufficient time to start a statement")
    tighten_statement_timeout(cursor, milliseconds)
    cursor.execute(query, params)
```

PostgreSQL treats zero as unlimited. The helper keeps a stricter existing
timeout and applies until the enclosing transaction ends. Recompute before
each expensive statement. Catch errors outside `atomic()` so Django rolls
back first. Use a shorter local `lock_timeout` for [lock contention](postgresql-locks.md).

The Django watchdog cannot cancel queries on external connections or child
threads. Bound connection establishment and socket waits too, as the
PostgreSQL sync cursor does for execute, fetch and commit.

### A broad exception handler can retry an expired task

Calling `self.retry()` inside `except Exception` can restart work that
Celery just stopped. Catch only the transient failure you expect.

```python
from requests.exceptions import Timeout

try:
    page = fetch_page()
except Timeout as exc:
    raise self.retry(exc=exc, countdown=10, max_retries=2)
```

In a bound task, this schedules a later attempt for a safe read and frees
the slot. `SoftTimeLimitExceeded` and `TimeLimitExceeded` propagate.
For a deadline spanning deliveries, persist a UTC expiry. A monotonic
deadline belongs to one execution.

### A timeout can hide a successful write

A receiver can accept a webhook before the call log preview times out.
Retrying on that preview failure would repeat the delivery.

```python
from requests.exceptions import RequestException

try:
    preview = read_preview(response)
except RequestException:
    preview = b"[incomplete response]"
record_call(response.status_code, preview)
```

This simplified example assumes the final status already arrived.
`WebhookHandler.make_request` keeps that status and marks an incomplete
preview. Before a status arrives, configured retries reuse
`X-Baserow-Delivery` and the payload's `batch_id` when present. Receivers
must deduplicate per webhook. A Celery limit can roll back the log and
advance the queue without retrying. A missing log cannot rule out delivery.

## Failures that affect the whole worker

| Pitfall | Example fix | Why it works |
| --- | --- | --- |
| A worker answers ping with every slot blocked. | Keep Redis prefetch disabled and run a second threaded consumer on the queue. | Waiting tasks stay available to the spare. Watch queue age and free slots together. |
| Extra threads exhaust connections. | Two workers × four slots × two database aliases can use 16 connections. Budget for child threads, other services and deployment overlap too. Size Redis separately. | A shared process can still open separate connections per thread. |
| One large import can take down every active task. | [Bound batches](#a-cpu-heavy-loop-can-delay-every-other-task), spool large inputs to disk and limit simultaneous imports. | Peak memory includes all active jobs. A process killed for exceeding its limit cannot run cleanup. |
| A worker dies after a remote write. | Reuse a durable operation ID as the provider's idempotency key. Check the receipt before retrying. | A replacement can identify an accepted write. If the outcome is uncertain and the provider cannot deduplicate, avoid automatic replay. |

[Background chat runs](../development/background-chat-runs.md) shows how
to recover expired claims. A fresh run ID can still repeat a tool effect.

## Verify a task on threaded workers

1. Exercise the real transport. Delay the first byte, trickle the body, hold a
   lock or stall the provider. Test both a shorter local timeout and a shorter
   task limit. Check elapsed time, exception type and number of attempts.
2. Confirm rollback, lease ownership, cleanup and absence of late writes.
   Run another task on the same thread to detect leaked state. Exercise two
   concurrent tasks with different limits.
3. Run `just b test tests/baserow/config/test_celery_config.py` for the worker
   contract and `./tests/celery/run.sh` for isolated Docker fault tests.
   The [test guide](../../tests/celery/README.md) lists the expected outcomes.
