from django.core.exceptions import PermissionDenied as DjangoPermissionDenied

import pytest
from rest_framework.exceptions import APIException

from baserow.api.exceptions import ThrottledAPIException
from baserow.core.exceptions import PermissionException
from baserow.core.jobs.exceptions import MaxJobCountExceeded
from baserow.core.telemetry.dispatch import (
    DURATION_BUCKETS_MS,
    DispatchOutcome,
    common_outcome_for,
)


class PluginRefused(APIException):
    status_code = 403


@pytest.mark.parametrize(
    "exc,outcome",
    [
        (ThrottledAPIException(), DispatchOutcome.THROTTLED),
        (MaxJobCountExceeded(), DispatchOutcome.THROTTLED),
        (PermissionException(), DispatchOutcome.DENIED),
        (DjangoPermissionDenied(), DispatchOutcome.DENIED),
        (PluginRefused(), DispatchOutcome.DENIED),
        (APIException(), DispatchOutcome.ERROR),
        (ValueError(), DispatchOutcome.ERROR),
    ],
)
def test_common_outcome_for(exc, outcome):
    assert common_outcome_for(exc) == outcome


def test_duration_buckets_reach_past_the_slowest_action():
    assert DURATION_BUCKETS_MS == sorted(DURATION_BUCKETS_MS)
    assert DURATION_BUCKETS_MS[-1] >= 120_000 * 2
