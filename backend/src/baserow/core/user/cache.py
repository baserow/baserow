from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings
from django.core.cache import cache

from loguru import logger

from baserow.core.async_redis import get_async_cache_redis

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractUser

_KEY_PREFIX = "user:"
_REVOKED_SESSION_KEY_PREFIX = "revoked_session:"
# The keys of the default cache contain the Baserow version. A revoked session must
# be found by a backend on any version, so its key uses this fixed version instead.
_REVOKED_SESSION_KEY_VERSION = 1


def _cache_key(user_id: int) -> str:
    return f"{_KEY_PREFIX}{user_id}"


def has_complete_profile(user: AbstractUser | None) -> bool:
    """
    Returns whether a cached user came with its whole profile. A profile cached by
    the previous release lacks the columns this release added.

    :param user: The user read from a cache.
    :return: Whether the user can be used without reading its profile again.
    """

    if user is None or not type(user).profile.is_cached(user):
        return False
    profile = getattr(user, "profile", None)
    return profile is not None and not profile.get_deferred_fields()


def _with_complete_profile(user: AbstractUser | None) -> AbstractUser | None:
    return user if has_complete_profile(user) else None


def get_cached_user(user_id: int) -> AbstractUser | None:
    """
    Return a cached User instance (with profile pre-loaded) or ``None`` on
    cache miss, an incomplete profile or when caching is disabled.
    """

    if settings.BASEROW_CACHE_TTL_SECONDS <= 0:
        return None
    return _with_complete_profile(cache.get(_cache_key(user_id)))


async def aget_cached_user(user_id: int) -> AbstractUser | None:
    """
    Async twin of :func:`get_cached_user` that never blocks the event loop.

    django-redis ships no async client, so the payload is read through the
    shared ``redis.asyncio`` pool and unpacked with django-redis' own key and
    codec helpers, which keeps the prefix, version, compressor and serializer
    from drifting apart.

    :param user_id: The id of the user to look up.
    :return: The cached user, usable without any further database access, or
        ``None`` when it is missing, unreadable or not fully preloaded.
    """

    if settings.BASEROW_CACHE_TTL_SECONDS <= 0:
        return None

    try:
        client = cache.client
        redis = await get_async_cache_redis()
        cached = await redis.get(client.make_key(_cache_key(user_id)))
        if cached is None:
            return None
        return _with_complete_profile(client.decode(cached))
    except Exception:
        logger.opt(exception=True).debug("Reading the async user cache failed.")
        return None


def set_cached_user(user: AbstractUser) -> None:
    """
    Store *user* (with its pre-loaded profile) in Redis.  No-op when the
    cache TTL is 0 or negative.
    """

    if settings.BASEROW_CACHE_TTL_SECONDS <= 0:
        return
    cache.set(
        _cache_key(user.id),
        user,
        timeout=settings.BASEROW_CACHE_TTL_SECONDS,
    )


def invalidate_cached_user(user_id: int) -> None:
    """
    Invalidate the cached User instance for the given user ID.  No-op when the
    cache TTL is 0 or negative.
    """

    if settings.BASEROW_CACHE_TTL_SECONDS <= 0:
        return
    cache.delete(_cache_key(user_id))


def _revoked_session_cache_key(session_hash: str) -> str:
    return f"{_REVOKED_SESSION_KEY_PREFIX}{session_hash}"


def mark_session_revoked(session_hash: str) -> None:
    """
    Records that the login session with the given hash has been revoked, so that
    its access tokens stop working. The record lives as long as the access tokens
    of the session can. Unlike the user cache it's always written, because it's a
    revocation record and not an optional cache, and it's readable by a backend on
    another Baserow version.

    :param session_hash: The hash of the revoked session.
    """

    cache.set(
        _revoked_session_cache_key(session_hash),
        True,
        timeout=int(settings.ACCESS_TOKEN_LIFETIME.total_seconds()) + 60,
        version=_REVOKED_SESSION_KEY_VERSION,
    )


def is_session_revoked(session_hash: str) -> bool:
    """
    :param session_hash: The hash of the session that must be checked.
    :return: Whether the session has been revoked recently enough for its access
        tokens to still be valid.
    """

    return (
        cache.get(
            _revoked_session_cache_key(session_hash),
            version=_REVOKED_SESSION_KEY_VERSION,
        )
        is not None
    )


async def ais_session_revoked(session_hash: str) -> bool:
    """
    Async twin of :func:`is_session_revoked` that never blocks the event loop.

    The key is read through the shared ``redis.asyncio`` pool with django-redis'
    own key helper, like :func:`aget_cached_user` does.

    :param session_hash: The hash of the session that must be checked.
    :return: Whether the session has been revoked. When the cache can't be read,
        ``True`` is returned, so that the caller falls back to the synchronous
        check, which decides.
    """

    try:
        redis = await get_async_cache_redis()
        key = cache.client.make_key(
            _revoked_session_cache_key(session_hash),
            version=_REVOKED_SESSION_KEY_VERSION,
        )
        return bool(await redis.exists(key))
    except Exception:
        logger.opt(exception=True).debug("Reading the revoked session cache failed.")
        return True
