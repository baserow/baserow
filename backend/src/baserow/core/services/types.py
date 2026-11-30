from dataclasses import dataclass, field
from datetime import date, datetime
from typing import NamedTuple, NewType, Optional, TypedDict, TypeVar

from baserow.core.formula.runtime_formula_context import RuntimeFormulaContext
from baserow.core.formula.types import BaserowFormulaObject
from baserow.core.services.models import Service


class ServiceDict(TypedDict):
    id: int
    integration_id: int
    type: str
    sample_data: dict
    sample_data_table_ids: Optional[list[int]]


class ServiceFilterDict(TypedDict):
    id: Optional[int]
    service: int
    type: str
    value: str


class RuntimeFilterDate(date):
    """A selected calendar day to compare in the target field's timezone."""


class ServiceSortDict(TypedDict):
    id: Optional[int]
    service: int
    field: int
    order: str


@dataclass
class PendingDispatch:
    """
    Returned inside a `DispatchResult` by a service whose work is not finished
    when `dispatch_data()` returns, e.g. a service that waits for a point in
    time. The consumer that owns the run (the automation runner) persists the
    node, frees the worker and calls `ServiceType.resume_dispatch()` once
    `resume_at` has passed. The builder and dashboard dispatchers do not
    support it.
    """

    # When to resume. None is reserved for waiters resumed by an external
    # event, which no consumer supports yet: the automation runner refuses it.
    resume_at: Optional[datetime] = None
    # JSON-serialisable state handed back to `resume_dispatch()`.
    state: dict = field(default_factory=dict)


@dataclass
class DispatchResult:
    data: dict = field(default_factory=dict)
    status: int = 200
    output_uid: str = ""
    # When set, the runner redirects execution to this service instead of
    # resolving the natural next step. Used to implement conditional jumps.
    destination_service_id: Optional[int] = None
    # When set, the automation runner starts the child workflow independently and
    # asynchronously polls for its response. These fields are internal and must not
    # be saved as reusable sample data.
    deferred_workflow_id: Optional[int] = field(
        default=None, metadata={"exclude_from_sample_data": True}
    )
    deferred_history_id: Optional[int] = field(
        default=None, metadata={"exclude_from_sample_data": True}
    )
    deferred_timeout_seconds: Optional[int] = field(
        default=None, metadata={"exclude_from_sample_data": True}
    )
    # When set, the service has not finished its work: the automation runner
    # suspends the node and resumes it later. Internal, never sample data.
    pending: Optional[PendingDispatch] = field(
        default=None, metadata={"exclude_from_sample_data": True}
    )


@dataclass
class UpdatedService:
    service: Service
    original_service_values: dict[str, any]
    new_service_values: dict[str, any]


class FormulaToResolve(NamedTuple):
    key: str
    formula: BaserowFormulaObject
    ensurer: callable
    label: str


ServiceDictSubClass = TypeVar("ServiceDictSubClass", bound="ServiceDict")

ServiceFilterDictSubClass = TypeVar(
    "ServiceFilterDictSubClass", bound="ServiceFilterDict"
)

ServiceSortDictSubClass = TypeVar("ServiceSortDictSubClass", bound="ServiceSortDict")

ServiceSubClass = TypeVar("ServiceSubClass", bound="Service")

ServiceForUpdate = NewType("ServiceForUpdate", Service)

RuntimeFormulaContextSubClass = TypeVar(
    "RuntimeFormulaContextSubClass", bound=RuntimeFormulaContext
)
