import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from baserow.core.code_runner.exceptions import (
    CodeRunnerExecutionError,
    CodeRunnerResultError,
)
from baserow.core.code_runner.registries import get_code_runner
from baserow_enterprise.code_runner.isolated_functions import QuickJSFunction
from baserow_isolated_runner.protocol import RunnerError, call
from baserow_isolated_runner.server import MAX_PROCESSES


def test_separate_runner_and_fresh_processes(isolated_runner, settings, monkeypatch):
    """The dedicated socket takes precedence even with inline SDKs."""
    _, path = isolated_runner
    settings.ISOLATED_RUNNER_MODE = "inline"
    settings.ISOLATED_RUNNER_EPHEMERAL_SOCKET = path
    script = """
import json, os, sys
payload = json.load(sys.stdin)
print(json.dumps({"result": {"pid": os.getpid(), "value": payload["context"]["value"]}}))
"""
    monkeypatch.setattr(
        QuickJSFunction, "command", lambda self: [sys.executable, "-c", script]
    )
    runner = get_code_runner()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda i: runner.run({"value": i}, "test"), range(2)))
    assert [r["value"] for r in results] == [0, 1]
    assert len({r["pid"] for r in results}) == 2
    settings.ISOLATED_RUNNER_EPHEMERAL_SOCKET = path + ".missing"
    with pytest.raises(CodeRunnerExecutionError, match="isolated code runner failed"):
        runner.run({}, "function main(){return {}}")


@pytest.mark.parametrize(
    "script, message",
    [
        ("import time; time.sleep(10)", "timed out"),
        ("import sys; sys.stdout.write('a'*2000000)", "too much output"),
        ("import sys; sys.stderr.write('a'*2000000)", "too much output"),
        ("import sys; sys.exit('all fuel consumed')", "instruction limit"),
    ],
)
def test_ephemeral_failure_reaps_child(
    isolated_runner, monkeypatch, caplog, script, message
):
    """A stalled or noisy runtime must not block later executions."""
    monkeypatch.setenv("BASEROW_ENTERPRISE_CODE_RUNNER_TIMEOUT_SECONDS", "1")
    monkeypatch.setattr(
        QuickJSFunction, "command", lambda self: [sys.executable, "-c", script]
    )
    with caplog.at_level(logging.INFO, logger="baserow_isolated_runner.ephemeral"):
        with pytest.raises(CodeRunnerExecutionError, match=message):
            get_code_runner().run({}, "private script")
    assert "private script" not in caplog.text
    assert "Stopped code pid=" in caplog.text


def test_reject_runtime_options(isolated_runner):
    _, path = isolated_runner
    with pytest.raises(RunnerError):
        call(
            path,
            QuickJSFunction.type,
            {"context": {}, "code": "", "command": ["untrusted"]},
        )


@pytest.mark.skipif(
    not (
        os.getenv("BASEROW_ENTERPRISE_CODE_RUNNER_WASMTIME_EXECUTABLE")
        and os.getenv("BASEROW_ENTERPRISE_CODE_RUNNER_QUICKJS_WASM_PATH")
    ),
    reason="Code runner runtime environment variables are not configured.",
)
def test_real_supervised_wasmtime(isolated_runner):
    """Exercise real WASI isolation, large frames, validation and guest errors."""
    runner = get_code_runner()
    data = {"value": "a" * 100000}
    assert runner.run(
        data, "function main(c){return {value:c.value, bridge:typeof std}}"
    ) == {**data, "bridge": "undefined"}
    with pytest.raises(CodeRunnerResultError, match="return an object"):
        runner.run({}, "function main(){return 1}")
    with pytest.raises(CodeRunnerExecutionError, match="expected failure"):
        runner.run({}, "function main(){throw new Error('expected failure')}")


def test_ephemeral_capacity_is_released(isolated_runner, monkeypatch, tmp_path):
    """Fill all slots with real children, reject overflow, then reuse capacity."""
    script = """
import os, sys, time, pathlib
directory = pathlib.Path(sys.argv[1])
(directory / str(os.getpid())).touch()
while not (directory / "release").exists():
    time.sleep(0.01)
print('{"result": {}}')
"""
    monkeypatch.setattr(
        QuickJSFunction,
        "command",
        lambda self: [sys.executable, "-c", script, str(tmp_path)],
    )
    runner = get_code_runner()
    with ThreadPoolExecutor(max_workers=MAX_PROCESSES) as pool:
        calls = [pool.submit(runner.run, {}, "test") for _ in range(MAX_PROCESSES)]
        try:
            deadline = time.monotonic() + 3
            while len(list(tmp_path.iterdir())) < MAX_PROCESSES:
                assert time.monotonic() < deadline
                time.sleep(0.01)
            with pytest.raises(
                CodeRunnerExecutionError, match="isolated code runner failed"
            ):
                runner.run({}, "overflow")
        finally:
            (tmp_path / "release").touch()
        assert all(future.result() == {} for future in calls)
    assert runner.run({}, "after release") == {}
