import time
from collections.abc import Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager
from functools import wraps
from math import ceil
from uuid import uuid4

from django.conf import settings

from django_redis import get_redis_connection
from loguru import logger
from redis.exceptions import RedisError
from rest_framework.throttling import BaseThrottle, SimpleRateThrottle

from baserow.api.exceptions import ThrottledAPIException
from baserow.core.utils import (
    generate_hash,
    get_user_remote_ip_address_from_request,
)

from .blacklist import blacklist_ip, blacklist_token
from .exceptions import RateLimitExceededException
from .types import RateLimit
from .utils import get_auth_token

BASEROW_CONCURRENCY_THROTTLE_REQUEST_ID = "baserow_concurrency_throttle_request_id"

# Slightly modified version of
# https://gist.github.com/ptarjan/e38f45f2dfe601419ca3af937fff574d
incr_concurrent_requests_count_if_allowed_lua_script = """
local key = KEYS[1]

local max_concurrent_requests = tonumber(ARGV[1])
local timestamp = tonumber(ARGV[2])
local request_id = ARGV[3]
local timeout = tonumber(ARGV[4])
local old_request_cutoff = timestamp - timeout

local count = redis.call("zcard", key)
local allowed = count < max_concurrent_requests

if not allowed then
  -- If we failed then try to expire any old requests that might still be running and try again
  -- We don't always call "zremrangebyscore" to speed up the normal path that doesn't get throttled.
  local num_removed = redis.call("zremrangebyscore", key, 0, old_request_cutoff)
  count = count - num_removed
  allowed = count < max_concurrent_requests
end

if allowed then
  redis.call("zadd", key, timestamp, request_id)
end

return { allowed, count }
"""


# Evaluates every configured rate limit and reserves a slot in the same round
# trip. Doing this in one script is what makes the limit hold under a burst:
# with a separate count and insert, parallel requests all observe the same free
# slot before any of them has taken it.
reserve_rate_limit_slot_if_allowed_lua_script = """
local key = KEYS[1]

local timestamp = tonumber(ARGV[1])
local member = ARGV[2]
local largest_period = tonumber(ARGV[3])

redis.call("zremrangebyscore", key, 0, timestamp - largest_period)

-- The first element tells the caller whether the slot was reserved, the rest
-- are the number of calls counted for every rate limit, in the same order.
local result = {1}
local allowed = true

for index = 4, #ARGV, 2 do
  local period = tonumber(ARGV[index])
  local number_of_calls = tonumber(ARGV[index + 1])
  local count = redis.call("zcount", key, timestamp - period, "+inf")

  result[#result + 1] = count

  if count >= number_of_calls then
    allowed = false
  end
end

if allowed then
  redis.call("zadd", key, timestamp, member)
  redis.call("expire", key, largest_period)
else
  result[1] = 0
end

return result
"""


def _get_redis_cli():
    return get_redis_connection("default")


_reserve_rate_limit_slot_script = None


def reserve_rate_limit_slot(
    redis_cli, cache_key: str, rate_limits: Iterable[RateLimit], now: float, member: str
) -> tuple[bool, list[int]]:
    """
    Reserves a slot for `member` in the sorted set at `cache_key` if none of the
    rate limits is exceeded, checking and reserving in one atomic step.

    :return: Whether the slot was reserved, and the number of calls counted for
        every rate limit, in the same order.
    """

    global _reserve_rate_limit_slot_script

    # Registering compiles the script once and lets redis-py call it by its
    # hash, falling back to sending the source when redis doesn't know it.
    if _reserve_rate_limit_slot_script is None:
        _reserve_rate_limit_slot_script = redis_cli.register_script(
            reserve_rate_limit_slot_if_allowed_lua_script
        )

    rate_limits = tuple(rate_limits)
    largest_period = max(rate.period_in_seconds for rate in rate_limits)

    args = [now, member, largest_period]
    for rate in rate_limits:
        args += [rate.period_in_seconds, rate.number_of_calls]

    reserved, *counts = _reserve_rate_limit_slot_script(
        keys=[cache_key], args=args, client=redis_cli
    )
    return bool(reserved), counts


class ConcurrentUserRequestsThrottle(SimpleRateThrottle):
    """
    Limits the number of concurrent requests made by a given user or IP address. When
    the limit is exceeded and the blacklist is enabled, the token or IP is blacklisted
    for a short time to prevent further abuse and reduce load on the system.  See
    ``ThrottleBlacklistMiddleware`` and ``baserow.throttling.blacklist``.
    """

    scope = "concurrent_user_requests"
    redis_cli = None

    def __new__(cls, *args, **kwargs):
        if cls.redis_cli is None:
            cls._init_redis_cli()
        return super().__new__(cls, *args, **kwargs)

    @classmethod
    def _init_redis_cli(cls):
        cls.redis_cli = _get_redis_cli()
        cls.is_allowed = cls.redis_cli.register_script(
            incr_concurrent_requests_count_if_allowed_lua_script
        )

    @classmethod
    def _get_ip(cls, request) -> str:
        return get_user_remote_ip_address_from_request(request)

    @classmethod
    def _debug(cls, request, log_msg, request_id=None, **kwargs):
        logger.debug(
            "{{path={path},user_id={user_id},req_id={request_id}}} " + log_msg,
            path=request.path,
            user_id=request.user.id if request.user.is_authenticated else None,
            request_id=str(request_id),
            **kwargs,
        )

    def parse_rate(self, rate):
        duration = settings.BASEROW_CONCURRENT_USER_REQUESTS_THROTTLE_TIMEOUT
        return int(rate), duration

    @classmethod
    def get_cache_key(cls, request, view=None) -> str | None:
        """
        Return a unique cache key for the given request, or ``None`` if the request
        should be exempt from throttling:

        - Staff users are always exempt.

        - if the user is authenticated, the key is base on the user ID, so all tokens
          for the same user share the same concurrency limit. An app user's ID is a
          row ID of its user source's table, so the key also holds the user source.

        - If the user is anonymous and IP-based throttling is enabled, the key is based
          on the client IP.

        - If the user is anonymous and IP-based throttling is disabled, ``None`` is
          returned to skip throttling.
        """

        # A module-level import is circular.
        from baserow.core.user_sources.user_source_user import UserSourceUser

        user = request.user

        if user.is_authenticated:
            if user.is_staff:  # Don't throttle staff users
                return None

            if isinstance(user, UserSourceUser):
                ident = f"user_source_{user.user_source.id}_{user.id}"
            else:
                ident = str(user.id)
        elif settings.BASEROW_THROTTLE_IP_ENABLED:
            ident = cls._get_ip(request)
        else:
            return None

        return cls.cache_format % {"scope": cls.scope, "ident": ident}

    def allow_request(self, request, view):
        profile = getattr(request.user, "profile", None)
        limit = (
            profile and getattr(profile, "concurrency_limit", None) or self.num_requests
        )

        if limit <= 0 or (cache_key := self.get_cache_key(request)) is None:
            self._debug(request, "ALLOWING: throttling skipped")
            return True

        self.cache_key = cache_key
        self.timestamp = timestamp = self.timer()
        request_id = str(uuid4())

        args = [limit, timestamp, request_id, self.duration]
        allowed, count = self.is_allowed([cache_key], args)

        if not allowed:
            self._raise_deny_exc(request, request_id, count, limit)

        return self._allow(request, request_id, count, limit)

    def _allow(self, request, request_id, count, limit):
        django_request = request._request
        # Needed to remove request from sorted set in on_request_processed when done.
        setattr(django_request, BASEROW_CONCURRENCY_THROTTLE_REQUEST_ID, request_id)
        self._debug(
            request,
            "ALLOWING: as count={count} < limit={limit}",
            request_id=request_id,
            count=count,
            limit=limit,
        )
        return True

    def _raise_deny_exc(self, request, request_id, count, limit):
        """
        Raise ThrottledAPIException to reject the request. When the blacklist
        is enabled (BASEROW_THROTTLE_BLACKLIST_TTL_SECONDS > 0) the caller is
        also blacklisted for that cooldown, and the cooldown is surfaced as
        the Retry-After hint; otherwise no Retry-After is emitted since a
        concurrency slot may free up at any moment.
        """

        cooldown = settings.BASEROW_THROTTLE_BLACKLIST_TTL_SECONDS
        if cooldown > 0:
            self._blacklist(request, ttl=cooldown)
        else:
            cooldown = None

        self._wait = cooldown
        self._debug(
            request,
            "DENYING: as count={count} >= limit={limit}. Cooldown {wait} secs",
            request_id=request_id,
            count=count,
            limit=limit,
            wait=cooldown,
        )

        raise ThrottledAPIException(wait=cooldown)

    @classmethod
    def _blacklist(cls, request, ttl: int | None = None) -> None:
        token = get_auth_token(request)
        if token:
            blacklist_token(token, ttl=ttl)
        else:
            ip = cls._get_ip(request)
            blacklist_ip(ip, ttl=ttl)

    @classmethod
    def on_request_processed(cls, request):
        request_id = getattr(request, BASEROW_CONCURRENCY_THROTTLE_REQUEST_ID, None)
        if request_id and (cache_key := cls.get_cache_key(request)):
            cls._debug(
                request, "UNTRACKING: request has finished", request_id=request_id
            )
            cls.redis_cli.zrem(cache_key, request_id)

    def wait(self):
        return self._wait


class RateLimitThrottle(BaseThrottle):
    """
    Throttles a view based on a configurable list of ``RateLimit`` rules, for
    example 30 calls per minute and 100 calls per hour at the same time. It's
    disabled when no rate limits are configured.

    Every allowed call reserves a slot in a Redis sorted set holding the
    timestamps of the recent calls, and all rate limits are evaluated against
    that same set. Checking and reserving happen in one atomic Lua script, so
    unlike DRF's ``SimpleRateThrottle``, which reads a list from the cache and
    writes it back, the limit also holds when requests come in parallel.

    Subclasses must set ``scope`` and implement ``get_rate_limits`` and
    ``get_ident``. Views that should only count calls that actually did
    something must call ``release`` when they didn't, because the slot is
    reserved before the view runs.
    """

    scope = None
    cache_key_format = "baserow_rate_limit:%(scope)s:%(ident)s"

    def __init__(self):
        self._wait = None
        self._reserved = None

    @property
    def redis_cli(self):
        return _get_redis_cli()

    def timer(self):
        return time.time()

    def get_rate_limits(self, request) -> Iterable[RateLimit]:
        """
        Returns the rate limits that must be applied to the provided request. An
        empty value disables the throttle.
        """

        raise NotImplementedError(
            "The get_rate_limits method must be implemented by the subclass."
        )

    def get_ident(self, request) -> str | None:
        """
        Returns the identifier of the subject the calls are counted for, for
        example a user id or an IP address, or ``None`` if the request must be
        exempt from the rate limits.
        """

        raise NotImplementedError(
            "The get_ident method must be implemented by the subclass."
        )

    def get_cache_key(self, request) -> str | None:
        ident = self.get_ident(request)

        if ident is None:
            return None

        return self.cache_key_format % {"scope": self.scope, "ident": ident}

    def allow_request(self, request, view) -> bool:
        rate_limits = tuple(self.get_rate_limits(request) or ())

        if not rate_limits or (cache_key := self.get_cache_key(request)) is None:
            return True

        now = self.timer()
        member = str(uuid4())
        reserved, counts = reserve_rate_limit_slot(
            self.redis_cli, cache_key, rate_limits, now, member
        )

        if not reserved:
            waits = [
                (self._seconds_until_window_frees_up(cache_key, rate, count, now), rate)
                for rate, count in zip(rate_limits, counts)
                if count >= rate.number_of_calls
            ]
            # Every exceeded rate limit has to accept the call again, so the one
            # that takes the longest determines when it's worth retrying.
            wait, rate = max(waits, key=lambda wait_and_rate: wait_and_rate[0])
            self._deny(request, cache_key, rate, wait)

        self._reserved = (cache_key, member)

        return True

    def release(self):
        """
        Gives the reserved slot back so that the call doesn't count towards the
        rate limits, for example because the view didn't get to do the work that
        the limits are meant to protect. Calling it without a reservation, or
        more than once, does nothing.
        """

        if self._reserved is None:
            return

        cache_key, member = self._reserved
        self._reserved = None
        self.redis_cli.zrem(cache_key, member)

    def _seconds_until_window_frees_up(
        self, cache_key: str, rate: RateLimit, count: int, now: float
    ) -> int:
        """
        Returns how long it takes before the provided rate limit accepts a call
        again, given that ``count`` calls are currently in its window.

        Enough of the oldest calls must leave the window to get back under the
        limit, so with `count` calls and a limit of `n` it's the `count - n + 1`
        oldest call that must expire.

        Only the calls within the window of this rate limit are looked at,
        because the sorted set also holds older calls that are only still
        relevant to a rate limit with a longer period.
        """

        window_start = now - rate.period_in_seconds
        oldest = self.redis_cli.zrangebyscore(
            cache_key,
            window_start,
            "+inf",
            start=max(0, count - rate.number_of_calls),
            num=1,
            withscores=True,
        )

        if not oldest:
            return rate.period_in_seconds

        oldest_timestamp = oldest[0][1]
        return max(1, ceil(oldest_timestamp + rate.period_in_seconds - self.timer()))

    def _deny(self, request, cache_key: str, rate: RateLimit, wait: int):
        logger.warning(
            "Denying {scope} request on path={path} for key={cache_key} for {wait} "
            "seconds. Exceeded limit: {calls} per {period}s",
            scope=self.scope,
            path=request.path,
            cache_key=cache_key,
            wait=wait,
            calls=rate.number_of_calls,
            period=rate.period_in_seconds,
        )
        self._wait = wait
        raise ThrottledAPIException(wait=wait)

    def wait(self):
        return self._wait


class WorkspaceInvitationRateThrottle(RateLimitThrottle):
    """
    Limits how many workspace invitations a single user can send, using the rate
    limits configured in ``BASEROW_WORKSPACE_INVITATION_RATE_LIMITS``.

    Only invitations that were actually created and emailed count, so a request
    failing on for example a permission or validation error doesn't cost the user
    any budget. The view takes care of that by releasing the reserved slot when
    it responds with an error.

    The counter is keyed on the user, not on the workspace, because an abuser can
    create as many workspaces as they like.
    """

    scope = "workspace_invitation"

    def get_rate_limits(self, request):
        return settings.BASEROW_WORKSPACE_INVITATION_RATE_LIMITS

    def get_ident(self, request) -> str | None:
        user = request.user

        if not user.is_authenticated or user.is_staff:
            return None

        return str(user.id)


class AnonymousEmailRateThrottle(RateLimitThrottle):
    """
    Limits per client IP how often the endpoints that send an email to an address
    given by an anonymous caller, like the password reset, can be called. Every
    call counts, also for unknown addresses, so the limit doesn't tell which
    addresses belong to an account.

    It only applies when ``BASEROW_THROTTLE_IP_ENABLED`` is set, because the
    client IP is only reliable when the proxies in front of Baserow pass it on
    correctly. Otherwise every caller could share one IP, or pick their own.
    """

    scope = "anonymous_email"

    def get_rate_limits(self, request):
        if not settings.BASEROW_THROTTLE_IP_ENABLED:
            return ()
        return settings.BASEROW_ANONYMOUS_EMAIL_IP_RATE_LIMITS

    def get_ident(self, request) -> str | None:
        return get_user_remote_ip_address_from_request(request)


class FailedAttemptsThrottle(RateLimitThrottle):
    """
    Counts the failed attempts for one subject. Use it through
    `limit_failed_attempts`, which gives the slot back when an attempt succeeds.
    """

    def __init__(self, scope: str, ident: str | None, rate_limits: Iterable[RateLimit]):
        super().__init__()
        self.scope = scope
        self.ident = ident
        self.rate_limits = rate_limits

    def get_rate_limits(self, request):
        return self.rate_limits

    def get_ident(self, request) -> str | None:
        return self.ident


@contextmanager
def limit_failed_attempts(
    request,
    scope: str,
    ident: str,
    rate_limits: Iterable[RateLimit],
    ip_rate_limits: Iterable[RateLimit] = (),
) -> Iterator[None]:
    """
    Limits how often the wrapped check, for example of a password, can fail. The
    check must raise an exception when it fails.

    The attempt is counted before the check runs, so that parallel requests can't
    all pass, and it's given back when the check succeeds. Earlier failures keep
    counting until they leave the window. A refused attempt isn't counted, so it
    doesn't make the wait longer.

    :param request: The request that makes the attempt.
    :param scope: Identifies what is checked, for example `password_login`.
    :param ident: Identifies what the attempts are for, for example an email
        address or the id of a view. It's stored and logged as a hash. Don't check
        whether it exists first, so that the limit is the same if it doesn't.
    :param rate_limits: How many attempts can fail for the `ident`, from any IP.
    :param ip_rate_limits: How many attempts can fail for one client IP, for any
        `ident`. Only applies when `BASEROW_THROTTLE_IP_ENABLED` is set, because
        the client IP isn't reliable otherwise.
    :raises ThrottledAPIException: When one of the limits is reached.
    """

    throttles = [FailedAttemptsThrottle(scope, generate_hash(ident), rate_limits)]
    if settings.BASEROW_THROTTLE_IP_ENABLED:
        # Goes first, so an IP that reached its limit doesn't use up the attempts
        # of the `ident`.
        ip_address = get_user_remote_ip_address_from_request(request)
        throttles.insert(
            0, FailedAttemptsThrottle(f"{scope}_ip", ip_address, ip_rate_limits)
        )

    def release():
        for throttle in throttles:
            try:
                throttle.release()
            except RedisError:
                # The slot expires by itself, so this must not change the response.
                logger.warning(
                    "Could not give back the attempt for scope={scope}",
                    scope=throttle.scope,
                )

    try:
        for throttle in throttles:
            throttle.allow_request(request, None)
    except Exception:
        # The check didn't run, so nothing counts.
        release()
        raise

    yield
    release()


def limit_failed_shared_link_passwords(
    request, scope: str, object_id: int
) -> AbstractContextManager[None]:
    """
    Applies `limit_failed_attempts` to the password of a shared link. Everybody who
    opens the link uses the same password, so they also share the limit. Only wrap
    the password check, so that a token that was already handed out keeps working.

    :param request: The request that makes the attempt.
    :param scope: Identifies the kind of shared object, for example `public_view`.
    :param object_id: The id of the shared object.
    :return: The context manager to run the password check in.
    """

    return limit_failed_attempts(
        request,
        scope=scope,
        ident=str(object_id),
        rate_limits=settings.BASEROW_SHARED_LINK_FAILED_ATTEMPTS_RATE_LIMITS,
        ip_rate_limits=settings.BASEROW_SHARED_LINK_FAILED_ATTEMPTS_IP_RATE_LIMITS,
    )


def consume_rate_limit(rate: RateLimit, name: str, key: str) -> bool:
    """
    Counts one call towards the rate limit identified by `name` and `key`, unless
    the limit is already reached. The check and the count happen in one atomic
    Redis script, so the limit also holds when called in parallel.

    :param rate: The number of allowed calls over specified period.
    :param name: Identifies what is limited, for example the email being sent.
        Calls with the same name and key share one limit.
    :param key: Identifies who the limit applies to, for example a username.
    :return: Whether the call is allowed.
    """

    reserved, _ = reserve_rate_limit_slot(
        _get_redis_cli(),
        f"baserow_rate_limit_fn:{name}:{key}",
        (rate,),
        time.time(),
        str(uuid4()),
    )
    return reserved


def rate_limit(rate: RateLimit, key: str, raise_exception: bool = True):
    """
    A general purpose throttling function decorator, limiting calls by the name
    of the decorated function and `key`. See `consume_rate_limit`.

    :param rate: The number of allowed calls over specified period.
    :param key: The key parametrizes the same function calls that should be
        throttled.
    :param raise_exception: Whether exception should be raised when the rate
        limit is exceeded.
    :raises RateLimitExceededException: Raised when the rate
        limit is exceeded.
    """

    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            if not consume_rate_limit(rate, func.__name__, key):
                if raise_exception:
                    raise RateLimitExceededException(
                        f"Rate limit exceeded for {func.__name__}"
                    )
                else:
                    return None

            return func(*args, **kwargs)

        return wrapper

    return decorator
