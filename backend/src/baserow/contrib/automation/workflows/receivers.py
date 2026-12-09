from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.dispatch import receiver

from baserow.contrib.automation.history.models import AutomationWorkflowHistory
from baserow.contrib.automation.models import Automation
from baserow.contrib.automation.nodes.models import AutomationNode
from baserow.contrib.automation.workflows.analytics import (
    RunSummary,
    node_types_by_id,
    sorted_unique,
    trigger_id_of,
    trigger_type_of,
)
from baserow.contrib.automation.workflows.constants import WORKFLOW_DIRTY_CACHE_KEY
from baserow.contrib.automation.workflows.last_viewed_types import (
    AutomationWorkflowLastViewedItemType,
)
from baserow.contrib.automation.workflows.models import AutomationWorkflow
from baserow.contrib.automation.workflows.signals import (
    automation_workflow_disabled,
    automation_workflow_loaded,
    automation_workflow_published,
    automation_workflow_run_finished,
    automation_workflow_test_run_started,
)
from baserow.contrib.automation.workflows.telemetry import record_run_finished
from baserow.core.cache import global_cache
from baserow.core.integrations.signals import integration_changed
from baserow.core.last_viewed.handler import LastViewedHandler
from baserow.core.posthog import capture_application_event
from baserow.core.signals import workspace_deleted
from baserow.core.subjects import UserSubjectType


@receiver(automation_workflow_loaded)
def automation_workflow_loaded_mark_last_viewed(sender, workflow, user, **kwargs):
    LastViewedHandler.schedule_mark_viewed(
        user, AutomationWorkflowLastViewedItemType.type, workflow.id
    )


@receiver(workspace_deleted)
def delete_published_automations_of_deleted_workspace(sender, workspace_id, **kwargs):
    # A published automation has no workspace of its own, so it isn't trashed with
    # the workspace it was published from. It's deleted instead, as it is when its
    # workflow or automation is deleted, so that it stops running.
    Automation.objects.filter(
        published_from__automation__workspace_id=workspace_id
    ).delete()


@receiver(integration_changed)
def integration_changed_mark_workflows_changed(sender, integration_id: int, **kwargs):
    """
    Marks every workflow with a node that uses the integration as changed, so that
    its next test run makes a new copy instead of reusing one that still has the
    integration as it was. The copies aren't marked: their nodes use the copies of
    the integrations made with them, and keep them, as a published workflow does.

    :param integration_id: The integration that was changed, deleted or restored.
    """

    workflow_ids = (
        AutomationNode.objects.filter(service__integration_id=integration_id)
        .values_list("workflow_id", flat=True)
        .distinct()
    )
    for workflow_id in workflow_ids:
        global_cache.update(
            WORKFLOW_DIRTY_CACHE_KEY.format(workflow_id), lambda _: True
        )


def _run_distinct_id(original_workflow: AutomationWorkflow) -> str:
    """Who a run, or anything else no member did, is captured under."""

    return f"automation_workflow_{original_workflow.id}"


@receiver(automation_workflow_published)
def capture_workflow_published(
    sender, user, workflow: AutomationWorkflow, is_first_publish=None, **kwargs
):
    """
    What the member published, as counts and types.

    :param workflow: The published copy. Its automation was published from the
        draft workflow, whose automation the event is captured under.
    """

    if not settings.POSTHOG_ENABLED:
        return

    def capture():
        draft_workflow = workflow.automation.published_from
        node_types = node_types_by_id(workflow)
        types = node_types.values()
        capture_application_event(
            draft_workflow.automation,
            user,
            "automation_workflow_published",
            {
                "automation_id": draft_workflow.automation_id,
                "workflow_id": draft_workflow.id,
                "trigger_type": node_types.get(trigger_id_of(workflow)),
                "node_count": len(node_types),
                "node_types": sorted_unique(types),
                "has_router": "router" in types,
                "has_iterator": "iterator" in types,
                "is_first_publish": is_first_publish,
            },
        )

    # Read once the publication committed, and robustly: the signal isn't sent
    # robustly, and a failure here must not fail the publication.
    transaction.on_commit(capture, robust=True)


@receiver(automation_workflow_test_run_started)
def capture_test_run_started(
    sender, user, workflow: AutomationWorkflow, simulate_until_node, **kwargs
):
    """
    A test run the member asked for in the editor. Its end is captured by
    `capture_run_finished`, unless it only runs up to one node.

    :param workflow: The draft workflow.
    :param simulate_until_node: The node the test runs up to, None for a full
        test run.
    """

    if not settings.POSTHOG_ENABLED:
        return

    properties = {
        "automation_id": workflow.automation_id,
        "workflow_id": workflow.id,
        "trigger_type": trigger_type_of(workflow),
        "simulate_until_node_type": (
            simulate_until_node.get_type().type if simulate_until_node else None
        ),
    }
    automation = workflow.automation
    transaction.on_commit(
        lambda: capture_application_event(
            automation, user, "automation_test_run_started", properties
        ),
        robust=True,
    )


@receiver(automation_workflow_disabled)
def capture_workflow_disabled(sender, workflow: AutomationWorkflow, reason, **kwargs):
    """
    A published workflow Baserow disabled. Nobody did, so it's captured without a
    person.

    :param workflow: The published workflow.
    """

    if not settings.POSTHOG_ENABLED:
        return

    original_workflow = workflow.get_original()
    capture_application_event(
        original_workflow.automation,
        None,
        "automation_workflow_disabled",
        {
            "automation_id": original_workflow.automation_id,
            "workflow_id": original_workflow.id,
            "reason": reason,
        },
        distinct_id=_run_distinct_id(original_workflow),
    )


def _original_workflow_of(workflow_history: AutomationWorkflowHistory):
    """
    The draft workflow of a run, with its automation, which every path that ends
    a run often has loaded already. Its workflow may be in the trash.
    """

    if AutomationWorkflowHistory.original_workflow.is_cached(workflow_history):
        return workflow_history.original_workflow
    return AutomationWorkflow.objects_and_trash.select_related("automation").get(
        id=workflow_history.original_workflow_id
    )


@receiver(automation_workflow_run_finished)
def capture_run_finished(
    sender,
    workflow_history: AutomationWorkflowHistory,
    summary: RunSummary,
    **kwargs,
):
    """
    One event per run, whichever way it ended. A test run is captured as the
    member who started it, every other run without a person. Nothing here may
    read the run's payload or what its nodes returned.
    """

    if not settings.POSTHOG_ENABLED:
        return

    original_workflow = _original_workflow_of(workflow_history)
    properties = {
        "automation_id": original_workflow.automation_id,
        "workflow_id": original_workflow.id,
        "trigger_type": summary.trigger_type,
        "status": workflow_history.status,
        "is_test_run": workflow_history.is_test_run,
        "duration_ms": summary.duration_ms,
        "triggered_by_type": (
            None
            if workflow_history.triggered_by_id is None
            else workflow_history.triggered_by_user_type
            or workflow_history.triggered_by_type
        ),
        "status_code": summary.status_code,
        **summary.node_stats,
    }

    user = None
    if (
        workflow_history.is_test_run
        and workflow_history.triggered_by_id is not None
        and workflow_history.triggered_by_type == UserSubjectType.type
    ):
        user = (
            get_user_model().objects.filter(id=workflow_history.triggered_by_id).first()
        )

    capture_application_event(
        original_workflow.automation,
        user,
        "automation_workflow_run_finished",
        properties,
        distinct_id=_run_distinct_id(original_workflow),
    )


automation_workflow_run_finished.connect(record_run_finished)
