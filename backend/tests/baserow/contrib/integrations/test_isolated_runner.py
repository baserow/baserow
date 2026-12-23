import asyncio
import logging
import os
import socket
import subprocess  # noqa: S404
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

import pytest

from baserow.contrib.integrations.google.isolated_functions import GmailPrepareSend
from baserow.core.exceptions import InstanceTypeAlreadyRegistered
from baserow.core.isolated_functions.registries import isolated_function_registry
from baserow_isolated_runner import server
from baserow_isolated_runner.errors import (
    RemoteExecutionError,
    RunnerCapacityError,
    RunnerConnectionError,
    RunnerProtocolError,
    RunnerTimeoutError,
    RunnerWorkerError,
)
from baserow_isolated_runner.protocol import (
    MAX_BYTES,
    RunnerError,
    call,
    receive,
    validate_reply,
)

from .isolated_fixture import EchoFunction, InspectFunction, InvalidValue

PREPARE_SEND = GmailPrepareSend.type


def test_inline_uses_caller_process_and_enforces_contract(adapters, settings):
    """An inline function needs no socket and cannot return an invalid result."""
    settings.ISOLATED_RUNNER_MODE = "inline"
    settings.ISOLATED_RUNNER_SOCKET = ""
    assert EchoFunction.run(value="hello") == {
        "value": "hello",
        "pid": os.getpid(),
    }
    for value in (1, "wrong", "a" * MAX_BYTES):
        with pytest.raises(RunnerError):
            EchoFunction.run(value=value)


def test_inline_errors_are_private_and_never_retried(adapters, settings, monkeypatch):
    settings.ISOLATED_RUNNER_MODE = "inline"
    calls = []

    def fail(self, value):
        calls.append(value)
        raise ValueError(value)

    monkeypatch.setattr(EchoFunction, "execute", fail)
    with pytest.raises(RunnerError) as error:
        EchoFunction.run(value="private data")
    assert calls == ["private data"]
    assert "private data" not in str(error.value)


def test_registered_functions_share_group_and_isolate_imports(
    adapters, isolated_runner
):
    result = EchoFunction.run(value="hello")
    assert InspectFunction.run() == {"pid": result["pid"], "loaded": []}


def test_duplicate_registration_is_rejected(adapters):
    with pytest.raises(InstanceTypeAlreadyRegistered):
        isolated_function_registry.register(EchoFunction())


@pytest.mark.parametrize("mode", ["inline", "socket"])
def test_only_registered_class_can_run(adapters, isolated_runner, settings, mode):
    """Neither an unknown name nor a copy of a registered name grants access."""

    class Unknown(EchoFunction):
        type = "test.unknown"

    class Impostor(EchoFunction):
        pass

    settings.ISOLATED_RUNNER_MODE = mode
    for function in (Unknown, Impostor):
        with pytest.raises(RunnerError, match="Unregistered isolated function"):
            function.run(value="hello")
    runner, _ = isolated_runner
    assert runner.workers[EchoFunction.group].process is None


@pytest.mark.usefixtures("adapters")
def test_concurrent_first_call_and_independent_workers(
    isolated_runner, isolated_runner_loop
):
    """One child per group, including simultaneous cold calls."""
    runner, path = isolated_runner
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(
            pool.map(lambda i: call(path, "test.echo", {"value": str(i)}), range(8))
        )
    assert [r["value"] for r in results] == list(map(str, range(8)))
    assert len({r["pid"] for r in results}) == 1
    runner.idle = 0.1
    assert call(path, PREPARE_SEND, {})["method"] == "POST"
    gmail = runner.workers[GmailPrepareSend.group]
    assert gmail.process.pid != results[0]["pid"]
    process = gmail.process
    asyncio.run_coroutine_threadsafe(process.wait(), isolated_runner_loop).result(
        timeout=3
    )
    runner.idle = 60
    call(path, PREPARE_SEND, {})
    assert gmail.process.pid != process.pid


@pytest.mark.usefixtures("adapters")
def test_failure_recovery(isolated_runner, monkeypatch):
    """Failed or stalled workers cannot poison a later exchange."""
    runner, path = isolated_runner
    first = call(path, "test.echo", {"value": "ok"})
    with pytest.raises(RunnerProtocolError):
        call(path, "test.echo", {"value": "wrong"})
    for value, error in (("crash", RunnerWorkerError), ("hang", RunnerTimeoutError)):
        with monkeypatch.context() as context:
            context.setattr(server, "CALL_TIMEOUT", 0.5)
            with pytest.raises(error):
                call(path, "test.echo", {"value": value})
        restarted = call(path, "test.echo", {"value": "ok"})
        assert restarted["pid"] != first["pid"]
        first = restarted


@pytest.mark.usefixtures("adapters")
def test_queue_timeout_keeps_busy_worker(
    isolated_runner, isolated_runner_loop, monkeypatch
):
    """A cancelled waiter cannot interrupt another caller's worker."""
    runner, path = isolated_runner
    first = call(path, "test.echo", {"value": "ok"})
    worker = runner.workers[EchoFunction.group]
    asyncio.run_coroutine_threadsafe(
        worker.lock.acquire(), isolated_runner_loop
    ).result(timeout=3)
    try:
        with monkeypatch.context() as context:
            context.setattr(server, "CALL_TIMEOUT", 0.1)
            with pytest.raises(RunnerTimeoutError):
                call(path, "test.echo", {"value": "queued"})
    finally:
        isolated_runner_loop.call_soon_threadsafe(worker.lock.release)
    assert call(path, "test.echo", {"value": "ok"}) == first


def test_reject_invalid_requests_and_overload(isolated_runner, caplog):
    """Unknown, malformed or excessive requests never reach an adapter."""
    runner, path = isolated_runner
    for name, params in [
        ("os.system", {}),
        (PREPARE_SEND, {"raw": "private content"}),
        (PREPARE_SEND, {"raw": "a" * MAX_BYTES}),
    ]:
        with pytest.raises(RunnerProtocolError):
            call(path, name, params)
    for data in [(runner.max_bytes + 1).to_bytes(4), b"\x00\x00\x00\x01{"]:
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(1)
            conn.connect(path)
            conn.sendall(data)
            assert receive(conn, time.monotonic() + 1) == {"runner_error": "protocol"}
    with ExitStack() as stack:
        for _ in range(server.MAX_CLIENTS):
            pending = stack.enter_context(socket.socket(socket.AF_UNIX))
            pending.settimeout(1)
            pending.connect(path)
            pending.sendall(b"\x00")
        with pytest.raises(RunnerCapacityError):
            call(path, PREPARE_SEND, {})
    assert runner.workers[GmailPrepareSend.group].process is None
    assert "private content" not in caplog.text


def test_gmail_prefork_and_synchronous_callers(isolated_runner, caplog):
    """Keep Celery's global signal handlers and app changes outside pytest."""
    _, path = isolated_runner
    with caplog.at_level(logging.INFO, logger=server.__name__):
        subprocess.run(  # noqa: S603
            [
                sys.executable,
                "-P",
                str(Path(__file__).with_name("gmail_probe.py")),
                path,
            ],
            check=True,
            timeout=40,
        )
    assert caplog.text.count("Started ") == 1


def test_private_socket_and_shutdown(isolated_runner, isolated_runner_loop, tmp_path):
    """Refuse shared directories and competing runners, then clean up."""
    runner, path = isolated_runner
    tmp_path.chmod(0o755)
    with pytest.raises(ValueError):
        asyncio.run(server.IsolatedRunner({}).serve(tmp_path / "unsafe"))
    with pytest.raises(BlockingIOError):
        asyncio.run(server.IsolatedRunner({}).serve(path))
    call(path, PREPARE_SEND, {})
    child = runner.workers[GmailPrepareSend.group].process
    isolated_runner_loop.call_soon_threadsafe(runner.stopping.set)
    asyncio.run_coroutine_threadsafe(child.wait(), isolated_runner_loop).result(
        timeout=3
    )
    with pytest.raises(RunnerError):
        call(path, PREPARE_SEND, {})


@pytest.mark.parametrize("mode", ["inline", "socket"])
def test_adapter_errors_are_sanitized_and_keep_worker(
    adapters, isolated_runner, settings, caplog, mode
):
    """Both transports expose the same diagnostics without losing a healthy worker."""
    settings.ISOLATED_RUNNER_MODE = mode
    pid = EchoFunction.run(value="ok")["pid"]
    with pytest.raises(InvalidValue, match="Invalid test value") as known:
        EchoFunction.run(value="declared")
    assert isinstance(known.value.__cause__, RemoteExecutionError)
    with pytest.raises(InvalidValue, match="Isolated function failed"):
        EchoFunction.run(value="private")
    with pytest.raises(RemoteExecutionError) as failure:
        EchoFunction.run(value="unexpected")
    diagnostic = failure.value.diagnostic
    assert diagnostic["type"] == "ValueError"
    assert diagnostic["module"] == "builtins"
    assert diagnostic["message"] == "Isolated function failed"
    frame = diagnostic["traceback"][-1]
    assert set(frame) == {"file", "function", "line"}
    assert frame["file"] == "isolated_fixture.py"
    assert frame["function"] == "execute"
    assert frame["line"] > 0
    assert "private SDK token" not in repr(diagnostic)
    assert "private SDK token" not in caplog.text
    assert any(
        getattr(record, "isolated_error", None) == diagnostic
        for record in caplog.records
    )
    assert EchoFunction.run(value="ok")["pid"] == pid


def test_reject_untrusted_error_fields():
    """Only allowlisted text and bounded code locations belong in a diagnostic."""
    diagnostic = {
        "type": "InvalidValue",
        "module": "unregistered",
        "message": "Invalid test value",
        "traceback": [],
    }
    assert RemoteExecutionError(diagnostic).declared_exception(EchoFunction) is None
    for changes in [
        {"message": "private SDK token"},
        {
            "traceback": [
                {"file": "/private/source.py", "function": "execute", "line": 1}
            ]
        },
        {"args": ["private SDK token"]},
    ]:
        with pytest.raises(ValueError):
            validate_reply({"error": {**diagnostic, **changes}}, EchoFunction)


def test_inline_preserves_celery_soft_timeout(adapters, settings, monkeypatch):
    from celery.exceptions import SoftTimeLimitExceeded

    def interrupt(self, value):
        raise SoftTimeLimitExceeded

    settings.ISOLATED_RUNNER_MODE = "inline"
    monkeypatch.setattr(EchoFunction, "execute", interrupt)
    with pytest.raises(SoftTimeLimitExceeded):
        EchoFunction.run(value="ok")


def test_infrastructure_log_omits_request_and_endpoint(
    adapters, settings, tmp_path, caplog
):
    settings.ISOLATED_RUNNER_URL = "unix://" + str(tmp_path / "secret-path")
    with pytest.raises(RunnerConnectionError) as error:
        EchoFunction.run(value="private value")
    assert "private value" not in str(error.value) + caplog.text
    assert "secret-path" not in str(error.value) + caplog.text
    assert any(
        getattr(record, "isolated_failure", None) == "connection"
        and record.isolated_function == EchoFunction.type
        for record in caplog.records
    )
