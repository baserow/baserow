from opentelemetry import metrics

from baserow.contrib.builder.workflow_actions.exceptions import (
    BuilderWorkflowActionCannotBeDispatched,
)
from baserow.contrib.builder.workflow_actions.types import BuilderDispatchOutcome
from baserow.core.services.exceptions import (
    DispatchException,
    InvalidContextContentDispatchException,
    InvalidContextDispatchException,
    PermissionDeniedDispatchException,
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.telemetry.dispatch import DURATION_BUCKETS_MS, common_outcome_for

meter = metrics.get_meter(__name__)

# No ids in any attribute: a builder or action id per series would give the
# backend one series per action.
builder_workflow_action_dispatch_counter = meter.create_counter(
    "baserow.builder.workflow_action.dispatch",
    unit="1",
    description="Builder workflow actions dispatched, by type and outcome.",
)
builder_workflow_action_dispatch_duration = meter.create_histogram(
    "baserow.builder.workflow_action.dispatch.duration",
    unit="ms",
    description="How long a builder workflow action dispatch took.",
    explicit_bucket_boundaries_advisory=DURATION_BUCKETS_MS,
)


def outcome_for(exc: Exception) -> BuilderDispatchOutcome:
    """
    What a builder workflow action dispatch that raised became, for analytics. A
    deactivated action type is refused like a missing permission, so it is
    `denied`.

    :param exc: What the dispatch raised.
    :return: The outcome.
    """

    if isinstance(exc, PermissionDeniedDispatchException):
        return BuilderDispatchOutcome.DENIED
    if isinstance(exc, ServiceImproperlyConfiguredDispatchException):
        return BuilderDispatchOutcome.MISCONFIGURED
    if isinstance(
        exc, (InvalidContextDispatchException, InvalidContextContentDispatchException)
    ):
        return BuilderDispatchOutcome.INVALID_INPUT
    if isinstance(exc, DispatchException):
        return BuilderDispatchOutcome.FAILED
    if isinstance(exc, BuilderWorkflowActionCannotBeDispatched):
        return BuilderDispatchOutcome.NOT_DISPATCHABLE
    return BuilderDispatchOutcome(common_outcome_for(exc))


def record_builder_workflow_action_dispatched(
    sender, workflow_action, outcome, duration_ms, **kwargs
):
    attributes = {
        "action_type": workflow_action.get_type().type,
        "outcome": str(outcome),
        "is_published": workflow_action.page.builder.workspace_id is None,
    }
    builder_workflow_action_dispatch_counter.add(1, attributes)
    builder_workflow_action_dispatch_duration.record(duration_ms, attributes)
