from opentelemetry import metrics

from baserow.contrib.automation.history.models import AutomationWorkflowHistory
from baserow.contrib.automation.workflows.analytics import RunSummary
from baserow.core.telemetry.dispatch import DURATION_BUCKETS_MS

meter = metrics.get_meter(__name__)

# No ids in any attribute: an automation or workflow id per series would give the
# backend one series per workflow.
automation_workflow_run_counter = meter.create_counter(
    "baserow.automation.workflow.run",
    unit="1",
    description="Automation workflow runs that ended, by trigger type and status.",
)
automation_workflow_run_duration = meter.create_histogram(
    "baserow.automation.workflow.run.duration",
    unit="ms",
    description="How long an automation workflow run took, from start to end.",
    explicit_bucket_boundaries_advisory=DURATION_BUCKETS_MS,
)


def record_run_finished(
    sender,
    workflow_history: AutomationWorkflowHistory,
    summary: RunSummary,
    **kwargs,
) -> None:
    attributes = {
        "trigger_type": summary.trigger_type or "unknown",
        "status": workflow_history.status,
        "is_test_run": workflow_history.is_test_run,
    }
    automation_workflow_run_counter.add(1, attributes)
    if summary.duration_ms is not None:
        automation_workflow_run_duration.record(summary.duration_ms, attributes)
