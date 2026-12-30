from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.test import RequestFactory
from django.test.utils import override_settings

import pytest
from freezegun import freeze_time
from redis.exceptions import RedisError

from baserow.api.exceptions import ThrottledAPIException
from baserow.throttling.handler import FailedAttemptsThrottle, limit_failed_attempts
from baserow.throttling.types import RateLimit

ONE_PER_MINUTE = (RateLimit(period_in_seconds=60, number_of_calls=1),)
FIVE_PER_MINUTE = (RateLimit(period_in_seconds=60, number_of_calls=5),)


def attempt(success, scope="scope", ident="1", ip="1.1.1.1", on_check=None, **kwargs):
    request = RequestFactory().post("/", REMOTE_ADDR=ip)
    kwargs.setdefault("rate_limits", ONE_PER_MINUTE)
    try:
        with limit_failed_attempts(request, scope, ident, **kwargs):
            if on_check:
                on_check()
            if not success:
                raise ValueError()
    except ValueError:
        return "failed"
    except ThrottledAPIException:
        return "refused"
    return "succeeded"


@freeze_time("2024-01-01 12:00:00")
def test_only_failed_attempts_count():
    assert attempt(True) == "succeeded"
    assert attempt(True) == "succeeded"
    assert attempt(False) == "failed"
    assert attempt(True) == "refused"


@freeze_time("2024-01-01 12:00:00")
def test_scopes_and_idents_have_their_own_limit():
    assert attempt(False) == "failed"
    assert attempt(False, ident="2") == "failed"
    assert attempt(False, scope="other") == "failed"
    assert attempt(False) == "refused"


@freeze_time("2024-01-01 12:00:00")
def test_without_rate_limits_nothing_is_refused():
    assert [attempt(False, rate_limits=()) for _ in range(3)] == ["failed"] * 3


@freeze_time("2024-01-01 12:00:00")
@override_settings(BASEROW_THROTTLE_IP_ENABLED=True)
def test_refused_attempt_does_not_count_for_the_ip():
    limits = {"ip_rate_limits": (RateLimit(60, 2),)}

    assert attempt(False, **limits) == "failed"
    assert attempt(False, **limits) == "refused"
    assert attempt(False, ident="2", **limits) == "failed"
    assert attempt(False, ident="3", **limits) == "refused"


def test_parallel_attempts_are_counted_before_the_check():
    # Without counting first, all of them would be checking at the same time.
    workers = 20
    start = Barrier(workers)
    checked = []

    def run(_):
        start.wait(timeout=10)
        return attempt(
            False, rate_limits=FIVE_PER_MINUTE, on_check=lambda: checked.append(1)
        )

    with ThreadPoolExecutor(workers) as executor:
        results = list(executor.map(run, range(workers)))

    assert results.count("failed") == 5
    assert results.count("refused") == 15
    assert len(checked) == 5


@freeze_time("2024-01-01 12:00:00")
def test_attempt_counts_while_the_check_is_running():
    during_check = []

    assert (
        attempt(True, on_check=lambda: during_check.append(attempt(True)))
        == "succeeded"
    )
    assert during_check == ["refused"]
    assert attempt(True) == "succeeded"


@freeze_time("2024-01-01 12:00:00")
@override_settings(BASEROW_THROTTLE_IP_ENABLED=True)
def test_nothing_counts_when_the_attempt_could_not_be_counted():
    limits = {"ip_rate_limits": ONE_PER_MINUTE}
    allow_request = FailedAttemptsThrottle.allow_request

    def fail_after_ip(self, request, view):
        if self.scope == "scope":
            raise RedisError()
        return allow_request(self, request, view)

    with patch.object(FailedAttemptsThrottle, "allow_request", fail_after_ip):
        with pytest.raises(RedisError):
            attempt(True, **limits)

    assert attempt(True, **limits) == "succeeded"


@freeze_time("2024-01-01 12:00:00")
def test_failing_to_give_the_attempt_back_does_not_change_the_result():
    with patch.object(FailedAttemptsThrottle, "release", side_effect=RedisError()):
        assert attempt(True) == "succeeded"
        assert attempt(True) == "refused"
