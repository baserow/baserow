from opentelemetry import metrics
from rest_framework.exceptions import ValidationError

from baserow.contrib.dashboard.data_sources.exceptions import (
    DashboardDataSourceImproperlyConfigured,
)
from baserow.contrib.dashboard.data_sources.types import DashboardDispatchOutcome
from baserow.core.services.exceptions import (
    DispatchException,
    DoesNotExist,
    InvalidContextContentDispatchException,
    InvalidContextDispatchException,
    PermissionDeniedDispatchException,
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.telemetry.dispatch import DURATION_BUCKETS_MS, common_outcome_for

meter = metrics.get_meter(__name__)

# No ids in any attribute: a dashboard or data source id per series would give
# the backend one series per data source.
dashboard_data_source_dispatch_counter = meter.create_counter(
    "baserow.dashboard.data_source.dispatch",
    unit="1",
    description="Dashboard data sources dispatched, by service type and outcome.",
)
dashboard_data_source_dispatch_duration = meter.create_histogram(
    "baserow.dashboard.data_source.dispatch.duration",
    unit="ms",
    description="How long a dashboard data source dispatch took.",
    explicit_bucket_boundaries_advisory=DURATION_BUCKETS_MS,
)


def outcome_for(exc: Exception) -> DashboardDispatchOutcome:
    """
    What a dashboard data source dispatch that raised became, for analytics.

    :param exc: What the dispatch raised.
    :return: The outcome.
    """

    if isinstance(exc, PermissionDeniedDispatchException):
        return DashboardDispatchOutcome.DENIED
    if isinstance(
        exc,
        (
            DashboardDataSourceImproperlyConfigured,
            ServiceImproperlyConfiguredDispatchException,
        ),
    ):
        return DashboardDispatchOutcome.MISCONFIGURED
    # `InvalidDashboardFilterValue` is a `ValidationError`.
    if isinstance(
        exc,
        (
            ValidationError,
            InvalidContextDispatchException,
            InvalidContextContentDispatchException,
        ),
    ):
        return DashboardDispatchOutcome.INVALID_INPUT
    if isinstance(exc, (DispatchException, DoesNotExist)):
        return DashboardDispatchOutcome.FAILED
    return DashboardDispatchOutcome(common_outcome_for(exc))


def record_data_source_dispatched(
    sender, data_source, outcome, duration_ms, is_public, **kwargs
):
    service = data_source.service
    attributes = {
        "service_type": service.get_type().type if service else "none",
        "outcome": str(outcome),
        "is_public": is_public,
    }
    dashboard_data_source_dispatch_counter.add(1, attributes)
    dashboard_data_source_dispatch_duration.record(duration_ms, attributes)
