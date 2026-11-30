import threading
from unittest.mock import Mock, patch
from uuid import uuid4

from django.core.cache import cache
from django.http import HttpRequest
from django.test import override_settings

import pytest

from baserow.core.cache import (
    GLOBAL_CACHE_VERSION,
    LocalCacheMiddleware,
    global_cache,
    local_cache,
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


def test_local_cache_set_stores_and_replaces_a_value():
    key = f"local-set-{uuid4().hex}"

    local_cache.set(key, "a")
    assert local_cache.get_if_cached(key) == "a"

    local_cache.set(key, "b")
    assert local_cache.get_if_cached(key) == "b"


@override_settings(BASEROW_USE_LOCAL_CACHE=False)
def test_local_cache_set_does_nothing_when_disabled():
    key = f"local-set-disabled-{uuid4().hex}"

    local_cache.set(key, "a")

    with override_settings(BASEROW_USE_LOCAL_CACHE=True):
        assert local_cache.get_if_cached(key, "missing") == "missing"


def test_global_get_reads_only_the_version_on_a_repeat_read():
    key = f"repeat-read-{uuid4().hex}"
    version_key = global_cache._get_version_cache_key(key)

    first = global_cache.get(key, default=lambda: {"a": [1, 2, 3]})

    with patch.object(cache, "get", wraps=cache.get) as mocked_get:
        second = global_cache.get(
            key, default=lambda: pytest.fail("must not compute again")
        )

    mocked_get.assert_called_once_with(version_key, 0)
    assert second is first


@pytest.mark.parametrize("value", [None, False, 0, ""])
def test_global_get_memoizes_falsy_values(value):
    key = f"falsy-{uuid4().hex}"
    version_key = global_cache._get_version_cache_key(key)

    assert global_cache.get(key, default=lambda: value) == value

    with patch.object(cache, "get", wraps=cache.get) as mocked_get:
        result = global_cache.get(
            key, default=lambda: pytest.fail("must not compute again")
        )

    mocked_get.assert_called_once_with(version_key, 0)
    assert result is value


def test_global_get_does_not_memoize_a_failing_default():
    key = f"failing-default-{uuid4().hex}"

    def default():
        raise ValueError("unexpected error")

    with pytest.raises(ValueError):
        global_cache.get(key, default=default)

    assert global_cache.get(key, default=lambda: "b") == "b"


def test_global_invalidate_is_seen_in_the_same_local_cache_scope():
    key = f"invalidate-{uuid4().hex}"

    assert global_cache.get(key, default=lambda: "a") == "a"

    global_cache.invalidate(key)

    assert global_cache.get(key, default=lambda: "b") == "b"


def test_global_invalidate_with_a_shared_invalidate_key_is_seen_in_the_same_scope():
    key_1 = f"shared-1-{uuid4().hex}"
    key_2 = f"shared-2-{uuid4().hex}"
    invalidate_key = f"shared-invalidate-{uuid4().hex}"

    assert global_cache.get(key_1, lambda: "a1", invalidate_key=invalidate_key) == "a1"
    assert global_cache.get(key_2, lambda: "a2", invalidate_key=invalidate_key) == "a2"

    global_cache.invalidate(invalidate_key=invalidate_key)

    assert global_cache.get(key_1, lambda: "b1", invalidate_key=invalidate_key) == "b1"
    assert global_cache.get(key_2, lambda: "b2", invalidate_key=invalidate_key) == "b2"


def test_global_update_is_seen_in_the_same_local_cache_scope():
    key = f"update-{uuid4().hex}"
    version_key = global_cache._get_version_cache_key(key)

    assert global_cache.get(key, default=lambda: "a") == "a"

    global_cache.update(key, lambda _: "b")

    with patch.object(cache, "get", wraps=cache.get) as mocked_get:
        result = global_cache.get(
            key, default=lambda: pytest.fail("must not compute again")
        )

    mocked_get.assert_called_once_with(version_key, 0)
    assert result == "b"


def test_global_get_sees_a_write_from_another_process_only_in_a_new_scope():
    key = f"other-process-{uuid4().hex}"
    value_key = global_cache._get_versioned_cache_key(key)

    assert global_cache.get(key, default=lambda: "a") == "a"

    # Stands in for another process writing the value.
    cache.set(value_key, "b")

    assert global_cache.get(key, default=lambda: "c") == "a"

    with local_cache.context():
        assert global_cache.get(key, default=lambda: "c") == "b"


def test_global_get_reads_redis_again_inside_an_isolated_scope():
    key = f"isolated-{uuid4().hex}"
    value_key = global_cache._get_versioned_cache_key(key)

    assert global_cache.get(key, default=lambda: "a") == "a"

    # Stands in for another process writing the value.
    cache.set(value_key, "b")

    with local_cache.isolated():
        assert global_cache.get(key, default=lambda: "c") == "b"

    assert global_cache.get(key, default=lambda: "c") == "b"


@override_settings(BASEROW_USE_LOCAL_CACHE=False)
def test_global_get_skips_the_local_layer_when_local_cache_is_disabled():
    key = f"disabled-{uuid4().hex}"
    value_key = global_cache._get_versioned_cache_key(key)

    assert global_cache.get(key, default=lambda: "a") == "a"

    cache.set(value_key, "b")

    assert global_cache.get(key, default=lambda: "c") == "b"


def _invalidate_from_another_process(version_key):
    # Bumps the version in Redis only, as another process would, without touching
    # the `local_cache` of this one.
    try:
        cache.incr(version_key)
    except ValueError:
        cache.set(version_key, 1)


def test_local_cache_request_scope_marks_the_request_and_clears_the_cache():
    before_key = f"request-scope-before-{uuid4().hex}"
    inside_key = f"request-scope-inside-{uuid4().hex}"

    assert local_cache.in_request() is False
    local_cache.set(before_key, "a")

    with local_cache.request_scope():
        assert local_cache.in_request() is True
        assert local_cache.get_if_cached(before_key, "missing") == "missing"

        with local_cache.context():
            assert local_cache.in_request() is True

        with local_cache.isolated():
            assert local_cache.in_request() is True

        with local_cache.request_scope():
            pass

        assert local_cache.in_request() is True

        local_cache.set(inside_key, "b")
        assert local_cache.get_if_cached(inside_key) == "b"

    assert local_cache.in_request() is False
    assert local_cache.get_if_cached(inside_key, "missing") == "missing"


def test_local_cache_middleware_opens_a_request_scope():
    middleware = LocalCacheMiddleware(
        get_response=lambda request: local_cache.in_request()
    )

    assert middleware(HttpRequest()) is True
    assert local_cache.in_request() is False


def test_global_get_reads_redis_once_per_request():
    key = f"request-repeat-read-{uuid4().hex}"

    with local_cache.request_scope():
        first = global_cache.get(key, default=lambda: {"a": [1, 2, 3]})

        with patch.object(cache, "get", wraps=cache.get) as mocked_get:
            second = global_cache.get(
                key, default=lambda: pytest.fail("must not compute again")
            )

    mocked_get.assert_not_called()
    assert second is first


@pytest.mark.parametrize("value", [None, False, 0, ""])
def test_global_get_memoizes_falsy_values_in_a_request(value):
    key = f"request-falsy-{uuid4().hex}"

    with local_cache.request_scope():
        assert global_cache.get(key, default=lambda: value) == value

        with patch.object(cache, "get", wraps=cache.get) as mocked_get:
            result = global_cache.get(
                key, default=lambda: pytest.fail("must not compute again")
            )

    mocked_get.assert_not_called()
    assert result is value


def test_global_invalidate_is_seen_in_the_same_request():
    key = f"request-invalidate-{uuid4().hex}"

    with local_cache.request_scope():
        assert global_cache.get(key, default=lambda: "a") == "a"

        global_cache.invalidate(key)

        assert global_cache.get(key, default=lambda: "b") == "b"


def test_global_invalidate_with_a_shared_invalidate_key_is_seen_in_the_same_request():
    key_1 = f"request-shared-1-{uuid4().hex}"
    key_2 = f"request-shared-2-{uuid4().hex}"
    invalidate_key = f"request-shared-invalidate-{uuid4().hex}"

    with local_cache.request_scope():
        assert (
            global_cache.get(key_1, lambda: "a1", invalidate_key=invalidate_key) == "a1"
        )
        assert (
            global_cache.get(key_2, lambda: "a2", invalidate_key=invalidate_key) == "a2"
        )

        global_cache.invalidate(invalidate_key=invalidate_key)

        assert (
            global_cache.get(key_1, lambda: "b1", invalidate_key=invalidate_key) == "b1"
        )
        assert (
            global_cache.get(key_2, lambda: "b2", invalidate_key=invalidate_key) == "b2"
        )


def test_global_get_ignores_another_process_invalidation_until_the_next_request():
    key = f"request-other-invalidation-{uuid4().hex}"
    version_key = global_cache._get_version_cache_key(key)

    with local_cache.request_scope():
        assert global_cache.get(key, default=lambda: "a") == "a"

        _invalidate_from_another_process(version_key)

        assert global_cache.get(key, default=lambda: "b") == "a"

    with local_cache.request_scope():
        assert global_cache.get(key, default=lambda: "b") == "b"


def test_global_get_sees_another_process_invalidation_outside_a_request():
    key = f"other-invalidation-{uuid4().hex}"
    version_key = global_cache._get_version_cache_key(key)

    assert global_cache.get(key, default=lambda: "a") == "a"

    _invalidate_from_another_process(version_key)

    assert global_cache.get(key, default=lambda: "b") == "b"


def test_global_update_is_seen_in_the_same_request():
    key = f"request-update-{uuid4().hex}"

    with local_cache.request_scope():
        assert global_cache.get(key, default=lambda: "a") == "a"

        global_cache.update(key, lambda _: "b")

        with patch.object(cache, "get", wraps=cache.get) as mocked_get:
            result = global_cache.get(
                key, default=lambda: pytest.fail("must not compute again")
            )

    mocked_get.assert_not_called()
    assert result == "b"


def test_global_update_writes_under_the_current_version_inside_a_request():
    key = f"request-update-version-{uuid4().hex}"
    version_key = global_cache._get_version_cache_key(key)
    new_value_key = f"{VERSION}_{GLOBAL_CACHE_VERSION}_{key}__version_1"

    with local_cache.request_scope():
        assert global_cache.get(key, default=lambda: "a") == "a"

        _invalidate_from_another_process(version_key)

        global_cache.update(key, lambda _: "b")

        assert cache.get(new_value_key) == "b"
        assert global_cache.get(key, default=lambda: "c") == "b"


@override_settings(BASEROW_USE_LOCAL_CACHE=False)
def test_global_get_reads_redis_in_a_request_when_local_cache_is_disabled():
    key = f"request-disabled-{uuid4().hex}"
    value_key = global_cache._get_versioned_cache_key(key)

    with local_cache.request_scope():
        assert global_cache.get(key, default=lambda: "a") == "a"

        cache.set(value_key, "b")

        assert global_cache.get(key, default=lambda: "c") == "b"
