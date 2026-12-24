# Celery thread failure tests

Run from the repository root with Bash and Docker Compose v2.

```bash
./tests/celery/run.sh
./tests/celery/run.sh -k 'regular or saturation'
```

The first run builds the backend dev image for the tests. Rebuild with
`docker compose -f tests/celery/compose.yaml build checks` after dependencies
change. The suite mounts the current code read-only and runs a real two-slot
worker through the Docker entrypoint. A separate Compose project provides a
private network, PostgreSQL and Redis for each invocation. It exposes no ports,
uses no provider credentials and removes the containers and volumes on exit.

Allow several minutes. The saturation test waits through the real 60-second
overdue grace. Use `-s` for worker log tails. The six-minute test timeout
excludes image builds. A timeout or missing worker reply fails the check.

## What each test proves

| Failure | Injection and expected result |
| --- | --- |
| Hung HTTP | A loopback server keeps sending bytes. The integration client honours the earlier deadline. A webhook log read, an Airtable attachment download and a HubSpot page each stop at the one-second task limit. The worker serves the next task. |
| Redis lock contention | A waiter reaches its task limit while the original owner retains its lease. The next task can acquire the released lock. |
| Long SQL | A statement deadline, a held advisory lock and a Celery hard limit interrupt separate transactions. Each rolls back its write and runs a fresh query on the same thread. |
| All slots blocked | Two tasks hold distinct PostgreSQL sessions and wait outside SQL. The worker answers ping with two overdue slots. The next message stays in Redis. A prefork spare serves it while the original worker drains. The regular worker also leaves waiting work in Redis. |
| CPU contention | Two tasks each consume one second of thread CPU on a shared one-CPU budget. Waiting work completes once capacity returns. |
| Freed slots | Twenty short tasks share two slots. Waiting work starts as soon as a slot frees, instead of after an idle second. |
| Memory exhaustion | A temporary address-space limit on the worker rejects a 128 MiB allocation with `MemoryError`. The same process serves new work after the limit is restored. Process loss is tested separately. |
| Connection exhaustion | Fill PostgreSQL and a separate two-client Redis server. Tasks report the connection failures and fresh tasks succeed after release. Disconnect the broker's blocked Redis reader separately and verify a new consumer processes work. |
| Worker crash | Kill a worker after its synthetic tool records a write. A replacement takes new work. Recovery leaves the live lease alone, then marks the run interrupted exactly once after the test advances lease expiry. |
| Duplicate writes | Deliver the same run twice while the first execution is blocked after a write. Both deliveries finish and the saved outcome has one tool receipt. The receipt is a Redis increment, so a replay would be visible. |

## Limits of the checks

These tests exercise [the contracts from #7202](https://github.com/baserow/baserow/pull/7202).
Only the crash and duplicate cases use the chat runner. A synthetic adapter
runs in place of a model or external tool. A new run ID can still repeat a
write. Check provider receipts before retrying an uncertain operation.

The test harness supplies spare capacity and initiates drains. A thread blocked
outside Django can outlive its deadline. The slot check reads the gauge callback
inside the worker. Verify [metric ingestion and alert delivery](../../docs/installation/monitoring.md#chat-run-and-worker-metrics)
in the deployment. Validate CPU latency, RSS, container OOM recovery, connection
budgets under peak load and replacement policies in staging. Keep forced
failures out of production.
