"""Offline cross-process Gmail check. Run in a fresh interpreter for Celery."""

import base64
import os
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from baserow_isolated_runner.server import discover_functions


def send(account, mode):
    """Exercise the real service with synthetic identity and mocked HTTP."""
    from django.test import override_settings

    from baserow.contrib.integrations.google.service_types import (
        GoogleGmailSendEmailServiceType,
    )

    service = GoogleGmailSendEmailServiceType()
    integration = SimpleNamespace(
        account_email=f"{account}@example.com", connected_by=None
    )
    values = {
        "to_emails": ["recipient@example.com"],
        "cc_emails": [],
        "bcc_emails": [],
        "subject": account,
        "body": "Hello",
    }
    with (
        override_settings(ISOLATED_RUNNER_MODE=mode),
        patch.object(service, "get_oauth_integration", return_value=integration),
        patch.object(service, "get_access_token", return_value=account),
        patch(
            "baserow.contrib.integrations.oauth_account.service_types.send_http_request",
            return_value=Mock(
                status_code=200, json=lambda: {"id": account, "threadId": "thread"}
            ),
        ) as http,
    ):
        result = service.dispatch_data(SimpleNamespace(body_type="plain"), values, None)
    http.assert_called_once()
    request = http.call_args.kwargs
    assert request["headers"]["Authorization"] == f"Bearer {account}"
    assert f"From: {account}@example.com".encode() in base64.urlsafe_b64decode(
        request["json"]["raw"]
    )
    assert result == {"id": account, "threadId": "thread"}
    assert ("googleapiclient" in sys.modules) == (mode == "inline")
    return os.getpid()


if __name__ == "__main__":
    functions = discover_functions()
    assert functions["gmail.prepare_send"].group == "google"
    assert not {"django", "celery", "googleapiclient"}.intersection(sys.modules)

    import django
    from django.test import override_settings

    from celery import Celery
    from celery.app.utils import find_app
    from celery.contrib.testing.worker import start_worker

    # Resolve the same app as the existing worker, beat and health check commands.
    resolved = find_app("baserow")
    from baserow import celery_app
    from baserow.config.celery import app as configured_app

    assert resolved is celery_app is configured_app
    django.setup()
    with (
        TemporaryDirectory() as directory,
        override_settings(ISOLATED_RUNNER_SOCKET=sys.argv[1]),
    ):
        app = Celery("probe", broker="memory://", backend=f"file://{directory}")
        task = app.task(send)
        caller = send("alice", "socket")
        with start_worker(app, pool="prefork", perform_ping_check=False):
            assert task.delay("bob", "socket").get(timeout=10) != caller
            assert task.delay("bob", "inline").get(timeout=10) != caller
