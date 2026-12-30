from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.signing import TimestampSigner
from django.shortcuts import reverse
from django.test.utils import override_settings

import jwt
import pytest
from freezegun import freeze_time
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_204_NO_CONTENT,
    HTTP_400_BAD_REQUEST,
    HTTP_401_UNAUTHORIZED,
    HTTP_429_TOO_MANY_REQUESTS,
)
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken
from rest_framework_simplejwt.utils import datetime_from_epoch

from baserow.core.handler import CoreHandler
from baserow.core.models import BlacklistedToken, Settings, UserLogEntry
from baserow.core.registries import Plugin, plugin_registry
from baserow.core.user.handler import UserHandler
from baserow.core.user.tasks import flush_expired_tokens
from baserow.core.user.utils import (
    USER_SESSION_SALT,
    generate_session_tokens_for_user,
)
from baserow.core.utils import generate_hash
from baserow.test_utils.helpers import AnyStr
from baserow.throttling.types import RateLimit

User = get_user_model()


@pytest.mark.django_db
def test_token_auth(api_client, data_fixture):
    data_fixture.create_password_provider()

    class TmpPlugin(Plugin):
        type = "tmp_plugin"
        called = False

        def user_signed_in(self, user):
            self.called = True

    plugin_mock = TmpPlugin()

    user = data_fixture.create_user(
        email="test@test.nl", password="password", first_name="Test1", is_active=True
    )

    assert not user.last_login

    response = api_client.post(
        reverse("api:user:token_auth"), {"password": "password"}, format="json"
    )
    response_json = response.json()
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response_json["email"] == ["This field is required."]

    # accept username for backward compatibility
    response = api_client.post(
        reverse("api:user:token_auth"),
        {"username": "invalid_mail", "password": "password"},
        format="json",
    )
    response_json = response.json()
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response_json["username"] == ["Enter a valid email address."]

    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "invalid_mail", "password": "password"},
        format="json",
    )
    response_json = response.json()
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response_json["email"] == ["Enter a valid email address."]

    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "no_existing@test.nl", "password": "password"},
        format="json",
    )
    response_json = response.json()
    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert (
        response_json["detail"] == "No active account found with the given credentials."
    )

    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test@test.nl", "password": "wrong_password"},
        format="json",
    )
    response_json = response.json()
    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert (
        response_json["detail"] == "No active account found with the given credentials."
    )

    with patch.dict(plugin_registry.registry, {"tmp": plugin_mock}):
        with freeze_time("2020-01-01 12:00"):
            response = api_client.post(
                reverse("api:user:token_auth"),
                {"email": "test@test.nl", "password": "password"},
                format="json",
            )
            response_json = response.json()
            assert response.status_code == HTTP_200_OK
            assert "access_token" in response_json
            assert "refresh_token" in response_json
            assert "user" in response_json
            assert response_json["user"]["username"] == "test@test.nl"
            assert response_json["user"]["first_name"] == "Test1"
            assert response_json["user"]["id"] == user.id
            assert response_json["user"]["is_staff"] is False
            assert plugin_mock.called

    user.refresh_from_db()
    assert user.last_login == datetime(2020, 1, 1, 12, 00, tzinfo=timezone.utc)

    logs = UserLogEntry.objects.all()
    assert len(logs) == 1
    assert logs[0].actor_id == user.id
    assert logs[0].action == "SIGNED_IN"
    assert logs[0].timestamp == datetime(2020, 1, 1, 12, 00, tzinfo=timezone.utc)

    with freeze_time("2020-01-02 12:00"):
        response = api_client.post(
            reverse("api:user:token_auth"),
            {"email": " teSt@teSt.nL ", "password": "password"},
            format="json",
        )
        response_json = response.json()
        assert response.status_code == HTTP_200_OK
        assert "access_token" in response_json
        assert "refresh_token" in response_json
        assert "user" in response_json
        assert response_json["user"]["username"] == "test@test.nl"
        assert response_json["user"]["first_name"] == "Test1"
        assert response_json["user"]["id"] == user.id
        assert response_json["user"]["is_staff"] is False

    user.refresh_from_db()
    assert user.last_login == datetime(2020, 1, 2, 12, 0, tzinfo=timezone.utc)

    data_fixture.create_user(
        email="test2@test.nl", password="password", first_name="Test1", is_active=False
    )
    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test2@test.nl", "password": "wrong_password"},
        format="json",
    )
    response_json = response.json()
    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert (
        response_json["detail"] == "No active account found with the given credentials."
    )

    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test2@test.nl", "password": "password"},
        format="json",
    )
    response_json = response.json()
    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert response_json["error"] == "ERROR_DEACTIVATED_USER"
    assert response_json["detail"] == "User account has been disabled."

    # Check that a login cancel user deletion
    user_to_be_deleted = data_fixture.create_user(
        email="test3@test.nl", password="password", to_be_deleted=True
    )

    # check that the user cannot refresh the token if set to be deleted
    refresh_token = str(RefreshToken.for_user(user_to_be_deleted))
    response = api_client.post(
        reverse("api:user:token_refresh"),
        {"refresh_token": refresh_token},
        format="json",
    )
    assert response.status_code == HTTP_401_UNAUTHORIZED
    response_json = response.json()
    assert response_json["error"] == "ERROR_INVALID_REFRESH_TOKEN"
    assert response_json["detail"] == "Refresh token is expired or invalid."

    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test3@test.nl", "password": "password"},
        format="json",
    )

    user_to_be_deleted.refresh_from_db()
    assert user_to_be_deleted.profile.to_be_deleted is False

    # check that now the user can refresh the token
    response = api_client.post(
        reverse("api:user:token_refresh"),
        {"refresh_token": refresh_token},
        format="json",
    )
    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert "access_token" in response_json
    assert "user" in response_json


@pytest.mark.django_db
def test_token_auth_email_verification_required(api_client, data_fixture):
    data_fixture.create_password_provider()
    user = data_fixture.create_user(email="test@example.com", password="password")
    settings = CoreHandler().get_settings()
    settings.email_verification = Settings.EmailVerificationOptions.ENFORCED
    settings.save()

    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test@example.com", "password": "password"},
        format="json",
    )

    response_json = response.json()
    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert response_json["error"] == "ERROR_EMAIL_VERIFICATION_REQUIRED"


@pytest.mark.django_db
def test_token_auth_email_verification_not_required(api_client, data_fixture):
    data_fixture.create_password_provider()
    user = data_fixture.create_user(email="test@example.com", password="password")
    settings = CoreHandler().get_settings()
    settings.email_verification = Settings.EmailVerificationOptions.RECOMMENDED
    settings.save()

    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test@example.com", "password": "password"},
        format="json",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert "access_token" in response_json


@pytest.mark.django_db
def test_token_auth_email_verification_not_required_staff(api_client, data_fixture):
    data_fixture.create_password_provider()
    user = data_fixture.create_user(
        email="test@example.com", password="password", is_staff=True
    )
    settings = CoreHandler().get_settings()
    settings.email_verification = Settings.EmailVerificationOptions.ENFORCED
    settings.save()

    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test@example.com", "password": "password"},
        format="json",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert "access_token" in response_json


@pytest.mark.django_db
def test_token_password_auth_disabled(api_client, data_fixture):
    data_fixture.create_password_provider(enabled=False)
    user, token = data_fixture.create_user_and_token(
        email="test@localhost", password="test"
    )

    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test@localhost", "password": "test"},
        format="json",
    )

    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert response.json() == {
        "error": "ERROR_AUTH_PROVIDER_DISABLED",
        "detail": "Authentication provider is disabled.",
    }


@pytest.mark.django_db
def test_token_auth_2fa_required(api_client, data_fixture):
    data_fixture.create_password_provider(enabled=True)
    user, token = data_fixture.create_user_and_token(
        email="test@localhost", password="test"
    )
    data_fixture.configure_totp(user)

    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test@localhost", "password": "test"},
        format="json",
    )

    assert response.status_code == HTTP_200_OK, response.json()
    assert response.json() == {"two_factor_auth": "totp", "token": AnyStr()}


@pytest.mark.django_db
@override_settings(
    BASEROW_LOGIN_FAILED_ATTEMPTS_RATE_LIMITS=(RateLimit.from_string("1/m"),)
)
def test_token_auth_right_password_is_not_counted_when_2fa_is_required(
    api_client, data_fixture
):
    data_fixture.create_password_provider()
    user = data_fixture.create_user(email="test@localhost", password="test")
    data_fixture.configure_totp(user)

    for _ in range(3):
        response = _password_login(api_client, "test@localhost", "test")
        assert response.status_code == HTTP_200_OK
        assert response.json() == {"two_factor_auth": "totp", "token": AnyStr()}


@pytest.mark.django_db
def test_token_password_auth_disabled_superadmin(api_client, data_fixture):
    data_fixture.create_password_provider(enabled=False)
    user, token = data_fixture.create_user_and_token(
        email="test@localhost", password="test", is_staff=True
    )

    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test@localhost", "password": "test"},
        format="json",
    )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert "access_token" in response_json
    assert "refresh_token" in response_json
    assert "user" in response_json
    assert response_json["user"]["id"] == user.id
    assert response_json["user"]["is_staff"] is True


@pytest.mark.django_db
def test_token_auth_limits_repeated_failed_logins(api_client, data_fixture):
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password")

    def login(password):
        return api_client.post(
            reverse("api:user:token_auth"),
            {"email": "test@test.nl", "password": password},
            format="json",
        ).status_code

    # The time stands still, so all logins fall within the same period.
    with freeze_time("2020-01-01 12:00"):
        assert login("password") == HTTP_200_OK
        assert login("wrong_password") == HTTP_401_UNAUTHORIZED

        # Far more than somebody who mistypes the password needs.
        failed = [login(f"wrong_password_{i}") for i in range(100)]
        after_failed = login("password")

    assert {
        "failed": set(failed),
        "after_failed": after_failed,
    } == {
        "failed": {HTTP_401_UNAUTHORIZED, HTTP_429_TOO_MANY_REQUESTS},
        "after_failed": HTTP_429_TOO_MANY_REQUESTS,
    }


def _password_login(api_client, email, password, **extra):
    return api_client.post(
        reverse("api:user:token_auth"),
        {"email": email, "password": password},
        format="json",
        **extra,
    )


@pytest.mark.django_db
@override_settings(
    BASEROW_LOGIN_FAILED_ATTEMPTS_RATE_LIMITS=(RateLimit.from_string("2/m"),)
)
def test_token_auth_works_again_after_the_period(api_client, data_fixture):
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password")

    with freeze_time("2020-01-01 12:00:00"):
        for _ in range(2):
            response = _password_login(api_client, "test@test.nl", "wrong")
            assert response.status_code == HTTP_401_UNAUTHORIZED

    # Refused logins don't make the wait longer.
    with freeze_time("2020-01-01 12:00:50"):
        for _ in range(3):
            response = _password_login(api_client, "test@test.nl", "password")
            assert response.status_code == HTTP_429_TOO_MANY_REQUESTS
            assert response.headers["Retry-After"] == "10"

    with freeze_time("2020-01-01 12:01:01"):
        response = _password_login(api_client, "test@test.nl", "password")
        assert response.status_code == HTTP_200_OK


@pytest.mark.django_db
@override_settings(
    BASEROW_LOGIN_FAILED_ATTEMPTS_RATE_LIMITS=(RateLimit.from_string("2/m"),)
)
def test_token_auth_limit_is_the_same_for_unknown_emails(api_client, data_fixture):
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password")

    def responses(email):
        result = [_password_login(api_client, email, "wrong") for _ in range(3)]
        return [(r.status_code, r.json(), r.headers.get("Retry-After")) for r in result]

    with freeze_time("2020-01-01 12:00"):
        known = responses("test@test.nl")
        unknown = responses("unknown@test.nl")

    assert [status for status, _, _ in known] == [401, 401, 429]
    assert known == unknown


@pytest.mark.django_db
@override_settings(
    BASEROW_LOGIN_FAILED_ATTEMPTS_RATE_LIMITS=(RateLimit.from_string("2/m"),)
)
def test_token_auth_limit_uses_the_normalized_email(api_client, data_fixture):
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password")

    with freeze_time("2020-01-01 12:00"):
        assert _password_login(api_client, "TEST@test.nl", "wrong").status_code == 401
        response = api_client.post(
            reverse("api:user:token_auth"),
            {"username": " Test@Test.nl ", "password": "wrong"},
            format="json",
        )
        assert response.status_code == 401
        assert _password_login(api_client, "test@test.nl", "wrong").status_code == 429


@pytest.mark.django_db
@override_settings(
    BASEROW_LOGIN_FAILED_ATTEMPTS_RATE_LIMITS=(RateLimit.from_string("2/m"),)
)
def test_token_auth_successful_login_only_gives_its_own_attempt_back(
    api_client, data_fixture
):
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password")
    data_fixture.create_user(email="test2@test.nl", password="password")

    with freeze_time("2020-01-01 12:00"):
        for _ in range(3):
            assert (
                _password_login(api_client, "test@test.nl", "password").status_code
                == 200
            )

        assert _password_login(api_client, "test@test.nl", "wrong").status_code == 401
        assert (
            _password_login(api_client, "test@test.nl", "password").status_code == 200
        )
        assert _password_login(api_client, "test@test.nl", "wrong").status_code == 401
        assert (
            _password_login(api_client, "test@test.nl", "password").status_code == 429
        )

        # Other accounts have their own limit.
        assert (
            _password_login(api_client, "test2@test.nl", "password").status_code == 200
        )


@pytest.mark.django_db
@override_settings(
    BASEROW_LOGIN_FAILED_ATTEMPTS_RATE_LIMITS=(RateLimit.from_string("1/m"),)
)
def test_token_auth_right_password_of_deactivated_user_is_not_counted(
    api_client, data_fixture
):
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password", is_active=False)

    with freeze_time("2020-01-01 12:00"):
        for _ in range(3):
            response = _password_login(api_client, "test@test.nl", "password")
            assert response.status_code == HTTP_401_UNAUTHORIZED
            assert response.json()["error"] == "ERROR_DEACTIVATED_USER"


@pytest.mark.django_db
@override_settings(
    BASEROW_THROTTLE_IP_ENABLED=True,
    BASEROW_LOGIN_FAILED_ATTEMPTS_RATE_LIMITS=(RateLimit.from_string("3/m"),),
    BASEROW_LOGIN_FAILED_ATTEMPTS_IP_RATE_LIMITS=(RateLimit.from_string("2/m"),),
)
def test_token_auth_limits_failed_logins_per_ip(api_client, data_fixture):
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password")

    def login(email, password, ip):
        return _password_login(
            api_client, email, password, HTTP_X_FORWARDED_FOR=ip
        ).status_code

    with freeze_time("2020-01-01 12:00"):
        assert login("a@test.nl", "wrong", "1.1.1.1") == 401
        assert login("b@test.nl", "wrong", "1.1.1.1") == 401
        # What the IP is refused doesn't count for the account.
        for _ in range(4):
            assert login("test@test.nl", "wrong", "1.1.1.1") == 429
        assert login("test@test.nl", "password", "2.2.2.2") == 200

        # The limit of the account holds for all IPs together.
        for ip in ["3.3.3.3", "4.4.4.4", "5.5.5.5"]:
            assert login("test@test.nl", "wrong", ip) == 401
        assert login("test@test.nl", "password", "6.6.6.6") == 429


@pytest.mark.django_db
@override_settings(
    BASEROW_THROTTLE_IP_ENABLED=False,
    BASEROW_LOGIN_FAILED_ATTEMPTS_IP_RATE_LIMITS=(RateLimit.from_string("1/m"),),
)
def test_token_auth_ip_limit_needs_ip_throttling_enabled(api_client, data_fixture):
    data_fixture.create_password_provider()

    with freeze_time("2020-01-01 12:00"):
        for email in ["a@test.nl", "b@test.nl", "c@test.nl"]:
            assert _password_login(api_client, email, "wrong").status_code == 401


@pytest.mark.django_db
def test_token_refresh(api_client, data_fixture):
    class TmpPlugin(Plugin):
        type = "tmp_plugin"
        called = False

        def user_signed_in(self, user):
            self.called = True

    plugin_mock = TmpPlugin()

    user = data_fixture.create_user(
        email="test@test.nl", password="password", first_name="Test1"
    )
    refresh_token = str(RefreshToken.for_user(user))

    response = api_client.post(
        reverse("api:user:token_refresh"), {"token": "WRONG_TOKEN"}, format="json"
    )
    assert response.status_code == HTTP_401_UNAUTHORIZED
    response_json = response.json()
    assert response_json["error"] == "ERROR_INVALID_REFRESH_TOKEN"
    assert response_json["detail"] == "Refresh token is expired or invalid."

    # DEPRECATED: "token" as body param is deprecated, use "refresh_token" instead
    with patch.dict(plugin_registry.registry, {"tmp": plugin_mock}):
        response = api_client.post(
            reverse("api:user:token_refresh"),
            {"token": refresh_token},
            format="json",
        )
        assert response.status_code == HTTP_200_OK
        response_json = response.json()
        assert "access_token" in response_json
        assert "user" in response_json
        assert response_json["user"]["username"] == "test@test.nl"
        assert response_json["user"]["first_name"] == "Test1"
        assert response_json["user"]["id"] == user.id
        assert response_json["user"]["is_staff"] is False
        assert not plugin_mock.called

    with patch.dict(plugin_registry.registry, {"tmp": plugin_mock}):
        response = api_client.post(
            reverse("api:user:token_refresh"),
            {"refresh_token": refresh_token},
            format="json",
        )
        assert response.status_code == HTTP_200_OK
        response_json = response.json()
        assert "access_token" in response_json
        assert "user" in response_json
        assert response_json["user"]["username"] == "test@test.nl"
        assert response_json["user"]["first_name"] == "Test1"
        assert response_json["user"]["id"] == user.id
        assert response_json["user"]["is_staff"] is False
        assert not plugin_mock.called

    with freeze_time("2019-01-01 12:00"):
        response = api_client.post(
            reverse("api:user:token_refresh"),
            json={"refresh_token": str(RefreshToken.for_user(user))},
        )
        assert response.status_code == HTTP_401_UNAUTHORIZED
        response_json = response.json()
        assert response_json["error"] == "ERROR_INVALID_REFRESH_TOKEN"
        assert response_json["detail"] == "Refresh token is expired or invalid."


@pytest.mark.django_db
def test_refresh_token_is_invalidated_after_password_change(api_client, data_fixture):
    with freeze_time("2020-01-01 12:00"):
        user = data_fixture.create_user(
            email="test@test.nl",
            password="password",
            first_name="Test1",
            is_active=True,
        )

        response = api_client.post(
            reverse("api:user:token_auth"),
            {"email": "test@test.nl", "password": "password"},
            format="json",
        )
        response_json = response.json()
        assert response.status_code == HTTP_200_OK
        refresh_token = response_json["refresh_token"]

    with freeze_time("2020-01-01 12:01"):
        UserHandler().change_password(user, "password", "test1234")

    with freeze_time("2020-01-01 12:02"):
        response = api_client.post(
            reverse("api:user:token_refresh"),
            {"refresh_token": refresh_token},
            format="json",
        )
        response_json = response.json()
        assert response.status_code == HTTP_401_UNAUTHORIZED
        assert response_json["error"] == "ERROR_INVALID_REFRESH_TOKEN"


@pytest.mark.django_db
def test_refresh_token_email_verification_required(api_client, data_fixture):
    data_fixture.create_password_provider()
    user = data_fixture.create_user(email="test@example.com", password="password")

    # obtain refresh token
    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test@example.com", "password": "password"},
        format="json",
    )
    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    refresh_token = response_json["refresh_token"]

    # change email verification setting
    settings = CoreHandler().get_settings()
    settings.email_verification = Settings.EmailVerificationOptions.ENFORCED
    settings.save()

    profile = user.profile
    profile.email_verified = False
    profile.save()

    # using the refresh token is not possible any more
    response = api_client.post(
        reverse("api:user:token_refresh"),
        {"refresh_token": refresh_token},
        format="json",
    )

    response_json = response.json()
    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert response_json["error"] == "ERROR_EMAIL_VERIFICATION_REQUIRED"


@pytest.mark.django_db
def test_refresh_token_email_verification_not_enforced(api_client, data_fixture):
    data_fixture.create_password_provider()
    user = data_fixture.create_user(email="test@example.com", password="password")

    # obtain refresh token
    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test@example.com", "password": "password"},
        format="json",
    )
    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    refresh_token = response_json["refresh_token"]

    # change email verification setting
    settings = CoreHandler().get_settings()
    settings.email_verification = Settings.EmailVerificationOptions.RECOMMENDED
    settings.save()

    profile = user.profile
    profile.email_verified = False
    profile.save()

    # using the refresh token is possible
    response = api_client.post(
        reverse("api:user:token_refresh"),
        {"refresh_token": refresh_token},
        format="json",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK


@pytest.mark.django_db
def test_refresh_token_email_verification_not_required(api_client, data_fixture):
    user = data_fixture.create_user(email="test@example.com", password="password")

    # obtain refresh token
    # the auth claim will not be set to password authentication
    tokens = generate_session_tokens_for_user(
        user, include_refresh_token=True, verified_email_claim=None
    )
    refresh_token = tokens["refresh_token"]

    # change email verification setting
    settings = CoreHandler().get_settings()
    settings.email_verification = Settings.EmailVerificationOptions.ENFORCED
    settings.save()

    profile = user.profile
    profile.email_verified = False
    profile.save()

    # using the refresh token is possible
    response = api_client.post(
        reverse("api:user:token_refresh"),
        {"refresh_token": refresh_token},
        format="json",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK


@pytest.mark.django_db
def test_refresh_token_email_verification_not_required_staff(api_client, data_fixture):
    user = data_fixture.create_user(
        email="test@example.com", password="password", is_staff=True
    )

    # obtain refresh token
    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test@example.com", "password": "password"},
        format="json",
    )
    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    refresh_token = response_json["refresh_token"]

    # change email verification setting
    settings = CoreHandler().get_settings()
    settings.email_verification = Settings.EmailVerificationOptions.ENFORCED
    settings.save()

    profile = user.profile
    profile.email_verified = False
    profile.save()

    # using the refresh token is possible
    response = api_client.post(
        reverse("api:user:token_refresh"),
        {"refresh_token": refresh_token},
        format="json",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK


@pytest.mark.django_db
def test_token_verify(api_client, data_fixture):
    class TmpPlugin(Plugin):
        type = "tmp_plugin"
        called = False

        def user_signed_in(self, user):
            self.called = True

    plugin_mock = TmpPlugin()

    user = data_fixture.create_user(
        email="test@test.nl", password="password", first_name="Test1"
    )
    refresh_token = str(RefreshToken.for_user(user))

    response = api_client.post(
        reverse("api:user:token_verify"), {"token": "WRONG_TOKEN"}, format="json"
    )
    assert response.status_code == HTTP_400_BAD_REQUEST

    with patch.dict(plugin_registry.registry, {"tmp": plugin_mock}):
        response = api_client.post(
            reverse("api:user:token_verify"),
            {"refresh_token": refresh_token},
            format="json",
        )
        response_json = response.json()
        assert response.status_code == HTTP_200_OK
        assert "user" in response_json
        assert response_json["user"]["username"] == "test@test.nl"
        assert response_json["user"]["first_name"] == "Test1"
        assert response_json["user"]["id"] == user.id
        assert response_json["user"]["is_staff"] is False
        assert not plugin_mock.called

    with freeze_time("2019-01-01 12:00"):
        response = api_client.post(
            reverse("api:user:token_verify"),
            json={"refresh_token": str(RefreshToken.for_user(user))},
        )
        assert response.status_code == HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_token_verify_email_verification_required(api_client, data_fixture):
    data_fixture.create_password_provider()
    user = data_fixture.create_user(email="test@example.com", password="password")

    # obtain refresh token
    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test@example.com", "password": "password"},
        format="json",
    )
    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    refresh_token = response_json["refresh_token"]

    # change email verification setting
    settings = CoreHandler().get_settings()
    settings.email_verification = Settings.EmailVerificationOptions.ENFORCED
    settings.save()

    profile = user.profile
    profile.email_verified = False
    profile.save()

    # using the refresh token is not possible any more
    response = api_client.post(
        reverse("api:user:token_verify"),
        {"refresh_token": refresh_token},
        format="json",
    )

    response_json = response.json()
    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert response_json["error"] == "ERROR_EMAIL_VERIFICATION_REQUIRED"


@pytest.mark.django_db
def test_token_verify_email_verification_not_required(api_client, data_fixture):
    user = data_fixture.create_user(email="test@example.com", password="password")

    # obtain refresh token
    # the auth claim will not be set to password authentication
    tokens = generate_session_tokens_for_user(
        user, include_refresh_token=True, verified_email_claim=None
    )
    refresh_token = tokens["refresh_token"]

    # change email verification setting
    settings = CoreHandler().get_settings()
    settings.email_verification = Settings.EmailVerificationOptions.ENFORCED
    settings.save()

    profile = user.profile
    profile.email_verified = False
    profile.save()

    # using the refresh token is possible
    response = api_client.post(
        reverse("api:user:token_verify"),
        {"refresh_token": refresh_token},
        format="json",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK


@pytest.mark.django_db
def test_token_verify_email_verification_not_required_staff(api_client, data_fixture):
    user = data_fixture.create_user(
        email="test@example.com", password="password", is_staff=True
    )

    # obtain refresh token
    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test@example.com", "password": "password"},
        format="json",
    )
    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    refresh_token = response_json["refresh_token"]

    # change email verification setting
    settings = CoreHandler().get_settings()
    settings.email_verification = Settings.EmailVerificationOptions.ENFORCED
    settings.save()

    profile = user.profile
    profile.email_verified = False
    profile.save()

    # using the refresh token is possible
    response = api_client.post(
        reverse("api:user:token_verify"),
        {"refresh_token": refresh_token},
        format="json",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK


@pytest.mark.django_db
def test_verify_token_is_invalidated_after_password_change(api_client, data_fixture):
    with freeze_time("2020-01-01 12:00"):
        user = data_fixture.create_user(
            email="test@test.nl",
            password="password",
            first_name="Test1",
            is_active=True,
        )

        response = api_client.post(
            reverse("api:user:token_auth"),
            {"email": "test@test.nl", "password": "password"},
            format="json",
        )
        response_json = response.json()
        assert response.status_code == HTTP_200_OK
        refresh_token = response_json["refresh_token"]

    with freeze_time("2020-01-01 12:01"):
        UserHandler().change_password(user, "password", "test1234")

    with freeze_time("2020-01-01 12:02"):
        response = api_client.post(
            reverse("api:user:token_verify"),
            {"refresh_token": refresh_token},
            format="json",
        )
        response_json = response.json()
        assert response.status_code == HTTP_401_UNAUTHORIZED
        assert response_json["error"] == "ERROR_INVALID_REFRESH_TOKEN"


@pytest.mark.django_db
def test_token_blacklist(api_client, data_fixture):
    user = data_fixture.create_user(
        email="test@test.nl", password="password", first_name="Test1"
    )

    response = api_client.post(
        reverse("api:user:token_blacklist"),
        {"refresh_token": "INVALID_TOKEN"},
        format="json",
    )
    assert response.status_code == HTTP_401_UNAUTHORIZED

    response = api_client.post(
        reverse("api:user:token_blacklist"),
        {},
        format="json",
    )
    assert response.status_code == HTTP_400_BAD_REQUEST

    refresh_token = RefreshToken.for_user(user)
    refresh_token_str = str(RefreshToken.for_user(user))

    response = api_client.post(
        reverse("api:user:token_blacklist"),
        {"refresh_token": refresh_token_str},
        format="json",
    )
    assert response.status_code == HTTP_204_NO_CONTENT

    token = BlacklistedToken.objects.get(hashed_token=generate_hash(refresh_token_str))

    assert refresh_token.payload["exp"] == token.expires_at.timestamp()
    assert token.hashed_token == generate_hash(refresh_token_str)

    response = api_client.post(
        reverse("api:user:token_refresh"),
        {"token": refresh_token_str},
        format="json",
    )
    response_json = response.json()
    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert response_json["error"] == "ERROR_INVALID_REFRESH_TOKEN"

    response = api_client.post(
        reverse("api:user:token_verify"),
        {"refresh_token": refresh_token_str},
        format="json",
    )
    response_json = response.json()
    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert response_json["error"] == "ERROR_INVALID_REFRESH_TOKEN"


def _refresh(api_client, refresh_token):
    return api_client.post(
        reverse("api:user:token_refresh"),
        {"refresh_token": refresh_token},
        format="json",
    )


@pytest.mark.django_db
def test_token_refresh_rotates_the_refresh_token(api_client, data_fixture):
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password")

    with freeze_time("2026-10-27 09:00:00"):
        response = api_client.post(
            reverse("api:user:token_auth"),
            {"email": "test@test.nl", "password": "password"},
            format="json",
        )
        login = response.json()

        response = _refresh(api_client, login["refresh_token"])
        assert response.status_code == HTTP_200_OK
        rotated = response.json()
        assert rotated["refresh_token"] != login["refresh_token"]
        user_session = TimestampSigner(salt=USER_SESSION_SALT).unsign_object(
            rotated["user_session"]
        )
        assert user_session["token_hash"] == generate_hash(rotated["refresh_token"])
        login_exp = RefreshToken(login["refresh_token"])["exp"]
        assert RefreshToken(rotated["refresh_token"])["exp"] == login_exp

    # Another tab that refreshed with the same token at the same time.
    with freeze_time("2026-10-27 09:00:20"):
        response = _refresh(api_client, login["refresh_token"])
        assert response.status_code == HTTP_200_OK

        response = _refresh(api_client, rotated["refresh_token"])
        assert response.status_code == HTTP_200_OK
        latest = response.json()

    # Replaying the first token later means it leaked, so the session is revoked.
    with freeze_time("2026-10-27 09:01:00"):
        response = _refresh(api_client, login["refresh_token"])
        assert response.status_code == HTTP_401_UNAUTHORIZED
        assert response.json()["error"] == "ERROR_INVALID_REFRESH_TOKEN"

        response = _refresh(api_client, latest["refresh_token"])
        assert response.status_code == HTTP_401_UNAUTHORIZED

        response = api_client.post(
            reverse("api:user:token_verify"),
            {"refresh_token": latest["refresh_token"]},
            format="json",
        )
        assert response.status_code == HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_token_blacklist_with_an_older_token_revokes_the_session(
    api_client, data_fixture
):
    user = data_fixture.create_user()
    refresh_token = str(RefreshToken.for_user(user))
    latest = _refresh(api_client, refresh_token).json()["refresh_token"]

    # The older token was already blacklisted by the rotation.
    response = api_client.post(
        reverse("api:user:token_blacklist"),
        {"refresh_token": refresh_token},
        format="json",
    )
    assert response.json()["error"] == "ERROR_REFRESH_TOKEN_ALREADY_BLACKLISTED"

    response = _refresh(api_client, latest)
    assert response.status_code == HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_revoked_session_outlives_flushing_expired_tokens(api_client, data_fixture):
    user = data_fixture.create_user()
    with freeze_time("2026-10-27 09:00"):
        refresh_token = str(RefreshToken.for_user(user))
        latest = _refresh(api_client, refresh_token).json()["refresh_token"]
        api_client.post(
            reverse("api:user:token_blacklist"),
            {"refresh_token": refresh_token},
            format="json",
        )

    with freeze_time("2026-10-28 09:00"):
        flush_expired_tokens()

        response = _refresh(api_client, latest)
        assert response.status_code == HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_token_refresh_keeps_the_refresh_token_claims(api_client, data_fixture):
    user = data_fixture.create_user()
    staff = data_fixture.create_user(is_staff=True)
    tokens = generate_session_tokens_for_user(
        user,
        include_refresh_token=True,
        verified_email_claim=Settings.EmailVerificationOptions.ENFORCED,
        impersonated_by_user_id=staff.id,
    )

    response = _refresh(api_client, tokens["refresh_token"])
    assert response.status_code == HTTP_200_OK
    rotated = RefreshToken(response.json()["refresh_token"])
    assert rotated["impersonated_by"] == staff.id
    assert rotated["verified_email_claim"] == Settings.EmailVerificationOptions.ENFORCED
    assert rotated["session_id"] == RefreshToken(tokens["refresh_token"])["jti"]
    assert rotated["jti"] != rotated["session_id"]


@pytest.mark.django_db
@override_settings(ROTATE_REFRESH_TOKENS=False)
def test_token_refresh_without_rotation(api_client, data_fixture):
    user = data_fixture.create_user()

    with freeze_time("2026-10-27 09:00:00"):
        refresh_token = str(RefreshToken.for_user(user))
        response = _refresh(api_client, refresh_token)
        assert response.status_code == HTTP_200_OK
        assert "refresh_token" not in response.json()

    with freeze_time("2026-10-27 10:00:00"):
        response = _refresh(api_client, refresh_token)
        assert response.status_code == HTTP_200_OK


def _login(api_client):
    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test@test.nl", "password": "password"},
        format="json",
    )
    assert response.status_code == HTTP_200_OK
    return response.json()


def _logout(api_client, refresh_token):
    response = api_client.post(
        reverse("api:user:token_blacklist"),
        {"refresh_token": refresh_token},
        format="json",
    )
    assert response.status_code == HTTP_204_NO_CONTENT


def _list_workspaces(api_client, access_token):
    return api_client.get(
        reverse("api:workspaces:list"),
        format="json",
        HTTP_AUTHORIZATION=f"JWT {access_token}",
    )


def _assert_access_token_rejected(api_client, access_token):
    response = _list_workspaces(api_client, access_token)
    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert response.json()["error"] == "ERROR_INVALID_ACCESS_TOKEN"


@pytest.mark.django_db
def test_access_token_rejected_after_logout(api_client, data_fixture):
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password")
    login = _login(api_client)

    _logout(api_client, login["refresh_token"])

    response = api_client.post(
        reverse("api:workspaces:list"),
        {"name": "Created after logout"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {login['access_token']}",
    )
    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert response.json()["error"] == "ERROR_INVALID_ACCESS_TOKEN"


@pytest.mark.django_db
def test_refreshed_access_token_rejected_after_logout(api_client, data_fixture):
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password")
    login = _login(api_client)

    # Another tab refreshed and holds a different access token.
    refreshed = _refresh(api_client, login["refresh_token"]).json()
    assert _list_workspaces(api_client, refreshed["access_token"]).status_code == (
        HTTP_200_OK
    )

    _logout(api_client, refreshed["refresh_token"])

    _assert_access_token_rejected(api_client, login["access_token"])
    _assert_access_token_rejected(api_client, refreshed["access_token"])


@pytest.mark.django_db
def test_access_tokens_rejected_after_logout_with_a_rotated_refresh_token(
    api_client, data_fixture
):
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password")
    login = _login(api_client)

    # Another tab refreshed, so the tab that logs out holds a rotated token.
    refreshed = _refresh(api_client, login["refresh_token"]).json()
    assert _list_workspaces(api_client, refreshed["access_token"]).status_code == (
        HTTP_200_OK
    )

    response = api_client.post(
        reverse("api:user:token_blacklist"),
        {"refresh_token": login["refresh_token"]},
        format="json",
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_REFRESH_TOKEN_ALREADY_BLACKLISTED"

    _assert_access_token_rejected(api_client, login["access_token"])
    _assert_access_token_rejected(api_client, refreshed["access_token"])


@pytest.mark.django_db
def test_logout_keeps_the_other_logins_of_the_user_working(api_client, data_fixture):
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password")
    first_login = _login(api_client)
    second_login = _login(api_client)

    _logout(api_client, first_login["refresh_token"])

    _assert_access_token_rejected(api_client, first_login["access_token"])
    response = _list_workspaces(api_client, second_login["access_token"])
    assert response.status_code == HTTP_200_OK
    response = _refresh(api_client, second_login["refresh_token"])
    assert response.status_code == HTTP_200_OK


@pytest.mark.django_db
def test_access_token_without_session_keeps_working_after_logout(
    api_client, data_fixture
):
    data_fixture.create_password_provider()
    user = data_fixture.create_user(email="test@test.nl", password="password")
    access_token = data_fixture.generate_token(user)
    login = _login(api_client)

    _logout(api_client, login["refresh_token"])

    _assert_access_token_rejected(api_client, login["access_token"])
    response = _list_workspaces(api_client, access_token)
    assert response.status_code == HTTP_200_OK


@pytest.mark.django_db
def test_reusing_a_rotated_refresh_token_revokes_the_session_access_tokens(
    api_client, data_fixture
):
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password")

    with freeze_time("2026-10-27 09:00:00"):
        login = _login(api_client)
        rotated = _refresh(api_client, login["refresh_token"]).json()

    with freeze_time("2026-10-27 09:01:00"):
        response = _list_workspaces(api_client, rotated["access_token"])
        assert response.status_code == HTTP_200_OK

        # Replaying the first token after the grace period revokes the session.
        response = _refresh(api_client, login["refresh_token"])
        assert response.status_code == HTTP_401_UNAUTHORIZED

        _assert_access_token_rejected(api_client, login["access_token"])
        _assert_access_token_rejected(api_client, rotated["access_token"])


@pytest.mark.django_db
def test_access_token_rejected_after_logout_with_an_expired_refresh_token(
    api_client, data_fixture
):
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password")

    with freeze_time("2026-10-27 09:00:00"):
        login = _login(api_client)
        expires_at = datetime_from_epoch(RefreshToken(login["refresh_token"])["exp"])

    # The access token of a refresh made just before the refresh token expires
    # outlives it.
    with freeze_time(expires_at - timedelta(minutes=1)):
        refreshed = _refresh(api_client, login["refresh_token"]).json()

    with freeze_time(expires_at + timedelta(minutes=1)):
        response = _list_workspaces(api_client, refreshed["access_token"])
        assert response.status_code == HTTP_200_OK

        response = api_client.post(
            reverse("api:user:token_blacklist"),
            {"refresh_token": refreshed["refresh_token"]},
            format="json",
        )
        assert response.status_code == HTTP_401_UNAUTHORIZED
        assert response.json()["error"] == "ERROR_INVALID_REFRESH_TOKEN"

        _assert_access_token_rejected(api_client, refreshed["access_token"])


@pytest.mark.django_db
def test_logout_with_an_expired_token_that_is_not_a_refresh_token_keeps_the_session(
    api_client, data_fixture
):
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password")

    with freeze_time("2026-10-27 09:00:00"):
        login = _login(api_client)
        refresh_token = RefreshToken(login["refresh_token"])
        expires_at = datetime_from_epoch(refresh_token["exp"])
        forged_refresh_token = jwt.encode(
            refresh_token.payload, "another_signing_key", jwt_settings.ALGORITHM
        )

    with freeze_time(expires_at - timedelta(minutes=1)):
        refreshed = _refresh(api_client, login["refresh_token"]).json()

    with freeze_time(expires_at + timedelta(minutes=1)):
        # The expired access token of the login is authentic and carries the
        # session, but it's not a refresh token.
        for token in [forged_refresh_token, login["access_token"]]:
            response = api_client.post(
                reverse("api:user:token_blacklist"),
                {"refresh_token": token},
                format="json",
            )
            assert response.status_code == HTTP_401_UNAUTHORIZED
            assert response.json()["error"] == "ERROR_INVALID_REFRESH_TOKEN"

        response = _list_workspaces(api_client, refreshed["access_token"])
        assert response.status_code == HTTP_200_OK


@pytest.mark.django_db
@pytest.mark.parametrize("rotate_refresh_tokens", [True, False])
def test_refreshed_access_token_carries_the_session_id(
    api_client, data_fixture, settings, rotate_refresh_tokens
):
    settings.ROTATE_REFRESH_TOKENS = rotate_refresh_tokens
    data_fixture.create_password_provider()
    data_fixture.create_user(email="test@test.nl", password="password")
    login = _login(api_client)
    session_id = RefreshToken(login["refresh_token"])["jti"]
    assert AccessToken(login["access_token"])["session_id"] == session_id

    response = _refresh(api_client, login["refresh_token"])
    assert response.status_code == HTTP_200_OK
    refreshed = response.json()
    assert AccessToken(refreshed["access_token"])["session_id"] == session_id

    # A refresh with the rotated token stays in the same session.
    response = _refresh(
        api_client, refreshed.get("refresh_token", login["refresh_token"])
    )
    assert response.status_code == HTTP_200_OK
    assert AccessToken(response.json()["access_token"])["session_id"] == session_id


def test_token_refresh_schema_documents_the_rotated_refresh_token(api_client):
    schema = api_client.get(reverse("api:json_schema")).json()
    response = schema["paths"]["/api/user/token-refresh/"]["post"]["responses"]["200"]
    properties = response["content"]["application/json"]["schema"]["properties"]
    assert "refresh_token" in properties


@pytest.mark.django_db
def test_token_auth_two_factor_token_is_not_access_token(api_client, data_fixture):
    data_fixture.create_password_provider()
    user = data_fixture.create_user(email="test@example.com", password="password")
    data_fixture.configure_totp(user)

    response = api_client.post(
        reverse("api:user:token_auth"),
        {"email": "test@example.com", "password": "password"},
        format="json",
    )

    response_json = response.json()
    two_fa_token = response_json["token"]

    # using 2fa token as access token should not work
    response = api_client.patch(
        reverse("api:user:account"),
        {
            "first_name": "Changed name",
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {two_fa_token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_401_UNAUTHORIZED, response_json
    assert response_json["error"] == "ERROR_INVALID_ACCESS_TOKEN"
