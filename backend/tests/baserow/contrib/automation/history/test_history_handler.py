from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.db import connection
from django.db.models import QuerySet
from django.db.models.signals import post_delete, pre_delete
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from freezegun import freeze_time

from baserow.contrib.automation.history.constants import HistoryStatusChoices
from baserow.contrib.automation.history.exceptions import (
    AutomationNodeHistoryDoesNotExist,
    AutomationWorkflowHistoryCancellationAlreadyRequested,
    AutomationWorkflowHistoryDoesNotExist,
    AutomationWorkflowHistoryNodeResultDoesNotExist,
    AutomationWorkflowHistoryNotRunning,
)
from baserow.contrib.automation.history.handler import AutomationHistoryHandler
from baserow.contrib.automation.history.models import (
    AutomationNodeHistory,
    AutomationNodeResult,
    AutomationWorkflowHistory,
    AutomationWorkflowHistoryResponse,
)
from baserow.contrib.automation.history.service import AutomationHistoryService
from baserow.contrib.automation.workflows.constants import WorkflowState
from baserow.contrib.integrations.core.constants import RESPONSE_BODY_TYPE

HANDLER_PATH = "baserow.contrib.automation.history.handler"


class FakeMonotonicClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def test_wait_for_workflow_response_uses_bounded_incremental_backoff():
    """The polling delay grows to its cap without exceeding the deadline."""

    clock = FakeMonotonicClock()
    history = MagicMock(status=HistoryStatusChoices.STARTED)
    handler = AutomationHistoryHandler()

    with (
        patch.object(handler, "get_workflow_history_response", return_value=None),
        patch(
            "baserow.contrib.automation.history.handler.time.monotonic",
            side_effect=clock.monotonic,
        ),
        patch(
            "baserow.contrib.automation.history.handler.time.sleep",
            side_effect=clock.sleep,
        ),
    ):
        response = handler.wait_for_workflow_response(history, timeout_seconds=3)

    assert response is None
    assert clock.sleeps == pytest.approx([0.1, 0.2, 0.4, 0.8, 1.0, 0.5])


def test_wait_for_workflow_response_returns_during_backoff():
    """A response is returned on the first poll that observes it."""

    clock = FakeMonotonicClock()
    history = MagicMock(status=HistoryStatusChoices.STARTED)
    expected_response = MagicMock()
    handler = AutomationHistoryHandler()

    with (
        patch.object(
            handler,
            "get_workflow_history_response",
            side_effect=[None, None, expected_response],
        ),
        patch(
            "baserow.contrib.automation.history.handler.time.monotonic",
            side_effect=clock.monotonic,
        ),
        patch(
            "baserow.contrib.automation.history.handler.time.sleep",
            side_effect=clock.sleep,
        ),
    ):
        response = handler.wait_for_workflow_response(history, timeout_seconds=3)

    assert response is expected_response
    assert clock.sleeps == pytest.approx([0.1, 0.2])


@pytest.mark.django_db
def test_get_workflow_histories_no_base_queryset(data_fixture):
    workflow = data_fixture.create_automation_workflow()

    result = AutomationHistoryHandler().get_workflow_histories(workflow)

    # Should return an empty queryset, since this workflow has no history
    assert list(result) == []


@pytest.mark.django_db
def test_get_workflow_histories_with_base_queryset(data_fixture):
    workflow = data_fixture.create_automation_workflow()

    result = AutomationHistoryHandler().get_workflow_histories(
        workflow, AutomationWorkflowHistory.objects.all()
    )

    # Should return an empty queryset, since this workflow has no history
    assert list(result) == []


@pytest.mark.django_db
def test_get_workflow_histories_returns_ordered_histories(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()
    history_1 = data_fixture.create_workflow_history(
        original_workflow=original_workflow
    )
    history_2 = data_fixture.create_workflow_history(
        original_workflow=original_workflow
    )

    result = AutomationHistoryHandler().get_workflow_histories(original_workflow)

    # Ensure latest is returned first
    assert list(result) == [history_2, history_1]


@pytest.mark.django_db
def test_create_workflow_history(data_fixture):
    original_workflow = data_fixture.create_automation_workflow()
    published_workflow = data_fixture.create_automation_workflow(
        state=WorkflowState.LIVE
    )
    published_workflow.automation.published_from = original_workflow
    published_workflow.automation.save()

    now = timezone.now()
    history = AutomationHistoryHandler().create_workflow_history(
        original_workflow,
        original_workflow,
        now,
        False,
    )

    assert isinstance(history, AutomationWorkflowHistory)
    assert history.workflow == original_workflow


@pytest.mark.django_db
def test_ensure_default_response_creates_empty_204_response(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    history = data_fixture.create_automation_workflow_history(workflow=workflow)

    response = AutomationHistoryHandler().ensure_default_response(history)
    second_response = AutomationHistoryHandler().ensure_default_response(history)

    assert response.id == second_response.id
    assert response.status_code == 204
    assert response.body is None
    assert response.body_type == RESPONSE_BODY_TYPE.EMPTY
    assert response.headers == {}
    assert response.source_node is None
    assert response.is_default is True


@pytest.mark.django_db
def test_get_workflow_histories_excludes_simulation_histories(data_fixture):
    """
    Simulation histories are deleted by the dispatch_node() once the final
    node is dispatched. However, we want to ensure they're excluded so that
    a user doesn't accidentally see them while the simulation is running.
    """

    workflow = data_fixture.create_automation_workflow()
    trigger = workflow.get_trigger()

    simulation_history = data_fixture.create_automation_workflow_history(
        workflow=workflow,
        simulate_until_node=trigger,
    )

    result = AutomationHistoryHandler().get_workflow_histories(workflow)

    assert len(result) == 0


@pytest.mark.django_db
def test_get_workflow_history(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    history = AutomationHistoryHandler().create_workflow_history(
        workflow,
        workflow,
        timezone.now(),
        False,
    )

    result = AutomationHistoryHandler().get_workflow_history(history_id=history.id)

    assert result == history


@pytest.mark.django_db
def test_get_workflow_history_does_not_exist(data_fixture):
    with pytest.raises(AutomationWorkflowHistoryDoesNotExist) as e:
        AutomationHistoryHandler().get_workflow_history(history_id=100)

    assert str(e.value) == "The automation workflow history 100 does not exist."


@pytest.mark.django_db
def test_get_workflow_history_respects_base_queryset(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    history = AutomationHistoryHandler().create_workflow_history(
        workflow,
        workflow,
        timezone.now(),
        False,
    )

    with pytest.raises(AutomationWorkflowHistoryDoesNotExist) as e:
        AutomationHistoryHandler().get_workflow_history(
            history_id=history.id,
            base_queryset=AutomationWorkflowHistory.objects.exclude(id=history.id),
        )


@pytest.mark.django_db
def test_get_workflow_history_prefetches_cancellation_requester(
    data_fixture, django_assert_num_queries
):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    history = data_fixture.create_automation_workflow_history(
        workflow=workflow,
        cancellation_requested_by=user,
        cancellation_requested_on=timezone.now(),
    )

    result = AutomationHistoryHandler().get_workflow_history(history_id=history.id)

    with django_assert_num_queries(0):
        assert result.cancellation_requested_by == user


@pytest.mark.django_db
def test_request_workflow_history_cancellation(data_fixture):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    history = data_fixture.create_automation_workflow_history(
        workflow=workflow, status=HistoryStatusChoices.STARTED
    )

    with freeze_time("2026-08-18 12:00:00"):
        result = AutomationHistoryHandler().request_workflow_history_cancellation(
            history, user
        )

    # Nothing is stopped yet: the run stays STARTED until the runner notices.
    assert result.id == history.id
    assert result.status == HistoryStatusChoices.STARTED
    assert result.completed_on is None
    assert result.cancellation_requested_by == user
    assert result.cancellation_requested_on.isoformat() == "2026-08-18T12:00:00+00:00"

    history.refresh_from_db()
    assert history.cancellation_requested_by == user
    assert history.cancellation_requested_on == result.cancellation_requested_on


@pytest.mark.django_db
def test_request_workflow_history_cancellation_already_requested(data_fixture):
    """
    A second request is refused so the requester knows somebody else asked
    first, and it must not clobber the attribution of the first one.
    """

    user = data_fixture.create_user()
    user_2 = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    history = data_fixture.create_automation_workflow_history(
        workflow=workflow, status=HistoryStatusChoices.STARTED
    )
    handler = AutomationHistoryHandler()

    with freeze_time("2026-08-18 12:00:00"):
        first = handler.request_workflow_history_cancellation(history, user)

    with freeze_time("2026-08-18 12:05:00"):
        with pytest.raises(AutomationWorkflowHistoryCancellationAlreadyRequested) as e:
            handler.request_workflow_history_cancellation(history, user_2)

    assert str(e.value) == (
        f"The cancellation of the automation workflow history {history.id} "
        "was already requested."
    )

    history.refresh_from_db()
    assert history.status == HistoryStatusChoices.STARTED
    assert history.cancellation_requested_by == user
    assert history.cancellation_requested_on == first.cancellation_requested_on


@pytest.mark.django_db
@pytest.mark.parametrize(
    "status",
    [
        HistoryStatusChoices.SUCCESS,
        HistoryStatusChoices.ERROR,
        HistoryStatusChoices.CANCELLED,
    ],
)
def test_request_workflow_history_cancellation_not_running(data_fixture, status):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    history = data_fixture.create_automation_workflow_history(
        workflow=workflow, status=status, completed_on=timezone.now()
    )

    with pytest.raises(AutomationWorkflowHistoryNotRunning) as e:
        AutomationHistoryHandler().request_workflow_history_cancellation(history, user)

    assert str(e.value) == (
        f"The automation workflow history {history.id} is not running."
    )

    # The resolved run is left untouched.
    history.refresh_from_db()
    assert history.status == status
    assert history.cancellation_requested_by is None
    assert history.cancellation_requested_on is None


@pytest.mark.django_db
def test_request_workflow_history_cancellation_stops_a_waiting_node(data_fixture):
    """
    A node that is only waiting to be resumed, e.g. a "Wait" node, holds no
    worker, so nothing of the run would notice the request before the node's
    resume task wakes up. Both the node and the run are stopped right away.
    """

    user = data_fixture.create_user(first_name="Ada")
    workflow = data_fixture.create_automation_workflow(user=user)
    history = data_fixture.create_automation_workflow_history(
        workflow=workflow, status=HistoryStatusChoices.STARTED
    )
    finished_node_history = data_fixture.create_automation_node_history(
        workflow_history=history,
        node=workflow.get_trigger(),
        status=HistoryStatusChoices.SUCCESS,
    )
    waiting_node_history = data_fixture.create_automation_node_history(
        workflow_history=history,
        node=data_fixture.create_automation_node(user=user, workflow=workflow),
        status=HistoryStatusChoices.WAITING,
    )

    with freeze_time("2026-08-18 12:00:00"):
        result = AutomationHistoryHandler().request_workflow_history_cancellation(
            history, user
        )

    # The caller gets the cancelled run, not the `started` one it asked about.
    assert result.status == HistoryStatusChoices.CANCELLED
    assert result.message == f"Cancelled by Ada ({user.id})."
    assert result.completed_on.isoformat() == "2026-08-18T12:00:00+00:00"

    waiting_node_history.refresh_from_db()
    assert waiting_node_history.status == HistoryStatusChoices.CANCELLED
    assert waiting_node_history.message == result.message
    assert waiting_node_history.completed_on.isoformat() == "2026-08-18T12:00:00+00:00"

    # A node that already finished keeps its own outcome.
    finished_node_history.refresh_from_db()
    assert finished_node_history.status == HistoryStatusChoices.SUCCESS
    assert finished_node_history.message == ""


@pytest.mark.django_db
def test_cancel_waiting_nodes_stops_every_waiting_node(data_fixture):
    """Branches of a run execute in parallel, so several can be waiting."""

    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    history = data_fixture.create_automation_workflow_history(
        workflow=workflow,
        status=HistoryStatusChoices.STARTED,
        cancellation_requested_by=user,
        cancellation_requested_on=timezone.now(),
    )
    waiting_node_histories = [
        data_fixture.create_automation_node_history(
            workflow_history=history,
            node=data_fixture.create_automation_node(user=user, workflow=workflow),
            status=HistoryStatusChoices.WAITING,
        )
        for _ in range(2)
    ]

    finalized = AutomationHistoryHandler().cancel_waiting_nodes(history)

    assert finalized is True
    for node_history in waiting_node_histories:
        node_history.refresh_from_db()
        assert node_history.status == HistoryStatusChoices.CANCELLED

    history.refresh_from_db()
    assert history.status == HistoryStatusChoices.CANCELLED


@pytest.mark.django_db
def test_cancel_waiting_nodes_leaves_the_run_to_a_running_node(data_fixture):
    """
    Another branch is mid-dispatch: it notices the request itself before it
    dispatches its next node, so the run is not finalized from here.
    """

    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    history = data_fixture.create_automation_workflow_history(
        workflow=workflow,
        status=HistoryStatusChoices.STARTED,
        cancellation_requested_by=user,
        cancellation_requested_on=timezone.now(),
    )
    waiting_node_history = data_fixture.create_automation_node_history(
        workflow_history=history,
        node=data_fixture.create_automation_node(user=user, workflow=workflow),
        status=HistoryStatusChoices.WAITING,
    )
    data_fixture.create_automation_node_history(
        workflow_history=history,
        node=data_fixture.create_automation_node(user=user, workflow=workflow),
        status=HistoryStatusChoices.STARTED,
    )

    finalized = AutomationHistoryHandler().cancel_waiting_nodes(history)

    assert finalized is False
    # The waiting node is still stopped: nothing is going to resume it.
    waiting_node_history.refresh_from_db()
    assert waiting_node_history.status == HistoryStatusChoices.CANCELLED

    history.refresh_from_db()
    assert history.status == HistoryStatusChoices.STARTED
    assert history.completed_on is None


@pytest.mark.django_db
def test_cancel_waiting_nodes_without_a_waiting_node(data_fixture):
    """The run is dispatching: the cancellation stays cooperative."""

    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    history = data_fixture.create_automation_workflow_history(
        workflow=workflow,
        status=HistoryStatusChoices.STARTED,
        cancellation_requested_by=user,
        cancellation_requested_on=timezone.now(),
    )
    node_history = data_fixture.create_automation_node_history(
        workflow_history=history,
        node=workflow.get_trigger(),
        status=HistoryStatusChoices.STARTED,
    )

    finalized = AutomationHistoryHandler().cancel_waiting_nodes(history)

    assert finalized is False
    node_history.refresh_from_db()
    assert node_history.status == HistoryStatusChoices.STARTED

    history.refresh_from_db()
    assert history.status == HistoryStatusChoices.STARTED


@pytest.mark.django_db
def test_cancel_waiting_nodes_leaves_a_claimed_node_alone(data_fixture):
    """
    The resume task claimed the node between our read and our write: it is
    resuming the node now and finalizes the run itself.
    """

    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    history = data_fixture.create_automation_workflow_history(
        workflow=workflow,
        status=HistoryStatusChoices.STARTED,
        cancellation_requested_by=user,
        cancellation_requested_on=timezone.now(),
    )
    node_history = data_fixture.create_automation_node_history(
        workflow_history=history,
        node=workflow.get_trigger(),
        status=HistoryStatusChoices.WAITING,
    )

    with patch.object(QuerySet, "update", return_value=0):
        finalized = AutomationHistoryHandler().cancel_waiting_nodes(history)

    assert finalized is False
    node_history.refresh_from_db()
    assert node_history.status == HistoryStatusChoices.WAITING

    history.refresh_from_db()
    assert history.status == HistoryStatusChoices.STARTED


@pytest.mark.django_db
@patch(f"{HANDLER_PATH}.automation_node_dispatch_cancelled")
def test_cancel_waiting_nodes_sends_the_cancelled_signal(mock_signal, data_fixture):
    """
    The readers of a run that is still shown as in progress refetch its node
    rows on the signal.
    """

    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    history = data_fixture.create_automation_workflow_history(
        workflow=workflow,
        status=HistoryStatusChoices.STARTED,
        cancellation_requested_by=user,
        cancellation_requested_on=timezone.now(),
    )
    node = data_fixture.create_automation_node(user=user, workflow=workflow)
    node_history = data_fixture.create_automation_node_history(
        workflow_history=history, node=node, status=HistoryStatusChoices.WAITING
    )

    handler = AutomationHistoryHandler()
    handler.cancel_waiting_nodes(history)

    mock_signal.send.assert_called_once()
    assert mock_signal.send.call_args.args == (handler,)
    kwargs = mock_signal.send.call_args.kwargs
    assert kwargs["node"].id == node.id
    assert kwargs["node_history"].id == node_history.id
    # The receivers see the stopped row, not the `waiting` one it was read as.
    assert kwargs["node_history"].status == HistoryStatusChoices.CANCELLED
    assert kwargs["node_history"].workflow_history is history


@pytest.mark.django_db
def test_finalize_workflow_history_cancellation(data_fixture):
    user = data_fixture.create_user(first_name="Ada")
    workflow = data_fixture.create_automation_workflow(user=user)
    history = data_fixture.create_automation_workflow_history(
        workflow=workflow,
        status=HistoryStatusChoices.STARTED,
        cancellation_requested_by=user,
        cancellation_requested_on=timezone.now(),
    )

    with freeze_time("2026-08-18 12:00:00"):
        finalized = AutomationHistoryHandler().finalize_workflow_history_cancellation(
            history
        )

    assert finalized is True

    history.refresh_from_db()
    assert history.status == HistoryStatusChoices.CANCELLED
    assert history.message == f"Cancelled by Ada ({user.id})."
    assert history.completed_on.isoformat() == "2026-08-18T12:00:00+00:00"


@pytest.mark.django_db
def test_finalize_workflow_history_cancellation_without_requester(data_fixture):
    """
    The requester is `SET_NULL` so it can be gone if the account was deleted.
    """

    workflow = data_fixture.create_automation_workflow()
    history = data_fixture.create_automation_workflow_history(
        workflow=workflow,
        status=HistoryStatusChoices.STARTED,
        cancellation_requested_by=None,
        cancellation_requested_on=timezone.now(),
    )

    finalized = AutomationHistoryHandler().finalize_workflow_history_cancellation(
        history
    )

    assert finalized is True

    history.refresh_from_db()
    assert history.status == HistoryStatusChoices.CANCELLED
    assert history.message == "Cancelled."
    assert history.completed_on is not None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "status",
    [
        HistoryStatusChoices.SUCCESS,
        HistoryStatusChoices.ERROR,
        HistoryStatusChoices.CANCELLED,
    ],
)
def test_finalize_workflow_history_cancellation_already_resolved(data_fixture, status):
    """
    Finalizing is idempotent and never overwrites a run that resolved in the
    meantime, e.g. by the timeout sweep or the dispatch-done handler.
    """

    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)
    completed_on = timezone.now()
    history = data_fixture.create_automation_workflow_history(
        workflow=workflow,
        status=status,
        message="original message",
        completed_on=completed_on,
        cancellation_requested_by=user,
        cancellation_requested_on=timezone.now(),
    )

    finalized = AutomationHistoryHandler().finalize_workflow_history_cancellation(
        history
    )

    assert finalized is False

    history.refresh_from_db()
    assert history.status == status
    assert history.message == "original message"
    assert history.completed_on == completed_on


@pytest.mark.django_db
def test_get_node_history(data_fixture):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    trigger = workflow.get_trigger()
    workflow_history = data_fixture.create_automation_workflow_history(
        user=user,
        workflow=workflow,
    )
    node_history = data_fixture.create_automation_node_history(
        user=user,
        workflow_history=workflow_history,
        node=trigger,
    )

    result = AutomationHistoryHandler().get_node_history(
        node_history_id=node_history.id
    )

    assert result == node_history


@pytest.mark.django_db
def test_get_node_history_does_not_exist():
    with pytest.raises(AutomationNodeHistoryDoesNotExist) as e:
        AutomationHistoryHandler().get_node_history(node_history_id=100)

    assert str(e.value) == "The automation node history 100 does not exist."


@pytest.mark.django_db
def test_get_node_history_respects_base_queryset(data_fixture):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    trigger = workflow.get_trigger()
    workflow_history = data_fixture.create_automation_workflow_history(
        user=user,
        workflow=workflow,
    )

    node_history = data_fixture.create_automation_node_history(
        user=user,
        workflow_history=workflow_history,
        node=trigger,
    )

    with pytest.raises(AutomationNodeHistoryDoesNotExist):
        AutomationHistoryHandler().get_node_history(
            node_history_id=node_history.id,
            base_queryset=AutomationNodeHistory.objects.exclude(id=node_history.id),
        )


@pytest.mark.django_db
def test_get_node_histories_returns_empty_when_no_histories(data_fixture):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    workflow_history = data_fixture.create_automation_workflow_history(
        user=user,
        workflow=workflow,
    )

    result = AutomationHistoryHandler().get_node_histories(workflow_history)

    assert list(result) == []


@pytest.mark.django_db
def test_get_node_histories_filters_by_workflow_history(data_fixture):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    trigger = workflow.get_trigger()
    workflow_history = data_fixture.create_automation_workflow_history(
        user=user,
        workflow=workflow,
    )
    other_workflow_history = data_fixture.create_automation_workflow_history(
        user=user,
        workflow=workflow,
    )

    node_history = data_fixture.create_automation_node_history(
        user=user,
        workflow_history=workflow_history,
        node=trigger,
    )
    data_fixture.create_automation_node_history(
        user=user,
        workflow_history=other_workflow_history,
        node=trigger,
    )

    result = AutomationHistoryHandler().get_node_histories(workflow_history)

    assert list(result) == [node_history]


@pytest.mark.django_db
def test_get_node_histories_ordering(data_fixture):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    trigger = workflow.get_trigger()
    workflow_history = data_fixture.create_automation_workflow_history(
        user=user,
        workflow=workflow,
    )

    earlier = timezone.now()
    later = earlier + timezone.timedelta(seconds=10)

    node_history_2 = data_fixture.create_automation_node_history(
        user=user,
        workflow_history=workflow_history,
        node=trigger,
        started_on=later,
    )
    node_history_1 = data_fixture.create_automation_node_history(
        user=user,
        workflow_history=workflow_history,
        node=trigger,
        started_on=earlier,
    )
    node_history_3 = data_fixture.create_automation_node_history(
        user=user,
        workflow_history=workflow_history,
        node=trigger,
        started_on=later,
    )

    result = AutomationHistoryHandler().get_node_histories(workflow_history)

    assert list(result) == [node_history_1, node_history_2, node_history_3]


@pytest.mark.django_db
def test_get_node_histories_prefetches_node_results(
    data_fixture, django_assert_num_queries
):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    trigger = workflow.get_trigger()
    workflow_history = data_fixture.create_automation_workflow_history(
        user=user,
        workflow=workflow,
    )
    node_history = data_fixture.create_automation_node_history(
        user=user,
        workflow_history=workflow_history,
        node=trigger,
    )
    node_result = data_fixture.create_automation_node_result(
        node_history=node_history,
    )

    result = list(AutomationHistoryHandler().get_node_histories(workflow_history))

    with django_assert_num_queries(0):
        result = list(result[0].node_results.all())

    assert result == [node_result]


@pytest.mark.django_db
def test_get_node_history_result(data_fixture):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    trigger = workflow.get_trigger()
    workflow_history = data_fixture.create_automation_workflow_history(
        user=user,
        workflow=workflow,
    )
    node_history = data_fixture.create_automation_node_history(
        user=user,
        workflow_history=workflow_history,
        node=trigger,
    )
    node_result = data_fixture.create_automation_node_result(
        node_history=node_history,
        result={"foo": "bar"},
    )

    result = AutomationHistoryHandler().get_node_history_result(node_history)

    assert result == node_result
    assert result.result == {"foo": "bar"}


@pytest.mark.django_db
def test_get_node_result_returns_latest_pass_when_node_loops(data_fixture):
    """
    When a node is dispatched multiple times in a single run (e.g. a "Go to node"
    jump loops back to it), several results share the same iteration_path. Reading
    the previous result should return the most recent pass rather than raising
    MultipleObjectsReturned.
    """

    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    trigger = workflow.get_trigger()
    workflow_history = data_fixture.create_automation_workflow_history(
        user=user,
        workflow=workflow,
    )

    earlier = timezone.now()
    later = earlier + timezone.timedelta(seconds=10)

    first_history = data_fixture.create_automation_node_history(
        user=user,
        workflow_history=workflow_history,
        node=trigger,
        started_on=earlier,
    )
    data_fixture.create_automation_node_result(
        node_history=first_history,
        iteration_path="",
        result={"pass": 1},
    )

    latest_history = data_fixture.create_automation_node_history(
        user=user,
        workflow_history=workflow_history,
        node=trigger,
        started_on=later,
    )
    data_fixture.create_automation_node_result(
        node_history=latest_history,
        iteration_path="",
        result={"pass": 2},
    )

    result = AutomationHistoryHandler().get_node_result(workflow_history, trigger, "")

    assert result == {"pass": 2}


@pytest.mark.django_db
def test_get_destination_labels(data_fixture):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    trigger = workflow.get_trigger()
    destination = data_fixture.create_local_baserow_create_row_action_node(
        workflow=workflow, reference_node=trigger, label="destination node"
    )
    goto_node = data_fixture.create_core_goto_action_node(
        workflow=workflow, reference_node=destination
    )
    goto_node.service.specific.destination_service = destination.service
    goto_node.service.specific.save()

    workflow_history = data_fixture.create_automation_workflow_history(
        user=user, workflow=workflow
    )
    goto_history = data_fixture.create_automation_node_history(
        user=user, workflow_history=workflow_history, node=goto_node
    )
    # A non-goto entry should be ignored.
    trigger_history = data_fixture.create_automation_node_history(
        user=user, workflow_history=workflow_history, node=trigger
    )

    labels = AutomationHistoryHandler().get_destination_labels(
        [goto_history, trigger_history]
    )

    assert labels == {
        goto_history.id: {
            "id": destination.id,
            "type": destination.get_type().type,
            "label": "destination node",
        }
    }


@pytest.mark.django_db
def test_get_destination_labels_without_custom_label(data_fixture):
    """
    When the destination node has no custom label, the returned label is empty but
    the node type is still provided so the frontend can show a generic name.
    """

    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    trigger = workflow.get_trigger()
    destination = data_fixture.create_local_baserow_create_row_action_node(
        workflow=workflow, reference_node=trigger
    )
    goto_node = data_fixture.create_core_goto_action_node(
        workflow=workflow, reference_node=destination
    )
    goto_node.service.specific.destination_service = destination.service
    goto_node.service.specific.save()

    workflow_history = data_fixture.create_automation_workflow_history(
        user=user, workflow=workflow
    )
    goto_history = data_fixture.create_automation_node_history(
        user=user, workflow_history=workflow_history, node=goto_node
    )

    labels = AutomationHistoryHandler().get_destination_labels([goto_history])

    assert destination.label == ""
    assert labels == {
        goto_history.id: {
            "id": destination.id,
            "type": destination.get_type().type,
            "label": "",
        }
    }


@pytest.mark.django_db
def test_get_destination_labels_query_count_does_not_grow_with_loops(data_fixture):
    """
    A "Go to node" that loops writes one history entry per pass. Resolving a
    destination costs several queries, so they must be resolved once per node
    rather than once per pass, otherwise a long loop causes an N+1.
    """

    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    trigger = workflow.get_trigger()
    destination = data_fixture.create_local_baserow_create_row_action_node(
        workflow=workflow, reference_node=trigger, label="destination node"
    )
    goto_node = data_fixture.create_core_goto_action_node(
        workflow=workflow, reference_node=destination
    )
    goto_node.service.specific.destination_service = destination.service
    goto_node.service.specific.save()

    service = AutomationHistoryService()

    def count_queries_for(passes):
        workflow_history = data_fixture.create_automation_workflow_history(
            user=user, workflow=workflow
        )
        for _ in range(passes):
            data_fixture.create_automation_node_history(
                user=user, workflow_history=workflow_history, node=goto_node
            )
            data_fixture.create_automation_node_history(
                user=user, workflow_history=workflow_history, node=destination
            )
        # Fetched the same way the API view does, so the node histories carry
        # non-specific nodes.
        node_histories = service.get_node_histories(user, workflow_history.id)
        with CaptureQueriesContext(connection) as captured:
            labels = AutomationHistoryHandler().get_destination_labels(node_histories)
        assert len(labels) == passes
        return len(captured.captured_queries)

    # Warm the content type cache so it doesn't skew the first measurement.
    count_queries_for(1)

    assert count_queries_for(1) == count_queries_for(10)


@pytest.mark.django_db
def test_get_node_history_result_does_not_exist(data_fixture):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    trigger = workflow.get_trigger()
    workflow_history = data_fixture.create_automation_workflow_history(
        user=user,
        workflow=workflow,
    )
    node_history = data_fixture.create_automation_node_history(
        user=user,
        workflow_history=workflow_history,
        node=trigger,
    )

    with pytest.raises(AutomationWorkflowHistoryNodeResultDoesNotExist):
        AutomationHistoryHandler().get_node_history_result(node_history)


@pytest.mark.django_db
def test_get_edge_labels_returns_empty_dict():
    assert AutomationHistoryHandler().get_edge_labels([]) == {}


@pytest.mark.django_db
def test_get_edge_labels_returns_expected_data(data_fixture):
    user, _ = data_fixture.create_user_and_token()
    workflow = data_fixture.create_automation_workflow(user=user)
    trigger = workflow.get_trigger()
    workflow_history = data_fixture.create_automation_workflow_history(
        user=user,
        workflow=workflow,
    )

    node_history_1 = data_fixture.create_automation_node_history(
        user=user,
        workflow_history=workflow_history,
        node=trigger,
    )
    data_fixture.create_automation_node_result(
        node_history=node_history_1,
        result={"edge": {"label": "foo label"}},
    )

    node_history_2 = data_fixture.create_automation_node_history(
        user=user,
        workflow_history=workflow_history,
        node=trigger,
    )
    data_fixture.create_automation_node_result(
        node_history=node_history_2,
        result={"edge": {"label": "bar label"}},
    )

    result = AutomationHistoryHandler().get_edge_labels(
        [node_history_1, node_history_2]
    )

    assert result == {
        node_history_1.id: "foo label",
        node_history_2.id: "bar label",
    }


@pytest.mark.django_db
def test_create_workflow_history_records_who_triggered_it(data_fixture):
    user = data_fixture.create_user()
    workflow = data_fixture.create_automation_workflow(user=user)

    history = AutomationHistoryHandler().create_workflow_history(
        original_workflow=workflow,
        workflow=workflow,
        started_on=timezone.now(),
        is_test_run=False,
        triggered_by=user,
    )

    history.refresh_from_db()
    assert history.triggered_by_id == user.id
    assert history.triggered_by_type == "auth.User"
    assert history.triggered_by_name == user.first_name


@pytest.mark.django_db
def test_create_workflow_history_records_identity_who_triggered_it(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    identity = data_fixture.create_identity(
        workspace=workflow.automation.workspace,
        name="Workflow identity",
    )

    history = AutomationHistoryHandler().create_workflow_history(
        original_workflow=workflow,
        workflow=workflow,
        started_on=timezone.now(),
        is_test_run=False,
        triggered_by=identity,
    )

    assert history.triggered_by_id == identity.id
    assert history.triggered_by_type == "auth.User"
    assert history.triggered_by_name == identity.first_name
    identity.delete()
    history.refresh_from_db()
    assert history.triggered_by_user_type == "identity"
    assert history.triggered_by_name == "Workflow identity"


@pytest.mark.django_db
def test_create_workflow_history_defaults_to_nobody(data_fixture):
    workflow = data_fixture.create_automation_workflow()

    history = AutomationHistoryHandler().create_workflow_history(
        original_workflow=workflow,
        workflow=workflow,
        started_on=timezone.now(),
        is_test_run=False,
    )

    assert history.triggered_by_id is None
    assert history.triggered_by_name == ""


@pytest.mark.django_db
def test_deleting_the_user_keeps_who_started_the_run(data_fixture):
    user = data_fixture.create_user(first_name="Ada")
    workflow = data_fixture.create_automation_workflow()

    history = AutomationHistoryHandler().create_workflow_history(
        original_workflow=workflow,
        workflow=workflow,
        started_on=timezone.now(),
        is_test_run=False,
        triggered_by=user,
    )
    user_id = user.id
    user.delete()

    history.refresh_from_db()
    assert history.triggered_by_id == user_id
    assert history.triggered_by_name == "Ada"


def _create_run_with_children(
    data_fixture,
    workflow,
    started_on=None,
    status=HistoryStatusChoices.SUCCESS,
    with_response=True,
):
    run = data_fixture.create_automation_workflow_history(
        workflow=workflow,
        started_on=started_on or timezone.now(),
        status=status,
        event_payload={"body": "x" * 100},
    )
    node_history = data_fixture.create_automation_node_history(
        workflow_history=run,
        node=workflow.get_trigger(),
        status=HistoryStatusChoices.SUCCESS,
    )
    data_fixture.create_automation_node_result(
        node_history=node_history, result={"v": 1}
    )
    if with_response:
        AutomationHistoryHandler().create_workflow_history_response(
            run, status_code=200
        )
    return run


def _rows_of_runs(run_ids):
    return {
        "runs": AutomationWorkflowHistory.objects.filter(id__in=run_ids).count(),
        "node_histories": AutomationNodeHistory.objects.filter(
            workflow_history_id__in=run_ids
        ).count(),
        "node_results": AutomationNodeResult.objects.filter(
            node_history__workflow_history_id__in=run_ids
        ).count(),
        "responses": AutomationWorkflowHistoryResponse.objects.filter(
            workflow_history_id__in=run_ids
        ).count(),
    }


@pytest.mark.django_db
def test_delete_workflow_histories_deletes_the_runs_with_their_children(
    data_fixture,
):
    workflow = data_fixture.create_automation_workflow()
    run_1, run_2, kept_run = [
        _create_run_with_children(data_fixture, workflow) for _ in range(3)
    ]

    with CaptureQueriesContext(connection) as ctx:
        deleted = AutomationHistoryHandler().delete_workflow_histories(
            [run_1.id, run_2.id]
        )

    assert deleted == 2
    assert _rows_of_runs([run_1.id, run_2.id]) == {
        "runs": 0,
        "node_histories": 0,
        "node_results": 0,
        "responses": 0,
    }
    assert _rows_of_runs([kept_run.id]) == {
        "runs": 1,
        "node_histories": 1,
        "node_results": 1,
        "responses": 1,
    }
    assert [
        q["sql"]
        for q in ctx.captured_queries
        if '"automation_automationworkflowhistory"."event_payload"' in q["sql"]
    ] == []


@pytest.mark.django_db
def test_delete_workflow_histories_with_no_id_runs_no_query():
    with CaptureQueriesContext(connection) as ctx:
        deleted = AutomationHistoryHandler().delete_workflow_histories([])

    assert deleted == 0
    assert len(ctx.captured_queries) == 0


@pytest.mark.django_db
def test_delete_entries_older_than_deletes_old_finished_runs_in_batches(
    data_fixture,
):
    workflow = data_fixture.create_automation_workflow()
    old = timezone.now() - timedelta(days=60)
    old_runs = [
        _create_run_with_children(
            data_fixture,
            workflow,
            started_on=old - timedelta(minutes=i),
            with_response=i == 0,
        )
        for i in range(5)
    ]
    started_run = _create_run_with_children(
        data_fixture,
        workflow,
        started_on=old,
        status=HistoryStatusChoices.STARTED,
        with_response=False,
    )
    recent_run = _create_run_with_children(data_fixture, workflow)

    deleted = AutomationHistoryHandler().delete_entries_older_than(
        timezone.now() - timedelta(days=30), batch_size=2
    )

    assert deleted == (5, False)
    assert _rows_of_runs([run.id for run in old_runs]) == {
        "runs": 0,
        "node_histories": 0,
        "node_results": 0,
        "responses": 0,
    }
    assert _rows_of_runs([started_run.id]) == {
        "runs": 1,
        "node_histories": 1,
        "node_results": 1,
        "responses": 0,
    }
    assert _rows_of_runs([recent_run.id]) == {
        "runs": 1,
        "node_histories": 1,
        "node_results": 1,
        "responses": 1,
    }


@pytest.mark.django_db
def test_delete_entries_over_max_count_deletes_the_runs_over_the_limit_in_batches(
    data_fixture,
):
    now = timezone.now()
    workflow = data_fixture.create_automation_workflow()
    runs = [
        _create_run_with_children(
            data_fixture, workflow, started_on=now - timedelta(days=days)
        )
        for days in range(3, 13)
    ]
    other_workflow = data_fixture.create_automation_workflow()
    other_runs = [
        _create_run_with_children(
            data_fixture, other_workflow, started_on=now - timedelta(days=5)
        )
        for _ in range(2)
    ]

    deleted = AutomationHistoryHandler().delete_entries_over_max_count(
        3, now - timedelta(days=2), batch_size=2
    )

    assert deleted == (7, False)
    kept_runs, deleted_runs = runs[:3], runs[3:]
    assert set(
        AutomationWorkflowHistory.objects.filter(
            original_workflow=workflow
        ).values_list("id", flat=True)
    ) == {run.id for run in kept_runs}
    assert _rows_of_runs([run.id for run in deleted_runs]) == {
        "runs": 0,
        "node_histories": 0,
        "node_results": 0,
        "responses": 0,
    }
    assert _rows_of_runs([run.id for run in kept_runs + other_runs]) == {
        "runs": 5,
        "node_histories": 5,
        "node_results": 5,
        "responses": 5,
    }


@pytest.mark.django_db
def test_delete_entries_over_max_count_keeps_the_runs_newer_than_the_cutoff(
    data_fixture,
):
    now = timezone.now()
    workflow = data_fixture.create_automation_workflow()
    recent_runs = [
        _create_run_with_children(
            data_fixture, workflow, started_on=now - timedelta(hours=hours)
        )
        for hours in range(1, 6)
    ]
    old_runs = [
        _create_run_with_children(
            data_fixture, workflow, started_on=now - timedelta(days=5, minutes=i)
        )
        for i in range(4)
    ]

    deleted = AutomationHistoryHandler().delete_entries_over_max_count(
        2, now - timedelta(days=2), batch_size=2
    )

    assert deleted == (4, False)
    assert set(
        AutomationWorkflowHistory.objects.filter(
            original_workflow=workflow
        ).values_list("id", flat=True)
    ) == {run.id for run in recent_runs}
    assert _rows_of_runs([run.id for run in old_runs])["runs"] == 0


@pytest.mark.django_db
def test_delete_entries_over_max_count_never_deletes_started_runs(data_fixture):
    now = timezone.now()
    workflow = data_fixture.create_automation_workflow()
    started_runs = [
        _create_run_with_children(
            data_fixture,
            workflow,
            started_on=now - timedelta(days=10, minutes=i),
            status=HistoryStatusChoices.STARTED,
            with_response=False,
        )
        for i in range(3)
    ]
    finished_runs = [
        _create_run_with_children(
            data_fixture, workflow, started_on=now - timedelta(days=days)
        )
        for days in range(1, 6)
    ]

    deleted = AutomationHistoryHandler().delete_entries_over_max_count(
        2, now, batch_size=2
    )

    assert deleted == (3, False)
    assert set(
        AutomationWorkflowHistory.objects.filter(
            original_workflow=workflow
        ).values_list("id", flat=True)
    ) == {run.id for run in started_runs + finished_runs[:2]}


@pytest.mark.django_db
def test_delete_entries_older_than_stops_on_the_time_limit(data_fixture):
    workflow = data_fixture.create_automation_workflow()
    old = timezone.now() - timedelta(days=60)
    runs = [
        _create_run_with_children(
            data_fixture,
            workflow,
            started_on=old - timedelta(minutes=i),
            with_response=False,
        )
        for i in range(5)
    ]
    run_ids = [run.id for run in runs]
    cutoff = timezone.now() - timedelta(days=30)

    assert AutomationHistoryHandler().delete_entries_older_than(
        cutoff, batch_size=2, time_limit=0
    ) == (2, True)
    assert _rows_of_runs(run_ids) == {
        "runs": 3,
        "node_histories": 3,
        "node_results": 3,
        "responses": 0,
    }

    assert AutomationHistoryHandler().delete_entries_older_than(
        cutoff, batch_size=2
    ) == (3, False)
    assert _rows_of_runs(run_ids)["runs"] == 0


@pytest.mark.django_db
def test_delete_entries_over_max_count_stops_on_the_time_limit(data_fixture):
    now = timezone.now()
    # Created first, so it is the first candidate, but it has nothing eligible:
    # it must not end the pass before a batch was deleted.
    workflow_a = data_fixture.create_automation_workflow()
    for hours in range(1, 5):
        _create_run_with_children(
            data_fixture,
            workflow_a,
            started_on=now - timedelta(hours=hours),
            with_response=False,
        )
    workflow_b = data_fixture.create_automation_workflow()
    for days in range(3, 9):
        _create_run_with_children(
            data_fixture,
            workflow_b,
            started_on=now - timedelta(days=days),
            with_response=False,
        )

    assert AutomationHistoryHandler().delete_entries_over_max_count(
        2, now - timedelta(days=2), batch_size=2, time_limit=0
    ) == (2, True)
    assert (
        AutomationWorkflowHistory.objects.filter(original_workflow=workflow_a).count()
        == 4
    )
    assert (
        AutomationWorkflowHistory.objects.filter(original_workflow=workflow_b).count()
        == 4
    )


@pytest.mark.django_db
def test_delete_entries_over_max_count_stops_on_the_time_limit_between_workflows(
    data_fixture,
):
    now = timezone.now()
    # Each workflow has fewer eligible runs than a batch, so the time limit can
    # only be checked between two workflows.
    workflows = [data_fixture.create_automation_workflow() for _ in range(2)]
    for workflow in workflows:
        for days in range(3, 8):
            _create_run_with_children(
                data_fixture,
                workflow,
                started_on=now - timedelta(days=days),
                with_response=False,
            )

    def runs_left():
        return [
            AutomationWorkflowHistory.objects.filter(original_workflow=workflow).count()
            for workflow in workflows
        ]

    assert AutomationHistoryHandler().delete_entries_over_max_count(
        2, now - timedelta(days=2), batch_size=10, time_limit=0
    ) == (3, True)
    assert runs_left() == [2, 5]

    # The second workflow is now the last candidate: nothing is left after it,
    # so the pass doesn't report that it stopped.
    assert AutomationHistoryHandler().delete_entries_over_max_count(
        2, now - timedelta(days=2), batch_size=10, time_limit=0
    ) == (3, False)
    assert runs_left() == [2, 2]


def _create_runs_with_node_histories(
    data_fixture, run_count, node_histories_per_run, started_on=None
):
    workflow = data_fixture.create_automation_workflow()
    node = workflow.get_trigger()
    started_on = started_on or timezone.now()
    runs = AutomationWorkflowHistory.objects.bulk_create(
        [
            AutomationWorkflowHistory(
                workflow=workflow,
                original_workflow=workflow,
                started_on=started_on - timedelta(minutes=index),
                status=HistoryStatusChoices.SUCCESS,
            )
            for index in range(run_count)
        ]
    )
    node_histories = AutomationNodeHistory.objects.bulk_create(
        [
            AutomationNodeHistory(
                workflow_history=run,
                node=node,
                started_on=run.started_on,
                status=HistoryStatusChoices.SUCCESS,
                iteration_path=str(index),
            )
            for run in runs
            for index in range(node_histories_per_run)
        ]
    )
    AutomationNodeResult.objects.bulk_create(
        [
            AutomationNodeResult(
                node_history=node_history,
                iteration_path=node_history.iteration_path,
                result={"v": 1},
            )
            for node_history in node_histories
        ]
    )
    return [run.id for run in runs]


@pytest.mark.django_db
def test_delete_workflow_histories_queries_do_not_grow_with_the_node_histories(
    data_fixture,
):
    handler = AutomationHistoryHandler()

    small_run_ids = _create_runs_with_node_histories(data_fixture, 2, 1)
    with CaptureQueriesContext(connection) as small:
        assert handler.delete_workflow_histories(small_run_ids) == 2

    # A run of a workflow that iterates has one node history per node and per
    # iteration.
    large_run_ids = _create_runs_with_node_histories(data_fixture, 2, 250)
    with CaptureQueriesContext(connection) as large:
        assert handler.delete_workflow_histories(large_run_ids) == 2

    assert _rows_of_runs(small_run_ids + large_run_ids) == {
        "runs": 0,
        "node_histories": 0,
        "node_results": 0,
        "responses": 0,
    }
    assert len(large.captured_queries) == len(small.captured_queries)
    # No row is loaded to be deleted.
    assert [
        q["sql"] for q in large.captured_queries if q["sql"].startswith("SELECT")
    ] == []


@pytest.mark.django_db
def test_delete_workflow_histories_knows_every_relation_to_the_history_models():
    expected_relations = {
        AutomationWorkflowHistory: {
            (AutomationNodeHistory, "workflow_history"),
            (AutomationWorkflowHistoryResponse, "workflow_history"),
        },
        AutomationNodeHistory: {(AutomationNodeResult, "node_history")},
        AutomationNodeResult: set(),
        AutomationWorkflowHistoryResponse: set(),
    }

    for model, expected in expected_relations.items():
        relations = {
            (relation.related_model, relation.field.name)
            for relation in model._meta.related_objects
        }
        assert relations == expected, (
            f"The relations to {model.__name__} changed. "
            "`AutomationHistoryHandler.delete_workflow_histories` deletes its rows "
            "without Django's delete collector, so update it to handle the rows "
            "of the new relation, then update this test."
        )
        for signal in (pre_delete, post_delete):
            assert not signal.has_listeners(model), (
                f"{model.__name__} has a delete signal receiver. "
                "`AutomationHistoryHandler.delete_workflow_histories` deletes its "
                "rows without sending delete signals, so update it, then update "
                "this test."
            )


@pytest.mark.django_db
def test_delete_entries_older_than_deletes_many_node_histories_in_batches(
    data_fixture,
):
    old = timezone.now() - timedelta(days=60)
    old_run_ids = _create_runs_with_node_histories(data_fixture, 3, 5, started_on=old)
    recent_run_ids = _create_runs_with_node_histories(data_fixture, 1, 5)

    with CaptureQueriesContext(connection) as ctx:
        deleted = AutomationHistoryHandler().delete_entries_older_than(
            timezone.now() - timedelta(days=30),
            batch_size=2,
            node_history_batch_size=4,
        )

    assert deleted == (3, False)
    assert _rows_of_runs(old_run_ids) == {
        "runs": 0,
        "node_histories": 0,
        "node_results": 0,
        "responses": 0,
    }
    assert _rows_of_runs(recent_run_ids) == {
        "runs": 1,
        "node_histories": 5,
        "node_results": 5,
        "responses": 0,
    }
    # The first two runs have 10 node histories: 8 are deleted 4 at a time and
    # the last 2 with the runs. The third run has 5: 4, then 1 with the run.
    assert [
        len(q["sql"].split(","))
        for q in ctx.captured_queries
        if q["sql"].startswith(
            'DELETE FROM "automation_automationnodehistory" '
            'WHERE "automation_automationnodehistory"."id" IN'
        )
    ] == [4, 4, 4]


@pytest.mark.django_db
def test_delete_entries_older_than_stops_on_the_time_limit_within_a_batch(
    data_fixture,
):
    old = timezone.now() - timedelta(days=60)
    run_ids = _create_runs_with_node_histories(data_fixture, 2, 5, started_on=old)
    cutoff = timezone.now() - timedelta(days=30)

    # The time limit is used up before the node histories of the first batch of
    # runs are all deleted: the call ends without an error and keeps the runs.
    assert AutomationHistoryHandler().delete_entries_older_than(
        cutoff, batch_size=2, time_limit=0, node_history_batch_size=4
    ) == (0, True)
    assert _rows_of_runs(run_ids) == {
        "runs": 2,
        "node_histories": 6,
        "node_results": 6,
        "responses": 0,
    }

    assert AutomationHistoryHandler().delete_entries_older_than(
        cutoff, batch_size=2, node_history_batch_size=4
    ) == (2, False)
    assert _rows_of_runs(run_ids) == {
        "runs": 0,
        "node_histories": 0,
        "node_results": 0,
        "responses": 0,
    }


@pytest.mark.django_db
def test_delete_entries_over_max_count_stops_on_the_time_limit_within_a_batch(
    data_fixture,
):
    now = timezone.now()
    run_ids = _create_runs_with_node_histories(
        data_fixture, 4, 5, started_on=now - timedelta(days=5)
    )

    # The 2 runs over the limit have 10 node histories.
    assert AutomationHistoryHandler().delete_entries_over_max_count(
        2, now, batch_size=2, time_limit=0, node_history_batch_size=4
    ) == (0, True)
    assert _rows_of_runs(run_ids) == {
        "runs": 4,
        "node_histories": 16,
        "node_results": 16,
        "responses": 0,
    }
    assert _rows_of_runs(run_ids[:2]) == {
        "runs": 2,
        "node_histories": 10,
        "node_results": 10,
        "responses": 0,
    }


@pytest.mark.django_db(transaction=True)
def test_delete_entries_older_than_killed_within_a_batch_keeps_what_it_deleted(
    data_fixture,
):
    old = timezone.now() - timedelta(days=60)
    run_ids = _create_runs_with_node_histories(data_fixture, 2, 6, started_on=old)
    cutoff = timezone.now() - timedelta(days=30)

    deletes_on_node_histories = []

    def kill_on_second_node_history_delete(execute, sql, params, many, context):
        if sql.lstrip().startswith('DELETE FROM "automation_automationnodehistory" '):
            deletes_on_node_histories.append(sql)
            if len(deletes_on_node_histories) == 2:
                # What Celery raises in the worker when the soft time limit hits.
                raise SoftTimeLimitExceeded()
        return execute(sql, params, many, context)

    with connection.execute_wrapper(kill_on_second_node_history_delete):
        with pytest.raises(SoftTimeLimitExceeded):
            AutomationHistoryHandler().delete_entries_older_than(
                cutoff, batch_size=2, node_history_batch_size=4
            )

    # The first 4 node histories were committed before the next 4 were stopped,
    # so the next pass doesn't start this batch of runs over.
    assert _rows_of_runs(run_ids) == {
        "runs": 2,
        "node_histories": 8,
        "node_results": 8,
        "responses": 0,
    }

    assert AutomationHistoryHandler().delete_entries_older_than(
        cutoff, batch_size=2, node_history_batch_size=4
    ) == (2, False)
    assert _rows_of_runs(run_ids) == {
        "runs": 0,
        "node_histories": 0,
        "node_results": 0,
        "responses": 0,
    }
