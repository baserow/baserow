from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING, Callable, TypeVar

from django.conf import settings
from django.core.cache import cache

from asgiref.local import Local
from loguru import logger
from redis.exceptions import LockNotOwnedError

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

    def set(self, key: str, value):
        """
        Stores the value for the key, replacing the one cached before if any. Nothing
        is stored when the cache is disabled.

        :param key: The key to store the value under.
        :param value: The value to store.
        """

        if not settings.BASEROW_USE_LOCAL_CACHE:
            return

        if not hasattr(self._local, "cache"):
            self._local.cache = {}

        self._local.cache[key] = value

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
    def request_scope(self):
        """
        Runs the block as an HTTP request: like `context`, the cache is cleared before
        and after the block, and `in_request` returns true inside it. The flag isn't
        an entry of the cache, so `clear`, a nested `context` and `isolated` keep it.
        """

        previous = getattr(self._local, "in_request", False)
        self._local.in_request = True
        try:
            with self.context():
                yield self
        finally:
            self._local.in_request = previous

    def in_request(self) -> bool:
        """
        :return: Whether the code runs inside a `request_scope`, so an HTTP request.
        """

        return getattr(self._local, "in_request", False)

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
    proper cleanup. It also marks the request scope, which lets `GlobalCache` keep
    version counters for the request.

    Usage:
        Add to MIDDLEWARE in Django settings:
        'baserow.core.cache.LocalCacheMiddleware'
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        with local_cache.request_scope():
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
    next read. Inside an HTTP request the version counter is kept too, so the request
    works on the values as it first read them, apart from its own `invalidate` and
    `update` calls; an `invalidate` from another process is seen from the next
    request. Elsewhere the version is read from Redis on every call. Setting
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
    LOCAL_VERSION_KEY_PREFIX = "global_cache_version_"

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

    def _get_version(self, version_key: str, from_redis: bool = False) -> int:
        """
        Returns the current version stored under the version key. Inside an HTTP
        request, the version is read from Redis once and then kept in `local_cache`
        for the rest of the request. Elsewhere it's read from Redis on every call.

        :param version_key: The key of the version counter.
        :param from_redis: Read the version from Redis even inside a request, and
            refresh the one kept for the request.
        :return: The current version.
        """

        local_key = f"{self.LOCAL_VERSION_KEY_PREFIX}{version_key}"

        if not from_redis and local_cache.in_request():
            local_version = local_cache.get_if_cached(local_key, SENTINEL)
            if local_version is not SENTINEL:
                return local_version

        version = cache.get(version_key, 0)

        if local_cache.in_request():
            local_cache.set(local_key, version)

        return version

    def _get_versioned_cache_key(
        self, key: str, invalidate_key: None | str = None, from_redis: bool = False
    ) -> str:
        version_key = self._get_version_cache_key(key, invalidate_key)

        version = self._get_version(version_key, from_redis)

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

        local_key = f"{self.LOCAL_VALUE_KEY_PREFIX}{cache_key_to_use}"
        local_value = local_cache.get_if_cached(local_key, SENTINEL)
        if local_value is not SENTINEL:
            logger.debug(f"Global cache local hit for: {key}")
            return local_value

        cached = cache.get(cache_key_to_use, SENTINEL)

        if cached is SENTINEL:
            use_lock = hasattr(cache, "lock")
            if use_lock:
                cache_lock = cache.lock(
                    f"{cache_key_to_use}__lock", timeout=lock_timeout
                )
                cache_lock.acquire()
            try:
                cached = cache.get(cache_key_to_use, SENTINEL)
                # We check again to make sure it hasn't been populated in the meantime
                # while acquiring the lock
                if cached is SENTINEL:
                    logger.debug(f"Global cache miss for: {key}")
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
                    logger.debug(f"Global cache hit for: {key}")
            finally:
                if use_lock:
                    try:
                        cache_lock.release()
                    except LockNotOwnedError:
                        # If the lock release fails, it might be because of the timeout
                        # and it's been stolen so we don't really care
                        pass
        else:
            logger.debug(f"Global cache hit for: {key}")

        local_cache.set(local_key, cached)
        return cached

    def update(
        self,
        key: str,
        callback: Callable[[T], T],
        default_value: T | Callable[[], T] | None = None,
        invalidate_key: None | str = None,
        timeout: int = 60,
        lock_timeout: int = 10,
    ) -> T:
        # The version is read from Redis, so the value is written where readers look
        # even after another process's invalidation.
        cache_key_to_use = self._get_versioned_cache_key(
            key, invalidate_key, from_redis=True
        )

        use_lock = hasattr(cache, "lock")
        if use_lock:
            cache_lock = cache.lock(f"{cache_key_to_use}__lock", timeout=lock_timeout)
            cache_lock.acquire()

        try:
            default = default_value() if callable(default_value) else default_value
            current_cached_value = cache.get(cache_key_to_use, default)
            new_value = callback(current_cached_value)
            cache.set(
                cache_key_to_use,
                new_value,
                timeout=timeout,
            )
        finally:
            if use_lock:
                try:
                    cache_lock.release()
                except LockNotOwnedError:
                    # If the lock release fails, it might be because of the timeout
                    # and it's been stolen so we don't really care
                    pass

        local_cache.set(f"{self.LOCAL_VALUE_KEY_PREFIX}{cache_key_to_use}", new_value)
        return new_value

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

        # Bumping the version changes the versioned cache key, so the `local_cache`
        # entry of the old version is never read again.
        try:
            cache.incr(version_key, 1)
        except ValueError:
            # If the cache key does not exist, initialize its versioning.
            cache.set(
                version_key,
                1,
                timeout=self.VERSION_KEY_TTL,
            )

        # The next read in this process fetches the new version.
        local_cache.delete(f"{self.LOCAL_VERSION_KEY_PREFIX}{version_key}")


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
