from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING, Callable, TypeVar
from uuid import uuid4

from django.conf import settings
from django.core.cache import cache

from asgiref.local import Local
from loguru import logger
from redis.exceptions import LockError, LockNotOwnedError

from baserow.version import VERSION as BASEROW_VERSION

if TYPE_CHECKING:
    from baserow.core.models import Settings

T = TypeVar("T")

# This var is to invalidate global cache when we can't bump the Baserow version for
# some reason.
GLOBAL_CACHE_VERSION = 3


class LocalCache:
    """
    A thread-safe and async-safe local cache implementation using asgiref.Local.

    This cache provides request-scoped storage in Django applications via the
    LocalCacheMiddleware. It ensures that data is isolated between different requests
    and is automatically cleaned up after each request cycle, preventing data leakage
    and maintaining proper cache lifecycle management.

    BASEROW_USE_LOCAL_CACHE is a development/debugging switch. Disabling it also
    prevents callers from sharing cached in-memory objects, which can affect
    functionality. Keep it enabled in normal operation.

    Example Usage:

        # Storing and retrieving a value
        value = local_cache.get(
            "user_123_data",
            default=lambda: expensive_computation()
        )

        # Context manager
        with local_cache.context():
           # The cache is cleared before and at the end of this block
    """

    def __init__(self):
        self._local = Local()

    def get(self, key: str, default: T | Callable[[], T] = None) -> T:
        """
        Get a value from the cache. If the key is not present:
        - If the default is callable, call it to get the value.
        - Otherwise, use the plain default value.
        The computed or plain default value is stored in the cache.
        As the cache is shared, ensure the key is unique to prevent collision.
        """

        if not settings.BASEROW_USE_LOCAL_CACHE:
            return default() if callable(default) else default

        if not hasattr(self._local, "cache"):
            self._local.cache = {}

        cached = self._local.cache

        if key not in cached:
            logger.debug(f"Local cache miss {key}")
            value = default() if callable(default) else default
            cached[key] = value
        else:
            logger.debug(f"Local cache hit {key}")

        return cached[key]

    def get_if_cached(self, key: str, default: T = None) -> T:
        """
        Returns the value cached for the key without computing or storing anything,
        unlike `get`, which stores the default on a miss. The default is returned when
        the key isn't cached or the cache is disabled.

        :param key: The key to look up.
        :param default: The value to return on a cache miss.
        :return: The cached value or the default.
        """

        if not settings.BASEROW_USE_LOCAL_CACHE or not hasattr(self._local, "cache"):
            return default

        return self._local.cache.get(key, default)

    def delete(self, key: str):
        """
        Delete a value from the cache. If the key does not exist, no action is taken.
        If the key ends with "*", all keys starting with the prefix are deleted.

        :param key: The key to delete from the cache.
        """

        deletions = getattr(self._local, "deletions", None)
        if deletions is not None:
            deletions.append(key)

        if not hasattr(self._local, "cache"):
            return

        logger.debug(f"Local cache key deletion for: {key}")

        if key.endswith("*"):
            for k in list(
                filter(lambda k: k.startswith(key[:-1]), self._local.cache.keys())
            ):
                del self._local.cache[k]
        else:
            if key in self._local.cache:
                del self._local.cache[key]

    def clear(self):
        """
        Clear all data from the cache.
        """

        deletions = getattr(self._local, "deletions", None)
        if deletions is not None:
            deletions.append("*")

        if hasattr(self._local, "cache"):
            del self._local.cache

    @contextmanager
    def context(self):
        """
        Context manager for automatic cache lifecycle management. Clears the cache
        before entering the context and ensures cleanup after exiting, even if an
        exception occurs.
        """

        self.clear()
        try:
            yield self
        finally:
            self.clear()

    @contextmanager
    def isolated(self):
        """
        Runs a block that can't read the entries cached before it, then merges the
        block's changes back: its deletions and clears apply to the earlier entries,
        and its own entries replace them. Afterwards the cache holds what it would
        hold without the scope; only reads inside the block start fresh.
        """

        outer_cache = getattr(self._local, "cache", None)
        outer_deletions = getattr(self._local, "deletions", None)
        self._local.cache = {}
        self._local.deletions = []
        try:
            yield self
        finally:
            inner_cache = getattr(self._local, "cache", {})
            deletions = self._local.deletions
            self._local.deletions = outer_deletions
            self._local.cache = outer_cache if outer_cache is not None else {}
            for key in deletions:
                self.delete(key)
            self._local.cache.update(inner_cache)


local_cache = LocalCache()


class LocalCacheMiddleware:
    """
    Django middleware for managing the lifecycle of LocalCache.

    This middleware ensures that the cache is cleared before and after
    each request, preventing data leakage between requests and maintaining
    proper cleanup.

    Usage:
        Add to MIDDLEWARE in Django settings:
        'baserow.core.cache.LocalCacheMiddleware'
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        with local_cache.context():
            return self.get_response(request)


SENTINEL = object()


class GlobalCache:
    """
    A global cache wrapper around the Django cache system that provides
    invalidation capabilities and a lock mechanism to prevent multiple
    concurrent updates. It's also versioned with Baserow version.

    Be careful to make sure all values used in the callback should be part of the key
    otherwise you may experience inconsistency.

    Each value is also kept in `local_cache` after its first read, so later reads in
    the same request or task skip the value's Redis read and the unpickling. The
    returned values are shared within that scope and must be treated as read-only.
    Within one scope, a timeout expiry or an `update` from another process is not
    seen until the scope ends, while an `invalidate` from any process is seen on the
    next read. The version is read from Redis on every call. Setting
    `BASEROW_USE_LOCAL_CACHE=false` disables this layer.

    Example Usage:

        # Storing and retrieving a value
        value = global_cache.get(
            "user_123_data",
            default=lambda: expensive_computation(),
            timeout=300
        )

        # Invalidating a cache key
        global_cache.invalidate("user_123_data")
    """

    VERSION_KEY_TTL = 60 * 60 * 24 * 10  # 10 days
    LOCAL_VALUE_KEY_PREFIX = "global_cache_value_"

    def __init__(self):
        self._local = Local()

    @contextmanager
    def _lock(
        self,
        key: str,
        invalidate_key: str | None = None,
        lock_timeout: int = 10,
        *,
        tolerate_expiry: bool = False,
    ):
        """
        Serialize read-modify-write operations using a version-independent lock.

        Immediate and deferred updates, invalidations and cache misses share this
        lock. Nested calls in the same execution context reuse it. Reads inside
        the outer block start with a fresh local cache. Ordinary cache hits do not
        acquire the lock.
        Set lock_timeout above the longest expected block: mutual exclusion ends
        when the Redis lease expires. Backends without locks cannot serialize calls.
        An expired lease raises LockNotOwnedError on release, unless
        tolerate_expiry is true, in which case it is only logged.
        """

        lock_key = f"{self._get_version_cache_key(key, invalidate_key)}__lock"
        held = getattr(self._local, "locks", ())
        if lock_key in held:
            yield self
            return

        cache_lock = None
        if hasattr(cache, "lock"):
            cache_lock = cache.lock(lock_key, timeout=lock_timeout)
            if not cache_lock.acquire():
                raise LockError(f"Could not acquire global cache lock: {lock_key}")

        self._local.locks = (*held, lock_key)
        try:
            with local_cache.isolated():
                yield self
        finally:
            self._local.locks = held
            if cache_lock is not None:
                try:
                    cache_lock.release()
                except LockNotOwnedError:
                    if not tolerate_expiry:
                        raise
                    logger.warning(
                        f"Global cache lock expired before release: {lock_key}"
                    )

    def _get_version_cache_key(
        self, key: str, invalidate_key: None | str = None
    ) -> str:
        """
        Generates a versioned cache key for tracking different versions of a cached
        value.

        :param key: The base cache key.
        :param invalidate_key: The key used when this cache is invalidated.
        :return: A modified cache key used for version tracking.
        """

        key = key if invalidate_key is None else invalidate_key

        return f"{BASEROW_VERSION}_{GLOBAL_CACHE_VERSION}_{key}__current_version"

    def _get_cache_key_with_version(self, key: str) -> str:
        """
        Generates a cache key with included version.

        :param key: The base cache key.
        :return: A modified cache key with version.
        """

        version = cache.get(self._get_version_cache_key(key), 0)
        return f"{BASEROW_VERSION}_{GLOBAL_CACHE_VERSION}_{key}__version_{version}"

    def _get_versioned_cache_key(
        self, key: str, invalidate_key: None | str = None
    ) -> str:
        version_key = self._get_version_cache_key(key, invalidate_key)

        version = cache.get(version_key, 0)

        cache_key_to_use = (
            f"{BASEROW_VERSION}_{GLOBAL_CACHE_VERSION}_{key}__version_{version}"
        )

        return cache_key_to_use

    def get(
        self,
        key: str,
        default: T | Callable[[], T] | None = None,
        invalidate_key: None | str = None,
        timeout: int | Callable[[T], int] = 60,
        lock_timeout: int = 10,
    ) -> T:
        """
        Retrieves a value from the cache if it exists; otherwise, sets it using the
        provided default value.

        This function also uses a lock (if available on the cache backend) to ensure
        multi call safety when setting a new value.

        :param key: The key of the cache value to get (or set). Make sure this key is
            unique and not used elsewhere.
        :param invalidate_key: The key used when this cache is invalidated. A default
            one is used if none is provided and this value otherwise. Can be used to
            invalidate multiple caches at the same time. When invalidating the cache you
            must use the same key later.
        :param default: The default value to store in the cache if the key is absent.
                        Can be either a literal value or a callable. If it's a callable,
                        the function is called to retrieve the default value.
        :param timeout: The cache timeout in seconds for newly set values, or a
            callable which selects the timeout from the newly computed value.
            Defaults to 60.
        :param lock_timeout: The number of seconds after which the lock guarding the
            computation of the default value expires. Set it above the slowest
            expected computation: if the lock expires while the computation is
            still running, the next waiter takes it over and repeats the work.
        :return: The cached value if it exists; otherwise, the newly set value.
        """

        cache_key_to_use = self._get_versioned_cache_key(key, invalidate_key)

        return local_cache.get(
            f"{self.LOCAL_VALUE_KEY_PREFIX}{cache_key_to_use}",
            default=lambda: self._get_from_global_cache(
                key, invalidate_key, cache_key_to_use, default, timeout, lock_timeout
            ),
        )

    def _get_from_global_cache(
        self,
        key: str,
        invalidate_key: str | None,
        cache_key_to_use: str,
        default: T | Callable[[], T] | None,
        timeout: int | Callable[[T], int],
        lock_timeout: int,
    ) -> T:
        """
        Reads the value from the shared cache, computing and storing the default
        under a lock when the value is missing.
        """

        cached = cache.get(cache_key_to_use, SENTINEL)

        if cached is SENTINEL:
            # The value is written under the version captured before the lock, so
            # an expired lease cannot make it stale: a later invalidation moves
            # readers to a new version. Return the value instead of raising.
            with self._lock(key, invalidate_key, lock_timeout, tolerate_expiry=True):
                cached = cache.get(cache_key_to_use, SENTINEL)
                # We check again to make sure it hasn't been populated in the meantime
                # while acquiring the lock
                if cached is SENTINEL:
                    logger.debug(f"Global cache miss for: {cache_key_to_use}")
                    if callable(default):
                        cached = default()
                    else:
                        cached = default

                    value_timeout = timeout(cached) if callable(timeout) else timeout
                    cache.set(
                        cache_key_to_use,
                        cached,
                        timeout=value_timeout,
                    )
                else:
                    logger.debug(f"Global cache hit for: {cache_key_to_use}")
        else:
            logger.debug(f"Global cache hit for: {cache_key_to_use}")

        return cached

    def update(
        self,
        key: str,
        callback: Callable[[T], T],
        default_value: T | Callable[[], T] | None = None,
        invalidate_key: None | str = None,
        timeout: int = 60,
        lock_timeout: int = 10,
        *,
        deferred: bool = False,
        return_previous: bool = False,
        condition: Callable[[T], bool] | None = None,
    ) -> T | Callable[[], T | None]:
        """
        Read and update the shared value under the mutation lock.

        Return the updated value, or the previous value if return_previous is true.
        If condition rejects the current value, return it without evaluating the
        callback or writing anything, preserving the existing expiry.

        With deferred=True, capture the version and return a callable suitable for
        on_commit instead. It checks the version and runs the update under one
        lock. An intervening invalidation makes it return None without evaluating
        callback, default_value or condition. Other updates do not change versions.
        """

        if deferred:
            with self._lock(key, invalidate_key, lock_timeout):
                expected_cache_key = self._get_versioned_cache_key(key, invalidate_key)

            def apply_update():
                """Apply the deferred update unless its version was invalidated."""

                with self._lock(key, invalidate_key, lock_timeout):
                    if (
                        self._get_versioned_cache_key(key, invalidate_key)
                        == expected_cache_key
                    ):
                        return self.update(
                            key,
                            callback,
                            default_value=default_value,
                            invalidate_key=invalidate_key,
                            timeout=timeout,
                            lock_timeout=lock_timeout,
                            return_previous=return_previous,
                            condition=condition,
                        )
                return None

            return apply_update

        with self._lock(key, invalidate_key, lock_timeout):
            cache_key_to_use = self._get_versioned_cache_key(key, invalidate_key)
            default = default_value() if callable(default_value) else default_value
            current_cached_value = cache.get(cache_key_to_use, default)
            if condition is not None and not condition(current_cached_value):
                return current_cached_value

            new_value = callback(current_cached_value)
            cache.set(cache_key_to_use, new_value, timeout=timeout)
            local_cache.delete(f"{self.LOCAL_VALUE_KEY_PREFIX}{cache_key_to_use}")
        return current_cached_value if return_previous else new_value

    def invalidate(self, key: None | str = None, invalidate_key: None | str = None):
        """
        Invalidates the cached value associated with the given key, ensuring that
        subsequent cache reads will miss and require a new value to be set.

        :param key: The cache key to invalidate.
        :param invalidate_key: The key to use for invalidation. If provided, this key
            must match the one given at cache creation.
        """

        version_key = self._get_version_cache_key(key, invalidate_key)

        logger.debug(f"Global cache invalidation for: {key or invalidate_key}")

        # A fresh token prevents concurrent invalidations from reusing a version.
        # Changing the version also makes old local entries unreachable.
        with self._lock(key, invalidate_key):
            cache.set(version_key, uuid4().hex, timeout=self.VERSION_KEY_TTL)


global_cache = GlobalCache()


_SETTINGS_CACHE_KEY = "core:settings"


def get_cached_settings() -> Settings | None:
    if settings.BASEROW_CACHE_TTL_SECONDS <= 0:
        return None
    return cache.get(_SETTINGS_CACHE_KEY)


def set_cached_settings(instance: Settings) -> None:
    if settings.BASEROW_CACHE_TTL_SECONDS <= 0:
        return
    cache.set(_SETTINGS_CACHE_KEY, instance, timeout=settings.BASEROW_CACHE_TTL_SECONDS)


def invalidate_cached_settings() -> None:
    if settings.BASEROW_CACHE_TTL_SECONDS <= 0:
        return
    cache.delete(_SETTINGS_CACHE_KEY)
