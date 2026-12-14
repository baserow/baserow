import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext, override_settings

import pytest
from freezegun import freeze_time

from baserow.contrib.database.api.tokens.authentications import TokenAuthentication
from baserow.contrib.database.tokens.cache import (
    _cache_key,
    cache,
    get_cached_token,
    invalidate_cached_token,
    set_cached_token,
)
from baserow.contrib.database.tokens.exceptions import TokenDoesNotExist
from baserow.contrib.database.tokens.handler import TokenHandler
from baserow.contrib.database.tokens.models import Token
from baserow.core.user.identity import is_human

_CACHE_ON = override_settings(BASEROW_CACHE_TTL_SECONDS=30)
_CACHE_OFF = override_settings(BASEROW_CACHE_TTL_SECONDS=0)


@pytest.mark.django_db
@_CACHE_ON
def test_set_and_get_cached_token(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    token = data_fixture.create_token(user=user, workspace=workspace)

    assert get_cached_token(token.key) is None

    set_cached_token(token)

    cached = get_cached_token(token.key)
    assert cached is not None
    assert cached.id == token.id
    assert cached.user_id == user.id
    assert cached.workspace_id == workspace.id


@pytest.mark.django_db
@_CACHE_ON
def test_cached_token_omits_auth_secrets(data_fixture):
    import pickle

    user = data_fixture.create_user(password="passwordhashcanary")
    workspace = data_fixture.create_workspace(user=user)
    token = data_fixture.create_token(user=user, workspace=workspace)
    invalidate_cached_token(token.key)

    TokenHandler().get_by_key(key=token.key)

    cached = cache.get(_cache_key(token.key))
    assert cached is not None
    payload = pickle.dumps(cached)
    assert token.key.encode() not in payload
    assert user.password.encode() not in payload


@pytest.mark.django_db
@_CACHE_OFF
def test_db_token_caching_disabled_when_ttl_is_zero(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    token = data_fixture.create_token(user=user, workspace=workspace)

    set_cached_token(token)
    assert get_cached_token(token.key) is None


@pytest.mark.django_db
@_CACHE_ON
def test_get_by_key_populates_cache_on_first_call(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    token = data_fixture.create_token(user=user, workspace=workspace)
    invalidate_cached_token(token.key)

    handler = TokenHandler()

    # First call — cache miss, hits DB
    with CaptureQueriesContext(connection) as ctx1:
        first = handler.get_by_key(key=token.key)
    assert first.id == token.id
    assert len(ctx1.captured_queries) >= 1

    # Second call — cache hit, no DB
    with CaptureQueriesContext(connection) as ctx2:
        second = handler.get_by_key(key=token.key)
    assert second.id == token.id
    assert len(ctx2.captured_queries) == 0


@pytest.mark.django_db
@_CACHE_ON
def test_token_http_request_runs_no_queries_after_cache_warmup(
    data_fixture, api_request_factory
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    token = data_fixture.create_token(user=user, workspace=workspace)
    invalidate_cached_token(token.key)

    auth = TokenAuthentication()

    def _make_request():
        return api_request_factory.get(
            "/api/database/rows/table/1/",
            HTTP_AUTHORIZATION=f"Token {token.key}",
        )

    # First request — cache miss, hits DB to resolve token + user + profile
    with CaptureQueriesContext(connection) as ctx1:
        authenticated_user, _ = auth.authenticate(_make_request())
    assert authenticated_user.id == user.id
    assert len(ctx1.captured_queries) >= 1

    # Subsequent requests — cache hit, full auth flow runs no queries
    for _ in range(3):
        with CaptureQueriesContext(connection) as ctx:
            authenticated_user, _ = auth.authenticate(_make_request())
        assert authenticated_user.id == user.id
        assert len(ctx.captured_queries) == 0, [q["sql"] for q in ctx.captured_queries]


@pytest.mark.django_db
@_CACHE_ON
def test_token_save_invalidates_cache(data_fixture, django_capture_on_commit_callbacks):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    token = data_fixture.create_token(user=user, workspace=workspace)
    set_cached_token(token)
    assert get_cached_token(token.key) is not None

    with django_capture_on_commit_callbacks(execute=True):
        token.name = "Renamed"
        token.save()

    assert get_cached_token(token.key) is None


@pytest.mark.django_db
@_CACHE_ON
def test_token_delete_invalidates_cache(
    data_fixture, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    token = data_fixture.create_token(user=user, workspace=workspace)
    set_cached_token(token)
    assert get_cached_token(token.key) is not None

    cached_key = token.key
    with django_capture_on_commit_callbacks(execute=True):
        token.delete()

    assert get_cached_token(cached_key) is None


@pytest.mark.django_db
@_CACHE_ON
def test_rotate_token_key_invalidates_old_and_new_key(
    data_fixture, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    token = data_fixture.create_token(user=user, workspace=workspace)
    old_key = token.key
    set_cached_token(token)
    assert get_cached_token(old_key) is not None

    with django_capture_on_commit_callbacks(execute=True):
        rotated = TokenHandler().rotate_token_key(user, token)

    assert rotated.key != old_key
    # The old key must no longer point to the stale cached token.
    assert get_cached_token(old_key) is None
    # The new key starts uncached; next get_by_key will re-populate it.
    assert get_cached_token(rotated.key) is None


@pytest.mark.django_db
@_CACHE_ON
def test_user_save_invalidates_token_cache(
    data_fixture, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    token = data_fixture.create_token(user=user, workspace=workspace)
    set_cached_token(token)
    assert get_cached_token(token.key) is not None

    with django_capture_on_commit_callbacks(execute=True):
        user.first_name = "Changed"
        user.save()

    assert get_cached_token(token.key) is None


@pytest.mark.django_db
@_CACHE_ON
def test_user_profile_save_invalidates_token_cache(
    data_fixture, django_capture_on_commit_callbacks
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    token = data_fixture.create_token(user=user, workspace=workspace)
    set_cached_token(token)
    assert get_cached_token(token.key) is not None

    with django_capture_on_commit_callbacks(execute=True):
        user.profile.concurrency_limit = 5
        user.profile.save()

    assert get_cached_token(token.key) is None


@pytest.mark.django_db
@_CACHE_ON
def test_token_cached_with_an_incomplete_profile_is_reloaded(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    token = data_fixture.create_token(user=user, workspace=workspace)
    cached_by_the_previous_release = (
        Token.objects.select_related("workspace", "user__profile")
        .defer("user__profile__user_type")
        .get(id=token.id)
    )
    set_cached_token(cached_by_the_previous_release)

    assert get_cached_token(token.key) is None
    assert is_human(TokenHandler().get_by_key(token.key).user)


@pytest.mark.django_db
@pytest.mark.parametrize("cache_ttl", [0, 30])
def test_get_by_key_records_the_last_call_once_per_interval(data_fixture, cache_ttl):
    token = data_fixture.create_token()
    start = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    def _call(at):
        # The real Redis TTL doesn't follow the frozen time.
        invalidate_cached_token(token.key)
        with freeze_time(at), CaptureQueriesContext(connection) as ctx:
            fetched = TokenHandler().get_by_key(token.key)
        token.refresh_from_db()
        assert fetched.last_call == token.last_call
        return [q["sql"] for q in ctx if q["sql"].startswith("UPDATE")]

    with override_settings(BASEROW_CACHE_TTL_SECONDS=cache_ttl):
        assert len(_call(start)) == 1
        assert token.last_call == start

        assert _call(start + timedelta(minutes=59)) == []
        assert token.last_call == start

        later = start + timedelta(minutes=61)
        assert len(_call(later)) == 1
        assert token.last_call == later


@pytest.mark.django_db
def test_update_last_call_with_a_custom_interval(data_fixture):
    token = data_fixture.create_token()
    handler = TokenHandler()
    start = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    with freeze_time(start):
        handler.update_last_call(token)
    with freeze_time(start + timedelta(minutes=5)):
        handler.update_last_call(token, update_interval=timedelta(minutes=10))
    token.refresh_from_db()
    assert token.last_call == start

    with freeze_time(start + timedelta(minutes=10)):
        handler.update_last_call(token, update_interval=timedelta(minutes=10))
    token.refresh_from_db()
    assert token.last_call == start + timedelta(minutes=10)


def _start_and_wait_until_blocked(executor, function):
    """
    Runs the function on another connection and returns its future once it waits for
    a lock held by the current transaction.
    """

    pids = []

    def _run():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                pids.append(cursor.fetchone()[0])
            return function()
        finally:
            connection.close()

    future = executor.submit(_run)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT cardinality(pg_blocking_pids(%s)) > 0", [pids[0] if pids else 0]
            )
            if cursor.fetchone()[0]:
                return future
        time.sleep(0.01)
    raise AssertionError("The parallel call never waited for a lock.")


@pytest.mark.django_db(transaction=True)
def test_update_last_call_writes_once_for_parallel_calls(data_fixture):
    token = data_fixture.create_token()
    loaded_by_the_other_call = Token.objects.get(id=token.id)

    with ThreadPoolExecutor(max_workers=1) as executor:
        with transaction.atomic():
            TokenHandler().update_last_call(token)
            first_call = token.last_call
            other_call = _start_and_wait_until_blocked(
                executor,
                lambda: TokenHandler().update_last_call(loaded_by_the_other_call),
            )
        other_call.result(timeout=10)

    token.refresh_from_db()
    assert token.last_call == first_call


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("revoke", ["rotate_token_key", "delete_token"])
@_CACHE_ON
def test_a_call_waiting_for_a_revocation_does_not_cache_the_old_key(
    data_fixture, revoke
):
    user = data_fixture.create_user()
    token = data_fixture.create_token(user=user)
    old_key = token.key
    invalidate_cached_token(old_key)

    with ThreadPoolExecutor(max_workers=1) as executor:
        with transaction.atomic():
            getattr(TokenHandler(), revoke)(user, token)
            call = _start_and_wait_until_blocked(
                executor, lambda: TokenHandler().get_by_key(old_key)
            )
        call.result(timeout=10)

    assert get_cached_token(old_key) is None
    with pytest.raises(TokenDoesNotExist):
        TokenHandler().get_by_key(old_key)


@pytest.mark.django_db
@_CACHE_OFF
def test_get_by_key_does_not_record_a_call_of_a_disabled_user(data_fixture):
    user = data_fixture.create_user(is_active=False)
    token = data_fixture.create_token(user=user)

    TokenHandler().get_by_key(token.key)

    token.refresh_from_db()
    assert token.last_call is None
