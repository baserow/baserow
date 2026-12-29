import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    "command",
    [
        ["-c", "import baserow.config.wsgi"],
        ["-c", "import baserow.config.asgi"],
        ["-m", "celery", "-A", "baserow", "worker", "--pool=solo"],
    ],
    ids=["wsgi", "asgi", "celery-worker"],
)
def test_a_server_or_worker_does_not_start_without_an_encryption_key(
    command: list[str],
):
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "baserow.config.settings.base",
        "PYTHONPATH": os.pathsep.join(sys.path),
        "SECRET_KEY": "test-secret-key",
        "BASEROW_ENCRYPTION_KEY": "",
    }
    result = subprocess.run(  # noqa: S603 - fixed commands in the current interpreter.
        [sys.executable, *command],
        check=False,
        capture_output=True,
        env=env,
        text=True,
        timeout=60,
    )

    assert result.returncode == 1, result.stdout + result.stderr
    assert "BASEROW_ENCRYPTION_KEY isn't set" in result.stderr
