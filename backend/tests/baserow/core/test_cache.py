import threading
from unittest.mock import Mock, patch
from uuid import uuid4

from django.core.cache import cache
from django.http import HttpRequest
from django.test import override_settings

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from redis.exceptions import LockError

from baserow.config.celery import _TaskRun
from baserow.core.cache import (
    GLOBAL_CACHE_VERSION,
    LocalCacheMiddleware,
    global_cache,
    local_cache,
    redis_lock,
)
from baserow.version import VERSION


# Simulate a Django view
def mock_view(request):
    user_profile = local_cache.get(
        "user_profile", lambda: {"id": 1, "name": "Test User"}
    )
    return user_profile


@pytest.fixture
def middleware():
    """Provide an instance of the middleware."""

    return LocalCacheMiddleware(get_response=mock_view)


def test_cache_storage(middleware):
    """Test that the cache stores and retrieves values correctly."""

    request = HttpRequest()
    response = middleware(request)

    assert response == {"id": 1, "name": "Test User"}

    # Test that the value is cached
    cached_value = local_cache.get("user_profile")
    assert cached_value is None


def test_callable_default():
    """Test that callable defaults are executed and cached."""

    # Check if the callable default was executed
    assert local_cache.get("user_profile", lambda: "test") == "test"


def test_cache_isolation(middleware):
    """Test that the cache is isolated between simulated requests."""

    local_cache.get("user_profile", "before")

    request1 = HttpRequest()
    result = middleware(request1)

    assert result == {"id": 1, "name": "Test User"}
    assert local_cache.get("user_profile", "No Cache") == "No Cache"

    # Simulate a new request and ensure the cache is isolated
    request2 = HttpRequest()
    middleware(request2)

    # Ensure the second request starts with an empty cache
    assert local_cache.get("user_profile", "No Cache") == "No Cache"


def test_cache_cleanup_after_request(middleware):
    """Test that the cache is cleared after the request lifecycle."""

    request = HttpRequest()
    middleware(request)

    # and after the cache, the cache should be cleaned up
    assert local_cache.get("user_profile", "after") == "after"


def test_isolated_scope_reads_fresh_and_merges_its_changes_back():
    with local_cache.context():
        local_cache.get("kept", "outer")
        local_cache.get("elements", "stale")
        local_cache.get("table_1_model", "stale")

        with local_cache.isolated():
            assert local_cache.get_if_cached("kept") is None
            local_cache.get("elements", "fresh")
            local_cache.delete("table_*")

        assert local_cache.get_if_cached("kept") == "outer"
        assert local_cache.get_if_cached("elements") == "fresh"
        assert local_cache.get_if_cached("table_1_model") is None

        with local_cache.isolated():
            local_cache.clear()

        assert local_cache.get_if_cached("kept") is None


@override_settings(BASEROW_USE_LOCAL_CACHE=False)
def test_cache_disabled():
    """
    Test that the cache does not store values when BASEROW_USE_LOCAL_CACHE is False.
    """

    assert local_cache.get("user_profile", lambda: "disabled") == "disabled"
    assert local_cache.get("user_profile") is None


@pytest.mark.parametrize(
    "key",
    [
        "foo",
        "foo_bar",
        "foo_bar_123",
    ],
)
def test_get_versioned_cache_key(key):
    result = global_cache._get_versioned_cache_key(key)
    assert result == f"{VERSION}_{GLOBAL_CACHE_VERSION}_{key}__version_0"


def test_global_get_supports_value_dependent_and_custom_lock_timeouts():
    key = f"value-dependent-timeout-{uuid4().hex}"
    mock_lock = Mock()

    with (
        patch.object(cache, "lock", return_value=mock_lock) as mocked_lock,
        patch.object(cache, "set") as mocked_set,
    ):
        result = global_cache.get(
            key,
            default=lambda: False,
            timeout=lambda ready: 300 if ready else 30,
            lock_timeout=45,
        )

    cache_key = global_cache._get_versioned_cache_key(key)
    assert result is False
    mocked_lock.assert_called_once_with(f"{cache_key}__lock", timeout=45)
    mocked_set.assert_called_once_with(cache_key, False, timeout=30)
    mock_lock.acquire.assert_called_once_with()
    mock_lock.release.assert_called_once_with()


def test_global_update_with_literal_default_value():
    def callback(data):
        return data + " world"

    result = global_cache.update(
        key="my-key",
        callback=callback,
        default_value="hello",
    )

    assert result == "hello world"

    cached_value = global_cache.get("my-key")
    assert cached_value == "hello world"


def test_global_update_with_callable_default_value():
    def callback(data):
        data.append("bar")
        return data

    result = global_cache.update(
        key="my-key", callback=callback, default_value=lambda: [], timeout=60
    )

    assert result == ["bar"]


def test_global_update_with_existing_cache_value():
    global_cache.get("my-key", lambda: ["apple", "banana"])

    def callback(data):
        data.append("cherry")
        return data

    result = global_cache.update(
        key="my-key", callback=callback, default_value=lambda: [], timeout=60
    )

    assert result == ["apple", "banana", "cherry"]


def test_global_update_with_locking():
    def callback(data):
        return data

    mock_lock = Mock()
    mock_lock.acquire = Mock()
    mock_lock.release = Mock()

    with patch.object(cache, "lock", return_value=mock_lock) as mocked_lock:
        global_cache.update(
            key="my-key", callback=callback, default_value="foo", timeout=60
        )

        # Ensure the lock was acquired and released
        cache_key = global_cache._get_versioned_cache_key("my-key")
        mocked_lock.assert_called_once_with(f"{cache_key}__lock", timeout=10)
        mock_lock.acquire.assert_called_once_with()
        mock_lock.release.assert_called_once_with()


def test_global_update_lock_release_on_exception():
    def callback(data):
        raise ValueError("unexpected error")

    mock_lock = Mock()
    mock_lock.acquire = Mock()
    mock_lock.release = Mock()

    with patch.object(cache, "lock", return_value=mock_lock):
        with pytest.raises(ValueError):
            global_cache.update(
                key="my-key", callback=callback, default_value="foo", timeout=60
            )

        # Verify lock was still released
        mock_lock.release.assert_called_once_with()


def test_global_update_with_custom_lock_timeout():
    mock_lock = Mock()
    mock_lock.acquire = Mock()
    mock_lock.release = Mock()

    with patch.object(cache, "lock", return_value=mock_lock) as mocked_lock:
        global_cache.update(
            key="my-key", callback=lambda v: v, default_value="foo", lock_timeout=45
        )

        cache_key = global_cache._get_versioned_cache_key("my-key")
        mocked_lock.assert_called_once_with(f"{cache_key}__lock", timeout=45)


def test_global_get_with_locking():
    mock_lock = Mock()
    mock_lock.acquire = Mock()
    mock_lock.release = Mock()

    with patch.object(cache, "lock", return_value=mock_lock) as mocked_lock:
        assert global_cache.get("my-key", default=lambda: "foo") == "foo"

        cache_key = global_cache._get_versioned_cache_key("my-key")
        mocked_lock.assert_called_once_with(f"{cache_key}__lock", timeout=10)
        mock_lock.acquire.assert_called_once_with()
        mock_lock.release.assert_called_once_with()

        # A cache hit doesn't touch the lock.
        assert global_cache.get("my-key", default=lambda: "bar") == "foo"
        mocked_lock.assert_called_once()


def test_global_get_with_custom_lock_timeout():
    mock_lock = Mock()
    mock_lock.acquire = Mock()
    mock_lock.release = Mock()

    with patch.object(cache, "lock", return_value=mock_lock) as mocked_lock:
        global_cache.get("my-key", default=lambda: "foo", lock_timeout=45)

        cache_key = global_cache._get_versioned_cache_key("my-key")
        mocked_lock.assert_called_once_with(f"{cache_key}__lock", timeout=45)


def test_global_get_lock_release_on_exception():
    mock_lock = Mock()
    mock_lock.acquire = Mock()
    mock_lock.release = Mock()

    def default():
        raise ValueError("unexpected error")

    with patch.object(cache, "lock", return_value=mock_lock):
        with pytest.raises(ValueError):
            global_cache.get("my-key", default=default)

        mock_lock.release.assert_called_once_with()


def test_global_get_waits_for_worker_computing_the_value():
    """
    Uses the real (fake redis) lock: a second worker asking for a missing value
    while another one is computing it waits for that computation instead of
    starting its own.
    """

    computing = threading.Event()
    finish = threading.Event()
    results = []

    def slow_default():
        computing.set()
        assert finish.wait(timeout=5)
        return "computed by worker"

    worker = threading.Thread(
        target=lambda: results.append(global_cache.get("my-key", slow_default))
    )
    worker.start()
    assert computing.wait(timeout=5)

    # Let the worker finish shortly after we start waiting on the lock.
    threading.Timer(0.3, finish.set).start()
    value = global_cache.get(
        "my-key", default=lambda: pytest.fail("must not compute a second time")
    )
    worker.join(timeout=5)

    assert value == "computed by worker"
    assert results == ["computed by worker"]


def test_global_get_recomputes_when_the_lock_expires_before_the_computation_ends():
    """
    Uses the real (fake redis) lock: if the worker computing the value takes
    longer than the lock timeout, the lock expires and the next waiter takes it
    over and computes the value itself.
    """

    computing = threading.Event()
    finish = threading.Event()

    def slow_default():
        computing.set()
        finish.wait(timeout=5)
        return "computed by slow worker"

    worker = threading.Thread(
        target=lambda: global_cache.get("my-key", slow_default, lock_timeout=0.2)
    )
    worker.start()
    assert computing.wait(timeout=5)

    value = global_cache.get(
        "my-key", default=lambda: "computed by waiter", lock_timeout=0.2
    )

    finish.set()
    worker.join(timeout=5)

    assert value == "computed by waiter"


def test_acquired_redis_lock_is_released_when_task_expires_during_acquisition():
    run = _TaskRun("redis")
    run.set_time_limits(10, None, None)
    lock = Mock(blocking=True)

    def acquire(blocking):
        run.check_time_limits(float("inf"))
        return True

    lock.acquire.side_effect = acquire

    def wait():
        with redis_lock(lock):
            pytest.fail("Started protected work after expiry")

    with pytest.raises(SoftTimeLimitExceeded):
        run.call(wait)
    lock.release.assert_called_once_with()


def test_redis_lock_preserves_a_shorter_local_wait():
    run = _TaskRun("redis")
    run.set_time_limits(10, None, None)
    lock = Mock(blocking=True, sleep=0.1, blocking_timeout=0.01)
    lock.acquire.return_value = False

    def wait():
        with redis_lock(lock):
            pytest.fail("Entered without owning the lock")

    with pytest.raises(LockError):
        run.call(wait)
    lock.acquire.assert_called_once_with(blocking=False)
    lock.release.assert_not_called()


def test_redis_lock_waits_for_another_task_to_release_it():
    run = _TaskRun("redis")
    run.set_time_limits(10, None, None)
    lock = Mock(blocking=True, sleep=0.001, blocking_timeout=None)
    lock.acquire.side_effect = [False, False, True]
    acquires_before_work = []

    def work():
        with redis_lock(lock):
            acquires_before_work.append(lock.acquire.call_count)

    run.call(work)
    assert acquires_before_work == [3]
    lock.release.assert_called_once_with()


def test_redis_lock_stops_waiting_at_the_task_limit():
    run = _TaskRun("redis")
    run.set_time_limits(0.1, None, None)
    lock = Mock(blocking=True, sleep=0.01, blocking_timeout=None)
    lock.acquire.return_value = False

    def work():
        with redis_lock(lock):
            pytest.fail("Entered without owning the lock")

    with pytest.raises(SoftTimeLimitExceeded):
        run.call(work)
    lock.release.assert_not_called()
