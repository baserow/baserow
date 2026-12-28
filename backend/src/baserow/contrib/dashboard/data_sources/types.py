from dataclasses import dataclass, field
from enum import StrEnum
from typing import NewType, TypedDict

from baserow.core.services.types import ServiceDictSubClass
from baserow.core.telemetry.dispatch import DispatchOutcome

from .models import DashboardDataSource

DashboardDataSourceForUpdate = NewType(
    "DashboardDataSourceForUpdate", DashboardDataSource
)


class DashboardDataSourceDict(TypedDict):
    id: int
    name: str
    order: str
    service: ServiceDictSubClass


@dataclass
class UpdatedDashboardDataSource:
    data_source: DashboardDataSource
    original_values: dict[str, any]
    new_values: dict[str, any]
    original_filter_links: dict[str, list] = field(default_factory=dict)
    updated_filter_widgets: list = field(default_factory=list)


class DashboardDispatchOutcome(StrEnum):
    """
    What became of a dashboard data source dispatch. Holds every
    `DispatchOutcome` value.
    """

    COMPLETED = DispatchOutcome.COMPLETED.value
    # The service raised while running, or the data it reads is gone.
    FAILED = DispatchOutcome.FAILED.value
    THROTTLED = DispatchOutcome.THROTTLED.value
    DENIED = DispatchOutcome.DENIED.value
    ERROR = DispatchOutcome.ERROR.value
    # The data source isn't configured well enough to run.
    MISCONFIGURED = "misconfigured"
    # A filter value the dashboard sent was refused.
    INVALID_INPUT = "invalid_input"
