"""Run with ./tests/celery/run.sh. Never point these tests at shared services."""

import os
import resource
import socket
import subprocess
import time
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from uuid import uuid4

import pytest

if Path.cwd() != Path("/checks") or os.getenv("REDIS_URL") != "redis://broker:6379/0":
    pytest.skip("Use ./tests/celery/run.sh", allow_module_level=True)

from django.db import OperationalError, connection, transaction
from django.utils import timezone

import probes
import psutil
from redis import Redis, RedisError

from baserow.config.celery import app
from baserow.core.chat_runs.handler import ChatRunHandler
from baserow.core.chat_runs.models import ChatRun
from baserow.core.chat_runs.tasks import execute_chat_run
from baserow.core.models import Workspace


def wait_for(predicate, timeout=15, interval=0.1):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if result := predicate():
            return result
        time.sleep(interval)
    pytest.fail(f"Timed out waiting for {predicate}")


@contextmanager
def start_worker(log, pool="threads", queue="probes", role="celery-exportworker"):
    node = f"checks-{uuid4().hex}@localhost"
    with log.open("w") as output:
        process = subprocess.Popen(  # noqa: S603
            [
                "/baserow/backend/docker/docker-entrypoint.sh",
                role,
                "-I",
                "probes",
                "-Q",
                queue,
                "-n",
                node,
                "--without-mingle",
                "--without-gossip",
            ],
            env=dict(
                os.environ,
                DATABASE_NAME=connection.settings_dict["NAME"],
                BASEROW_CELERY_POOL=pool,
                BASEROW_AMOUNT_OF_WORKERS="2",
            ),
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for(
                lambda: process.poll() is not None or "ready." in log.read_text(), 45
            )
            assert process.poll() is None
            yield process, app.control.inspect(destination=[node], timeout=3)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            print(log.read_text()[-3000:])


@pytest.fixture(scope="module")
def worker(django_db_setup, tmp_path_factory):
    with start_worker(tmp_path_factory.mktemp("worker") / "worker.log") as worker:
        yield worker


def submit(task, *args, **options):
    return task.apply_async(args=args, queue="probes", **options)


def slots(inspector):
    return inspector._request("slots")[inspector.destination[0]]


@pytest.mark.parametrize(
    "client_name,budget,limit,expected",
    [
        ("integration", 1, 30, "timeout"),
        ("integration", 30, 1, "task limit"),
        ("webhook", None, 1, "task limit"),
        ("airtable", None, 1, "task limit"),
        ("hubspot", None, 1, "task limit"),
    ],
)
def test_http_deadline_stops_a_trickling_response(
    worker, client_name, budget, limit, expected
):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(8)
        result = submit(
            probes.request,
            listener.getsockname()[1],
            client_name,
            budget,
            time_limit=limit,
            soft_time_limit=limit,
        )
        client, _ = listener.accept()
        with client:
            client.settimeout(3)
            assert client.recv(4096).startswith(b"GET / ")
            client.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n")
            for _ in range(30):
                if result.ready():
                    break
                try:
                    client.sendall(b"x")
                except (BrokenPipeError, ConnectionResetError):
                    break
                time.sleep(0.1)
            assert result.get(timeout=1) == expected
    assert submit(probes.identify).get(timeout=5) == [worker[0].pid, "threads"]


def test_redis_lease_does_not_determine_how_long_a_waiter_blocks(worker):
    key = uuid4().hex
    with probes.broker.lock(key, timeout=30) as owner:
        result = submit(probes.acquire_lock, key, soft_time_limit=1, time_limit=10)
        assert result.get(timeout=5) == "soft"
        assert owner.owned()
    assert submit(probes.acquire_lock, key).get(timeout=5) == "acquired"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("mode", ["statement", "lock", "watchdog"])
def test_query_timeout_rolls_back_and_releases_connection(worker, mode):
    name = uuid4().hex
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(42)")
        result = submit(
            probes.blocked_query, name, mode, time_limit=2, soft_time_limit=2
        )
        assert result.get(timeout=8) == [mode, 0]
    assert not Workspace.objects.filter(name=name).exists()


def test_cpu_contention_delays_but_does_not_lose_work(worker):
    key = uuid4().hex
    busy = [submit(probes.burn_cpu, key) for _ in range(2)]
    wait_for(lambda: probes.broker.llen(key) == 2)
    assert slots(worker[1])["running"] == 2
    waiting = submit(probes.identify)
    assert probes.broker.llen("probes") == 1
    probes.broker.rpush(key + ":start", "go", "go")
    assert all(result.get(timeout=20) >= 1 for result in busy)
    assert waiting.get(timeout=5) == [worker[0].pid, "threads"]


def test_freed_slots_take_waiting_work_immediately(worker):
    started = time.monotonic()
    tasks = [submit(probes.short, 0.1) for _ in range(20)]
    for task in tasks:
        task.get(timeout=15)
    # Two slots need one second. Idling between refills takes about nine.
    assert time.monotonic() - started < 4


def test_memory_pressure_is_bounded_and_worker_recovers(worker):
    process = psutil.Process(worker[0].pid)
    # Restrict only the worker's virtual address space, never exhaust the host.
    previous = process.rlimit(resource.RLIMIT_AS)
    limit = process.memory_info().vms + 64 * 1024 * 1024
    try:
        process.rlimit(resource.RLIMIT_AS, (limit, previous[1]))
        with pytest.raises(MemoryError):
            submit(probes.allocate).get(timeout=8)
    finally:
        process.rlimit(resource.RLIMIT_AS, previous)
    assert submit(probes.identify).get(timeout=5) == [process.pid, "threads"]


def test_regular_worker_leaves_work_on_broker(django_db_setup, tmp_path):
    with start_worker(
        tmp_path / "regular.log", queue="regular", role="celery-worker"
    ) as (_, inspector):
        key = uuid4().hex
        held = [probes.hold.apply_async(args=[key], queue="regular") for _ in range(2)]
        try:
            wait_for(lambda: probes.broker.llen(key) == 2)
            waiting = probes.identify.apply_async(queue="regular")
            assert inspector.ping()
            assert inspector.reserved() == {inspector.destination[0]: []}
            assert probes.broker.llen("regular") == 1
        finally:
            probes.broker.rpush(key + ":release", "go", "go")
        for task in held:
            task.get(timeout=5)
        assert waiting.get(timeout=5)[1] == "threads"


@pytest.mark.django_db(transaction=True)
def test_postgres_refuses_connections_then_recovers(worker):
    with ExitStack() as stack:
        with pytest.raises(OperationalError, match="too many clients"):
            for _ in range(13):
                stack.enter_context(closing(connection.copy())).ensure_connection()
        with pytest.raises(OperationalError, match="too many clients"):
            submit(probes.query_database).get(timeout=8)
    assert submit(probes.query_database).get(timeout=5) == 1


def test_broker_disconnect_resumes_consumption(worker):
    def consumers():
        # Idle control connections can also report BRPOP as their last command.
        sockets = psutil.Process(worker[0].pid).net_connections(kind="tcp")
        addresses = {f"{s.laddr.ip}:{s.laddr.port}" for s in sockets}
        return {
            client["id"]
            for client in probes.broker.client_list()
            if client["cmd"] == "brpop"
            and "b" in client["flags"]
            and client["addr"] in addresses
        }

    (consumer,) = wait_for(consumers)
    assert probes.broker.client_kill_filter(_id=consumer) == 1
    wait_for(lambda: consumers() - {consumer})
    assert submit(probes.identify).get(timeout=8) == [worker[0].pid, "threads"]


def test_redis_refuses_connections_then_recovers(worker):
    with Redis(host="limited-redis") as a, Redis(host="limited-redis") as b:
        assert a.ping() and b.ping()
        with pytest.raises(RedisError, match="max number of clients"):
            submit(probes.query_redis).get(timeout=10)
    assert submit(probes.query_redis).get(timeout=5)


def create_run():
    workspace = Workspace.objects.create(name=uuid4().hex)
    return ChatRunHandler().create_run("resilience", workspace.id, workspace, None, {})


@pytest.mark.django_db(transaction=True)
def test_duplicate_deliveries_write_once(worker):
    run = create_run()
    key = str(run.id)
    first = submit(execute_chat_run, key)
    try:
        wait_for(lambda: probes.broker.get(key))
        duplicate = submit(execute_chat_run, key)
        assert wait_for(lambda: probes.broker.get(duplicate.id)) == "SUCCESS"
        assert not probes.broker.exists(first.id)
    finally:
        probes.broker.set(f"{key}:release", 1)
    assert wait_for(lambda: probes.broker.get(first.id)) == "SUCCESS"
    run.refresh_from_db()
    assert run.status == "completed"
    assert run.outcome == {"receipt": key}
    assert probes.broker.get(key) == "1"


@pytest.mark.django_db(transaction=True)
def test_worker_loss_does_not_replay_a_committed_tool_write(tmp_path):
    run = create_run()
    key = str(run.id)
    with start_worker(tmp_path / "victim.log", queue="loss") as (victim, _):
        task = execute_chat_run.apply_async(args=[key], queue="loss")
        wait_for(lambda: probes.broker.get(key))
        victim.kill()
        victim.wait(timeout=5)
    assert not probes.broker.exists(task.id)
    assert not ChatRunHandler().finalize_lost_runs()
    with start_worker(tmp_path / "replacement.log", queue="loss") as (replacement, _):
        check = probes.identify.apply_async(queue="loss")
        assert check.get(timeout=8) == [replacement.pid, "threads"]
        ChatRun.objects.filter(id=run.id).update(lease_expires_at=timezone.now())
        assert ChatRunHandler().finalize_lost_runs() == 1
        assert ChatRunHandler().finalize_lost_runs() == 0
        run.refresh_from_db()
        assert (run.status, run.error_code) == ("failed", "interrupted")
        assert probes.broker.get(key) == "1"
        assert not probes.broker.exists(task.id)


def test_saturation_leaves_work_for_a_spare_and_drains(worker, tmp_path):
    process, inspector = worker
    node = inspector.destination[0]
    key = uuid4().hex
    held = [submit(probes.hold, key, time_limit=2, soft_time_limit=2) for _ in range(2)]
    try:
        wait_for(lambda: probes.broker.llen(key) == 2)
        assert len(set(probes.broker.lrange(key, 0, -1))) == 2
        waiting = submit(probes.identify)
        # Keep the real 60-second overdue grace to exercise the production watchdog.
        wait_for(lambda: slots(inspector)["overdue"] == 2, timeout=75, interval=1)
        assert inspector.ping()[node] == {"ok": "pong"}
        assert probes.broker.llen("probes") == 1
        assert not waiting.ready()
        with start_worker(tmp_path / "spare.log", pool="prefork"):
            assert waiting.get(timeout=8)[1] == "prefork"
            app.control.cancel_consumer("probes", destination=[node], reply=True)
            wait_for(lambda: inspector.active_queues() == {node: []})
            assert submit(probes.identify).get(timeout=8)[1] == "prefork"
            assert all(not job.ready() for job in held)
            probes.broker.rpush(key + ":release", "go", "go")
            assert all(job.get(timeout=8) == process.pid for job in held)
            wait_for(lambda: slots(inspector)["available"] == 2)
            for inspect in (
                inspector.active,
                inspector.reserved,
                inspector.scheduled,
                inspector.active_queues,
            ):
                assert inspect() == {node: []}
    finally:
        if not all(job.ready() for job in held):
            probes.broker.rpush(key + ":release", "go", "go")
        app.control.add_consumer("probes", destination=[node], reply=True)
    assert submit(probes.identify).get(timeout=5) == [process.pid, "threads"]
