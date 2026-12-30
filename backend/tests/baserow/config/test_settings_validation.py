import json
import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    "hosts,expected",
    [("", []), (" Postfix, 10.0.0.5, ,POSTFIX,", ["10.0.0.5", "postfix"])],
)
def test_allowed_smtp_hosts_leave_the_general_address_setting_off(hosts, expected):
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(sys.path),
        "BASEROW_INTEGRATIONS_ALLOWED_SMTP_HOSTS": hosts,
    }
    env.pop("BASEROW_INTEGRATIONS_ALLOW_PRIVATE_ADDRESS", None)
    result = subprocess.run(  # noqa: S603 - run the test interpreter with fixed code.
        [
            sys.executable,
            "-c",
            "import json; from baserow.config.settings import base; "
            "print(json.dumps([base.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS, "
            "sorted(base.INTEGRATIONS_ALLOWED_SMTP_HOSTS)]))",
        ],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    allow_private, allowed_hosts = json.loads(result.stdout.splitlines()[-1])
    assert allow_private is False
    assert allowed_hosts == expected


def _import_base_settings(retention_hours: str) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(sys.path),
        "BASEROW_REALTIME_REPLAY_RETENTION_HOURS": retention_hours,
    }
    return subprocess.run(  # noqa: S603 - only the current interpreter runs fixed code.
        [sys.executable, "-c", "import baserow.config.settings.base"],
        check=False,
        capture_output=True,
        env=env,
        text=True,
    )


@pytest.mark.parametrize("retention_hours", ["0", "-1"])
def test_non_positive_realtime_replay_retention_is_rejected(retention_hours: str):
    """
    A non-positive retention disables compaction instead of failing, so the guard
    in ``settings.base`` is the only thing stopping it.

    The settings module validates at import time, so the check can only be
    exercised from a fresh interpreter; the ``settings`` fixture never re-runs it.
    """

    result = _import_base_settings(retention_hours)

    assert result.returncode != 0
    assert (
        "BASEROW_REALTIME_REPLAY_RETENTION_HOURS must be a positive integer"
        in result.stderr
    )


@pytest.mark.parametrize(
    "name",
    [
        "BASEROW_AGENT_MAX_ACTIVE_RUNS_PER_WORKSPACE",
        "BASEROW_AGENT_MAX_ACTIVE_RUNS_PER_USER",
        "BASEROW_AGENT_MAX_ACTIONS_PER_AGENT",
    ],
)
@pytest.mark.parametrize(
    "configured,expected",
    [(None, "None"), ("", "None"), ("0", "None"), ("-1", "None"), ("10", "10")],
)
def test_agent_limits_are_optional(name: str, configured: str | None, expected: str):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    if configured is None:
        env.pop(name, None)
    else:
        env[name] = configured

    result = subprocess.run(  # noqa: S603 - only the current interpreter runs fixed code.
        [
            sys.executable,
            "-c",
            f"from baserow.config.settings import base; print(base.{name})",
        ],
        check=False,
        capture_output=True,
        env=env,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == expected


KEY_LISTS = ["SECRET_KEY_FALLBACKS", "BASEROW_ENCRYPTION_KEY_FALLBACKS"]


def _read_key_list(name: str, value: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), name: value}
    return subprocess.run(  # noqa: S603 - only the current interpreter runs fixed code.
        [
            sys.executable,
            "-c",
            f"import json; from baserow.config.settings import base; "
            f"print(json.dumps(base.{name}))",
        ],
        check=False,
        capture_output=True,
        env=env,
        text=True,
    )


@pytest.mark.parametrize("name", KEY_LISTS)
@pytest.mark.parametrize(
    "value,expected",
    [("", "[]"), ("  ", "[]"), ('[" old,key ", "other"]', '[" old,key ", "other"]')],
)
def test_key_fallbacks_keep_commas_and_spaces_in_a_key(
    name: str, value: str, expected: str
):
    result = _read_key_list(name, value)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == expected


@pytest.mark.parametrize("name", KEY_LISTS)
@pytest.mark.parametrize("value", ["old-key", '"old-key"', "[1]", '[""]'])
def test_key_fallbacks_must_be_a_json_array_of_keys(name: str, value: str):
    result = _read_key_list(name, value)

    assert result.returncode != 0
    assert f"{name} must be a JSON array of keys" in result.stderr


@pytest.mark.parametrize("key,starts", [("", False), ("k" * 32, True)])
def test_encrypting_all_secrets_needs_a_dedicated_key(key: str, starts: bool):
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(sys.path),
        "BASEROW_ENCRYPT_ALL_SECRETS": "true",
        "BASEROW_ENCRYPTION_KEY": key,
    }
    result = subprocess.run(  # noqa: S603 - only the current interpreter runs fixed code.
        [
            sys.executable,
            "-c",
            "from baserow.config.settings import base; "
            "print(base.BASEROW_ENCRYPT_ALL_SECRETS)",
        ],
        check=False,
        capture_output=True,
        env=env,
        text=True,
    )

    assert (result.returncode == 0) is starts, result.stderr
    if starts:
        assert result.stdout.strip().splitlines()[-1] == "True"
    else:
        assert "needs BASEROW_ENCRYPTION_KEY" in result.stderr


@pytest.mark.parametrize(
    "configured_length,expected_length",
    [("", "12"), ("3", "7"), ("20", "20"), ("50", "50"), ("60", "50")],
)
def test_workspace_invitation_link_length_defaults_to_12_between_7_and_50(
    configured_length: str, expected_length: str
):
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(sys.path),
        "BASEROW_WORKSPACE_INVITATION_LINK_LENGTH": configured_length,
    }
    result = subprocess.run(  # noqa: S603 - only the current interpreter runs fixed code.
        [
            sys.executable,
            "-c",
            "from baserow.config.settings import base; "
            "print(base.BASEROW_WORKSPACE_INVITATION_LINK_LENGTH)",
        ],
        check=True,
        capture_output=True,
        env=env,
        text=True,
    )

    assert result.stdout.strip().splitlines()[-1] == expected_length


AGENT_TRIGGER_LIMIT_VARIABLES = (
    "BASEROW_AGENT_TRIGGER_RATE_LIMITS",
    "BASEROW_AGENT_TRIGGER_AGENT_RATE_LIMITS",
    "BASEROW_AGENT_TRIGGER_MAX_QUEUED_RUNS",
    "BASEROW_AGENT_TRIGGER_MAX_PARALLEL_RUNS",
    "BASEROW_AGENT_TRIGGER_MAX_BATCHES_PER_EVENT",
)
DEFAULT_AGENT_TRIGGER_LIMITS = (
    "((10, 5), (30, 300), (100, 3600)) ((20, 60), (300, 3600)) 10 5 10"
)


def _read_agent_trigger_limits(**configured: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    for name in AGENT_TRIGGER_LIMIT_VARIABLES:
        env.pop(name, None)
    env.update(configured)
    return subprocess.run(  # noqa: S603 - only the current interpreter runs fixed code.
        [
            sys.executable,
            "-c",
            "from baserow.config.settings import base; "
            "print(base.AGENT_TRIGGER_RATE_LIMITS, "
            "base.AGENT_TRIGGER_AGENT_RATE_LIMITS, "
            "base.AGENT_TRIGGER_MAX_QUEUED_RUNS, "
            "base.AGENT_TRIGGER_MAX_PARALLEL_RUNS, "
            "base.AGENT_TRIGGER_MAX_BATCHES_PER_EVENT)",
        ],
        check=False,
        capture_output=True,
        env=env,
        text=True,
    )


@pytest.mark.parametrize(
    "configured,expected",
    [
        ({}, DEFAULT_AGENT_TRIGGER_LIMITS),
        ({"BASEROW_AGENT_TRIGGER_RATE_LIMITS": ""}, DEFAULT_AGENT_TRIGGER_LIMITS),
        (
            {
                "BASEROW_AGENT_TRIGGER_RATE_LIMITS": "1, 3600",
                "BASEROW_AGENT_TRIGGER_AGENT_RATE_LIMITS": ",",
                "BASEROW_AGENT_TRIGGER_MAX_QUEUED_RUNS": "1",
                "BASEROW_AGENT_TRIGGER_MAX_PARALLEL_RUNS": "0",
                "BASEROW_AGENT_TRIGGER_MAX_BATCHES_PER_EVENT": "0",
            },
            "((1, 3600),) () 1 0 1",
        ),
    ],
    ids=["unset", "empty_keeps_default", "custom_and_disabled"],
)
def test_agent_trigger_limits_are_read_as_pairs(
    configured: dict[str, str], expected: str
):
    result = _read_agent_trigger_limits(**configured)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == expected


@pytest.mark.parametrize("value", ["10,5,30", "10,five", "0,0", "10,-5"])
def test_agent_trigger_rate_limits_must_be_integer_pairs(value: str):
    result = _read_agent_trigger_limits(BASEROW_AGENT_TRIGGER_RATE_LIMITS=value)

    assert result.returncode != 0
    assert "BASEROW_AGENT_TRIGGER_RATE_LIMITS must contain" in result.stderr
