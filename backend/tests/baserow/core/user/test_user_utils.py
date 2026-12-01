import pytest
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from baserow.core.user.cache import mark_session_revoked
from baserow.core.user.utils import (
    SESSION_ID_CLAIM,
    generate_session_tokens_for_user,
    get_refresh_token_session_hash,
    get_session_hash,
    is_access_token_session_revoked,
    normalize_email_address,
)


def test_normalize_email_address():
    assert normalize_email_address(" test@test.nl ") == "test@test.nl"
    assert normalize_email_address("TeST@TEST.nl") == "test@test.nl"


@pytest.mark.django_db
def test_generate_session_tokens_for_user_links_the_access_token_to_the_session(
    data_fixture,
):
    user = data_fixture.create_user()

    tokens = generate_session_tokens_for_user(user, include_refresh_token=True)
    refresh_token = RefreshToken(tokens["refresh_token"])
    access_token = AccessToken(tokens["access_token"])
    assert access_token[SESSION_ID_CLAIM] == refresh_token["jti"]
    # The jti of the login refresh token is the session id.
    assert SESSION_ID_CLAIM not in refresh_token

    tokens = generate_session_tokens_for_user(user, session_id="the-session")
    assert AccessToken(tokens["access_token"])[SESSION_ID_CLAIM] == "the-session"

    tokens = generate_session_tokens_for_user(user)
    assert SESSION_ID_CLAIM not in AccessToken(tokens["access_token"])


@pytest.mark.django_db
def test_is_access_token_session_revoked(data_fixture):
    user = data_fixture.create_user()
    tokens = generate_session_tokens_for_user(user, include_refresh_token=True)
    access_token = AccessToken(tokens["access_token"])
    refresh_token = RefreshToken(tokens["refresh_token"])
    access_token_without_session = AccessToken.for_user(user)

    assert not is_access_token_session_revoked(access_token)
    assert not is_access_token_session_revoked(access_token_without_session)

    mark_session_revoked(get_refresh_token_session_hash(refresh_token))

    assert get_refresh_token_session_hash(refresh_token) == get_session_hash(
        refresh_token["jti"]
    )
    assert is_access_token_session_revoked(access_token)
    assert not is_access_token_session_revoked(access_token_without_session)


@pytest.mark.django_db
def test_is_access_token_session_revoked_by_another_baserow_version(
    data_fixture, settings
):
    user = data_fixture.create_user()
    tokens = generate_session_tokens_for_user(user, include_refresh_token=True)
    access_token = AccessToken(tokens["access_token"])
    other_tokens = generate_session_tokens_for_user(user, include_refresh_token=True)
    other_access_token = AccessToken(other_tokens["access_token"])

    mark_session_revoked(
        get_refresh_token_session_hash(RefreshToken(tokens["refresh_token"]))
    )

    # The keys of the default cache contain the Baserow version, so this is the
    # same cache as a backend on another version addresses it.
    settings.CACHES = {
        **settings.CACHES,
        "default": {**settings.CACHES["default"], "VERSION": "0.0.0"},
    }

    assert is_access_token_session_revoked(access_token)
    assert not is_access_token_session_revoked(other_access_token)
