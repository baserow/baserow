import json
import random
import string
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qsl, urlparse

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.db.models import Max
from django.test.utils import override_settings
from django.urls import reverse
from django.utils.timezone import now

import pytest
import responses
from rest_framework.status import HTTP_200_OK, HTTP_302_FOUND, HTTP_404_NOT_FOUND

from baserow.core.app_auth_providers.models import AppAuthProvider
from baserow.core.auth_provider.models import AuthProviderModel
from baserow.core.auth_provider.types import UserInfo
from baserow.core.cache import global_cache
from baserow.core.registries import plugin_registry
from baserow_enterprise.application_users.usage import get_over_limit_cache_key
from baserow_enterprise.integrations.common.sso.oauth2.app_auth_provider_types import (
    OpenIdConnectAppAuthProviderType,
)
from baserow_enterprise.integrations.common.sso.oauth2.models import (
    OpenIdConnectAppAuthProviderModel,
)
from baserow_enterprise.sso.oauth2.models import OpenIdConnectAuthProviderModel
from baserow_premium.application_user_usage.constants import (
    DEFAULT_APPLICATION_USERS_LIMIT,
)
from baserow_premium.license.plugin import LicensePlugin
from baserow_premium.plugins import PremiumPlugin

from ...local_baserow.helpers import populate_local_baserow_test_data

OAUTH_STATE = "generated_oauth_state"


@pytest.fixture(autouse=True)
def enable_enterprise_for_all_tests_here(enable_enterprise):
    pass


@pytest.fixture
def self_hosted_license_plugin():
    """
    Force the self-hosted license plugin so the application user limit resolves
    from the licenses (the default limit here) in every environment, including
    the SaaS one.
    """

    premium_plugin = plugin_registry.get_by_type(PremiumPlugin)
    with patch.object(
        premium_plugin,
        "get_license_plugin",
        lambda cache_queries=False: LicensePlugin(cache_queries),
    ):
        yield


@pytest.mark.django_db
@override_settings(
    BASEROW_APPLICATION_USER_LIMIT_GRACE_PERIOD_HOURS=1,
)
@patch(
    "baserow_premium.application_user_usage.handler."
    "ApplicationUserUsageHandler.aggregate_user_source_counts"
)
@patch.object(OpenIdConnectAppAuthProviderType, "get_user_info")
def test_oauth2_callback_redirects_with_error_over_application_user_limit(
    mock_get_user_info,
    mock_aggregate_user_source_counts,
    api_client,
    data_fixture,
    self_hosted_license_plugin,
):
    """
    A login through the OIDC app auth provider of a workspace that has been over
    its application user limit for longer than the grace period must redirect
    back to the page the login was initiated from with the
    `errorApplicationUserLimitReached` error code, so the auth form can render it
    inline, instead of signing the user in.
    """

    mock_aggregate_user_source_counts.return_value = DEFAULT_APPLICATION_USERS_LIMIT + 1
    data = populate_local_baserow_test_data(data_fixture)
    user_source = data["user_source"]
    application_url = user_source.application.get_type().get_application_urls(
        user_source.application.specific
    )[0]
    provider = OpenIdConnectAppAuthProviderModel.objects.create(
        user_source=user_source,
        name="oidc",
        base_url="https://idp.example.com",
        client_id="clientid",
        secret="secret",
    )
    mock_get_user_info.return_value = (
        UserInfo(email="new@baserow.io", name="New user"),
        application_url,
    )

    workspace = user_source.application.specific.get_workspace()
    global_cache.update(
        get_over_limit_cache_key(workspace.id),
        lambda _: (now() - timedelta(hours=2)).isoformat(),
    )

    session = api_client.session
    session["oauth_2_provider_id"] = provider.id
    provider.get_type().store_oauth_state(provider, session, OAUTH_STATE)
    session.save()
    api_client.cookies[settings.SESSION_COOKIE_NAME] = session.session_key

    UserModel = data["user_table"].get_model()
    count_before = UserModel.objects.count()

    response = api_client.get(
        reverse(
            "api:user_sources:sso_oauth2_openid_connect:callback",
            kwargs={"user_source_uid": user_source.uid},
        ),
        {"code": "testcode", "state": OAUTH_STATE},
    )

    assert response.status_code == HTTP_302_FOUND
    # Redirected back to the originating page (under the application), not signed in.
    assert response["Location"].startswith(application_url)
    query_params = dict(parse_qsl(urlparse(response["Location"]).query))
    assert (
        query_params[f"oidc_error__{user_source.id}"]
        == "errorApplicationUserLimitReached"
    )
    assert f"user_source_oidc_token__{user_source.id}" not in query_params
    # The view swallows the refusal inside its transaction, so a user row created
    # before the limit check would have been committed. The first time user must not
    # have been auto-provisioned.
    assert UserModel.objects.count() == count_before


@pytest.mark.django_db
@responses.activate
@override_settings(DEBUG=True)
@pytest.mark.parametrize("email_verified", [False, "false"])
@pytest.mark.parametrize(
    "email_attr_key,expected_email,expected_error",
    [
        # AWS Cognito setup identifying app users by their id signs them in even
        # though their email is unverified.
        ("sub", "cognito-sub", None),
        ("email", None, "errorUnverifiedEmail"),
    ],
)
def test_oauth2_callback_email_verified_only_applies_to_email_identifier(
    email_attr_key,
    expected_email,
    expected_error,
    email_verified,
    api_client,
    data_fixture,
):
    data = populate_local_baserow_test_data(data_fixture)
    user_source = data["user_source"]
    application_url = user_source.application.get_type().get_application_urls(
        user_source.application.specific
    )[0]
    provider = OpenIdConnectAppAuthProviderModel.objects.create(
        user_source=user_source,
        name="cognito",
        base_url="https://idp.example.com",
        client_id="clientid",
        secret="secret",
        authorization_url="https://idp.example.com/oauth2/authorize",
        access_token_url="https://idp.example.com/oauth2/token",
        user_info_url="https://idp.example.com/oauth2/userInfo",
        email_attr_key=email_attr_key,
    )
    responses.add(
        responses.POST,
        provider.access_token_url,
        json={"access_token": "testtoken", "token_type": "Bearer"},
    )
    responses.add(
        responses.GET,
        provider.user_info_url,
        json={
            "sub": "cognito-sub",
            "email": "unverified@example.com",
            "email_verified": email_verified,
            "name": "App user",
        },
    )

    session = api_client.session
    session["oauth_2_provider_id"] = provider.id
    provider.get_type().store_oauth_state(provider, session, OAUTH_STATE)
    OpenIdConnectAppAuthProviderType().push_request_data_to_session(
        session, {"original": application_url}
    )
    session.save()
    api_client.cookies[settings.SESSION_COOKIE_NAME] = session.session_key

    response = api_client.get(
        reverse(
            "api:user_sources:sso_oauth2_openid_connect:callback",
            kwargs={"user_source_uid": user_source.uid},
        ),
        {"code": "testcode", "state": OAUTH_STATE},
    )

    assert response.status_code == HTTP_302_FOUND
    assert response["Location"].startswith(application_url)
    query_params = dict(parse_qsl(urlparse(response["Location"]).query))
    user_emails = list(
        data["user_table"]
        .get_model()
        .objects.values_list(f"field_{data['fields'][0].id}", flat=True)
    )
    if expected_error:
        assert query_params[f"oidc_error__{user_source.id}"] == expected_error
        assert f"user_source_oidc_token__{user_source.id}" not in query_params
        assert "unverified@example.com" not in user_emails
    else:
        assert f"oidc_error__{user_source.id}" not in query_params
        assert f"user_source_oidc_token__{user_source.id}" in query_params
        assert expected_email in user_emails


def create_provider_and_session(api_client, data_fixture, with_state=True):
    """
    Returns a provider and its application URL, with the client session as the
    login view leaves it.
    """

    data = populate_local_baserow_test_data(data_fixture)
    user_source = data["user_source"]
    application_url = user_source.application.get_type().get_application_urls(
        user_source.application.specific
    )[0]
    provider = OpenIdConnectAppAuthProviderModel.objects.create(
        user_source=user_source,
        name="oidc",
        base_url="https://idp.example.com",
        client_id="clientid",
        secret="secret",
        authorization_url="https://idp.example.com/authorize",
        access_token_url="https://idp.example.com/token",
        user_info_url="https://idp.example.com/userinfo",
    )

    session = api_client.session
    session["oauth_2_provider_id"] = provider.id
    if with_state:
        provider.get_type().store_oauth_state(provider, session, OAUTH_STATE)
    OpenIdConnectAppAuthProviderType().push_request_data_to_session(
        session, {"original": application_url}
    )
    session.save()
    api_client.cookies[settings.SESSION_COOKIE_NAME] = session.session_key

    return provider, application_url


def get_callback_url(provider):
    return reverse(
        "api:user_sources:sso_oauth2_openid_connect:callback",
        kwargs={"user_source_uid": provider.user_source.uid},
    )


def assert_auth_flow_error(response, provider, application_url):
    assert response.status_code == HTTP_302_FOUND
    assert response["Location"].startswith(application_url)
    query_params = dict(parse_qsl(urlparse(response["Location"]).query))
    user_source_id = provider.user_source.id
    assert query_params[f"oidc_error__{user_source_id}"] == "errorAuthFlowError"
    assert f"user_source_oidc_token__{user_source_id}" not in query_params


def assert_signed_in(response, provider, application_url):
    assert response.status_code == HTTP_302_FOUND
    assert response["Location"].startswith(application_url)
    query_params = dict(parse_qsl(urlparse(response["Location"]).query))
    user_source_id = provider.user_source.id
    assert f"oidc_error__{user_source_id}" not in query_params
    assert f"user_source_oidc_token__{user_source_id}" in query_params


@pytest.mark.django_db
@patch.object(OpenIdConnectAppAuthProviderType, "get_user_info")
@pytest.mark.parametrize(
    "query_params",
    [
        {},
        {"state": ""},
        {"state": "attacker_state"},
        # A non ASCII value must not break the constant time compare.
        {"state": "\u00e9tat"},
    ],
)
def test_oauth2_callback_rejects_missing_or_wrong_state(
    mock_get_user_info, query_params, api_client, data_fixture
):
    provider, application_url = create_provider_and_session(api_client, data_fixture)
    mock_get_user_info.return_value = (
        UserInfo(email="new@baserow.io", name="New user"),
        application_url,
    )

    response = api_client.get(
        get_callback_url(provider), {"code": "testcode", **query_params}
    )

    assert_auth_flow_error(response, provider, application_url)
    mock_get_user_info.assert_not_called()


@pytest.mark.django_db
@patch.object(OpenIdConnectAppAuthProviderType, "get_user_info")
def test_oauth2_callback_rejects_session_without_state(
    mock_get_user_info, api_client, data_fixture
):
    """
    The login CSRF case: the victim's browser went through the login view for a
    provider, but the callback carries the state of the attacker's own flow.
    """

    provider, application_url = create_provider_and_session(
        api_client, data_fixture, with_state=False
    )
    mock_get_user_info.return_value = (
        UserInfo(email="new@baserow.io", name="New user"),
        application_url,
    )

    response = api_client.get(
        get_callback_url(provider), {"code": "testcode", "state": "attacker_state"}
    )

    assert_auth_flow_error(response, provider, application_url)
    mock_get_user_info.assert_not_called()


@pytest.mark.django_db
@patch.object(OpenIdConnectAppAuthProviderType, "get_user_info")
def test_oauth2_callback_rejects_fresh_session(
    mock_get_user_info, api_client, data_fixture
):
    data = populate_local_baserow_test_data(data_fixture)
    provider = OpenIdConnectAppAuthProviderModel.objects.create(
        user_source=data["user_source"],
        name="oidc",
        base_url="https://idp.example.com",
        client_id="clientid",
        secret="secret",
    )

    response = api_client.get(
        get_callback_url(provider), {"code": "testcode", "state": OAUTH_STATE}
    )

    # Without the provider id in the session there is no application to redirect to.
    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_AUTH_PROVIDER_DOES_NOT_EXIST"
    mock_get_user_info.assert_not_called()


@pytest.mark.django_db
@patch.object(OpenIdConnectAppAuthProviderType, "get_user_info")
def test_oauth2_callback_replay_from_the_same_browser_is_rejected(
    mock_get_user_info, api_client, data_fixture
):
    provider, application_url = create_provider_and_session(api_client, data_fixture)
    mock_get_user_info.return_value = (
        UserInfo(email="new@baserow.io", name="New user"),
        application_url,
    )
    callback_url = get_callback_url(provider)
    params = {"code": "testcode", "state": OAUTH_STATE}

    assert_signed_in(api_client.get(callback_url, params), provider, application_url)

    # The provider id is popped by the first callback too. Put it back so this
    # checks the state itself.
    session = api_client.session
    session["oauth_2_provider_id"] = provider.id
    session.save()
    api_client.cookies[settings.SESSION_COOKIE_NAME] = session.session_key

    assert_auth_flow_error(
        api_client.get(callback_url, params), provider, application_url
    )
    assert mock_get_user_info.call_count == 1


@pytest.mark.django_db
@responses.activate
@override_settings(DEBUG=True)
def test_oauth2_flow_checks_state_from_the_login_view(api_client, data_fixture):
    """
    Goes through the real login and callback views, with only the provider's HTTP
    endpoints mocked, so the state comes from what the login view stored.
    """

    provider, application_url = create_provider_and_session(
        api_client, data_fixture, with_state=False
    )
    responses.add(
        responses.POST,
        provider.access_token_url,
        json={"access_token": "testtoken", "token_type": "Bearer"},
    )
    responses.add(
        responses.GET,
        provider.user_info_url,
        json={"email": "new@baserow.io", "name": "New user"},
    )

    login_url = reverse(
        "api:user_sources:sso_oauth2_openid_connect:login",
        kwargs={"user_source_uid": provider.user_source.uid},
    )

    def start_login():
        response = api_client.get(
            login_url, {"iss": provider.base_url, "original": application_url}
        )
        assert response.status_code == HTTP_302_FOUND
        return dict(parse_qsl(urlparse(response["Location"]).query))["state"]

    callback_url = get_callback_url(provider)

    start_login()
    response = api_client.get(
        callback_url, {"code": "testcode", "state": "attacker_state"}
    )
    assert_auth_flow_error(response, provider, application_url)
    assert len(responses.calls) == 0

    state = start_login()
    response = api_client.get(callback_url, {"code": "testcode", "state": state})
    assert_signed_in(response, provider, application_url)


def start_builder_login(api_client, provider, original):
    """
    Goes through the real login view and returns where it sends the browser.
    """

    response = api_client.get(
        reverse(
            "api:user_sources:sso_oauth2_openid_connect:login",
            kwargs={"user_source_uid": provider.user_source.uid},
        ),
        {"iss": provider.base_url, "original": original},
    )
    assert response.status_code == HTTP_302_FOUND
    return response["Location"]


def get_state(location):
    return dict(parse_qsl(urlparse(location).query))["state"]


def start_core_login(api_client, provider):
    response = api_client.get(
        reverse("api:enterprise_sso_oauth2:login", kwargs={"provider_id": provider.id})
    )
    assert response.status_code == HTTP_302_FOUND
    return get_state(response["Location"])


def get_core_callback_url(provider):
    return reverse(
        "api:enterprise_sso_oauth2:callback", kwargs={"provider_id": provider.id}
    )


CORE_AUTH_FLOW_ERROR_URL = (
    f"{settings.PUBLIC_WEB_FRONTEND_URL}/login/error?error=errorAuthFlowError"
)


@pytest.mark.django_db
@responses.activate
@override_settings(DEBUG=True)
def test_state_from_a_builder_login_at_an_attacker_idp_is_rejected_by_core_callback(
    api_client, data_fixture, enterprise_data_fixture, synced_roles
):
    """
    Anyone can build an application with their own IdP, which sees the state of a
    login started there. It must not be able to use that state to send the browser
    to the callback of an instance wide provider with its own authorization code.
    """

    attacker_provider, application_url = create_provider_and_session(
        api_client, data_fixture, with_state=False
    )
    google = enterprise_data_fixture.create_oauth_provider(
        type="google", client_id="g_client_id", secret="g_secret"
    )
    google_type = google.get_type()
    responses.add(
        responses.POST,
        google_type.get_access_token_url(google),
        json={"access_token": "testtoken", "token_type": "Bearer"},
    )
    responses.add(
        responses.GET,
        google_type.get_user_info_url(google),
        json={"name": "Attacker", "email": "attacker@example.com"},
    )

    location = start_builder_login(api_client, attacker_provider, application_url)
    assert location.startswith(attacker_provider.authorization_url)

    response = api_client.get(
        get_core_callback_url(google),
        {"code": "attacker_code", "state": get_state(location)},
    )

    assert response["Location"] == CORE_AUTH_FLOW_ERROR_URL
    assert len(responses.calls) == 0


@pytest.fixture
def builder_and_core_providers_with_the_same_id(
    api_client, data_fixture, enterprise_data_fixture
):
    """
    Core and builder providers live in separate tables, so they can have the same
    id, and both have the `openid_connect` type.
    """

    data = populate_local_baserow_test_data(data_fixture)
    user_source = data["user_source"]
    # The builder fixture creates password providers, so choose an id unused by
    # either parent table before creating the two providers with the same id.
    shared_id = (
        max(
            AuthProviderModel.objects.aggregate(value=Max("id"))["value"] or 0,
            AppAuthProvider.objects.aggregate(value=Max("id"))["value"] or 0,
        )
        + 1
    )
    core_provider = enterprise_data_fixture.create_oauth_provider(
        id=shared_id,
        content_type=ContentType.objects.get_for_model(OpenIdConnectAuthProviderModel),
        type="openid_connect",
        client_id="clientid",
        secret="secret",
        base_url="https://core-idp.example.com",
        authorization_url="https://core-idp.example.com/authorize",
        access_token_url="https://core-idp.example.com/token",
        user_info_url="https://core-idp.example.com/userinfo",
    )
    builder_provider = OpenIdConnectAppAuthProviderModel.objects.create(
        id=core_provider.id,
        content_type=ContentType.objects.get_for_model(
            OpenIdConnectAppAuthProviderModel
        ),
        user_source=user_source,
        name="oidc",
        base_url="https://idp.example.com",
        client_id="clientid",
        secret="secret",
        authorization_url="https://idp.example.com/authorize",
        access_token_url="https://idp.example.com/token",
        user_info_url="https://idp.example.com/userinfo",
    )
    application_url = user_source.application.get_type().get_application_urls(
        user_source.application.specific
    )[0]
    return core_provider, builder_provider, application_url


@pytest.mark.django_db
@responses.activate
@override_settings(DEBUG=True)
def test_builder_state_is_rejected_by_core_provider_with_the_same_id(
    api_client, builder_and_core_providers_with_the_same_id, synced_roles
):
    core_provider, builder_provider, application_url = (
        builder_and_core_providers_with_the_same_id
    )
    assert core_provider.id == builder_provider.id
    responses.add(
        responses.POST,
        core_provider.access_token_url,
        json={"access_token": "testtoken", "token_type": "Bearer"},
    )
    responses.add(
        responses.GET,
        core_provider.user_info_url,
        json={"name": "Attacker", "email": "attacker@example.com"},
    )

    state = get_state(
        start_builder_login(api_client, builder_provider, application_url)
    )
    response = api_client.get(
        get_core_callback_url(core_provider),
        {"code": "attacker_code", "state": state},
    )

    assert response["Location"] == CORE_AUTH_FLOW_ERROR_URL
    assert len(responses.calls) == 0


@pytest.mark.django_db
@responses.activate
@override_settings(DEBUG=True)
def test_core_state_is_rejected_by_builder_provider_with_the_same_id(
    api_client, builder_and_core_providers_with_the_same_id
):
    core_provider, builder_provider, application_url = (
        builder_and_core_providers_with_the_same_id
    )
    responses.add(
        responses.POST,
        builder_provider.access_token_url,
        json={"access_token": "testtoken", "token_type": "Bearer"},
    )
    responses.add(
        responses.GET,
        builder_provider.user_info_url,
        json={"name": "Attacker", "email": "attacker@example.com"},
    )

    # The builder login leaves the provider id its callback needs in the session.
    start_builder_login(api_client, builder_provider, application_url)
    core_state = start_core_login(api_client, core_provider)

    response = api_client.get(
        get_callback_url(builder_provider),
        {"code": "attacker_code", "state": core_state},
    )

    assert_auth_flow_error(response, builder_provider, application_url)
    assert len(responses.calls) == 0


@pytest.mark.django_db
def test_login_after_an_abandoned_login_at_another_provider_gets_a_new_state(
    api_client, data_fixture, enterprise_data_fixture
):
    provider, application_url = create_provider_and_session(
        api_client, data_fixture, with_state=False
    )
    google = enterprise_data_fixture.create_oauth_provider(
        type="google", client_id="g_client_id", secret="g_secret"
    )

    abandoned_state = start_core_login(api_client, google)
    builder_state = get_state(
        start_builder_login(api_client, provider, application_url)
    )
    second_builder_state = get_state(
        start_builder_login(api_client, provider, application_url)
    )

    assert abandoned_state != builder_state
    assert builder_state != second_builder_state


@pytest.mark.django_db
@patch.object(OpenIdConnectAppAuthProviderType, "get_user_info")
def test_oauth2_callback_from_a_stale_tab_keeps_the_login_of_the_other_tab_working(
    mock_get_user_info, api_client, data_fixture
):
    provider, application_url = create_provider_and_session(
        api_client, data_fixture, with_state=False
    )
    mock_get_user_info.return_value = (
        UserInfo(email="new@baserow.io", name="New user"),
        application_url,
    )

    stale_tab_state = get_state(
        start_builder_login(api_client, provider, application_url)
    )
    other_tab_state = get_state(
        start_builder_login(api_client, provider, application_url)
    )

    stale_response = api_client.get(
        get_callback_url(provider), {"code": "testcode", "state": stale_tab_state}
    )
    assert_auth_flow_error(stale_response, provider, application_url)

    valid_response = api_client.get(
        get_callback_url(provider), {"code": "testcode", "state": other_tab_state}
    )
    assert_signed_in(valid_response, provider, application_url)


def random_text(length):
    # Random text barely compresses, unlike a repeated character.
    return "".join(
        random.Random(0).choices(string.ascii_letters + string.digits, k=length)
    )


@pytest.mark.django_db
@responses.activate
@override_settings(DEBUG=True)
def test_oauth2_login_with_an_original_too_long_for_the_cookie_still_succeeds(
    api_client, data_fixture
):
    provider, application_url = create_provider_and_session(
        api_client, data_fixture, with_state=False
    )
    responses.add(
        responses.POST,
        provider.access_token_url,
        json={"access_token": "testtoken", "token_type": "Bearer"},
    )
    responses.add(
        responses.GET,
        provider.user_info_url,
        json={"email": "new@baserow.io", "name": "New user"},
    )

    location = start_builder_login(
        api_client, provider, f"{application_url}/{random_text(5000)}"
    )

    assert len(api_client.cookies[settings.SESSION_COOKIE_NAME].OutputString()) <= 4096
    assert "original" not in json.loads(api_client.session["oauth_request_data"])

    response = api_client.get(
        get_callback_url(provider),
        {"code": "testcode", "state": get_state(location)},
    )
    assert_signed_in(response, provider, application_url)


def call_oauth2_callback_with_original(api_client, user_source, original):
    provider = OpenIdConnectAppAuthProviderModel.objects.create(
        user_source=user_source,
        name="idp",
        base_url="https://idp.example.com",
        client_id="clientid",
        secret="secret",
        authorization_url="https://idp.example.com/oauth2/authorize",
        access_token_url="https://idp.example.com/oauth2/token",
        user_info_url="https://idp.example.com/oauth2/userInfo",
    )
    responses.add(
        responses.POST,
        provider.access_token_url,
        json={"access_token": "testtoken", "token_type": "Bearer"},
    )
    responses.add(
        responses.GET,
        provider.user_info_url,
        json={
            "sub": "sub",
            "email": "app-user@example.com",
            "email_verified": True,
            "name": "App user",
        },
    )

    session = api_client.session
    session["oauth_2_provider_id"] = provider.id
    provider.get_type().store_oauth_state(provider, session, OAUTH_STATE)
    OpenIdConnectAppAuthProviderType().push_request_data_to_session(
        session, {"original": original}
    )
    session.save()
    api_client.cookies[settings.SESSION_COOKIE_NAME] = session.session_key

    return api_client.get(
        reverse(
            "api:user_sources:sso_oauth2_openid_connect:callback",
            kwargs={"user_source_uid": user_source.uid},
        ),
        {"code": "testcode", "state": OAUTH_STATE},
    )


@pytest.mark.django_db
@responses.activate
@override_settings(DEBUG=True)
@pytest.mark.parametrize(
    "original_template",
    [
        "{scheme}://attacker.example\\@{netloc}{path}",
        "{scheme}://attacker.example@{netloc}{path}",
        "{scheme}://{netloc}\\.attacker.example{path}",
        "{scheme}://{netloc}{path}\tx",
        "//attacker.example",
        "{scheme}://[attacker.example/",
    ],
)
def test_oauth2_callback_does_not_send_the_token_to_a_smuggled_host(
    original_template, api_client, data_fixture
):
    data = populate_local_baserow_test_data(data_fixture)
    user_source = data["user_source"]
    application_url = user_source.application.get_type().get_application_urls(
        user_source.application.specific
    )[0]
    parsed = urlparse(application_url)
    original = original_template.format(
        scheme=parsed.scheme, netloc=parsed.netloc, path=parsed.path
    )

    response = call_oauth2_callback_with_original(api_client, user_source, original)

    assert response.status_code == HTTP_302_FOUND
    location = response["Location"]
    assert location.startswith(
        f"{application_url}?user_source_oidc_token__{user_source.id}="
    ) or location.startswith(
        f"{application_url}/?user_source_oidc_token__{user_source.id}="
    )
    assert "attacker.example" not in location


@pytest.mark.django_db
@responses.activate
@override_settings(DEBUG=True)
def test_oauth2_callback_removes_callback_params_from_original(
    api_client, data_fixture
):
    data = populate_local_baserow_test_data(data_fixture)
    user_source = data["user_source"]
    application_url = user_source.application.get_type().get_application_urls(
        user_source.application.specific
    )[0]
    original = (
        f"{application_url}/login?next=%2Ftoto"
        f"&user_source_oidc_token__{user_source.id}=ATTACKER"
        "&user_source_saml_token__999=x"
    )

    response = call_oauth2_callback_with_original(api_client, user_source, original)

    assert response.status_code == HTTP_302_FOUND
    location = response["Location"]
    assert "ATTACKER" not in location
    # The frontend ignores a callback unless it has exactly one token param.
    assert [name for name, _ in parse_qsl(urlparse(location).query)] == [
        "next",
        f"user_source_oidc_token__{user_source.id}",
    ]


@pytest.mark.django_db
@responses.activate
@override_settings(DEBUG=True)
def test_oauth2_callback_keeps_the_https_origin_of_the_site(api_client, data_fixture):
    data = populate_local_baserow_test_data(data_fixture)
    user_source = data["user_source"]
    application_url = user_source.application.get_type().get_application_urls(
        user_source.application.specific
    )[0]
    hostname = urlparse(application_url).hostname

    response = call_oauth2_callback_with_original(
        api_client, user_source, f"https://{hostname}/login"
    )

    assert response.status_code == HTTP_302_FOUND
    assert response["Location"].startswith(
        f"https://{hostname}/login?user_source_oidc_token__{user_source.id}="
    )


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_oauth2_login_with_an_unknown_issuer_redirects_with_error(
    api_client, data_fixture
):
    """
    An issuer that matches none of the user source's providers redirects back to
    the application with the provider does not exist error.
    """

    provider, application_url = create_provider_and_session(
        api_client, data_fixture, with_state=False
    )
    user_source_id = provider.user_source.id

    response = api_client.get(
        reverse(
            "api:user_sources:sso_oauth2_openid_connect:login",
            kwargs={"user_source_uid": provider.user_source.uid},
        ),
        {"iss": "https://unknown.example.com", "original": application_url},
    )

    assert response.status_code == HTTP_302_FOUND
    assert response["Location"].startswith(application_url)
    query_params = dict(parse_qsl(urlparse(response["Location"]).query))
    assert query_params[f"oidc_error__{user_source_id}"] == "errorProviderDoesNotExist"


def disable_provider(provider):
    provider.enabled = False
    provider.save()


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_oauth2_login_uses_only_an_enabled_provider(api_client, data_fixture):
    provider, application_url = create_provider_and_session(
        api_client, data_fixture, with_state=False
    )

    location = start_builder_login(api_client, provider, application_url)
    assert location.startswith(provider.authorization_url)

    disable_provider(provider)

    location = start_builder_login(api_client, provider, application_url)
    assert location.startswith(application_url)
    assert dict(parse_qsl(urlparse(location).query)) == {
        f"oidc_error__{provider.user_source.id}": "errorProviderDoesNotExist"
    }


@pytest.mark.django_db
@responses.activate
@override_settings(DEBUG=True)
def test_oauth2_callback_uses_only_an_enabled_provider(api_client, data_fixture):
    """
    A provider that is disabled between the login and the callback is handled like
    one that doesn't exist.
    """

    provider, application_url = create_provider_and_session(
        api_client, data_fixture, with_state=False
    )
    responses.add(
        responses.POST,
        provider.access_token_url,
        json={"access_token": "testtoken", "token_type": "Bearer"},
    )
    responses.add(
        responses.GET,
        provider.user_info_url,
        json={"email": "new@baserow.io", "name": "New user"},
    )

    state = get_state(start_builder_login(api_client, provider, application_url))
    disable_provider(provider)

    response = api_client.get(
        get_callback_url(provider), {"code": "testcode", "state": state}
    )

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_AUTH_PROVIDER_DOES_NOT_EXIST"
    assert len(responses.calls) == 0


@pytest.mark.django_db
def test_public_builder_lists_only_enabled_auth_providers(api_client, data_fixture):
    data = populate_local_baserow_test_data(data_fixture)
    user_source = data["user_source"]
    providers = [
        OpenIdConnectAppAuthProviderModel.objects.create(
            user_source=user_source,
            name=name,
            base_url=f"https://{name}.example.com",
            client_id="clientid",
            secret="secret",
            enabled=enabled,
        )
        for name, enabled in [("first", True), ("second", False)]
    ]

    response = api_client.get(
        reverse(
            "api:builder:domains:get_builder_by_domain_name",
            kwargs={"domain_name": data["domain"].domain_name},
        )
    )

    assert response.status_code == HTTP_200_OK
    (public_user_source,) = response.json()["user_sources"]
    assert [ap["id"] for ap in public_user_source["auth_providers"]] == [
        data["auth_provider"].id,
        providers[0].id,
    ]


@pytest.mark.django_db
def test_editor_can_list_and_update_a_disabled_oidc_provider(api_client, data_fixture):
    data = populate_local_baserow_test_data(data_fixture)
    user_source = data["unpublished_user_source"]
    provider = OpenIdConnectAppAuthProviderModel.objects.create(
        user_source=user_source,
        name="oidc",
        base_url="https://idp.example.com",
        client_id="clientid",
        secret="secret",
        enabled=False,
    )
    headers = {"HTTP_AUTHORIZATION": f"JWT {data_fixture.generate_token(data['user'])}"}
    item_url = reverse(
        "api:user_sources:item", kwargs={"user_source_id": user_source.id}
    )

    response = api_client.get(
        reverse(
            "api:user_sources:list",
            kwargs={"application_id": user_source.application_id},
        ),
        **headers,
    )
    assert response.status_code == HTTP_200_OK
    assert provider.id in [ap["id"] for ap in response.json()[0]["auth_providers"]]

    # Saving the user source itself leaves its providers as they are.
    response = api_client.patch(
        item_url, {"name": "New name"}, format="json", **headers
    )
    assert response.status_code == HTTP_200_OK
    provider.refresh_from_db()
    assert provider.enabled is False

    with provider.get_type().apply_patch_pytest():
        response = api_client.patch(
            item_url,
            {
                "auth_providers": [
                    {
                        "type": "openid_connect",
                        "name": "New oidc",
                        "base_url": provider.base_url,
                        "client_id": "new client",
                        "secret": "new secret",
                    }
                ]
            },
            format="json",
            **headers,
        )
    assert response.status_code == HTTP_200_OK
    (updated_provider,) = response.json()["auth_providers"]
    assert updated_provider["name"] == "New oidc"
    assert updated_provider["client_id"] == "new client"
