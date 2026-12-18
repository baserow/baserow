"""
What the automation's PostHog events and OpenTelemetry metrics read from a
workflow and its runs: types, counts and statuses only, never a name, a payload or
what a node returned.
"""

from typing import Dict, Iterable, List, Optional

from django.contrib.contenttypes.models import ContentType

from baserow.contrib.automation.history.constants import HistoryStatusChoices
from baserow.contrib.automation.history.models import (
    AutomationNodeHistory,
    AutomationWorkflowHistory,
    AutomationWorkflowHistoryResponse,
)
from baserow.contrib.automation.nodes.models import AutomationNode
from baserow.contrib.automation.nodes.registries import automation_node_type_registry
from baserow.contrib.automation.workflows.models import AutomationWorkflow
from baserow.core.registry import InstanceTypeDoesNotExist

HTTP_TRIGGER_TYPE = "http_trigger"


def node_type_for_content_type(content_type_id: Optional[int]) -> Optional[str]:
    """
    :param content_type_id: The content type of a node.
    :return: The node's type, or None when it's unknown or no longer registered.
    """

    if content_type_id is None:
        return None
    model = ContentType.objects.get_for_id(content_type_id).model_class()
    try:
        return automation_node_type_registry.get_by_model(model).type
    except InstanceTypeDoesNotExist:
        return None


def node_types_by_id(workflow: AutomationWorkflow) -> Dict[int, Optional[str]]:
    """
    :param workflow: A workflow.
    :return: The type of each of its nodes, trashed ones excluded, by node id, in
        one query.
    """

    rows = AutomationNode.objects.filter(workflow=workflow).values_list(
        "id", "content_type_id"
    )
    return {id_: node_type_for_content_type(ct) for id_, ct in rows}


def trigger_id_of(workflow: AutomationWorkflow) -> Optional[int]:
    """
    :param workflow: A workflow.
    :return: The id of its trigger, read from its graph without a query.
    """

    trigger_id = workflow.graph.get(workflow.get_graph_handler().GRAPH_ROOT_KEY)
    return None if trigger_id is None else int(trigger_id)


def trigger_type_of(workflow: AutomationWorkflow) -> Optional[str]:
    """
    :param workflow: A workflow.
    :return: The type of its trigger, or None when it has none.
    """

    trigger_id = trigger_id_of(workflow)
    if trigger_id is None:
        return None
    content_type_id = (
        AutomationNode.objects_and_trash.filter(id=trigger_id)
        .values_list("content_type_id", flat=True)
        .first()
    )
    return node_type_for_content_type(content_type_id)


def sorted_unique(values: Iterable[Optional[str]]) -> List[str]:
    return sorted({value for value in values if value})


class RunSummary:
    """
    What the run-finished event and metrics say about one run. Each part is read
    once, when first needed, so that the PostHog receiver and the OpenTelemetry
    one, which get the same summary with the signal, share the queries.
    """

    def __init__(self, workflow_history: AutomationWorkflowHistory):
        self.history = workflow_history
        self._trigger_type = None
        self._trigger_type_read = False
        self._node_stats = None

    @property
    def trigger_type(self) -> Optional[str]:
        if not self._trigger_type_read:
            self._trigger_type = trigger_type_of(self.history.workflow)
            self._trigger_type_read = True
        return self._trigger_type

    @property
    def duration_ms(self) -> Optional[int]:
        if self.history.completed_on is None:
            return None
        delta = self.history.completed_on - self.history.started_on
        return round(delta.total_seconds() * 1000)

    @property
    def node_stats(self) -> dict:
        """The node dispatches of the run, in one query."""

        if self._node_stats is None:
            rows = AutomationNodeHistory.objects.filter(
                workflow_history_id=self.history.id
            ).values_list("status", "node__content_type_id")
            dispatch_count = retry_count = 0
            failed_node_type = None
            for status, content_type_id in rows:
                if status == HistoryStatusChoices.RETRIED:
                    retry_count += 1
                    continue
                dispatch_count += 1
                if status == HistoryStatusChoices.ERROR and failed_node_type is None:
                    failed_node_type = node_type_for_content_type(content_type_id)
            self._node_stats = {
                "node_dispatch_count": dispatch_count,
                "retry_count": retry_count,
                "failed_node_type": failed_node_type,
            }
        return self._node_stats

    @property
    def status_code(self) -> Optional[int]:
        """
        The status code of the response an HTTP trigger run produced: what the
        caller gets back when the trigger waits for the response. A caller that
        doesn't wait gets a 204 right away, and one that gave up waiting a 504.
        Every other run gets a default response nobody reads, so it's None for
        them.
        """

        if self.trigger_type != HTTP_TRIGGER_TYPE:
            return None
        return (
            AutomationWorkflowHistoryResponse.objects.filter(
                workflow_history_id=self.history.id
            )
            .values_list("status_code", flat=True)
            .first()
        )
