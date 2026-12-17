from datetime import timedelta

from django.db import transaction
from django.utils import timezone

import pytest

from baserow.core.chat_runs import telemetry
from baserow.core.chat_runs.handler import ChatRunHandler
from baserow.core.chat_runs.models import ChatRun
from baserow.core.chat_runs.tasks import execute_chat_run, sweep_chat_runs

pytestmark = pytest.mark.django_db(transaction=True)


def test_run_metrics_count_committed_transitions_once(
    create_run, mocker, output_buffer
):
    accepted = mocker.patch.object(telemetry.runs_accepted, "add")
    wait = mocker.patch.object(telemetry.queue_wait, "record")
    finished = mocker.patch.object(telemetry.runs_finished, "add")
    duration = mocker.patch.object(telemetry.duration, "record")
    token = mocker.patch.object(telemetry.time_to_first_token, "record")
    mocker.patch(
        "baserow.core.chat_runs.telemetry.get_worker_pool", return_value="threads"
    )

    with transaction.atomic():
        create_run(claim=True)
        transaction.set_rollback(True)
    accepted.assert_not_called()
    wait.assert_not_called()

    run = create_run(context={"prompt": "private"})
    accepted.assert_called_once_with(1, {"run_type": "fake"})
    execute_chat_run(str(run.id))
    execute_chat_run(str(run.id))
    run.refresh_from_db()

    labels = {"run_type": "fake", "worker_pool": "threads"}
    wait.assert_called_once_with(
        (run.started_on - run.created_on).total_seconds(), labels
    )
    token.assert_called_once_with(mocker.ANY, labels)
    assert (
        wait.call_args.args[0] <= token.call_args.args[0] <= duration.call_args.args[0]
    )
    terminal = {**labels, "status": "completed"}
    finished.assert_called_once_with(1, {**terminal, "error_code": ""})
    duration.assert_called_once_with(
        (run.finished_on - run.created_on).total_seconds(), terminal
    )


def test_terminal_metrics_ignore_rollback_and_unclaimed_work_has_no_pool(
    create_run, mocker
):
    finished = mocker.patch.object(telemetry.runs_finished, "add")
    duration = mocker.patch.object(telemetry.duration, "record")
    handler = ChatRunHandler()
    run = create_run()
    with transaction.atomic():
        handler.claim_run(run.id)
        handler.finish_run(run.id, "completed")
        transaction.set_rollback(True)
    finished.assert_not_called()
    duration.assert_not_called()
    handler.fail_not_started_run(run.id)
    finished.assert_called_once_with(
        1,
        {
            "run_type": "fake",
            "status": "failed",
            "error_code": "not_started",
            "worker_pool": "unclaimed",
        },
    )


def test_sweep_samples_unclaimed_and_lost_work_before_recovery(create_run, mocker):
    mocker.patch("baserow.core.chat_runs.handler.otel_is_enabled", return_value=True)
    age = mocker.patch.object(telemetry.oldest_queued_age, "record")
    queued = mocker.patch.object(telemetry.queued, "record")
    expired = mocker.patch.object(telemetry.expired_leases, "record")
    finished = mocker.patch.object(telemetry.runs_finished, "add")
    waiting = create_run()
    lost = create_run(chat_id=2, claim=True)
    create_run(chat_id=3, claim=True)
    now = timezone.now()
    mocker.patch("baserow.core.chat_runs.handler.timezone.now", return_value=now)
    ChatRun.objects.filter(id=waiting.id).update(created_on=now - timedelta(seconds=42))
    ChatRun.objects.filter(id=lost.id).update(
        lease_expires_at=now - timedelta(seconds=1)
    )
    sweep_chat_runs()
    age.assert_called_once_with(42)
    queued.assert_called_once_with(1)
    expired.assert_called_once_with(1)
    finished.assert_called_once_with(
        1,
        {
            "run_type": "fake",
            "worker_pool": "unknown",
            "status": "failed",
            "error_code": "interrupted",
        },
    )

    ChatRunHandler().claim_run(waiting.id)
    sweep_chat_runs()
    age.assert_called_with(0)
    queued.assert_called_with(0)
    expired.assert_called_with(0)


def test_backlog_sampling_is_one_query_only_when_enabled(
    mocker, django_assert_num_queries
):
    enabled = mocker.patch(
        "baserow.core.chat_runs.handler.otel_is_enabled", return_value=False
    )
    with django_assert_num_queries(0):
        ChatRunHandler().record_backlog()
    enabled.return_value = True
    with django_assert_num_queries(1):
        ChatRunHandler().record_backlog()


def test_sampling_failure_does_not_skip_recovery(create_run, mocker):
    run = create_run(claim=True)
    ChatRun.objects.filter(id=run.id).update(
        lease_expires_at=timezone.now() - timedelta(seconds=1)
    )
    mocker.patch.object(ChatRunHandler, "record_backlog", side_effect=RuntimeError)
    sweep_chat_runs()
    run.refresh_from_db()
    assert run.error_code == "interrupted"


@pytest.mark.parametrize("stream_fails", [False, True])
def test_stream_metrics_cannot_prevent_persistence(
    create_run, mocker, output_buffer, stream_fails
):
    token = mocker.patch.object(
        telemetry.time_to_first_token, "record", side_effect=RuntimeError
    )
    unavailable = mocker.patch.object(
        telemetry.output_unavailable, "add", side_effect=RuntimeError
    )
    if stream_fails:
        output_buffer.append.side_effect = TimeoutError()
    run = create_run()
    execute_chat_run(str(run.id))
    run.refresh_from_db()
    assert run.status == "completed"
    assert run.outcome["content"] == "Hello"
    if stream_fails:
        token.assert_not_called()
        unavailable.assert_called_once_with(
            1, {"run_type": "fake", "worker_pool": "unknown", "reason": "append_failed"}
        )
    else:
        token.assert_called_once()
        unavailable.assert_not_called()
        output_buffer.invalidate.assert_not_awaited()
