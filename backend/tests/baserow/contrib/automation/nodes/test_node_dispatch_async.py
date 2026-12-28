import time
from types import SimpleNamespace
from unittest.mock import ANY, patch

from django.db import DataError, connection
from django.test.utils import override_settings
from django.utils import timezone

import pytest
from celery.canvas import Signature
from celery.exceptions import SoftTimeLimitExceeded, TimeLimitExceeded
from loguru import logger

from baserow.config.celery import clear_local
from baserow.contrib.automation.history.constants import HistoryStatusChoices
from baserow.contrib.automation.history.handler import AutomationHistoryHandler
from baserow.contrib.automation.history.models import (
    AutomationNodeHistory,
    AutomationNodeResult,
    AutomationWorkflowHistory,
)
from baserow.contrib.automation.nodes.constants import (
    AUTOMATION_NODE_MAX_RETRIES,
    AUTOMATION_NODE_RETRY_COUNTDOWNS,
)
from baserow.contrib.automation.nodes.handler import AutomationNodeHandler
from baserow.contrib.automation.nodes.tasks import (
    dispatch_node_celery_task,
    resume_deferred_node_celery_task,
)
from baserow.contrib.automation.nodes.types import NodeDispatchRetry
from baserow.contrib.automation.workflows.tasks import handle_workflow_dispatch_done
from baserow.core.services.exceptions import (
    RuntimeDispatchException,
    ServiceImproperlyConfiguredDispatchException,
    UnexpectedDispatchException,
)
from baserow.core.services.types import DispatchResult
from baserow.test_utils.helpers import AnyInt, AnyStr

TRIGGER_NODE_TYPE_PATH = (
    "baserow.contrib.automation.nodes.node_types.LocalBaserowRowsCreatedTriggerNodeType"
)
HTTP_NODE_TYPE_PATH = (
    "baserow.contrib.automation.nodes.node_types.CoreHTTPRequestActionNodeType"
)
NODE_HANDLER_PATH = "baserow.contrib.automation.nodes.handler"
UPSERT_ROW_SERVICE_TYPE_PATH = (
    "baserow.contrib.integrations.local_baserow.service_types"
    ".LocalBaserowUpsertRowServiceType"
)
TASKS_PATH = "baserow.contrib.automation.workflows.tasks"
HTTP_SERVICE_SEND_PATH = (
    "baserow.contrib.integrations.core.service_types.send_http_request"
)


def test_resume_deferred_node_retries_with_response_poll_interval():
    """An unfinished child workflow schedules another response poll."""

    deferred_history = SimpleNamespace(status=HistoryStatusChoices.STARTED)
    retry_error = RuntimeError("retry requested")

    with (
        patch(
            "baserow.contrib.automation.history.handler."
            "AutomationHistoryHandler.get_workflow_history",
            return_value=deferred_history,
        ),
        patch(
            "baserow.contrib.automation.history.handler."
            "AutomationHistoryHandler.get_workflow_history_response",
            return_value=None,
        ),
        patch.object(
            resume_deferred_node_celery_task,
            "retry",
            side_effect=retry_error,
        ) as retry,
        pytest.raises(RuntimeError, match="retry requested"),
    ):
        resume_deferred_node_celery_task.run(1, 2, "", time.time() + 10)

    retry.assert_called_once_with(countdown=0.1)


@pytest.mark.django_db
def test_resume_deferred_node_does_not_load_response_after_timeout():
    """An expired poll completes as timed out without loading a late response."""

    deferred_history = SimpleNamespace(status=HistoryStatusChoices.STARTED)
    with (
        patch(
            "baserow.contrib.automation.history.handler."
            "AutomationHistoryHandler.get_workflow_history",
            return_value=deferred_history,
        ),
        patch(
            "baserow.contrib.automation.history.handler."
            "AutomationHistoryHandler.get_workflow_history_response"
        ) as get_response,
        patch(
            "baserow.contrib.automation.nodes.handler."
            "AutomationNodeHandler.complete_deferred_node",
            return_value=None,
        ) as complete_deferred_node,
    ):
        resume_deferred_node_celery_task.run(1, 2, "", time.time() - 1)

    get_response.assert_not_called()
    complete_deferred_node.assert_called_once_with(1, 2, "", True, None)


def assert_dispatches_next_node(result, *expected_tasks):
    """
    Helper to assert that the correct signature is returned.

    expected_tasks are tuples, e.g.: (node, history, iterations)
    """

    assert isinstance(result, Signature)
    assert len(result.tasks) == len(expected_tasks)
    for i, (node, history, iterations) in enumerate(expected_tasks):
        task = result.tasks[i]
        if hasattr(task, "tasks"):
            assert len(task.tasks) == 1
            task = task.tasks[0]
        assert task.args == (node.id, history.id, iterations)


def execute_dispatch_signature_tree(result):
    """
    Execute the returned Celery canvas in-process by recursively dispatching each
    leaf node in order.
    """

    if result is None:
        return

    assert isinstance(result, Signature)

    if hasattr(result, "tasks"):
        for task in result.tasks:
            execute_dispatch_signature_tree(task)
        return

    next_result = AutomationNodeHandler().dispatch_node(*result.args)
    clear_local()
    execute_dispatch_signature_tree(next_result)


def create_workflow(
    data_fixture,
    user=None,
    action_node_type="create_row",
    action_node_service_value=None,
):
    if user is None:
        user = data_fixture.create_user()

    workflow = data_fixture.create_automation_workflow(
        user, trigger_type="local_baserow_rows_created"
    )
    integration = data_fixture.create_local_baserow_integration(
        user=user, application=workflow.automation
    )
    database = data_fixture.create_database_application(
        workspace=workflow.automation.workspace
    )
    trigger_table = data_fixture.create_database_table(database=database)
    trigger_table_field_a = data_fixture.create_text_field(table=trigger_table)
    trigger_table_field_b = data_fixture.create_text_field(table=trigger_table)
    action_table = data_fixture.create_database_table(database=database)
    action_table_field = data_fixture.create_text_field(table=action_table)

    trigger = workflow.get_trigger()
    trigger_service = trigger.service.specific
    trigger_service.table = trigger_table
    trigger_service.integration = integration
    trigger_service.save()

    action_table_row = None

    if action_node_type == "create_row":
        action_node = data_fixture.create_local_baserow_create_row_action_node(
            workflow=workflow,
            previous_node=trigger,
            service=data_fixture.create_local_baserow_upsert_row_service(
                table=action_table,
                integration=integration,
            ),
        )
    elif action_node_type == "update_row" and action_node_service_value:
        action_table_row = action_table.get_model().objects.create(
            **{f"field_{action_table_field.id}": action_node_service_value}
        )
        action_node = data_fixture.create_local_baserow_update_row_action_node(
            workflow=workflow,
            previous_node=trigger,
            service=data_fixture.create_local_baserow_upsert_row_service(
                table=action_table,
                integration=integration,
                row_id=action_table_row.id,
            ),
        )
    elif action_node_type == "delete_row":
        action_table_row = action_table.get_model().objects.create(
            **{f"field_{action_table_field.id}": action_node_service_value}
        )
        action_node = data_fixture.create_local_baserow_delete_row_action_node(
            workflow=workflow,
            previous_node=trigger,
            service=data_fixture.create_local_baserow_delete_row_service(
                table=action_table,
                integration=integration,
                row_id=action_table_row.id,
            ),
        )

    if action_node_type in ("create_row", "update_row"):
        action_node.service.field_mappings.create(
            field=action_table_field,
            value=f"get('previous_node.{trigger.id}.0.{trigger_table_field_a.db_column}')",
        )

    history = create_workflow_history(
        data_fixture, workflow, [trigger_table_field_a, trigger_table_field_b]
    )

    return {
        "user": "user",
        "integration": integration,
        "workflow": workflow,
        "trigger_node": trigger,
        "action_node": action_node,
        "workflow_history": history,
        "action_table": action_table,
        "action_table_field": action_table_field,
        "action_table_row": action_table_row,
        "trigger_table": trigger_table,
        "trigger_table_field_a": trigger_table_field_a,
        "trigger_table_field_b": trigger_table_field_b,
    }


def create_workflow_history(data_fixture, workflow, trigger_table_fields):
    original_workflow = workflow.get_original()
    return data_fixture.create_automation_workflow_history(
        workflow=original_workflow,
        event_payload={
            "results": [
                {
                    "id": 100,
                    "order": "10.00000000000000000000",
                    trigger_table_fields[0].name: "Apple",
                    trigger_table_fields[1].name: "Red",
                },
                {
                    "id": 101,
                    "order": "10.00000000000000000000",
                    trigger_table_fields[0].name: "Banana",
                    trigger_table_fields[1].name: "Yellow",
                },
            ],
            "has_next_page": False,
        },
    )


def create_dispatch_limit_workflow(data_fixture, simulate=False):
    """
    Build a workflow + history for exercising the per-run node dispatch cap.
    """

    data = create_workflow(data_fixture)
    node = data["trigger_node"]
    history = data["workflow_history"]

    if simulate:
        history.simulate_until_node = node
        history.save()

    return node, history


@pytest.mark.django_db
def test_dispatch_node_service_error(data_fixture):
    user = data_fixture.create_user()
    trigger_node = data_fixture.create_local_baserow_rows_created_trigger_node(
        user=user
    )
    # create action node without any table configured
    data_fixture.create_local_baserow_create_row_action_node(
        workflow=trigger_node.workflow
    )
    original_workflow = trigger_node.workflow.get_original()

    workflow_history = data_fixture.create_automation_workflow_history(
        workflow=original_workflow
    )

    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )
    assert result is None

    workflow_history.refresh_from_db()
    error = "is misconfigured and cannot be dispatched"
    assert error in workflow_history.message
    assert workflow_history.status == HistoryStatusChoices.ERROR

    node_history = AutomationNodeHistory.objects.get(workflow_history=workflow_history)
    assert error in node_history.message
    assert node_history.status == HistoryStatusChoices.ERROR

    node_result = AutomationNodeResult.objects.get(node_history=node_history)
    assert node_result.result == {}
    assert node_result.iteration_path == ""


@pytest.mark.django_db
@pytest.mark.parametrize("limit", [SoftTimeLimitExceeded(), TimeLimitExceeded(1)])
def test_dispatch_node_task_limit_does_not_log_resolved_values(limit, data_fixture):
    data = create_workflow(data_fixture)
    workflow_history = data["workflow_history"]
    http_node = data_fixture.create_automation_node(
        type="http_request", workflow=data["workflow"]
    )
    service = http_node.service.specific
    service.url = "'https://example.com/hook?api_key=URLSECRET'"
    service.body_type = "raw"
    service.body_content = "'BODYSECRET'"
    service.save()
    service.headers.create(key="Authorization", value="'Bearer HEADERSECRET'")
    handler = AutomationNodeHandler()
    for node in [data["trigger_node"], data["action_node"]]:
        handler.dispatch_node(node.id, history_id=workflow_history.id)
        clear_local()

    written = []
    sink_id = logger.add(written.append, diagnose=True, backtrace=True)
    try:
        with patch(HTTP_SERVICE_SEND_PATH, side_effect=limit):
            result = handler.dispatch_node(http_node.id, history_id=workflow_history.id)
    finally:
        logger.remove(sink_id)

    assert result is None
    logged = "".join(written)
    assert "SECRET" not in logged
    assert "Traceback" not in logged
    node_history = AutomationNodeHistory.objects.get(node=http_node)
    assert node_history.status == HistoryStatusChoices.ERROR
    assert "ran out of time" in node_history.message


@pytest.mark.django_db
@pytest.mark.parametrize("aborted", [True, False])
def test_dispatch_node_failure_only_undoes_writes_if_the_transaction_is_aborted(
    data_fixture, aborted
):
    node = data_fixture.create_automation_node(type="http_request")
    workflow_history = data_fixture.create_automation_workflow_history(
        workflow=node.workflow.get_original()
    )

    def dispatch(node, dispatch_context):
        service = node.service.specific
        service.sample_data = {"_error": "Written."}
        service.save()
        if aborted:
            with pytest.raises(DataError), connection.cursor() as cursor:
                cursor.execute("SELECT 1 / 0")
            raise TimeLimitExceeded(1)
        raise ServiceImproperlyConfiguredDispatchException("Connect again.")

    with patch(f"{HTTP_NODE_TYPE_PATH}.dispatch", side_effect=dispatch):
        AutomationNodeHandler().dispatch_node(node.id, history_id=workflow_history.id)

    node_history = AutomationNodeHistory.objects.get(node=node)
    assert node_history.status == HistoryStatusChoices.ERROR
    assert ("ran out of time" if aborted else "Connect again.") in node_history.message
    service = node.service.specific
    service.refresh_from_db()
    assert service.sample_data == (None if aborted else {"_error": "Written."})


@pytest.mark.django_db
@patch(f"{TRIGGER_NODE_TYPE_PATH}.dispatch")
@patch(f"{NODE_HANDLER_PATH}.logger")
def test_dispatch_node_unexpected_error(mock_logger, mock_dispatch, data_fixture):
    mock_dispatch.side_effect = ValueError("Unexpected error!")

    data = create_workflow(data_fixture)
    trigger_node = data["trigger_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )
    assert result is None
    workflow_history.refresh_from_db()
    error = (
        f"Unexpected error while running workflow {trigger_node.workflow.id}. "
        "Error: Unexpected error!"
    )
    mock_logger.exception.assert_called_once_with(error)
    assert error in workflow_history.message
    assert workflow_history.status == HistoryStatusChoices.ERROR

    node_history = AutomationNodeHistory.objects.get(workflow_history=workflow_history)
    assert error in node_history.message
    assert node_history.status == HistoryStatusChoices.ERROR

    node_result = AutomationNodeResult.objects.get(node_history=node_history)
    assert node_result.result == {}
    assert node_result.iteration_path == ""


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.logger")
def test_dispatch_node_database_error_does_not_break_transaction(
    mock_logger, data_fixture
):
    """
    Regression test: when a service dispatch raises a *database* error, it
    leaves the surrounding transaction in a "needs rollback" state. The service
    dispatch wraps its work in a savepoint so the surrounding transaction stays
    usable, allowing the error handling path to persist the failure
    (workflow/node history) instead of crashing with a
    TransactionManagementError on the broken transaction.
    """

    data = create_workflow(data_fixture)
    trigger_node = data["trigger_node"]
    action_node = data["action_node"]
    workflow_history = data["workflow_history"]

    # First dispatch the trigger so the action node has its previous results.
    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )
    assert_dispatches_next_node(result, (action_node, workflow_history, None))

    def _broken_db_dispatch_data(*args, **kwargs):
        # Run a failing query inside the dispatch so the connection is marked
        # as needing a rollback, then let the resulting database error
        # propagate, mimicking a real service dispatch hitting a DB error.
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM table_that_does_not_exist_xyz")

    # Now dispatch the action node, whose service dispatch hits a DB error.
    # This must not raise a TransactionManagementError.
    with patch(
        "baserow.contrib.integrations.local_baserow.service_types"
        ".LocalBaserowUpsertRowServiceType.dispatch_data",
        side_effect=_broken_db_dispatch_data,
    ):
        result = AutomationNodeHandler().dispatch_node(
            action_node.id,
            history_id=workflow_history.id,
        )
    assert result is None

    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.ERROR
    assert "Unexpected error while running workflow" in workflow_history.message

    node_history = (
        AutomationNodeHistory.objects.filter(workflow_history=workflow_history)
        .order_by("-id")
        .first()
    )
    assert node_history.status == HistoryStatusChoices.ERROR
    assert "Unexpected error while running workflow" in node_history.message


@pytest.mark.django_db
@patch(f"{TRIGGER_NODE_TYPE_PATH}.dispatch")
@patch(f"{NODE_HANDLER_PATH}.logger")
def test_dispatch_node_expected_error(mock_logger, mock_dispatch, data_fixture):
    mock_dispatch.side_effect = UnexpectedDispatchException("Mock external API error")

    data = create_workflow(data_fixture)
    trigger_node = data["trigger_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )
    assert result is None
    workflow_history.refresh_from_db()
    error = (
        f"Error while running workflow {trigger_node.workflow.id}. "
        "Error: Mock external API error"
    )

    mock_logger.warning.assert_called_once_with(error)
    # Ensure error/exception are not logged, since that would cause
    # Sentry to create an issue.
    mock_logger.error.assert_not_called()
    mock_logger.exception.assert_not_called()

    assert error in workflow_history.message
    assert workflow_history.status == HistoryStatusChoices.ERROR

    node_history = AutomationNodeHistory.objects.get(workflow_history=workflow_history)
    assert error in node_history.message
    assert node_history.status == HistoryStatusChoices.ERROR

    node_result = AutomationNodeResult.objects.get(node_history=node_history)
    assert node_result.result == {}
    assert node_result.iteration_path == ""


@pytest.mark.django_db
def test_dispatch_node_dispatches_trigger(data_fixture):
    data = create_workflow(data_fixture)
    trigger_node = data["trigger_node"]
    action_node = data["action_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )

    handle_workflow_dispatch_done(history_id=workflow_history.id)

    workflow_history.refresh_from_db()
    assert workflow_history.message == ""
    assert workflow_history.status == HistoryStatusChoices.SUCCESS

    node_history = AutomationNodeHistory.objects.get(workflow_history=workflow_history)
    assert node_history.message == ""
    assert node_history.status == HistoryStatusChoices.SUCCESS

    node_result = AutomationNodeResult.objects.get(node_history=node_history)
    assert node_result.iteration_path == ""
    assert node_result.result == workflow_history.event_payload

    assert_dispatches_next_node(result, (action_node, workflow_history, None))


@pytest.mark.django_db
def test_dispatch_node_dispatches_action_create_row(data_fixture):
    data = create_workflow(data_fixture)
    trigger_node = data["trigger_node"]
    action_node = data["action_node"]
    workflow_history = data["workflow_history"]
    action_table = data["action_table"]
    action_table_field = data["action_table_field"]

    # First dispatch the trigger
    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )

    assert_dispatches_next_node(result, (action_node, workflow_history, None))

    assert action_table.get_model().objects.all().count() == 0

    # Next dispatch the action
    result = AutomationNodeHandler().dispatch_node(
        action_node.id,
        history_id=workflow_history.id,
    )
    assert result is None

    # Make sure the action dispatched correctly
    value = getattr(
        action_table.get_model().objects.all()[0], action_table_field.db_column
    )
    assert value == "Apple"

    handle_workflow_dispatch_done(history_id=workflow_history.id)
    workflow_history.refresh_from_db()
    assert workflow_history.message == ""
    assert workflow_history.status == HistoryStatusChoices.SUCCESS

    node_history = (
        AutomationNodeHistory.objects.filter(workflow_history=workflow_history)
        .order_by("-id")
        .first()
    )
    assert node_history.message == ""
    assert node_history.status == HistoryStatusChoices.SUCCESS

    node_result = AutomationNodeResult.objects.get(node_history=node_history)
    assert node_result.iteration_path == ""
    assert node_result.result == {
        action_table_field.name: "Apple",
        "id": AnyInt(),
        "order": AnyStr(),
    }


@pytest.mark.django_db
def test_dispatch_node_dispatches_iterator_children(data_fixture):
    data = data_fixture.iterator_graph_fixture()
    trigger_node = data["trigger_node"]
    trigger_table_fields = data["trigger_table_fields"]
    iterator_node = data["iterator_node"]
    iterator_child_1_node = data["iterator_child_1_node"]
    iterator_child_1_table = data["iterator_child_1_table"]
    iterator_child_1_table_fields = data["iterator_child_1_table_fields"]
    iterator_child_2_node = data["iterator_child_2_node"]
    iterator_child_2_table_fields = data["iterator_child_2_table_fields"]
    after_iteration_node = data["after_iteration_node"]

    workflow_history = create_workflow_history(
        data_fixture,
        trigger_node.workflow,
        trigger_table_fields,
    )

    # First dispatch the trigger
    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )
    assert_dispatches_next_node(result, (iterator_node, workflow_history, None))

    assert iterator_child_1_table.get_model().objects.all().count() == 0

    # Next dispatch the iterator node
    result = AutomationNodeHandler().dispatch_node(
        iterator_node.id,
        history_id=workflow_history.id,
    )
    # Clear the local cache between dispatch_node() calls to simulate
    # how Celery clears the local cache between tasks in production.
    clear_local()

    # result is a chain of chords
    assert isinstance(result, Signature)

    # Make sure the iterator children's node history and results are persisted.
    # There are two rows in the payload, so we expect two histories.
    assert AutomationNodeHistory.objects.filter(node=iterator_child_1_node).count() == 0

    result = AutomationNodeHandler().dispatch_node(
        iterator_child_1_node.id,
        history_id=workflow_history.id,
        current_iterations={iterator_node.id: 0},
    )
    clear_local()

    assert_dispatches_next_node(
        result, (iterator_child_2_node, workflow_history, {iterator_node.id: 0})
    )

    # Manually dispatch child 1 for iteration 1
    result = AutomationNodeHandler().dispatch_node(
        iterator_child_1_node.id,
        history_id=workflow_history.id,
        current_iterations={iterator_node.id: 1},
    )
    clear_local()

    assert_dispatches_next_node(
        result, (iterator_child_2_node, workflow_history, {iterator_node.id: 1})
    )

    node_histories = AutomationNodeHistory.objects.filter(
        node=iterator_child_1_node, status=HistoryStatusChoices.SUCCESS
    ).order_by("id")
    assert len(node_histories) == 2

    # workflow history should still be "started", since the final node
    # hasn't been dispatched yet.
    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.STARTED

    # Dispatch the after iteration node
    result = AutomationNodeHandler().dispatch_node(
        after_iteration_node.id,
        history_id=workflow_history.id,
    )

    # There are no next nodes
    assert result is None

    # workflow history should be finally be updated as success
    handle_workflow_dispatch_done(history_id=workflow_history.id)
    workflow_history.refresh_from_db()
    assert workflow_history.message == ""
    assert workflow_history.status == HistoryStatusChoices.SUCCESS


@pytest.mark.django_db
@override_settings(AUTOMATION_MAX_NODE_DISPATCHES_PER_RUN=100)
def test_dispatch_node_fully_dispatches_nested_iterator_workflow(data_fixture):
    data = data_fixture.nested_iterator_graph_fixture()
    trigger_node = data["trigger_node"]
    trigger_table_fields = data["trigger_table_fields"]
    child_iterator_child_1_table = data["child_iterator_child_1_table"]
    child_iterator_child_1_table_fields = data["child_iterator_child_1_table_fields"]
    child_iterator_child_2_table = data["child_iterator_child_2_table"]
    child_iterator_child_2_table_fields = data["child_iterator_child_2_table_fields"]
    after_iteration_table = data["after_iteration_table"]

    original_workflow = trigger_node.workflow.get_original()
    workflow_history = data_fixture.create_automation_workflow_history(
        workflow=original_workflow,
        event_payload={
            "results": [
                {
                    "id": 100,
                    "order": "10.00000000000000000000",
                    trigger_table_fields[0].name: "Apple",
                    trigger_table_fields[1].name: [
                        {"Name": "Fuji", "Color": "Red"},
                        {"Name": "Granny Smith", "Color": "Green"},
                    ],
                },
                {
                    "id": 101,
                    "order": "20.00000000000000000000",
                    trigger_table_fields[0].name: "Banana",
                    trigger_table_fields[1].name: [
                        {"Name": "Cavendish", "Color": "Yellow"},
                        {"Name": "Plantain", "Color": "Green"},
                    ],
                },
            ],
            "has_next_page": False,
        },
    )

    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )
    clear_local()
    execute_dispatch_signature_tree(result)

    handle_workflow_dispatch_done(history_id=workflow_history.id)

    workflow_history.refresh_from_db()
    assert workflow_history.message == ""
    assert workflow_history.status == HistoryStatusChoices.SUCCESS

    child_1_rows = list(
        child_iterator_child_1_table.get_model()
        .objects.order_by("id")
        .values_list(child_iterator_child_1_table_fields[0].db_column, flat=True)
    )
    assert child_1_rows == ["Fuji", "Granny Smith", "Cavendish", "Plantain"]

    child_2_rows = list(
        child_iterator_child_2_table.get_model()
        .objects.order_by("id")
        .values_list(child_iterator_child_2_table_fields[0].db_column, flat=True)
    )
    assert child_2_rows == ["Fuji", "Granny Smith", "Cavendish", "Plantain"]

    assert after_iteration_table.get_model().objects.count() == 1


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.automation_node_updated")
def test_dispatch_node_dispatches_trigger_simulation(
    mock_automation_node_updated,
    data_fixture,
):
    data = create_workflow(data_fixture)
    trigger_node = data["trigger_node"]
    trigger_table_field_a = data["trigger_table_field_a"]
    trigger_table_field_b = data["trigger_table_field_b"]

    workflow_history = data["workflow_history"]
    workflow_history.simulate_until_node = trigger_node
    workflow_history.save()

    assert trigger_node.service.specific.sample_data is None

    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )

    # There are no next nodes
    assert result is None

    # Ensure workflow history is deleted, since we don't want history
    # entries for simulations.
    handle_workflow_dispatch_done(
        workflow_history.id, simulate_until_node_id=trigger_node.id
    )
    assert (
        AutomationWorkflowHistory.objects.filter(id=workflow_history.id).exists()
        is False
    )

    # Ensure the sample data is saved
    trigger_node.service.specific.refresh_from_db()
    assert trigger_node.service.specific.sample_data == {
        "data": {
            "results": [
                {
                    "id": AnyInt(),
                    "order": AnyStr(),
                    trigger_table_field_a.name: "Apple",
                    trigger_table_field_b.name: "Red",
                },
                {
                    "id": AnyInt(),
                    "order": AnyStr(),
                    trigger_table_field_a.name: "Banana",
                    trigger_table_field_b.name: "Yellow",
                },
            ],
            "has_next_page": False,
        },
        "status": 200,
        "output_uid": "",
        "destination_service_id": None,
    }

    mock_automation_node_updated.send.assert_called_once_with(
        ANY, user=None, node=trigger_node
    )


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.automation_node_updated")
def test_dispatch_node_dispatches_action_simulation(
    mock_automation_node_updated,
    data_fixture,
):
    data = create_workflow(data_fixture)
    trigger_node = data["trigger_node"]
    action_node = data["action_node"]
    action_table_field = data["action_table_field"]
    trigger_table_field_a = data["trigger_table_field_a"]
    trigger_table_field_b = data["trigger_table_field_b"]

    workflow_history = data["workflow_history"]
    workflow_history.simulate_until_node = action_node
    workflow_history.save()

    assert action_node.service.specific.sample_data is None

    # Simulate the trigger first so that the dispatch context can populate
    # previous_node_results from the database.
    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )
    assert_dispatches_next_node(result, (action_node, workflow_history, None))

    # Make sure the trigger node simulation saves a history entry
    node_history = AutomationNodeHistory.objects.get(workflow_history=workflow_history)
    assert node_history.message == ""
    assert node_history.status == HistoryStatusChoices.SUCCESS

    node_result = AutomationNodeResult.objects.get(node_history=node_history)
    assert node_result.iteration_path == ""
    assert node_result.result == {
        "results": [
            {
                "id": AnyInt(),
                "order": AnyStr(),
                trigger_table_field_a.name: "Apple",
                trigger_table_field_b.name: "Red",
            },
            {
                "id": AnyInt(),
                "order": AnyStr(),
                trigger_table_field_a.name: "Banana",
                trigger_table_field_b.name: "Yellow",
            },
        ],
        "has_next_page": False,
    }

    # Now simulate the action
    result = AutomationNodeHandler().dispatch_node(
        action_node.id,
        history_id=workflow_history.id,
    )
    # There are no next nodes
    assert result is None

    # Ensure the sample data is saved
    action_node.service.specific.refresh_from_db()
    assert action_node.service.specific.sample_data == {
        "data": {
            action_table_field.name: "Apple",
            "id": AnyInt(),
            "order": AnyStr(),
        },
        "output_uid": "",
        "destination_service_id": None,
        "status": 200,
    }

    mock_automation_node_updated.send.assert_called_once_with(
        ANY, user=None, node=action_node
    )

    # Ensure workflow history is deleted, since we don't want history
    # entries for simulations.
    handle_workflow_dispatch_done(
        workflow_history.id, simulate_until_node_id=action_node.id
    )
    assert (
        AutomationWorkflowHistory.objects.filter(id=workflow_history.id).exists()
        is False
    )


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.automation_node_updated")
def test_dispatch_node_simulation_error_misconfigured_service_sends_node_updated_signal(
    mock_automation_node_updated,
    data_fixture,
):
    data = create_workflow(data_fixture)
    trigger_node = data["trigger_node"]
    action_node = data["action_node"]

    workflow_history = data["workflow_history"]
    workflow_history.simulate_until_node = action_node
    workflow_history.save()

    assert action_node.service.specific.sample_data is None

    # Simulate the trigger first so that the dispatch context can populate
    # previous_node_results from the database.
    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )
    assert_dispatches_next_node(result, (action_node, workflow_history, None))

    # Break the action node's service
    action_node.service.specific.table = None
    action_node.service.specific.save()

    # Now simulate the action node, which should fail
    result = AutomationNodeHandler().dispatch_node(
        action_node.id,
        history_id=workflow_history.id,
    )
    assert result is None

    action_node.service.specific.refresh_from_db()
    assert action_node.service.specific.sample_data == {"_error": "No table selected"}

    # Make sure the node updated signal is sent
    mock_automation_node_updated.send.assert_called_once_with(
        ANY, user=None, node=action_node
    )


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.automation_node_updated")
def test_dispatch_node_simulation_error_dispatch_exception_sends_node_updated_signal(
    mock_automation_node_updated,
    data_fixture,
):
    data = create_workflow(data_fixture)
    trigger_node = data["trigger_node"]
    action_node = data["action_node"]

    workflow_history = data["workflow_history"]
    workflow_history.simulate_until_node = action_node
    workflow_history.save()

    assert action_node.service.specific.sample_data is None

    # Simulate the trigger first so that the dispatch context can populate
    # previous_node_results from the database.
    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )
    assert_dispatches_next_node(result, (action_node, workflow_history, None))

    # Simulate an UnexpectedDispatchException
    node_type = action_node.get_type()
    with patch.object(
        type(node_type),
        "dispatch",
        side_effect=UnexpectedDispatchException("Mock dispatch error"),
    ):
        result = AutomationNodeHandler().dispatch_node(
            action_node.id,
            history_id=workflow_history.id,
        )

    assert result is None

    action_node.service.specific.refresh_from_db()
    assert action_node.service.specific.sample_data is None

    # Make sure the node updated signal is sent
    mock_automation_node_updated.send.assert_called_once_with(
        ANY, user=None, node=action_node
    )


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.automation_node_updated")
def test_dispatch_node_simulation_error_unknown_exception_sends_node_updated_signal(
    mock_automation_node_updated,
    data_fixture,
):
    data = create_workflow(data_fixture)
    trigger_node = data["trigger_node"]
    action_node = data["action_node"]

    workflow_history = data["workflow_history"]
    workflow_history.simulate_until_node = action_node
    workflow_history.save()

    assert action_node.service.specific.sample_data is None

    # Simulate the trigger first so that the dispatch context can populate
    # previous_node_results from the database.
    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )
    assert_dispatches_next_node(result, (action_node, workflow_history, None))

    # Simulate an unexpected error that is handled by the
    # `except Exception:` block.
    node_type = action_node.get_type()
    with patch.object(
        type(node_type), "dispatch", side_effect=ValueError("Mock unexpected error")
    ):
        result = AutomationNodeHandler().dispatch_node(
            action_node.id,
            history_id=workflow_history.id,
        )

    assert result is None

    action_node.service.specific.refresh_from_db()
    assert action_node.service.specific.sample_data is None

    # Make sure the node updated signal is sent
    mock_automation_node_updated.send.assert_called_once_with(
        ANY, user=None, node=action_node
    )


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.automation_node_updated")
@patch(f"{NODE_HANDLER_PATH}.logger")
def test_dispatch_node_simulation_unstorable_sample_data_does_not_break_transaction(
    mock_logger,
    mock_automation_node_updated,
    data_fixture,
):
    """
    Regression test: when PostgreSQL rejects the sample data of a simulated
    node (here a NUL character, which it refuses in a json column), the failing
    save used to leave the surrounding transaction needing a rollback, so
    recording the error crashed with a TransactionManagementError and the test
    run hung in the started state. The save runs in a savepoint of its own now:
    the run is marked as failed, and the failure reaches the sample data.
    """

    data = create_workflow(data_fixture)
    trigger_node = data["trigger_node"]
    action_node = data["action_node"]

    workflow_history = data["workflow_history"]
    workflow_history.simulate_until_node = action_node
    workflow_history.save()

    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )
    assert_dispatches_next_node(result, (action_node, workflow_history, None))

    with (
        patch(
            f"{UPSERT_ROW_SERVICE_TYPE_PATH}.dispatch_data",
            return_value={"body": "%PDF-1.4\x00"},
        ),
        patch(
            f"{UPSERT_ROW_SERVICE_TYPE_PATH}.dispatch_transform",
            side_effect=lambda data: DispatchResult(data=data),
        ),
    ):
        # This must not raise a TransactionManagementError.
        result = AutomationNodeHandler().dispatch_node(
            action_node.id,
            history_id=workflow_history.id,
        )

    assert result is None

    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.ERROR
    assert "Unexpected error while running workflow" in workflow_history.message

    node_history = (
        AutomationNodeHistory.objects.filter(workflow_history=workflow_history)
        .order_by("-id")
        .first()
    )
    assert node_history.status == HistoryStatusChoices.ERROR

    action_node.service.specific.refresh_from_db()
    assert "_error" in action_node.service.specific.sample_data

    mock_automation_node_updated.send.assert_called_once_with(
        ANY, user=None, node=action_node
    )


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.automation_node_updated")
def test_dispatch_node_dispatches_iterator_simulation(
    mock_automation_node_updated,
    data_fixture,
):
    data = data_fixture.iterator_graph_fixture()
    trigger_node = data["trigger_node"]
    trigger_table_fields = data["trigger_table_fields"]
    iterator_node = data["iterator_node"]
    iterator_child_1_table_fields = data["iterator_child_1_table_fields"]
    iterator_child_1_node = data["iterator_child_1_node"]
    iterator_child_2_node = data["iterator_child_2_node"]
    after_iteration_node = data["after_iteration_node"]

    workflow_history = create_workflow_history(
        data_fixture,
        trigger_node.workflow,
        trigger_table_fields,
    )
    workflow_history.simulate_until_node = iterator_child_2_node
    workflow_history.save()

    # Ensure that the iterator node and children don't yet have sample data
    assert iterator_child_2_node.service.specific.sample_data is None

    # Simulate the trigger first so that the dispatch context can populate
    # previous_node_results from the database.
    for node in [trigger_node, iterator_node]:
        result = AutomationNodeHandler().dispatch_node(
            node.id,
            history_id=workflow_history.id,
        )
        # Clear the local cache between dispatch_node() calls to simulate
        # how Celery clears the local cache between tasks in production.
        clear_local()

    assert_dispatches_next_node(
        result,
        (iterator_child_1_node, workflow_history, {iterator_node.id: 0}),
        (after_iteration_node, workflow_history, None),
    )

    for child_node in [iterator_child_1_node, iterator_child_2_node]:
        result = AutomationNodeHandler().dispatch_node(
            child_node.id,
            history_id=workflow_history.id,
            current_iterations={iterator_node.id: 0},
        )

    # No more nodes to dispatch
    assert result is None

    handle_workflow_dispatch_done(
        workflow_history.id, simulate_until_node_id=iterator_child_2_node.id
    )

    # Make sure the last iterator node simulation saves a history entry
    iterator_child_2_node.service.specific.refresh_from_db()
    assert iterator_child_2_node.service.specific.sample_data == {
        "data": {
            iterator_child_1_table_fields[0].name: AnyStr(),
            "id": AnyInt(),
            "order": AnyStr(),
        },
        "output_uid": "",
        "destination_service_id": None,
        "status": 200,
    }

    mock_automation_node_updated.send.assert_called_once_with(
        ANY, user=None, node=iterator_child_2_node
    )

    # Ensure workflow history is deleted, since we don't want history
    # entries for simulations.
    assert (
        AutomationWorkflowHistory.objects.filter(id=workflow_history.id).exists()
        is False
    )


@pytest.mark.django_db
def test_dispatch_node_dispatches_test_run(
    data_fixture,
):
    data = data_fixture.iterator_graph_fixture()
    trigger_node = data["trigger_node"]
    trigger_table_fields = data["trigger_table_fields"]
    iterator_node = data["iterator_node"]
    iterator_child_1_node = data["iterator_child_1_node"]
    iterator_child_2_node = data["iterator_child_2_node"]
    after_iteration_node = data["after_iteration_node"]

    workflow_history = create_workflow_history(
        data_fixture,
        trigger_node.workflow,
        trigger_table_fields,
    )

    for node in [trigger_node, iterator_node]:
        result = AutomationNodeHandler().dispatch_node(
            node.id,
            history_id=workflow_history.id,
        )
        # Clear the local cache between dispatch_node() calls to simulate
        # how Celery clears the local cache between tasks in production.
        clear_local()

    assert_dispatches_next_node(
        result,
        (iterator_child_1_node, workflow_history, {iterator_node.id: 0}),
        (iterator_child_1_node, workflow_history, {iterator_node.id: 1}),
        (after_iteration_node, workflow_history, None),
    )

    # workflow history should still be "started", since the after iteration node
    # hasn't been dispatched yet.
    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.STARTED

    # Make sure all nodes have a history and node result
    for node in [trigger_node, iterator_node]:
        for node_history in AutomationNodeHistory.objects.filter(
            workflow_history=workflow_history,
            node=node,
        ):
            assert node_history.message == ""
            assert node_history.status == HistoryStatusChoices.SUCCESS

            node_result = AutomationNodeResult.objects.get(node_history=node_history)
            assert node_result.iteration_path == ""
            assert len(node_result.result) > 0

    for node in [iterator_child_1_node, iterator_child_2_node]:
        for index, node_history in enumerate(
            AutomationNodeHistory.objects.filter(
                workflow_history=workflow_history,
                node=node,
            )
        ):
            assert node_history.message == ""
            assert node_history.status == HistoryStatusChoices.SUCCESS

            node_result = AutomationNodeResult.objects.get(node_history=node_history)
            assert node_result.iteration_path == str(index)
            assert len(node_result.result) > 0

    # Ensure workflow history is exists for test runs
    handle_workflow_dispatch_done(history_id=workflow_history.id)
    assert (
        AutomationWorkflowHistory.objects.filter(id=workflow_history.id).exists()
        is True
    )

    # Dispatch the after iteration node
    result = AutomationNodeHandler().dispatch_node(
        after_iteration_node.id,
        history_id=workflow_history.id,
    )
    # there are no next nodes
    assert result is None

    # workflow history should be finally be updated as success
    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.SUCCESS


@pytest.mark.django_db
def test_dispatch_node_dispatches_action_update_row(data_fixture):
    data = create_workflow(
        data_fixture,
        action_node_type="update_row",
        action_node_service_value="foo",
    )
    trigger_node = data["trigger_node"]
    action_node = data["action_node"]
    workflow_history = data["workflow_history"]
    action_table = data["action_table"]
    action_table_field = data["action_table_field"]

    # The value before the action updates the table
    result = getattr(
        action_table.get_model().objects.all()[0], action_table_field.db_column
    )
    assert result == "foo"

    for node in [trigger_node, action_node]:
        result = AutomationNodeHandler().dispatch_node(
            node.id,
            history_id=workflow_history.id,
        )

    # there are no next nodes
    assert result is None

    # The value after the action updates the table
    result = getattr(
        action_table.get_model().objects.all()[0], action_table_field.db_column
    )
    # Comes from the event_payload in workflow history
    assert result == "Apple"

    handle_workflow_dispatch_done(history_id=workflow_history.id)
    workflow_history.refresh_from_db()
    assert workflow_history.message == ""
    assert workflow_history.status == HistoryStatusChoices.SUCCESS

    node_history = AutomationNodeHistory.objects.get(
        workflow_history=workflow_history,
        node=action_node,
    )
    assert node_history.message == ""
    assert node_history.status == HistoryStatusChoices.SUCCESS

    node_result = AutomationNodeResult.objects.get(node_history=node_history)
    assert node_result.iteration_path == ""
    assert node_result.result == {
        action_table_field.name: "Apple",
        "id": AnyInt(),
        "order": AnyStr(),
    }


@pytest.mark.django_db
def test_dispatch_node_dispatches_action_delete_row(data_fixture):
    data = create_workflow(
        data_fixture,
        action_node_type="delete_row",
    )
    trigger_node = data["trigger_node"]
    action_node = data["action_node"]
    workflow_history = data["workflow_history"]
    action_table = data["action_table"]

    # The row before it is deleted
    assert action_table.get_model().objects.all().count() == 1

    for node in [trigger_node, action_node]:
        result = AutomationNodeHandler().dispatch_node(
            node.id,
            history_id=workflow_history.id,
        )

    # there are no next nodes
    assert result is None

    # The row after it is deleted
    assert action_table.get_model().objects.all().count() == 0

    handle_workflow_dispatch_done(history_id=workflow_history.id)
    workflow_history.refresh_from_db()
    assert workflow_history.message == ""
    assert workflow_history.status == HistoryStatusChoices.SUCCESS

    node_history = AutomationNodeHistory.objects.get(
        workflow_history=workflow_history,
        node=action_node,
    )
    assert node_history.message == ""
    assert node_history.status == HistoryStatusChoices.SUCCESS

    node_result = AutomationNodeResult.objects.get(node_history=node_history)
    assert node_result.iteration_path == ""
    assert node_result.result == {}


@pytest.mark.django_db
def test_dispatch_node_dispatches_action_router(data_fixture):
    data = create_workflow(
        data_fixture,
        action_node_type="update_row",
        action_node_service_value="foo",
    )
    workflow = data["workflow"]
    trigger_node = data["trigger_node"]
    action_node = data["action_node"]
    workflow_history = data["workflow_history"]
    action_table = data["action_table"]
    action_table_field = data["action_table_field"]
    action_table_row = data["action_table_row"]
    integration = data["integration"]

    router_node = data_fixture.create_core_router_action_node(
        workflow=workflow,
        reference_node=action_node,
        position="south",
    )
    data_fixture.create_core_router_service_edge(
        service=router_node.service, label="Edge 1", condition="'false'"
    )
    edge_2 = data_fixture.create_core_router_service_edge(
        service=router_node.service,
        label="Edge 2",
        condition="'true'",
        skip_output_node=True,
    )
    edge_2_node = data_fixture.create_local_baserow_update_row_action_node(
        workflow=workflow,
        reference_node=router_node,
        position="south",
        output=edge_2.uid,
        service_kwargs={
            "table": action_table,
            "integration": integration,
            "row_id": action_table_row.id,
        },
    )
    edge_2_node.service.field_mappings.create(
        field=action_table_field, value="'Cherry'"
    )

    trigger_node.workflow.refresh_from_db()

    # The value before the router edge 2 updates the table
    result = getattr(
        action_table.get_model().objects.all()[0], action_table_field.db_column
    )
    assert result == "foo"

    for node in [trigger_node, action_node, router_node, edge_2_node]:
        result = AutomationNodeHandler().dispatch_node(
            node.id,
            history_id=workflow_history.id,
        )

    # there are no next nodes
    assert result is None

    # The value after the router edge 2 updates the table
    result = getattr(
        action_table.get_model().objects.all()[0], action_table_field.db_column
    )
    assert result == "Cherry"

    handle_workflow_dispatch_done(history_id=workflow_history.id)
    workflow_history.refresh_from_db()
    assert workflow_history.message == ""
    assert workflow_history.status == HistoryStatusChoices.SUCCESS

    node_history = AutomationNodeHistory.objects.get(
        workflow_history=workflow_history,
        node=edge_2_node,
    )
    assert node_history.message == ""
    assert node_history.status == HistoryStatusChoices.SUCCESS

    node_result = AutomationNodeResult.objects.get(node_history=node_history)
    assert node_result.iteration_path == ""
    assert node_result.result == {
        action_table_field.name: "Cherry",
        "id": AnyInt(),
        "order": AnyStr(),
    }


@pytest.mark.django_db(transaction=True)
def test_dispatch_node_with_advanced_formulas(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    integration = data_fixture.create_local_baserow_integration(
        user=user,
        application=data_fixture.create_automation_application(workspace=workspace),
    )
    database = data_fixture.create_database_application(workspace=workspace)

    trigger_table, trigger_table_fields, _ = data_fixture.build_table(
        user=user,
        columns=[
            ("Food", "text"),
            ("Spiciness", "number"),
        ],
        rows=[
            ["Paneer Tikka", 5],
            ["Gobi Manchurian", 8],
        ],
    )

    action_table, action_table_fields, _ = data_fixture.build_table(
        database=database,
        user=user,
        columns=[("Name", "text")],
        rows=[],
    )
    workflow = data_fixture.create_automation_workflow(
        user, state="live", automation=integration.application
    )
    trigger = workflow.get_trigger()
    trigger_service = trigger.service.specific
    trigger_service.table = trigger_table
    trigger_service.integration = integration
    trigger_service.save()
    action_node = data_fixture.create_local_baserow_create_row_action_node(
        workflow=workflow,
        service=data_fixture.create_local_baserow_upsert_row_service(
            table=action_table,
            integration=integration,
        ),
    )
    action_node.service.field_mappings.create(
        field=action_table_fields[0],
        value=(
            "concat('The comparison is ', "
            f"get('previous_node.{trigger.id}.0.{trigger_table_fields[1].db_column}') "
            "> 7)"
        ),
    )

    action_table_model = action_table.get_model()
    assert action_table_model.objects.count() == 0

    original_workflow = workflow.get_original()
    workflow_history = data_fixture.create_automation_workflow_history(
        workflow=original_workflow,
        event_payload={
            "results": [
                {
                    "id": 100,
                    "order": "10.00000000000000000000",
                    trigger_table_fields[0].name: "Paneer Tikka",
                    trigger_table_fields[1].name: 5,
                },
                {
                    "id": 101,
                    "order": "10.00000000000000000000",
                    trigger_table_fields[0].name: "Gobi Manchurian",
                    trigger_table_fields[1].name: 8,
                },
            ],
            "has_next_page": False,
        },
    )

    result = AutomationNodeHandler().dispatch_node(
        trigger.id,
        history_id=workflow_history.id,
    )
    assert_dispatches_next_node(result, (action_node, workflow_history, None))

    result = AutomationNodeHandler().dispatch_node(
        action_node.id,
        history_id=workflow_history.id,
    )
    assert result is None

    handle_workflow_dispatch_done(history_id=workflow_history.id)
    row = action_table_model.objects.first()
    assert getattr(row, action_table_fields[0].db_column) == "The comparison is false"


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.automation_node_updated")
def test_dispatch_node_dispatches_router_edge_simulation(
    mock_automation_node_updated,
    data_fixture,
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    integration = data_fixture.create_local_baserow_integration(
        user=user,
        application=data_fixture.create_automation_application(workspace=workspace),
    )
    database = data_fixture.create_database_application(workspace=workspace)

    # Create trigger
    workflow = data_fixture.create_automation_workflow(
        automation=integration.application,
        user=user,
        trigger_type="local_baserow_rows_created",
    )
    trigger_node = workflow.get_trigger()
    trigger_table = data_fixture.create_database_table(database=database)
    trigger_table_field = data_fixture.create_text_field(table=trigger_table)
    trigger_service = trigger_node.service.specific
    trigger_service.table = trigger_table
    trigger_service.integration = integration
    trigger_service.save()

    # Create first router with two edges
    router_a = data_fixture.create_core_router_action_node(
        workflow=workflow,
        reference_node=trigger_node,
        position="south",
        label="Router A",
    )
    router_a_edge_1 = data_fixture.create_core_router_service_edge(
        service=router_a.service,
        label="Router A Edge 1",
        condition="'true'",
        skip_output_node=True,
    )
    data_fixture.create_core_router_service_edge(
        service=router_a.service,
        label="Router A Edge 2",
        condition="'false'",
    )

    # Create second router on edge_1 of router_a
    router_b = data_fixture.create_core_router_action_node(
        workflow=workflow,
        reference_node=router_a,
        position="south",
        output=router_a_edge_1.uid,
        label="Router B",
    )
    data_fixture.create_core_router_service_edge(
        service=router_b.service,
        label="Router B Edge 1",
        condition="'false'",
        skip_output_node=True,
    )
    router_b_edge_2 = data_fixture.create_core_router_service_edge(
        service=router_b.service,
        label="Router B Edge 2",
        condition="'true'",
        skip_output_node=True,
    )

    # Create action node on edge_2 of router_b
    action_table = data_fixture.create_database_table(database=database)
    action_table_field = data_fixture.create_text_field(table=action_table)
    action_node = data_fixture.create_local_baserow_create_row_action_node(
        workflow=workflow,
        reference_node=router_b,
        position="south",
        output=router_b_edge_2.uid,
        label="Action node",
        service_kwargs={
            "table": action_table,
            "integration": integration,
        },
    )
    action_node.service.field_mappings.create(
        field=action_table_field,
        value="'Pumpkin Pie'",
    )

    # Ensure there is no sample data yet
    for node in [trigger_node, router_a, router_b, action_node]:
        assert node.service.specific.sample_data is None

    original_workflow = workflow.get_original()
    workflow_history = data_fixture.create_automation_workflow_history(
        workflow=original_workflow,
        event_payload={
            "results": [
                {
                    "id": 1,
                    "order": "1.00000000000000000000",
                    trigger_table_field.name: "Cherry Cake",
                }
            ],
            "has_next_page": False,
        },
    )
    workflow_history.simulate_until_node = action_node
    workflow_history.save()

    for node in [trigger_node, router_a, router_b, action_node]:
        result = AutomationNodeHandler().dispatch_node(
            node.id,
            history_id=workflow_history.id,
        )

    # there are no next nodes
    assert result is None

    # Verify sample_data is saved for the action node
    action_node.service.specific.refresh_from_db()
    assert action_node.service.specific.sample_data == {
        "data": {
            action_table_field.name: "Pumpkin Pie",
            "id": AnyInt(),
            "order": AnyStr(),
        },
        "output_uid": AnyStr(),
        "status": 200,
        "destination_service_id": None,
    }

    mock_automation_node_updated.send.assert_called_once_with(
        ANY, user=None, node=action_node
    )

    # Verify workflow history is deleted for simulations
    handle_workflow_dispatch_done(
        workflow_history.id, simulate_until_node_id=action_node.id
    )
    assert (
        AutomationWorkflowHistory.objects.filter(id=workflow_history.id).exists()
        is False
    )


@pytest.mark.django_db
def test_dispatch_node_sets_workflow_history_error(data_fixture):
    """
    Ensure that when a node raises an error, the workflow history status
    is correctly set to ERROR.
    """

    data = create_workflow(data_fixture)
    trigger_node = data["trigger_node"]
    action_node = data["action_node"]
    workflow_history = data["workflow_history"]

    # Trigger dispatches successfully
    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )
    assert isinstance(result, Signature)

    # Cause the action node to fail by unsetting its table
    action_node.service.specific.table = None
    action_node.service.specific.save()

    result = AutomationNodeHandler().dispatch_node(
        action_node.id,
        history_id=workflow_history.id,
    )
    assert result is None

    # chord callback shouldn't overwrite ERROR with SUCCESS
    handle_workflow_dispatch_done(history_id=workflow_history.id)

    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.ERROR
    assert "No table selected" in workflow_history.message


@pytest.mark.django_db
def test_dispatch_node_iterator_with_no_rows(data_fixture):
    """
    This test ensures that when the iterator node receives no nodes,
    an empty chain is not created (which would cause a crash).
    """

    # We want an Iterator node with no next-nodes. This is to ensure that when
    # an iterator receives no rows, it doesn't create an empty chain.
    data = data_fixture.iterator_graph_fixture(create_after_iteration_node=False)
    trigger_node = data["trigger_node"]
    trigger_table_fields = data["trigger_table_fields"]
    iterator_node = data["iterator_node"]
    iterator_child_1_node = data["iterator_child_1_node"]

    # Create workflow history with 0 rows in the event payload.
    original_workflow = trigger_node.workflow.get_original()

    workflow_history = data_fixture.create_automation_workflow_history(
        workflow=original_workflow,
        event_payload={
            "results": [],
            "has_next_page": False,
        },
    )

    # Dispatch the trigger.
    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )
    assert_dispatches_next_node(result, (iterator_node, workflow_history, None))

    # Dispatch the iterator.
    result = AutomationNodeHandler().dispatch_node(
        iterator_node.id,
        history_id=workflow_history.id,
    )
    # Ensure we never return an empty chain, which would cause
    # self.replace() to crash with an error.
    assert result is None


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.logger")
def test_dispatch_node_with_deleted_node(mock_logger, data_fixture):
    """
    In the rare case where a node is deleted between the time a dispatch
    is queued and when the task actually runs, we should handle this
    gracefully instead of crashing.
    """

    data = create_workflow(data_fixture)
    action_node = data["action_node"]
    history = data["workflow_history"]

    # delete the node to simulate a race condition
    action_node_id = action_node.id
    action_node.delete()

    result = AutomationNodeHandler().dispatch_node(action_node_id, history.id)
    assert result is None
    expected_error = (
        f"Node with ID {action_node_id} was not found. The node was likely "
        "deleted before the task was executed."
    )
    mock_logger.warning.assert_called_once_with(expected_error)


@pytest.mark.django_db
def test_dispatch_node_finalizes_requested_cancellation(data_fixture):
    """
    When a cancellation was requested, the runner stops before dispatching the
    next node: the node is not executed, no node history is written and the run
    is marked as cancelled.
    """

    user = data_fixture.create_user(first_name="Ada")
    data = create_workflow(data_fixture, user=user)
    action_node = data["action_node"]
    action_table = data["action_table"]
    workflow_history = data["workflow_history"]
    workflow_history.cancellation_requested_by = user
    workflow_history.cancellation_requested_on = timezone.now()
    workflow_history.save()

    result = AutomationNodeHandler().dispatch_node(
        action_node.id, history_id=workflow_history.id
    )

    assert result is None
    assert action_table.get_model().objects.count() == 0
    assert not AutomationNodeHistory.objects.filter(
        workflow_history=workflow_history
    ).exists()

    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.CANCELLED
    assert workflow_history.message == f"Cancelled by Ada ({user.id})."
    assert workflow_history.completed_on is not None


@pytest.mark.django_db
def test_dispatch_node_skips_already_cancelled_run(data_fixture):
    """
    The remaining tasks of a run can still fire after it was finalized (e.g. the
    tasks of an iterator's chain, or after the timeout sweep). They must not
    execute anything nor touch the resolved run.
    """

    data = create_workflow(data_fixture)
    action_node = data["action_node"]
    action_table = data["action_table"]
    workflow_history = data["workflow_history"]
    completed_on = timezone.now()
    workflow_history.status = HistoryStatusChoices.CANCELLED
    workflow_history.message = "Cancelled."
    workflow_history.completed_on = completed_on
    workflow_history.save()

    result = AutomationNodeHandler().dispatch_node(
        action_node.id, history_id=workflow_history.id
    )

    assert result is None
    assert action_table.get_model().objects.count() == 0
    assert not AutomationNodeHistory.objects.filter(
        workflow_history=workflow_history
    ).exists()

    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.CANCELLED
    assert workflow_history.message == "Cancelled."
    assert workflow_history.completed_on == completed_on


@pytest.mark.django_db
def test_dispatch_node_cancellation_requested_mid_run(data_fixture):
    """
    End-to-end: the trigger runs, the user requests a cancellation, the next
    node is not dispatched and the dispatch-done handler does not flip the
    cancelled run back to success.
    """

    user = data_fixture.create_user(first_name="Ada")
    data = create_workflow(data_fixture, user=user)
    trigger_node = data["trigger_node"]
    action_node = data["action_node"]
    action_table = data["action_table"]
    workflow_history = data["workflow_history"]
    handler = AutomationNodeHandler()

    result = handler.dispatch_node(trigger_node.id, history_id=workflow_history.id)
    assert_dispatches_next_node(result, (action_node, workflow_history, None))

    AutomationHistoryHandler().request_workflow_history_cancellation(
        workflow_history, user
    )

    result = handler.dispatch_node(action_node.id, history_id=workflow_history.id)
    assert result is None
    assert action_table.get_model().objects.count() == 0

    handle_workflow_dispatch_done(history_id=workflow_history.id)

    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.CANCELLED
    assert workflow_history.message == f"Cancelled by Ada ({user.id})."

    # Only the trigger ran, and its own entry resolved normally.
    node_histories = list(
        AutomationNodeHistory.objects.filter(workflow_history=workflow_history)
    )
    assert len(node_histories) == 1
    assert node_histories[0].node_id == trigger_node.id
    assert node_histories[0].status == HistoryStatusChoices.SUCCESS


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.automation_node_updated")
def test_dispatch_node_simulation_copies_sample_data_to_draft_node(
    mock_automation_node_updated,
    data_fixture,
):
    data = create_workflow(data_fixture)
    workflow = data["workflow"]
    trigger_node = data["trigger_node"]

    workflow_history = data_fixture.create_automation_workflow_history(
        original_workflow=workflow,
        workflow=workflow,
        simulate_until_node=trigger_node,
        is_test_run=True,
    )

    assert trigger_node.service.specific.sample_data is None
    AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )

    # Ensure the sample_data is saved to the draft node's service
    trigger_node.service.specific.refresh_from_db()
    assert trigger_node.service.specific.sample_data is not None

    # Ensure a signal is sent for the draft node
    mock_automation_node_updated.send.assert_called_once_with(
        ANY, user=None, node=trigger_node
    )


@pytest.mark.django_db
@patch(f"{TASKS_PATH}.automation_workflow_dispatch_done")
def test_handle_workflow_dispatch_done_sends_signal_on_success(
    mock_dispatch_done_signal, data_fixture
):
    data = create_workflow(data_fixture)
    workflow_history = data["workflow_history"]
    assert workflow_history.status == HistoryStatusChoices.STARTED

    handle_workflow_dispatch_done(history_id=workflow_history.id)

    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.SUCCESS
    mock_dispatch_done_signal.send.assert_called_once()
    assert (
        mock_dispatch_done_signal.send.call_args.kwargs["workflow_history"].id
        == workflow_history.id
    )


@pytest.mark.django_db
@patch(f"{TASKS_PATH}.automation_workflow_dispatch_done")
def test_handle_workflow_dispatch_done_sends_signal_on_error(
    mock_dispatch_done_signal, data_fixture
):
    data = create_workflow(data_fixture)
    workflow_history = data["workflow_history"]
    workflow_history.status = HistoryStatusChoices.ERROR
    workflow_history.message = "Node failed"
    workflow_history.save()

    handle_workflow_dispatch_done(history_id=workflow_history.id)

    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.ERROR
    mock_dispatch_done_signal.send.assert_called_once()
    assert (
        mock_dispatch_done_signal.send.call_args.kwargs["workflow_history"].id
        == workflow_history.id
    )


@pytest.mark.django_db
@patch(f"{TASKS_PATH}.logger")
@patch(f"{TASKS_PATH}.automation_workflow_dispatch_done")
def test_handle_workflow_dispatch_done_tolerates_a_deleted_history(
    mock_dispatch_done_signal, mock_logger, data_fixture
):
    """
    The workflow, and with it the run's history, can be deleted while the run is
    still in flight. The tail of the chain has nothing left to update.
    """

    data = create_workflow(data_fixture)
    history_id = data["workflow_history"].id
    AutomationWorkflowHistory.objects.filter(id=history_id).delete()

    handle_workflow_dispatch_done(history_id=history_id)

    mock_dispatch_done_signal.send.assert_not_called()
    mock_logger.warning.assert_called_once()


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.automation_node_dispatch_started")
@patch(f"{NODE_HANDLER_PATH}.automation_node_dispatch_completed")
def test_dispatch_node_sends_started_and_completed_signals_on_success(
    mock_dispatch_completed,
    mock_dispatch_started,
    data_fixture,
):
    data = create_workflow(data_fixture)
    trigger_node = data["trigger_node"]
    workflow_history = data["workflow_history"]

    handler = AutomationNodeHandler()
    handler.dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )

    mock_dispatch_started.send.assert_called_once_with(
        sender=handler,
        node=trigger_node,
        workflow_history=workflow_history,
    )
    mock_dispatch_completed.send.assert_called_once_with(
        sender=handler,
        node=trigger_node,
        node_history=ANY,
    )


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.automation_node_dispatch_completed")
def test_dispatch_node_completed_signal_sent_after_node_history_created(
    mock_dispatch_completed,
    data_fixture,
):
    """
    The post-dispatch hook (e.g. saas automation usage) relies on the node
    history being fully finalized when the completed signal is sent: the
    completed_on/status fields are persisted and the node result exists. This
    is required for time-based usage costs, which read completed_on.
    """

    captured = {}

    def capture_state(*args, **kwargs):
        node_history = kwargs["node_history"]
        captured["completed_on"] = node_history.completed_on
        captured["status"] = node_history.status
        captured["result_exists"] = AutomationNodeResult.objects.filter(
            node_history=node_history
        ).exists()

    # Capture the node history's state when the signal fires
    mock_dispatch_completed.send.side_effect = capture_state

    data = create_workflow(data_fixture)
    trigger_node = data["trigger_node"]
    workflow_history = data["workflow_history"]

    assert AutomationNodeResult.objects.exists() is False

    AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )

    mock_dispatch_completed.send.assert_called_once()
    assert captured["completed_on"] is not None
    assert captured["status"] == HistoryStatusChoices.SUCCESS
    # If the signal was run before the node history was saved, this
    # would be False.
    assert captured["result_exists"] is True


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.automation_node_dispatch_completed")
@patch(f"{TRIGGER_NODE_TYPE_PATH}.dispatch")
def test_dispatch_node_does_not_send_completed_signal_on_error(
    mock_dispatch,
    mock_dispatch_completed,
    data_fixture,
):
    mock_dispatch.side_effect = ValueError("Foo error")

    data = create_workflow(data_fixture)
    trigger_node = data["trigger_node"]
    workflow_history = data["workflow_history"]

    AutomationNodeHandler().dispatch_node(
        trigger_node.id,
        history_id=workflow_history.id,
    )

    # completed signal should not be sent because the dispatch failed.
    mock_dispatch_completed.send.assert_not_called()


@pytest.mark.django_db
@override_settings(AUTOMATION_MAX_NODE_DISPATCHES_PER_RUN=1)
def test_dispatch_node_enforces_per_run_dispatch_limit(data_fixture):
    node, history = create_dispatch_limit_workflow(data_fixture)

    # First dispatch is within the limit.
    AutomationNodeHandler().dispatch_node(node.id, history.id)
    clear_local()
    history.refresh_from_db()
    assert history.status != HistoryStatusChoices.ERROR

    # Second dispatch exceeds the limit and errors the run at the workflow level.
    result = AutomationNodeHandler().dispatch_node(node.id, history.id)
    assert result is None
    history.refresh_from_db()
    assert history.status == HistoryStatusChoices.ERROR
    assert "exceeded the maximum of 1 node dispatches" in history.message


@pytest.mark.django_db
@override_settings(AUTOMATION_MAX_NODE_DISPATCHES_PER_RUN=1)
@patch(f"{NODE_HANDLER_PATH}.automation_node_updated")
def test_dispatch_node_enforces_dispatch_limit_when_simulating(
    mock_automation_node_updated, data_fixture
):
    # The cap is a backstop against infinite loops and applies to simulations
    # too. A legitimate simulation dispatches each node on the path to the
    # simulated node once, so it never gets near the cap.
    node, history = create_dispatch_limit_workflow(data_fixture, simulate=True)

    # First dispatch is within the limit.
    AutomationNodeHandler().dispatch_node(node.id, history.id)
    clear_local()
    history.refresh_from_db()
    assert history.status != HistoryStatusChoices.ERROR

    # Second dispatch exceeds the limit and errors the run at the workflow level.
    result = AutomationNodeHandler().dispatch_node(node.id, history.id)
    assert result is None
    history.refresh_from_db()
    assert history.status == HistoryStatusChoices.ERROR
    assert "exceeded the maximum of 1 node dispatches" in history.message

    # The frontend is notified about the simulated node on the error path too,
    # in addition to the notification sent by the first, successful dispatch.
    assert mock_automation_node_updated.send.call_count == 2
    mock_automation_node_updated.send.assert_called_with(ANY, user=None, node=node)


@pytest.mark.django_db
def test_check_node_dispatch_limit_counts_per_run(data_fixture):
    _, history = create_dispatch_limit_workflow(data_fixture)
    handler = AutomationNodeHandler()

    with override_settings(AUTOMATION_MAX_NODE_DISPATCHES_PER_RUN=2):
        assert handler._check_node_dispatch_limit(history.id) is False
        assert handler._check_node_dispatch_limit(history.id) is False
        assert handler._check_node_dispatch_limit(history.id) is True


@pytest.mark.django_db
def test_dispatch_node_iterator_child_failure_stops_the_run(data_fixture):
    """
    The iterations of an iterator and the node after it are pre-chained as
    Celery tasks, so they still fire after one child failed. None of them may
    run: the run is already errored.
    """

    data = data_fixture.iterator_graph_fixture()
    trigger_node = data["trigger_node"]
    iterator_node = data["iterator_node"]
    iterator_child_1_node = data["iterator_child_1_node"]
    iterator_child_2_node = data["iterator_child_2_node"]
    after_iteration_node = data["after_iteration_node"]
    workflow_history = create_workflow_history(
        data_fixture, trigger_node.workflow, data["trigger_table_fields"]
    )
    handler = AutomationNodeHandler()

    for node in [trigger_node, iterator_node]:
        handler.dispatch_node(node.id, history_id=workflow_history.id)
        clear_local()

    with patch.object(
        type(iterator_child_1_node.get_type()),
        "dispatch",
        side_effect=UnexpectedDispatchException("Row 1 failed"),
    ):
        result = handler.dispatch_node(
            iterator_child_1_node.id,
            history_id=workflow_history.id,
            current_iterations={iterator_node.id: 0},
        )
    clear_local()

    assert result is None
    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.ERROR
    assert "Row 1 failed" in workflow_history.message

    # The rest of the first iteration, the second iteration and the node after
    # the iterator are dispatched by their pre-chained tasks regardless.
    for node, current_iterations in [
        (iterator_child_2_node, {iterator_node.id: 0}),
        (iterator_child_1_node, {iterator_node.id: 1}),
        (iterator_child_2_node, {iterator_node.id: 1}),
        (after_iteration_node, None),
    ]:
        result = handler.dispatch_node(
            node.id,
            history_id=workflow_history.id,
            current_iterations=current_iterations,
        )
        clear_local()
        assert result is None

    child_1_histories = AutomationNodeHistory.objects.filter(
        workflow_history=workflow_history, node_id=iterator_child_1_node.id
    )
    assert [h.status for h in child_1_histories] == [HistoryStatusChoices.ERROR]
    assert not AutomationNodeHistory.objects.filter(
        workflow_history=workflow_history,
        node_id__in=[iterator_child_2_node.id, after_iteration_node.id],
    ).exists()

    # The chord callback must not flip the errored run to success either.
    handle_workflow_dispatch_done(history_id=workflow_history.id)
    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.ERROR


@pytest.mark.django_db
def test_dispatch_node_skips_already_errored_run(data_fixture):
    """
    Like a cancelled run, a run that a sibling branch already errored must not
    execute anything when one of its remaining tasks fires.
    """

    data = create_workflow(data_fixture)
    action_node = data["action_node"]
    action_table = data["action_table"]
    workflow_history = data["workflow_history"]
    completed_on = timezone.now()
    workflow_history.status = HistoryStatusChoices.ERROR
    workflow_history.message = "A sibling node failed."
    workflow_history.completed_on = completed_on
    workflow_history.save()

    result = AutomationNodeHandler().dispatch_node(
        action_node.id, history_id=workflow_history.id
    )

    assert result is None
    assert action_table.get_model().objects.count() == 0
    assert not AutomationNodeHistory.objects.filter(
        workflow_history=workflow_history
    ).exists()

    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.ERROR
    assert workflow_history.message == "A sibling node failed."
    assert workflow_history.completed_on == completed_on


RETRY_CONDITION_ON_429 = "get('current_node.status_code') = 429"


def http_response(status_code):
    """What the HTTP request node returns for an answer with this status."""

    return DispatchResult(
        data={
            "status_code": status_code,
            "headers": {},
            "body": {},
            "raw_body": "",
            "body_omitted": False,
        }
    )


def create_retrying_workflow(data_fixture, simulate=False, is_test_run=False, **policy):
    """
    Trigger -> HTTP request -> create row, where the HTTP request node retries
    by default. The trigger is dispatched, so the HTTP request node is the next
    one to run.
    """

    data = create_workflow(data_fixture)
    workflow = data["workflow"]
    trigger_node = data["trigger_node"]
    workflow_history = data["workflow_history"]

    http_node = data_fixture.create_automation_node(
        type="http_request",
        workflow=workflow,
        reference_node=trigger_node,
        position="south",
        output="",
        **{"on_failure": "retry", "max_retries": 2, **policy},
    )
    data["http_node"] = http_node

    if simulate:
        workflow_history.simulate_until_node = http_node
    workflow_history.is_test_run = is_test_run
    workflow_history.save()

    result = AutomationNodeHandler().dispatch_node(
        trigger_node.id, history_id=workflow_history.id
    )
    assert_dispatches_next_node(result, (http_node, workflow_history, None))
    clear_local()

    return data


def test_retry_countdown_runs_the_last_retry_about_thirteen_seconds_later():
    handler = AutomationNodeHandler()

    countdowns = [
        handler._retry_countdown(attempt)
        for attempt in range(1, AUTOMATION_NODE_MAX_RETRIES + 1)
    ]

    assert countdowns == [1, 1, 2, 3, 6]
    assert sum(countdowns) == 13
    # One countdown per allowed retry; the last one is repeated should the
    # limit ever grow.
    assert len(AUTOMATION_NODE_RETRY_COUNTDOWNS) == AUTOMATION_NODE_MAX_RETRIES
    assert handler._retry_countdown(AUTOMATION_NODE_MAX_RETRIES + 1) == 6


@pytest.mark.django_db
@pytest.mark.parametrize("attempt,countdown", [(1, 1), (2, 1)])
@patch(f"{HTTP_NODE_TYPE_PATH}.dispatch")
@patch(f"{NODE_HANDLER_PATH}.logger")
def test_dispatch_node_retries_a_runtime_failure(
    mock_logger, mock_dispatch, data_fixture, attempt, countdown
):
    mock_dispatch.side_effect = RuntimeDispatchException("Connection reset")
    data = create_retrying_workflow(data_fixture)
    http_node = data["http_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        http_node.id, history_id=workflow_history.id, attempt=attempt
    )

    assert result == NodeDispatchRetry(
        node_id=http_node.id,
        history_id=workflow_history.id,
        attempt=attempt,
        countdown=countdown,
    )

    error = (
        f"Error while running workflow {http_node.workflow_id}. Error: Connection reset"
    )
    node_history = AutomationNodeHistory.objects.get(
        workflow_history=workflow_history, node_id=http_node.id
    )
    assert node_history.status == HistoryStatusChoices.RETRIED
    assert node_history.attempt == attempt
    assert node_history.completed_on is not None
    assert node_history.message == f"Retry {attempt} of 2 scheduled. {error}"

    # Written even when empty: the history API derives the iteration path
    # from the result row.
    node_result = AutomationNodeResult.objects.get(node_history=node_history)
    assert node_result.result == {}
    assert node_result.iteration_path == ""

    # The run goes on: the next attempt writes its own entry.
    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.STARTED
    assert workflow_history.completed_on is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "max_retries,attempt,prefix",
    [
        (2, 3, "Failed after 2 retries."),
        (1, 2, "Failed after 1 retry."),
    ],
)
@patch(f"{HTTP_NODE_TYPE_PATH}.dispatch")
@patch(f"{NODE_HANDLER_PATH}.logger")
def test_dispatch_node_fails_the_run_when_the_retries_are_exhausted(
    mock_logger, mock_dispatch, data_fixture, max_retries, attempt, prefix
):
    mock_dispatch.side_effect = RuntimeDispatchException("Connection reset")
    data = create_retrying_workflow(data_fixture, max_retries=max_retries)
    http_node = data["http_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        http_node.id, history_id=workflow_history.id, attempt=attempt
    )

    assert result is None

    error = (
        f"{prefix} Error while running workflow {http_node.workflow_id}. "
        "Error: Connection reset"
    )
    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.ERROR
    assert workflow_history.message == error
    assert workflow_history.completed_on is not None

    node_history = AutomationNodeHistory.objects.get(
        workflow_history=workflow_history, node_id=http_node.id
    )
    assert node_history.status == HistoryStatusChoices.ERROR
    assert node_history.attempt == attempt
    assert node_history.message == error

    # Nothing after the failed node ran.
    assert data["action_table"].get_model().objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "policy,exception,message",
    [
        # Only a transient failure can be retried, whatever the policy says.
        (
            {},
            UnexpectedDispatchException("Bad answer"),
            "Error while running workflow {workflow_id}. Error: Bad answer",
        ),
        (
            {},
            ServiceImproperlyConfiguredDispatchException("No URL"),
            "The node is misconfigured and cannot be dispatched. No URL",
        ),
        (
            {"on_failure": "stop"},
            RuntimeDispatchException("Connection reset"),
            "Error while running workflow {workflow_id}. Error: Connection reset",
        ),
    ],
)
@patch(f"{HTTP_NODE_TYPE_PATH}.dispatch")
@patch(f"{NODE_HANDLER_PATH}.logger")
def test_dispatch_node_does_not_retry_when_the_policy_says_so(
    mock_logger, mock_dispatch, data_fixture, policy, exception, message
):
    mock_dispatch.side_effect = exception
    data = create_retrying_workflow(data_fixture, **policy)
    http_node = data["http_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        http_node.id, history_id=workflow_history.id
    )

    assert result is None
    assert mock_dispatch.call_count == 1

    error = message.format(workflow_id=http_node.workflow_id)
    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.ERROR
    assert workflow_history.message == error

    node_history = AutomationNodeHistory.objects.get(
        workflow_history=workflow_history, node_id=http_node.id
    )
    assert node_history.status == HistoryStatusChoices.ERROR
    assert node_history.attempt == 1
    assert node_history.message == error


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.automation_node_updated")
@patch(f"{HTTP_NODE_TYPE_PATH}.dispatch")
@patch(f"{NODE_HANDLER_PATH}.logger")
def test_dispatch_node_does_not_retry_while_simulating(
    mock_logger, mock_dispatch, mock_automation_node_updated, data_fixture
):
    """
    A simulation runs up to a node to fetch its sample data: its first failure
    ends it, and the frontend is told about the node as before.
    """

    mock_dispatch.side_effect = RuntimeDispatchException("Connection reset")
    data = create_retrying_workflow(data_fixture, simulate=True)
    http_node = data["http_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        http_node.id, history_id=workflow_history.id
    )

    assert result is None
    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.ERROR

    node_history = AutomationNodeHistory.objects.get(
        workflow_history=workflow_history, node_id=http_node.id
    )
    assert node_history.status == HistoryStatusChoices.ERROR
    assert node_history.message == (
        f"Error while running workflow {http_node.workflow_id}. Error: Connection reset"
    )
    mock_automation_node_updated.send.assert_called_once_with(
        ANY, user=None, node=http_node
    )


@pytest.mark.django_db
@patch(f"{HTTP_NODE_TYPE_PATH}.dispatch")
@patch(f"{NODE_HANDLER_PATH}.logger")
def test_dispatch_node_retries_in_a_test_run(mock_logger, mock_dispatch, data_fixture):
    """
    A test run retries like a live run, so the editor shows what the published
    workflow will do.
    """

    mock_dispatch.side_effect = RuntimeDispatchException("Connection reset")
    data = create_retrying_workflow(data_fixture, is_test_run=True)
    http_node = data["http_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        http_node.id, history_id=workflow_history.id
    )

    assert isinstance(result, NodeDispatchRetry)
    assert result.attempt == 1
    node_history = AutomationNodeHistory.objects.get(
        workflow_history=workflow_history, node_id=http_node.id
    )
    assert node_history.status == HistoryStatusChoices.RETRIED
    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.STARTED


@pytest.mark.django_db
@patch(f"{HTTP_NODE_TYPE_PATH}.dispatch")
def test_dispatch_node_retries_when_the_retry_condition_matches(
    mock_dispatch, data_fixture
):
    mock_dispatch.return_value = http_response(429)
    data = create_retrying_workflow(
        data_fixture,
        retry_condition=RETRY_CONDITION_ON_429,
    )
    http_node = data["http_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        http_node.id, history_id=workflow_history.id
    )

    assert result == NodeDispatchRetry(
        node_id=http_node.id,
        history_id=workflow_history.id,
        attempt=1,
        countdown=1,
    )

    node_history = AutomationNodeHistory.objects.get(
        workflow_history=workflow_history, node_id=http_node.id
    )
    assert node_history.status == HistoryStatusChoices.RETRIED
    assert node_history.attempt == 1
    assert node_history.message == (
        "The retry condition matched. Retry 1 of 2 scheduled."
    )

    # The answer is kept, so it can still be inspected in the history.
    node_result = AutomationNodeResult.objects.get(node_history=node_history)
    assert node_result.result == http_response(429).data
    assert node_result.iteration_path == ""

    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.STARTED


@pytest.mark.django_db
@patch(f"{HTTP_NODE_TYPE_PATH}.dispatch")
def test_dispatch_node_succeeds_when_the_retry_condition_does_not_match(
    mock_dispatch, data_fixture
):
    mock_dispatch.return_value = http_response(200)
    data = create_retrying_workflow(
        data_fixture,
        retry_condition=RETRY_CONDITION_ON_429,
    )
    http_node = data["http_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        http_node.id, history_id=workflow_history.id
    )

    assert_dispatches_next_node(result, (data["action_node"], workflow_history, None))

    node_history = AutomationNodeHistory.objects.get(
        workflow_history=workflow_history, node_id=http_node.id
    )
    assert node_history.status == HistoryStatusChoices.SUCCESS
    assert node_history.attempt == 1
    assert node_history.message == ""
    node_result = AutomationNodeResult.objects.get(node_history=node_history)
    assert node_result.result == http_response(200).data


@pytest.mark.django_db
@patch(f"{HTTP_NODE_TYPE_PATH}.dispatch")
def test_dispatch_node_fails_the_run_when_the_retry_condition_still_matches(
    mock_dispatch, data_fixture
):
    mock_dispatch.return_value = http_response(429)
    data = create_retrying_workflow(
        data_fixture,
        retry_condition=RETRY_CONDITION_ON_429,
    )
    http_node = data["http_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        http_node.id, history_id=workflow_history.id, attempt=3
    )

    assert result is None

    error = "The retry condition still matched after 2 retries."
    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.ERROR
    assert workflow_history.message == error

    node_history = AutomationNodeHistory.objects.get(
        workflow_history=workflow_history, node_id=http_node.id
    )
    assert node_history.status == HistoryStatusChoices.ERROR
    assert node_history.attempt == 3
    assert node_history.message == error
    node_result = AutomationNodeResult.objects.get(node_history=node_history)
    assert node_result.result == http_response(429).data


@pytest.mark.django_db
@pytest.mark.parametrize(
    "policy",
    [
        {"on_failure": "stop"},
        {"retry_condition": ""},
        {"retry_condition": "   "},
    ],
)
@patch(f"{HTTP_NODE_TYPE_PATH}.dispatch")
def test_dispatch_node_only_checks_the_retry_condition_when_retrying(
    mock_dispatch, data_fixture, policy
):
    mock_dispatch.return_value = http_response(429)
    data = create_retrying_workflow(
        data_fixture,
        **{
            "retry_condition": RETRY_CONDITION_ON_429,
            **policy,
        },
    )
    http_node = data["http_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        http_node.id, history_id=workflow_history.id
    )

    assert_dispatches_next_node(result, (data["action_node"], workflow_history, None))
    node_history = AutomationNodeHistory.objects.get(
        workflow_history=workflow_history, node_id=http_node.id
    )
    assert node_history.status == HistoryStatusChoices.SUCCESS


@pytest.mark.django_db
@patch(f"{HTTP_NODE_TYPE_PATH}.dispatch")
def test_dispatch_node_fails_the_run_when_the_retry_condition_is_invalid(
    mock_dispatch, data_fixture
):
    mock_dispatch.return_value = http_response(429)
    data = create_retrying_workflow(
        data_fixture,
        # The closing parenthesis of `get()` is missing.
        retry_condition="get('current_node.status_code' = 429",
    )
    http_node = data["http_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        http_node.id, history_id=workflow_history.id
    )

    assert result is None

    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.ERROR
    assert workflow_history.message.startswith(
        "The retry condition of this node is invalid."
    )

    node_history = AutomationNodeHistory.objects.get(
        workflow_history=workflow_history, node_id=http_node.id
    )
    assert node_history.status == HistoryStatusChoices.ERROR
    assert node_history.message == workflow_history.message
    node_result = AutomationNodeResult.objects.get(node_history=node_history)
    assert node_result.result == http_response(429).data


@pytest.mark.django_db
@patch(
    f"{NODE_HANDLER_PATH}.AutomationNodeHandler._retry_condition_matches",
    side_effect=RuntimeError("kaboom"),
)
@patch(f"{HTTP_NODE_TYPE_PATH}.dispatch")
@patch(f"{NODE_HANDLER_PATH}.logger")
def test_dispatch_node_fails_the_run_when_the_retry_condition_cannot_be_evaluated(
    mock_logger, mock_dispatch, mock_retry_condition_matches, data_fixture
):
    """
    A bug in a runtime function must not leave the run `started` forever.
    """

    mock_dispatch.return_value = http_response(429)
    data = create_retrying_workflow(
        data_fixture,
        retry_condition=RETRY_CONDITION_ON_429,
    )
    http_node = data["http_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        http_node.id, history_id=workflow_history.id
    )

    assert result is None

    error = (
        "Unexpected error while evaluating the retry condition of this node. "
        "Error: kaboom"
    )
    mock_logger.exception.assert_called_once_with(error)
    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.ERROR
    assert workflow_history.message == error
    node_history = AutomationNodeHistory.objects.get(
        workflow_history=workflow_history, node_id=http_node.id
    )
    assert node_history.status == HistoryStatusChoices.ERROR
    assert node_history.message == error


@pytest.mark.django_db
@patch(f"{NODE_HANDLER_PATH}.automation_node_updated")
@patch(f"{HTTP_NODE_TYPE_PATH}.dispatch")
def test_dispatch_node_ignores_the_retry_condition_while_simulating(
    mock_dispatch, mock_automation_node_updated, data_fixture
):
    mock_dispatch.return_value = http_response(429)
    data = create_retrying_workflow(
        data_fixture,
        simulate=True,
        retry_condition=RETRY_CONDITION_ON_429,
    )
    http_node = data["http_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        http_node.id, history_id=workflow_history.id
    )

    # The simulation reached its node: nothing else is dispatched.
    assert result is None
    mock_automation_node_updated.send.assert_called_once_with(
        ANY, user=None, node=http_node
    )
    assert not AutomationNodeHistory.objects.filter(
        workflow_history=workflow_history, status=HistoryStatusChoices.RETRIED
    ).exists()
    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.STARTED


@pytest.mark.django_db
@patch(f"{HTTP_NODE_TYPE_PATH}.dispatch")
def test_dispatch_node_evaluates_the_retry_condition_in_a_test_run(
    mock_dispatch, data_fixture
):
    mock_dispatch.return_value = http_response(429)
    data = create_retrying_workflow(
        data_fixture,
        is_test_run=True,
        retry_condition=RETRY_CONDITION_ON_429,
    )
    http_node = data["http_node"]
    workflow_history = data["workflow_history"]

    result = AutomationNodeHandler().dispatch_node(
        http_node.id, history_id=workflow_history.id
    )

    assert isinstance(result, NodeDispatchRetry)
    node_history = AutomationNodeHistory.objects.get(
        workflow_history=workflow_history, node_id=http_node.id
    )
    assert node_history.status == HistoryStatusChoices.RETRIED


@pytest.mark.django_db
@patch(f"{HTTP_NODE_TYPE_PATH}.dispatch")
@patch(f"{NODE_HANDLER_PATH}.logger")
def test_dispatch_node_continues_with_the_next_node_after_a_successful_retry(
    mock_logger, mock_dispatch, data_fixture
):
    mock_dispatch.side_effect = [
        RuntimeDispatchException("Connection reset"),
        RuntimeDispatchException("Connection reset"),
        http_response(200),
    ]
    data = create_retrying_workflow(data_fixture)
    http_node = data["http_node"]
    action_node = data["action_node"]
    workflow_history = data["workflow_history"]
    handler = AutomationNodeHandler()

    for attempt in (1, 2):
        result = handler.dispatch_node(
            http_node.id, history_id=workflow_history.id, attempt=attempt
        )
        clear_local()
        assert isinstance(result, NodeDispatchRetry)
        assert (result.attempt, result.countdown) == (attempt, 1)

    result = handler.dispatch_node(
        http_node.id, history_id=workflow_history.id, attempt=3
    )
    clear_local()
    assert_dispatches_next_node(result, (action_node, workflow_history, None))

    execute_dispatch_signature_tree(result)
    handle_workflow_dispatch_done(history_id=workflow_history.id)

    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.SUCCESS
    assert workflow_history.message == ""

    http_histories = AutomationNodeHistory.objects.filter(
        workflow_history=workflow_history, node_id=http_node.id
    ).order_by("attempt")
    assert [(h.attempt, h.status) for h in http_histories] == [
        (1, HistoryStatusChoices.RETRIED),
        (2, HistoryStatusChoices.RETRIED),
        (3, HistoryStatusChoices.SUCCESS),
    ]

    # The node after the retried one ran once.
    assert (
        AutomationNodeHistory.objects.filter(
            workflow_history=workflow_history, node_id=action_node.id
        ).count()
        == 1
    )
    assert data["action_table"].get_model().objects.count() == 1


@pytest.mark.django_db
def test_dispatch_node_celery_task_schedules_the_next_attempt():
    """
    A retry is scheduled outside the dispatch transaction, with the attempt
    that just failed incremented. Mirrors the deferred node poll above.
    """

    retry_error = RuntimeError("retry requested")
    scheduled_retry = NodeDispatchRetry(node_id=1, history_id=2, attempt=1, countdown=1)

    with (
        patch(
            f"{NODE_HANDLER_PATH}.AutomationNodeHandler.dispatch_node",
            return_value=scheduled_retry,
        ) as dispatch_node,
        patch.object(
            dispatch_node_celery_task, "retry", side_effect=retry_error
        ) as retry,
        pytest.raises(RuntimeError, match="retry requested"),
    ):
        dispatch_node_celery_task.run(1, 2)

    dispatch_node.assert_called_once_with(1, 2, current_iterations=None, attempt=1)
    retry.assert_called_once_with(countdown=1, kwargs={"attempt": 2})


@pytest.mark.django_db
def test_dispatch_node_celery_task_does_not_retry_a_finished_dispatch():
    with (
        patch(
            f"{NODE_HANDLER_PATH}.AutomationNodeHandler.dispatch_node",
            return_value=None,
        ) as dispatch_node,
        patch.object(dispatch_node_celery_task, "retry") as retry,
    ):
        assert dispatch_node_celery_task.run(1, 2, attempt=3) is None

    dispatch_node.assert_called_once_with(1, 2, current_iterations=None, attempt=3)
    retry.assert_not_called()


@pytest.mark.django_db
@patch(f"{HTTP_NODE_TYPE_PATH}.dispatch")
@patch(f"{NODE_HANDLER_PATH}.logger")
def test_dispatch_node_celery_task_retries_until_the_node_succeeds(
    mock_logger, mock_dispatch, data_fixture
):
    """
    Drives the Celery task the way a worker does: every scheduled retry runs
    the task again with the next attempt. The HTTP request node is the last
    node of the workflow, so the task ends the run instead of replacing itself.
    """

    mock_dispatch.side_effect = [
        RuntimeDispatchException("Connection reset"),
        RuntimeDispatchException("Connection reset"),
        http_response(200),
    ]
    data = create_workflow(data_fixture)
    workflow_history = data["workflow_history"]
    http_node = data_fixture.create_automation_node(
        type="http_request",
        workflow=data["workflow"],
        on_failure="retry",
        max_retries=2,
    )
    handler = AutomationNodeHandler()

    for node in [data["trigger_node"], data["action_node"]]:
        result = handler.dispatch_node(node.id, history_id=workflow_history.id)
        clear_local()
    assert_dispatches_next_node(result, (http_node, workflow_history, None))

    attempt = 1
    scheduled = []
    while True:
        with patch.object(
            dispatch_node_celery_task,
            "retry",
            side_effect=RuntimeError("retry requested"),
        ) as retry:
            try:
                result = dispatch_node_celery_task.run(
                    http_node.id, workflow_history.id, attempt=attempt
                )
            except RuntimeError:
                scheduled.append(retry.call_args.kwargs)
                attempt = retry.call_args.kwargs["kwargs"]["attempt"]
                clear_local()
                continue
        break

    assert result is None
    assert scheduled == [
        {"countdown": 1, "kwargs": {"attempt": 2}},
        {"countdown": 1, "kwargs": {"attempt": 3}},
    ]
    assert mock_dispatch.call_count == 3

    handle_workflow_dispatch_done(history_id=workflow_history.id)
    workflow_history.refresh_from_db()
    assert workflow_history.status == HistoryStatusChoices.SUCCESS
    assert workflow_history.message == ""

    error = (
        f"Error while running workflow {http_node.workflow_id}. Error: Connection reset"
    )
    http_histories = list(
        AutomationNodeHistory.objects.filter(
            workflow_history=workflow_history, node_id=http_node.id
        ).order_by("attempt")
    )
    assert [(h.attempt, h.status) for h in http_histories] == [
        (1, HistoryStatusChoices.RETRIED),
        (2, HistoryStatusChoices.RETRIED),
        (3, HistoryStatusChoices.SUCCESS),
    ]
    assert [h.message for h in http_histories] == [
        f"Retry 1 of 2 scheduled. {error}",
        f"Retry 2 of 2 scheduled. {error}",
        "",
    ]
    assert [
        AutomationNodeResult.objects.get(node_history=h).result for h in http_histories
    ] == [{}, {}, http_response(200).data]
