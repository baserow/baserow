"""Bind Drive subscriptions to live Automation nodes and commit accepted events."""

from datetime import timedelta

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from loguru import logger

from baserow.config.celery import app
from baserow.contrib.automation.history.constants import HistoryStatusChoices
from baserow.contrib.automation.nodes.models import AutomationNode
from baserow.contrib.automation.workflows.constants import WorkflowState
from baserow.contrib.automation.workflows.models import AutomationWorkflow
from baserow.contrib.integrations.google.drive_triggers import (
    GoogleDriveTriggerServiceType,
)
from baserow.contrib.integrations.google.models import (
    GoogleDriveObservation,
    GoogleDriveSubscription,
    GoogleIntegration,
)
from baserow.core.integrations.handler import IntegrationHandler
from baserow.core.models import WorkspaceUser
from baserow.core.services.exceptions import DispatchException


def live_nodes():
    """Exclude archived copies and trashed originals, including their workspaces."""
    return AutomationNode.objects.filter(
        workflow__state=WorkflowState.LIVE,
        workflow__automation__published_from__in=AutomationWorkflow.objects.all(),
        service__trashed=False,
        service__integration__trashed=False,
    )


@app.task(queue="export")
def schedule_drive_polls():
    """Sweep retired subscriptions and fan out a bounded batch, oldest first."""
    subscriptions = GoogleDriveSubscription.objects
    stale = list(
        subscriptions.exclude(
            service_id__in=live_nodes().values("service_id")
        ).values_list("pk", flat=True)[:100]
    )
    subscriptions.filter(pk__in=stale).delete()
    for pk in (
        subscriptions.filter(due__lte=timezone.now())
        .order_by("due", "pk")
        .values_list("pk", flat=True)[:100]
    ):
        poll_drive_subscription.delay(pk)


def active_node(state):
    """Check generation, integration ownership and node type before every request."""
    node = (
        live_nodes()
        .filter(service_id=state.service_id)
        .select_related("workflow__automation__published_from__automation", "service")
        .first()
    )
    if not node:
        return None
    service = node.service.specific
    kind = service.get_type()
    node_type = node.get_type()
    if (
        not isinstance(kind, GoogleDriveTriggerServiceType)
        or node_type.service_type != kind.type
    ):
        return None
    node_type.check_service_belongs_to_workflow(node.workflow, service)
    account = kind.get_oauth_integration(service)
    if not account.connected or account.generation != state.generation:
        return None
    # Publishing copies the connection with its sign-in timestamp. Require the
    # originating grant to still exist, even if the draft has since been edited.
    original = node.workflow.automation.published_from
    sources = GoogleIntegration.objects.filter(
        application__workspace_id=original.automation.workspace_id,
        account_id=account.account_id,
        connected_by_id=account.connected_by_id,
        connected_client=account.connected_client,
        connected_at=account.connected_at,
    ).only("application_id")
    if not any(
        IntegrationHandler().is_integration_usable(
            source, application_id=original.automation_id
        )
        for source in sources
    ):
        return None
    if not WorkspaceUser.objects.filter(
        workspace_id=original.automation.workspace_id,
        user_id=account.connected_by_id,
    ).exists():
        return None
    return node


@app.task(queue="export")
def poll_drive_subscription(pk):
    """Claim a two-minute lease, then fetch outside transactions so OAuth can rotate."""
    now = timezone.now()
    lease = now + timedelta(minutes=2)
    rows = GoogleDriveSubscription.objects.filter(pk=pk)
    if not rows.filter(due__lte=now).update(due=lease):
        return
    claimed = rows.filter(due=lease)
    state = claimed.first()
    if not state:
        return
    try:
        if not (node := active_node(state)):
            claimed.delete()
            return
        service = node.service.specific
        kind = service.get_type()
        token, changes = kind.fetch_page(service, state.cursor)
        for file in kind.observed_files(service, changes, state.baseline):
            if not deliver(claimed, node.workflow_id, service, kind, file):
                raise RuntimeError("Workflow did not accept the event.")
        claimed.update(
            cursor=token,
            baseline=state.baseline or now,
            failures=0,
            last_error="",
            due=timezone.now() + timedelta(seconds=60),
        )
    except Exception as exc:
        # Never log provider bodies, tokens or formulas. Leave the cursor untouched.
        delay = max(
            min(3600, 60 * 2 ** min(state.failures, 6)),
            min(86400, getattr(exc, "retry_after", None) or 0),
        )
        message = (
            str(exc)
            if isinstance(exc, DispatchException)
            else "Drive event delivery failed."
        )
        logger.warning(
            "Drive subscription {}: {} ({})", pk, message, type(exc).__name__
        )
        claimed.update(
            failures=F("failures") + 1,
            last_error=message,
            due=timezone.now() + timedelta(seconds=delay),
        )


@transaction.atomic
def deliver(claimed, workflow_id, service, kind, file):
    """Commit one observation with its history. Retried pages skip accepted versions."""
    if (
        not AutomationWorkflow.objects.select_for_update(of=("self",))
        .filter(pk=workflow_id, state=WorkflowState.LIVE)
        .first()
    ):
        return False
    state = claimed.select_for_update().first()
    if not state or not active_node(state):
        return False
    seen = GoogleDriveObservation.objects.filter(subscription=state, file_id=file["id"])
    version = int(file["version"])
    if seen.exists() and (
        kind.event_kind == "created" or seen.filter(version__gte=version).exists()
    ):
        return True
    histories = kind.on_event([service], file)
    if not any(
        getattr(h, "status", None) == HistoryStatusChoices.STARTED for h in histories
    ):
        return False
    GoogleDriveObservation.objects.update_or_create(
        subscription=state, file_id=file["id"], defaults={"version": version}
    )
    return True
