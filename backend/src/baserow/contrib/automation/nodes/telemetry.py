from django.db import transaction

from opentelemetry import metrics

from baserow.contrib.automation.history.models import AutomationNodeHistory
from baserow.contrib.automation.nodes.models import AutomationNode

meter = metrics.get_meter(__name__)

# No ids in any attribute: a node id per series would give the backend one series
# per node. Node dispatches go to OpenTelemetry only, never to PostHog: a run
# dispatches many of them.
automation_node_dispatch_counter = meter.create_counter(
    "baserow.automation.node.dispatch",
    unit="1",
    description="Automation node dispatches, by node type and status.",
)


def record_node_dispatched(
    sender, node: AutomationNode, node_history: AutomationNodeHistory, **kwargs
) -> None:
    """
    Counts one attempt of a node, once its history entry has its final status:
    connected to `automation_node_dispatch_completed`, and called by the handler
    for the attempts that failed or are retried, which send no signal.
    """

    def record():
        automation_node_dispatch_counter.add(
            1,
            {
                "node_type": node.get_type().type,
                "status": node_history.status,
                "is_test_run": node_history.workflow_history.is_test_run,
            },
        )

    # A deadlock can roll the attempt back, and a broken counter must never
    # interrupt dispatch or prevent the next task from being scheduled.
    transaction.on_commit(record, robust=True)
