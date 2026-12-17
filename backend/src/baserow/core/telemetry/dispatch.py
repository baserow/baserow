"""
What the runtime metrics of every module share: the duration buckets of their
histograms and the outcomes an exception maps to. Each module keeps its own
counters and histograms in its own `telemetry.py`, as
`baserow.contrib.database.workflow_actions.telemetry` does.
"""

from enum import StrEnum

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied

from rest_framework.exceptions import APIException

from baserow.api.exceptions import ThrottledAPIException
from baserow.core.exceptions import PermissionException
from baserow.core.jobs.exceptions import MaxJobCountExceeded

# The SDK's default boundaries stop at 10s, while an HTTP action's timeout goes
# up to 120s and its watchdog allows twice that, so every slow endpoint would
# land in the same bucket as a timeout.
DURATION_BUCKETS_MS = [
    5,
    10,
    25,
    50,
    100,
    250,
    500,
    1000,
    2500,
    5000,
    10000,
    30000,
    60000,
    120000,
    240000,
]


class DispatchOutcome(StrEnum):
    """
    The outcomes every module's runtime events share. A module that needs more
    defines its own enum with these values plus its own, so the same outcome reads
    the same in every module.
    """

    # Baserow ran it.
    COMPLETED = "completed"
    # One of the actions it ran failed.
    FAILED = "failed"
    # Refused for carrying too much traffic.
    THROTTLED = "throttled"
    # Refused because the user may not run it.
    DENIED = "denied"
    # Anything else that raised.
    ERROR = "error"


def common_outcome_for(exc: Exception) -> DispatchOutcome:
    """
    What a dispatch that raised became, for the exceptions any module can meet. A
    module checks its own exceptions first and falls back on this.

    :param exc: What the dispatch raised.
    :return: `throttled`, `denied` or `error`.
    """

    if isinstance(exc, (ThrottledAPIException, MaxJobCountExceeded)):
        # The per-user job cap is a throttle too: both refuse a dispatch for
        # carrying too much traffic, not for anything wrong with it.
        return DispatchOutcome.THROTTLED
    # A 403 from outside core is a plugin refusing the dispatch, a SaaS quota for
    # instance, which core has no error code for.
    if isinstance(exc, (PermissionException, DjangoPermissionDenied)) or (
        isinstance(exc, APIException) and exc.status_code == 403
    ):
        return DispatchOutcome.DENIED
    return DispatchOutcome.ERROR
