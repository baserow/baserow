from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Dict

from baserow.core.telemetry.dispatch import DispatchOutcome
from baserow.core.workflow_actions.models import WorkflowAction
from baserow.core.workflow_actions.types import WorkflowActionDict


class BuilderWorkflowActionDict(WorkflowActionDict):
    page_id: int
    element_id: int
    event: str


@dataclass
class UpdatedBuilderWorkflowAction:
    workflow_action: WorkflowAction
    original_values: Dict[str, Any]
    new_values: Dict[str, Any]


class BuilderDispatchOutcome(StrEnum):
    """
    What became of a builder workflow action dispatch. Holds every
    `DispatchOutcome` value.
    """

    COMPLETED = DispatchOutcome.COMPLETED.value
    # The service raised while running.
    FAILED = DispatchOutcome.FAILED.value
    THROTTLED = DispatchOutcome.THROTTLED.value
    DENIED = DispatchOutcome.DENIED.value
    ERROR = DispatchOutcome.ERROR.value
    # The service isn't configured well enough to run.
    MISCONFIGURED = "misconfigured"
    # What the page sent, like a form's values, was refused.
    INVALID_INPUT = "invalid_input"
    # The action runs in the browser, so the server can't run it.
    NOT_DISPATCHABLE = "not_dispatchable"
