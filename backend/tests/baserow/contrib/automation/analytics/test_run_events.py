from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.db import transaction
from django.test import override_settings

import pytest
from freezegun import freeze_time

from baserow.contrib.automation.history.constants import HistoryStatusChoices
from baserow.contrib.automation.history.handler import AutomationHistoryHandler
from baserow.contrib.automation.history.models import (
    AutomationNodeHistory,
    AutomationWorkflowHistory,
)
from baserow.contrib.automation.nodes.handler import AutomationNodeHandler
from baserow.contrib.automation.nodes.models import AutomationNode
from baserow.contrib.automation.workflows.exceptions import (
    AutomationWorkflowRateLimited,
)
from baserow.contrib.automation.workflows.handler import AutomationWorkflowHandler
from baserow.contrib.automation.workflows.tasks import handle_workflow_dispatch_done

RUN_KEYS = [
    "automation_id",
    "workflow_id",
    "trigger_type",
    "status",
    "is_test_run",
    "duration_ms",
    "triggered_by_type",
    "status_code",
    "node_dispatch_count",
    "retry_count",
    "failed_node_type",
    "application_id",
    "application_type",
    "workspace_id",
]
RUN_FINISHED = "automation_workflow_run_finished"
NOW = datetime(2026, 4, 16, 12, 0, 0, tzinfo=timezone.utc)


def create_published_run(data_fixture, trigger_type="periodic", **kwargs):
    """A run of the published copy of a new workflow, still going."""

    workflow = data_fixture.create_automation_workflow(trigger_type=trigger_type)
    data_fixture.create_local_baserow_create_row_action_node(workflow=workflow)
    published = AutomationWorkflowHandler().publish(workflow)
    history = data_fixture.create_automation_workflow_history(
        workflow=published, original_workflow=workflow, **kwargs
    )
    return workflow, published, history


def action_of(published):
    """The action node of a workflow made by `create_published_run`."""

    trigger = published.get_trigger()
    return (
        AutomationNode.objects.filter(workflow=published)
        .exclude(id=trigger.id)
        .get()
        .specific
    )


def add_node_row(history, node, status):
    return AutomationNodeHistory.objects.create(
        workflow_history=history,
        node=node,
        started_on=history.started_on,
        status=status,
    )


@pytest.mark.django_db
def test_successful_run_is_captured_without_a_person(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    workflow, published, history = create_published_run(
        data_fixture, started_on=NOW - timedelta(seconds=2)
    )
    trigger = published.get_trigger()
    action = action_of(published)
    add_node_row(history, trigger, HistoryStatusChoices.SUCCESS)
    add_node_row(history, action, HistoryStatusChoices.RETRIED)
    add_node_row(history, action, HistoryStatusChoices.SUCCESS)

    with freeze_time(NOW), django_capture_on_commit_callbacks(execute=True):
        handle_workflow_dispatch_done(history_id=history.id)

    event = posthog_events.one(RUN_FINISHED)
    event.assert_property_keys([*RUN_KEYS, "$process_person_profile"])
    assert not event.has_person
    assert event.distinct_id == f"automation_workflow_{workflow.id}"
    # The draft's ids and workspace, not the published copy's.
    assert event.properties == {
        **event.properties,
        "automation_id": workflow.automation_id,
        "application_id": workflow.automation_id,
        "workspace_id": workflow.automation.workspace_id,
        "workflow_id": workflow.id,
        "trigger_type": "periodic",
        "status": "success",
        "is_test_run": False,
        "duration_ms": 2000,
        "triggered_by_type": None,
        "status_code": None,
        "node_dispatch_count": 2,
        "retry_count": 1,
        "failed_node_type": None,
    }


@pytest.mark.django_db
def test_run_finished_reads_no_draft_from_the_published_copy(
    data_fixture,
    posthog_events,
    django_capture_on_commit_callbacks,
    django_assert_num_queries,
):
    _, _, history = create_published_run(data_fixture)

    with django_capture_on_commit_callbacks() as callbacks:
        handle_workflow_dispatch_done(history_id=history.id)

    # The trigger's type and the node rows, nothing else: the draft automation
    # came with the run.
    with django_assert_num_queries(2):
        for callback in callbacks:
            callback()

    posthog_events.one(RUN_FINISHED)


@pytest.mark.django_db
def test_http_trigger_run_sends_the_status_code_it_answered_with(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    _, _, history = create_published_run(data_fixture, trigger_type="http_trigger")
    AutomationHistoryHandler().create_workflow_history_response(
        history, status_code=201, body={"secret": "value"}
    )

    with django_capture_on_commit_callbacks(execute=True):
        handle_workflow_dispatch_done(history_id=history.id)

    event = posthog_events.one(RUN_FINISHED)
    assert event.properties["trigger_type"] == "http_trigger"
    assert event.properties["status_code"] == 201


@pytest.mark.django_db
def test_test_run_is_captured_as_the_member_who_started_it(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    history = data_fixture.create_automation_workflow_history(
        workflow=workflow,
        is_test_run=True,
        triggered_by_id=user.id,
        triggered_by_user_type="human",
    )

    with django_capture_on_commit_callbacks(execute=True):
        handle_workflow_dispatch_done(history_id=history.id)

    event = posthog_events.one(RUN_FINISHED)
    event.assert_property_keys([*RUN_KEYS, "user_email"])
    assert event.has_person
    assert event.distinct_id == user.id
    assert event.properties["is_test_run"] is True
    assert event.properties["triggered_by_type"] == "human"


@pytest.mark.django_db
def test_failed_run_is_captured_once_with_the_node_that_failed(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    _, published, history = create_published_run(data_fixture)
    action = action_of(published)
    node_history = add_node_row(history, action, HistoryStatusChoices.STARTED)

    with django_capture_on_commit_callbacks(execute=True):
        AutomationNodeHandler()._handle_workflow_error(node_history, "", "Boom")
        # The end of the run's chain still runs, and leaves the error alone.
        handle_workflow_dispatch_done(history_id=history.id)

    event = posthog_events.one(RUN_FINISHED)
    assert event.properties["status"] == "error"
    assert event.properties["failed_node_type"] == "local_baserow_create_row"
    assert event.properties["node_dispatch_count"] == 1


@pytest.mark.django_db
def test_run_failed_by_two_branches_at_once_is_captured_once(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    """Two iterations of a loop that read the run while it was going both fail."""

    _, published, history = create_published_run(data_fixture)
    action = action_of(published)
    node_histories = [
        AutomationNodeHistory.objects.create(
            workflow_history=AutomationWorkflowHistory.objects.get(id=history.id),
            node=action,
            started_on=history.started_on,
            status=HistoryStatusChoices.STARTED,
        )
        for _ in range(2)
    ]

    with django_capture_on_commit_callbacks(execute=True):
        for node_history in node_histories:
            AutomationNodeHandler()._handle_workflow_error(node_history, "", "Boom")

    assert posthog_events.one(RUN_FINISHED).properties["status"] == "error"


@pytest.mark.django_db
def test_run_failed_after_a_sweep_ended_it_is_not_captured_again(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    _, published, history = create_published_run(data_fixture)
    node_history = add_node_row(history, action_of(published), "started")

    with django_capture_on_commit_callbacks(execute=True):
        # Ended by a cancellation while the node, which read the run before,
        # was still running.
        AutomationHistoryHandler().finalize_workflow_history_cancellation(
            AutomationWorkflowHistory.objects.get(id=history.id)
        )
        AutomationNodeHandler()._handle_workflow_error(node_history, "", "Boom")

    history.refresh_from_db()
    assert history.status == HistoryStatusChoices.CANCELLED
    assert history.message == "Cancelled."
    node_history.refresh_from_db()
    assert node_history.status == HistoryStatusChoices.ERROR
    assert posthog_events.one(RUN_FINISHED).properties["status"] == "cancelled"


@pytest.mark.django_db
def test_cancelled_run_is_captured(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    _, _, history = create_published_run(data_fixture)

    with django_capture_on_commit_callbacks(execute=True):
        handler = AutomationHistoryHandler()
        assert handler.finalize_workflow_history_cancellation(history)
        # A second finalization changes nothing, and isn't counted.
        assert not handler.finalize_workflow_history_cancellation(history)
        handle_workflow_dispatch_done(history_id=history.id)

    event = posthog_events.one(RUN_FINISHED)
    assert event.properties["status"] == "cancelled"


@pytest.mark.django_db
def test_run_of_deleted_workflow_is_captured_as_cancelled(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    _, published, history = create_published_run(data_fixture)
    node_history = add_node_row(
        history, published.get_trigger(), HistoryStatusChoices.WAITING
    )

    with django_capture_on_commit_callbacks(execute=True):
        AutomationNodeHandler()._cancel_run_of_deleted_workflow(node_history)

    assert posthog_events.one(RUN_FINISHED).properties["status"] == "cancelled"


@pytest.mark.django_db
def test_run_failed_while_waiting_in_a_loop_is_captured(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    _, published, history = create_published_run(data_fixture)
    node_history = add_node_row(
        history, published.get_trigger(), HistoryStatusChoices.WAITING
    )

    with django_capture_on_commit_callbacks(execute=True):
        AutomationNodeHandler()._fail_stale_waiting_node_in_loop(
            node_history.id, history.id
        )

    assert posthog_events.one(RUN_FINISHED).properties["status"] == "error"


@override_settings(AUTOMATION_WORKFLOW_TIMEOUT_HOURS=1)
@pytest.mark.django_db
def test_timed_out_runs_are_captured(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    _, _, timed_out = create_published_run(
        data_fixture, started_on=NOW - timedelta(hours=2)
    )
    _, _, running = create_published_run(data_fixture, started_on=NOW)
    _, _, finished = create_published_run(
        data_fixture,
        started_on=NOW - timedelta(hours=2),
        status=HistoryStatusChoices.SUCCESS,
    )

    with freeze_time(NOW), django_capture_on_commit_callbacks(execute=True):
        AutomationWorkflowHandler().mark_failure_for_timed_out_history()

    event = posthog_events.one(RUN_FINISHED)
    assert event.properties["workflow_id"] == timed_out.original_workflow_id
    assert event.properties["status"] == "error"
    assert event.properties["duration_ms"] == 2 * 60 * 60 * 1000


@override_settings(
    AUTOMATION_RUN_STALL_TIMEOUT_MINUTES=60,
    AUTOMATION_RUN_STALL_SWEEP_INTERVAL_MINUTES=5,
    AUTOMATION_WORKFLOW_TIMEOUT_HOURS=24,
)
@pytest.mark.django_db
def test_stalled_runs_are_captured(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    _, _, history = create_published_run(
        data_fixture, started_on=NOW - timedelta(minutes=61)
    )

    with freeze_time(NOW), django_capture_on_commit_callbacks(execute=True):
        assert AutomationWorkflowHandler().mark_failure_for_stalled_history() == 1

    event = posthog_events.one(RUN_FINISHED)
    assert event.properties["workflow_id"] == history.original_workflow_id
    assert event.properties["status"] == "error"


@pytest.mark.django_db
def test_run_refused_before_it_started_is_captured(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    workflow = data_fixture.create_automation_workflow()
    published = AutomationWorkflowHandler().publish(workflow)

    with (
        patch.object(
            AutomationWorkflowHandler,
            "before_run",
            side_effect=AutomationWorkflowRateLimited("too fast"),
        ),
        django_capture_on_commit_callbacks(execute=True),
    ):
        AutomationWorkflowHandler().async_start_workflow(published)

    event = posthog_events.one(RUN_FINISHED)
    assert event.properties["status"] == "error"
    assert event.properties["duration_ms"] == 0
    assert event.properties["node_dispatch_count"] == 0


@pytest.mark.django_db
def test_simulation_is_not_captured(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    workflow = data_fixture.create_automation_workflow()
    trigger = workflow.get_trigger()
    history = data_fixture.create_automation_workflow_history(
        workflow=workflow, is_test_run=True, simulate_until_node=trigger
    )
    node_history = add_node_row(history, trigger, HistoryStatusChoices.STARTED)

    with django_capture_on_commit_callbacks(execute=True):
        AutomationNodeHandler()._handle_workflow_error(node_history, "", "Boom")

    assert posthog_events.named(RUN_FINISHED) == []


@pytest.mark.django_db
def test_run_ended_in_a_rolled_back_transaction_is_not_captured(
    data_fixture, posthog_events, django_capture_on_commit_callbacks
):
    """A transaction retried after a deadlock must not count the run twice."""

    _, _, history = create_published_run(data_fixture)

    with django_capture_on_commit_callbacks(execute=True):
        with pytest.raises(RuntimeError), transaction.atomic():
            AutomationHistoryHandler().finalize_workflow_history_cancellation(history)
            raise RuntimeError("deadlock")

    assert posthog_events.named(RUN_FINISHED) == []


@pytest.mark.django_db
def test_run_and_node_metrics_carry_no_ids(
    data_fixture, django_capture_on_commit_callbacks
):
    _, published, history = create_published_run(
        data_fixture, started_on=NOW - timedelta(seconds=1)
    )
    action = action_of(published)
    node_history = add_node_row(history, action, HistoryStatusChoices.STARTED)

    with (
        patch(
            "baserow.contrib.automation.workflows.telemetry."
            "automation_workflow_run_counter"
        ) as run_counter,
        patch(
            "baserow.contrib.automation.workflows.telemetry."
            "automation_workflow_run_duration"
        ) as run_duration,
        patch(
            "baserow.contrib.automation.nodes.telemetry."
            "automation_node_dispatch_counter"
        ) as node_counter,
        freeze_time(NOW),
        django_capture_on_commit_callbacks(execute=True),
    ):
        AutomationNodeHandler()._handle_workflow_error(node_history, "", "Boom")

    attributes = {"trigger_type": "periodic", "status": "error", "is_test_run": False}
    run_counter.add.assert_called_once_with(1, attributes)
    run_duration.record.assert_called_once_with(1000, attributes)
    node_counter.add.assert_called_once_with(
        1,
        {
            "node_type": "local_baserow_create_row",
            "status": "error",
            "is_test_run": False,
        },
    )


@pytest.mark.django_db
def test_node_metric_failure_does_not_interrupt_dispatch(
    data_fixture, django_capture_on_commit_callbacks
):
    """A failed counter must leave subsequent commit callbacks free to run."""
    _, published, history = create_published_run(data_fixture)
    node = action_of(published)
    attempt = add_node_row(history, node, HistoryStatusChoices.SUCCESS)
    completed = []

    with (
        patch(
            "baserow.contrib.automation.nodes.telemetry."
            "automation_node_dispatch_counter.add",
            side_effect=RuntimeError("Counter unavailable"),
        ) as add,
        django_capture_on_commit_callbacks(execute=True),
    ):
        AutomationNodeHandler()._after_node_dispatch(node, attempt)
        transaction.on_commit(lambda: completed.append(True))
        add.assert_not_called()

    add.assert_called_once()
    assert completed == [True]


@override_settings(AUTOMATION_WORKFLOW_TIMEOUT_HOURS=1)
@pytest.mark.django_db(transaction=True)
def test_timeout_reports_the_waiting_node_that_failed(data_fixture, posthog_events):
    """The cleanup task runs in autocommit, so on_commit executes immediately."""
    with transaction.atomic():
        workflow = data_fixture.create_automation_workflow(trigger_type="periodic")
        data_fixture.create_core_wait_action_node(workflow=workflow)
        published = AutomationWorkflowHandler().publish(workflow)
        history = data_fixture.create_automation_workflow_history(
            workflow=published,
            original_workflow=workflow,
            started_on=NOW - timedelta(hours=2),
        )
    add_node_row(history, action_of(published), HistoryStatusChoices.WAITING)

    with freeze_time(NOW):
        AutomationWorkflowHandler().mark_failure_for_timed_out_history()

    event = posthog_events.one(RUN_FINISHED)
    assert event.properties["failed_node_type"] == "wait"
