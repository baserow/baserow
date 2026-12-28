"""Tasks loaded only by the disposable Celery test workers."""

import asyncio
import os
import time

from django.db import OperationalError, connection, transaction

from celery import signals
from celery.exceptions import SoftTimeLimitExceeded, TimeLimitExceeded
from celery.worker.control import inspect_command
from redis import Redis
from requests.exceptions import Timeout

from baserow.config import celery
from baserow.config.celery import app
from baserow.contrib.database.airtable.constants import (
    AIRTABLE_DOWNLOAD_FILE_TYPE_FETCH,
)
from baserow.contrib.database.airtable.handler import AirtableFileImport
from baserow.contrib.database.airtable.models import DownloadFile
from baserow.contrib.database.webhooks.handler import WebhookHandler
from baserow.contrib.integrations.utils import send_http_request
from baserow.core.cache import redis_lock
from baserow.core.chat_runs.models import ChatRunStatus
from baserow.core.chat_runs.registries import ChatRunType, chat_run_type_registry
from baserow.core.chat_runs.tasks import execute_chat_run
from baserow.core.chat_runs.types import ChatRunOutcome
from baserow.core.models import Workspace
from baserow.core.psycopg import errors, tighten_statement_timeout
from baserow_enterprise.data_sync.hubspot_contacts_data_sync import (
    HubspotContactsDataSyncType,
)

broker = Redis.from_url(
    "redis://broker:6379/0", socket_timeout=150, decode_responses=True
)


@inspect_command()
def slots(state):
    return {
        point.attributes["state"]: point.value
        for point in celery._observe_worker_slots(None)
    }


@app.task
def identify():
    return [os.getpid(), celery.get_worker_pool()]


@app.task
def request(port, client, budget):
    url = f"http://127.0.0.1:{port}/"
    try:
        if client == "webhook":
            WebhookHandler().make_request("GET", url, {}, {})
        elif client == "hubspot":
            provider = HubspotContactsDataSyncType()
            provider.base_url = url
            provider._request("GET", "")
        elif client == "airtable":
            archive = AirtableFileImport({}, "test", {}, lambda name, file: None)
            file = DownloadFile(
                url, "", "", "", AIRTABLE_DOWNLOAD_FILE_TYPE_FETCH, "Table", "Files", 1
            )
            archive.add_files({"example": file})
            with archive.open("example"):
                return "downloaded"
        else:
            send_http_request(
                "GET", url, deadline=time.monotonic() + budget, operation_timeout=5
            )
    except Timeout:
        return "timeout"
    except TimeLimitExceeded:
        return "task limit"


@app.task
def acquire_lock(key):
    try:
        with redis_lock(broker.lock(key, timeout=30)):
            return "acquired"
    except SoftTimeLimitExceeded:
        return "soft"


@app.task
def blocked_query(name, mode):
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            Workspace.objects.create(name=name)
            if mode == "lock":
                cursor.execute("SET LOCAL lock_timeout = '250ms'")
                cursor.execute("SELECT pg_advisory_xact_lock(42)")
            else:
                if mode == "statement":
                    tighten_statement_timeout(cursor, 250)
                cursor.execute("SELECT pg_sleep(30)")
    except TimeLimitExceeded:
        reason = "watchdog"
    except OperationalError as exc:
        if isinstance(exc.__cause__, errors.QueryCanceled):
            reason = "statement"
        elif isinstance(exc.__cause__, errors.LockNotAvailable):
            reason = "lock"
        else:
            raise
    else:
        return "committed"
    # Exercise the same thread and connection immediately after rollback.
    return [reason, Workspace.objects.filter(name=name).count()]


@app.task
def hold(key):
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        broker.rpush(key, cursor.fetchone()[0])
    if not broker.blpop(key + ":release", timeout=130):
        raise TimeoutError("No release received")
    return os.getpid()


@app.task
def short(seconds):
    time.sleep(seconds)


@app.task
def burn_cpu(key):
    broker.rpush(key, os.getpid())
    if not broker.blpop(key + ":start", timeout=10):
        raise TimeoutError("No start received")
    started = time.thread_time()
    until = time.monotonic() + 15
    while time.monotonic() < until:
        if time.thread_time() - started > 1:
            return time.thread_time() - started
    raise TimeoutError("No CPU progress")


@app.task
def allocate():
    return len(bytearray(128 * 1024 * 1024))


@app.task
def query_database():
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        return cursor.fetchone()[0]


@app.task
def query_redis():
    with Redis(
        host="limited-redis", socket_timeout=2, socket_connect_timeout=2
    ) as client:
        return client.ping()


class RecordingRun(ChatRunType):
    type = "resilience"

    async def execute(self, run, journal):
        # A non-idempotent receipt makes a second tool execution observable.
        broker.incr(str(run.id))
        async with asyncio.timeout(90):
            while not broker.exists(f"{run.id}:release"):
                await asyncio.sleep(0.1)
        return ChatRunOutcome(ChatRunStatus.COMPLETED)

    def persist_outcome(self, run, outcome):
        return {"receipt": str(run.id)}


chat_run_type_registry.register(RecordingRun())


@signals.task_postrun.connect
def delivery_finished(sender, task_id, state, **kwargs):
    if sender.name == execute_chat_run.name:
        broker.set(task_id, state)
