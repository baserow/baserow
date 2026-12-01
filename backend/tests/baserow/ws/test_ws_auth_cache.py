from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test.utils import override_settings

import pytest
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from baserow.core.async_redis import get_async_cache_redis
from baserow.core.user.cache import (
    aget_cached_user,
    invalidate_cached_user,
    set_cached_user,
)
from baserow.core.user.handler import UserHandler
from baserow.core.user.utils import (
    ais_access_token_session_revoked,
    generate_session_tokens_for_user,
)
from baserow.ws.auth import _get_cached_authenticated_user, get_user

User = get_user_model()

_CACHE_ON = override_settings(BASEROW_CACHE_TTL_SECONDS=30)
_CACHE_OFF = override_settings(BASEROW_CACHE_TTL_SECONDS=0)


def warm_cache(user):
    """Cache the user the way the HTTP authentication path does."""

    set_cached_user(
        User.objects.select_related("profile").defer("password").get(pk=user.pk)
    )


def forbid_executor(monkeypatch):
    """Every executor submission funnels through _run_sync."""

    def fail(*args, **kwargs):
        raise AssertionError("cached authentication must not submit to an executor")

    monkeypatch.setattr("baserow.ws.telemetry._run_sync", fail)


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@_CACHE_ON
async def test_cached_user_authenticates_without_any_executor(
    data_fixture, monkeypatch
):
    user, token = data_fixture.create_user_and_token()
    warm_cache(user)

    forbid_executor(monkeypatch)

    authenticated = await get_user(token)

    assert authenticated is not None
    assert authenticated.id == user.id


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@_CACHE_ON
async def test_cache_miss_falls_back_to_the_database(data_fixture):
    user, token = data_fixture.create_user_and_token()
    invalidate_cached_user(user.id)

    authenticated = await get_user(token)

    assert authenticated is not None
    assert authenticated.id == user.id


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@_CACHE_OFF
async def test_authentication_still_works_when_the_cache_is_disabled(data_fixture):
    user, token = data_fixture.create_user_and_token()

    authenticated = await get_user(token)

    assert authenticated is not None
    assert authenticated.id == user.id


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@_CACHE_ON
async def test_token_issued_before_the_last_password_change_is_rejected(data_fixture):
    user, token = data_fixture.create_user_and_token()
    user.profile.last_password_change = datetime.now(tz=timezone.utc) + timedelta(
        minutes=5
    )
    user.profile.save()
    warm_cache(user)

    assert await get_user(token) is None


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@_CACHE_ON
async def test_user_scheduled_for_deletion_is_rejected(data_fixture):
    user, token = data_fixture.create_user_and_token()
    user.profile.to_be_deleted = True
    user.profile.save()
    warm_cache(user)

    assert await get_user(token) is None


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@_CACHE_ON
async def test_deactivated_user_is_rejected(data_fixture):
    user, token = data_fixture.create_user_and_token()
    user.is_active = False
    user.save()
    warm_cache(user)

    assert await get_user(token) is None


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@_CACHE_ON
async def test_a_rejecting_cache_entry_never_denies_a_valid_user(data_fixture):
    """The database stays authoritative, so a stale negative must not lock anyone out."""

    user, token = data_fixture.create_user_and_token()
    stale = User.objects.select_related("profile").defer("password").get(pk=user.pk)
    stale.is_active = False
    set_cached_user(stale)

    authenticated = await get_user(token)

    assert authenticated is not None
    assert authenticated.id == user.id


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@_CACHE_ON
async def test_cached_user_without_a_preloaded_profile_falls_back(data_fixture):
    """Reading an unloaded profile would hit the database from the event loop."""

    user, token = data_fixture.create_user_and_token()
    set_cached_user(User.objects.defer("password").get(pk=user.pk))

    authenticated = await get_user(token)

    assert authenticated is not None
    assert authenticated.id == user.id


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@_CACHE_ON
async def test_old_release_cached_profile_falls_back_without_deferred_queries(
    data_fixture, monkeypatch
):
    user, token = data_fixture.create_user_and_token()
    for field in ("user_type", "trashed", "last_active"):
        del user.profile.__dict__[field]
    set_cached_user(user)
    # Django must reject any accidental synchronous database access on this thread.
    monkeypatch.delenv("DJANGO_ALLOW_ASYNC_UNSAFE", raising=False)

    assert await aget_cached_user(user.id) is None
    authenticated = await get_user(token)

    assert authenticated is not None
    assert authenticated.id == user.id


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@_CACHE_ON
async def test_invalid_token_is_rejected(data_fixture):
    data_fixture.create_user_and_token()

    assert await get_user("not-a-token") is None


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@_CACHE_ON
async def test_access_token_of_a_revoked_session_is_rejected(data_fixture):
    user = data_fixture.create_user()
    tokens = generate_session_tokens_for_user(user, include_refresh_token=True)
    UserHandler().revoke_refresh_token_session(RefreshToken(tokens["refresh_token"]))
    warm_cache(user)

    assert await _get_cached_authenticated_user(tokens["access_token"]) is None
    assert await get_user(tokens["access_token"]) is None


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@_CACHE_ON
async def test_access_token_of_a_session_revoked_by_another_baserow_version_is_rejected(
    data_fixture,
):
    user = data_fixture.create_user()
    tokens = generate_session_tokens_for_user(user, include_refresh_token=True)
    other_tokens = generate_session_tokens_for_user(user, include_refresh_token=True)
    UserHandler().revoke_refresh_token_session(RefreshToken(tokens["refresh_token"]))

    # The keys of the default cache contain the Baserow version, so this is the
    # same cache as a backend on another version addresses it.
    other_version = {**settings.CACHES["default"], "VERSION": "0.0.0"}
    with override_settings(CACHES={**settings.CACHES, "default": other_version}):
        warm_cache(user)

        assert await ais_access_token_session_revoked(
            AccessToken(tokens["access_token"])
        )
        assert not await ais_access_token_session_revoked(
            AccessToken(other_tokens["access_token"])
        )
        assert await _get_cached_authenticated_user(tokens["access_token"]) is None
        assert await get_user(tokens["access_token"]) is None
        authenticated = await get_user(other_tokens["access_token"])
        assert authenticated.id == user.id


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@_CACHE_ON
async def test_unreadable_revoked_session_falls_back_to_the_database(
    data_fixture, monkeypatch
):
    """A cached user must not authenticate a token whose session can't be checked."""

    user = data_fixture.create_user()
    tokens = generate_session_tokens_for_user(user, include_refresh_token=True)
    access_token = tokens["access_token"]
    warm_cache(user)

    cached = await _get_cached_authenticated_user(access_token)
    assert cached is not None
    assert cached.id == user.id

    async def fail(*args, **kwargs):
        raise ConnectionError("The revoked session can't be read.")

    # The cached user is read with another command, so it stays readable.
    monkeypatch.setattr(await get_async_cache_redis(), "exists", fail)

    assert await aget_cached_user(user.id) is not None
    assert await ais_access_token_session_revoked(AccessToken(access_token))
    assert await _get_cached_authenticated_user(access_token) is None

    authenticated = await get_user(access_token)
    assert authenticated is not None
    assert authenticated.id == user.id

    UserHandler().revoke_refresh_token_session(RefreshToken(tokens["refresh_token"]))

    assert await get_user(access_token) is None


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@_CACHE_ON
async def test_access_token_of_an_active_session_authenticates_without_any_executor(
    data_fixture, monkeypatch
):
    user = data_fixture.create_user()
    tokens = generate_session_tokens_for_user(user, include_refresh_token=True)
    warm_cache(user)

    forbid_executor(monkeypatch)

    authenticated = await get_user(tokens["access_token"])

    assert authenticated is not None
    assert authenticated.id == user.id
