import threading
import time
from unittest.mock import Mock, patch
from uuid import uuid4

from django.core.cache import cache, caches
from django.http import HttpRequest
from django.test import override_settings

import pytest
from redis.exceptions import LockError, LockNotOwnedError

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
    version_key = global_cache._get_version_cache_key(key)
    mocked_lock.assert_called_once_with(f"{version_key}__lock", timeout=45)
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
        version_key = global_cache._get_version_cache_key("my-key")
        mocked_lock.assert_called_once_with(f"{version_key}__lock", timeout=10)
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

        version_key = global_cache._get_version_cache_key("my-key")
        mocked_lock.assert_called_once_with(f"{version_key}__lock", timeout=45)


def test_global_get_with_locking():
    mock_lock = Mock()
    mock_lock.acquire = Mock()
    mock_lock.release = Mock()

    with patch.object(cache, "lock", return_value=mock_lock) as mocked_lock:
        assert global_cache.get("my-key", default=lambda: "foo") == "foo"

        version_key = global_cache._get_version_cache_key("my-key")
        mocked_lock.assert_called_once_with(f"{version_key}__lock", timeout=10)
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

        version_key = global_cache._get_version_cache_key("my-key")
        mocked_lock.assert_called_once_with(f"{version_key}__lock", timeout=45)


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
    over and computes the value itself. The slow worker still returns the value it
    computed instead of failing on the expired lock.
    """

    computing = threading.Event()
    finish = threading.Event()

    def slow_default():
        computing.set()
        finish.wait(timeout=5)
        return "computed by slow worker"

    results = []
    errors = []

    def run_slow_worker():
        try:
            results.append(global_cache.get("my-key", slow_default, lock_timeout=0.2))
        except Exception as exc:
            errors.append(exc)

    worker = threading.Thread(target=run_slow_worker)
    worker.start()
    assert computing.wait(timeout=5)

    value = global_cache.get(
        "my-key", default=lambda: "computed by waiter", lock_timeout=0.2
    )

    finish.set()
    worker.join(timeout=5)

    assert value == "computed by waiter"
    assert errors == []
    assert results == ["computed by slow worker"]


def test_global_update_raises_when_the_lock_expires_before_the_callback_ends():
    """
    Unlike a read, an update whose callback outlives the lock may not have been
    exclusive, so the expired lock is reported to the caller.
    """

    def slow_callback(value):
        time.sleep(0.3)
        return value + 1

    with pytest.raises(LockNotOwnedError):
        global_cache.update(
            "my-update-key", slow_callback, default_value=0, lock_timeout=0.1
        )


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
    assert global_cache.get(key, default=lambda: "a") == "a"

    global_cache.update(key, lambda _: "b")

    assert (
        global_cache.get(key, default=lambda: pytest.fail("must not compute again"))
        == "b"
    )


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
    # Changes Redis only, without touching this process's local cache.
    token = uuid4().hex
    cache.set(version_key, token, timeout=global_cache.VERSION_KEY_TTL)
    return token


def test_global_get_sees_another_process_invalidation_in_the_same_scope():
    key = f"request-other-invalidation-{uuid4().hex}"
    version_key = global_cache._get_version_cache_key(key)

    with local_cache.context():
        assert global_cache.get(key, default=lambda: "a") == "a"

        _invalidate_from_another_process(version_key)

        assert global_cache.get(key, default=lambda: "b") == "b"

    with local_cache.context():
        assert global_cache.get(key, default=lambda: "b") == "b"


def test_global_get_sees_another_process_invalidation_outside_a_request():
    key = f"other-invalidation-{uuid4().hex}"
    version_key = global_cache._get_version_cache_key(key)

    assert global_cache.get(key, default=lambda: "a") == "a"

    _invalidate_from_another_process(version_key)

    assert global_cache.get(key, default=lambda: "b") == "b"


def test_global_update_writes_under_the_current_version_inside_a_request():
    key = f"request-update-version-{uuid4().hex}"
    version_key = global_cache._get_version_cache_key(key)

    with local_cache.context():
        assert global_cache.get(key, default=lambda: "a") == "a"

        token = _invalidate_from_another_process(version_key)
        new_value_key = f"{VERSION}_{GLOBAL_CACHE_VERSION}_{key}__version_{token}"

        global_cache.update(key, lambda _: "b")

        assert cache.get(new_value_key) == "b"
        assert global_cache.get(key, default=lambda: "c") == "b"


@override_settings(BASEROW_USE_LOCAL_CACHE=False)
def test_global_get_reads_redis_in_a_request_when_local_cache_is_disabled():
    key = f"request-disabled-{uuid4().hex}"
    value_key = global_cache._get_versioned_cache_key(key)

    with local_cache.context():
        assert global_cache.get(key, default=lambda: "a") == "a"

        cache.set(value_key, "b")

        assert global_cache.get(key, default=lambda: "c") == "b"


def test_global_invalidate_uses_a_fresh_token_after_version_key_expiry():
    """An expired version key must not cause an earlier version to be reused."""

    key = f"expired-version-{uuid4().hex}"
    version_key = global_cache._get_version_cache_key(key)

    global_cache.invalidate(key)
    first_token = cache.get(version_key)
    assert isinstance(first_token, str)
    assert len(first_token) == 32
    assert global_cache.get(key, default=lambda: "old") == "old"

    cache.delete(version_key)
    global_cache.invalidate(key)

    assert cache.get(version_key) != first_token
    assert global_cache.get(key, default=lambda: "new") == "new"


def test_global_concurrent_invalidations_do_not_reuse_a_version():
    """A delayed invalidation must hide values cached after a competing one."""

    key = f"concurrent-invalidation-{uuid4().hex}"
    version_key = global_cache._get_version_cache_key(key)
    backend_cache = caches["default"]
    original_set = backend_cache.set

    def delay_invalidation(cache_key, value, **kwargs):
        assert cache_key == version_key
        with patch.object(backend_cache, "set", original_set):
            global_cache.invalidate(key)
            assert (
                global_cache.get(key, default=lambda: "intermediate") == "intermediate"
            )
        return original_set(cache_key, value, **kwargs)

    with patch.object(backend_cache, "set", side_effect=delay_invalidation):
        global_cache.invalidate(key)

    assert global_cache.get(key, default=lambda: "fresh") == "fresh"


def test_global_lock_serializes_read_modify_write_and_refreshes_local_values():
    """A waiter must read the winner's value even if it cached an older one."""

    key = f"locked-increment-{uuid4().hex}"
    assert global_cache.get(key, default=0) == 0
    holding = threading.Event()
    finish = threading.Event()
    errors = []

    def increment_in_worker():
        try:
            with global_cache._lock(key):
                current = global_cache.get(key, default=0)
                holding.set()
                assert finish.wait(timeout=5)
                global_cache.update(key, lambda _: current + 1)
        except Exception as exc:
            errors.append(exc)

    worker = threading.Thread(target=increment_in_worker)
    worker.start()
    try:
        assert holding.wait(timeout=5)
        # Release the holder while this thread waits for its lock.
        threading.Timer(0.2, finish.set).start()
        with global_cache._lock(key):
            current = global_cache.get(key, default=0)
            assert current == 1
            global_cache.update(key, lambda _: current + 1)
    finally:
        finish.set()
        worker.join(timeout=5)

    assert not worker.is_alive()
    assert errors == []
    assert global_cache.get(key) == 2


def test_global_lock_is_shared_by_an_invalidation_group_and_survives_version_changes():
    """Nested mutations of a group reuse one stable lock across token changes."""

    group = f"locked-group-{uuid4().hex}"
    mock_lock = Mock()
    with patch.object(cache, "lock", return_value=mock_lock) as mocked_lock:
        with global_cache._lock("first", invalidate_key=group):
            global_cache.update("first", lambda _: "a", invalidate_key=group)
            global_cache.invalidate(invalidate_key=group)
            global_cache.update("second", lambda _: "b", invalidate_key=group)

    lock_key = global_cache._get_version_cache_key("first", group)
    mocked_lock.assert_called_once_with(f"{lock_key}__lock", timeout=10)
    mock_lock.acquire.assert_called_once_with()
    mock_lock.release.assert_called_once_with()
    assert global_cache.get("first", default="new", invalidate_key=group) == "new"
    assert global_cache.get("second", invalidate_key=group) == "b"


def test_global_lock_does_not_run_the_block_when_acquisition_fails():
    mock_lock = Mock()
    mock_lock.acquire.return_value = False
    with patch.object(cache, "lock", return_value=mock_lock):
        with pytest.raises(LockError):
            with global_cache._lock("unavailable"):
                pytest.fail("must not run without acquiring the lock")
    mock_lock.release.assert_not_called()


def test_deferred_update_is_deferred_and_uses_the_current_value():
    """Preparing must not compute the default or transform a stale snapshot."""

    key = f"prepared-update-{uuid4().hex}"
    default_value = Mock(return_value=0)
    apply_update = global_cache.update(
        key,
        lambda current: current + 1,
        default_value=default_value,
        deferred=True,
    )
    default_value.assert_not_called()
    assert cache.get(global_cache._get_versioned_cache_key(key)) is None

    global_cache.update(key, lambda _: 5)
    apply_update()

    assert global_cache.get(key) == 6


@pytest.mark.parametrize("shared_group", [False, True])
def test_deferred_update_is_discarded_after_invalidation(shared_group):
    """An invalidation must discard the update without evaluating its inputs."""

    key = f"prepared-invalidation-{uuid4().hex}"
    group = f"prepared-group-{uuid4().hex}" if shared_group else None
    apply_update = global_cache.update(
        key,
        lambda current: pytest.fail("must not update an invalidated value"),
        default_value=lambda: pytest.fail("must not compute the default"),
        invalidate_key=group,
        deferred=True,
    )

    global_cache.invalidate(key, invalidate_key=group)
    apply_update()

    assert global_cache.get(key, default="fresh", invalidate_key=group) == "fresh"


def test_deferred_update_excludes_invalidation_until_the_write_finishes():
    """The version check and deferred write must share one critical section."""

    key = f"prepared-lock-{uuid4().hex}"
    attempting = threading.Event()
    finished = threading.Event()
    errors = []

    def invalidate_in_worker():
        attempting.set()
        try:
            global_cache.invalidate(key)
        except Exception as exc:
            errors.append(exc)
        finally:
            finished.set()

    worker = threading.Thread(target=invalidate_in_worker, daemon=True)

    def compute_value(current):
        worker.start()
        assert attempting.wait(timeout=5)
        assert not finished.wait(timeout=0.2)
        return "written before invalidation"

    apply_update = global_cache.update(key, compute_value, deferred=True)
    try:
        apply_update()
    finally:
        if worker.ident is not None:
            worker.join(timeout=5)

    assert not worker.is_alive()
    assert errors == []
    assert global_cache.get(key, default="fresh") == "fresh"


def test_conditional_update_returns_the_previous_value_and_preserves_expiry():
    """A refused reservation must not extend the original reservation window."""

    key = f"conditional-reservation-{uuid4().hex}"
    value_key = global_cache._get_versioned_cache_key(key)
    assert (
        global_cache.update(
            key,
            lambda _: False,
            default_value=True,
            timeout=30,
            return_previous=True,
            condition=bool,
        )
        is True
    )
    assert global_cache.get(key) is False

    with patch.object(cache, "set", wraps=cache.set) as mocked_set:
        assert (
            global_cache.update(
                key,
                lambda _: pytest.fail("must not reserve again"),
                default_value=True,
                timeout=300,
                return_previous=True,
                condition=bool,
            )
            is False
        )

    mocked_set.assert_not_called()
    assert 0 < cache.ttl(value_key) <= 30


def test_deferred_update_evaluates_its_condition_when_executed():
    """A deferred condition uses the current value, rather than a snapshot."""

    key = f"deferred-condition-{uuid4().hex}"
    apply_update = global_cache.update(
        key,
        lambda _: pytest.fail("condition should reject the update"),
        default_value=True,
        return_previous=True,
        condition=bool,
        deferred=True,
    )
    global_cache.update(key, lambda _: False)

    assert apply_update() is False
    assert global_cache.get(key) is False
