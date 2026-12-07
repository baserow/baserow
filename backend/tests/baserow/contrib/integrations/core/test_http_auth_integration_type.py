import base64
import json
from unittest.mock import Mock

from django.db import connection
from django.urls import reverse

import pytest
from rest_framework.status import HTTP_200_OK, HTTP_400_BAD_REQUEST

from baserow.contrib.integrations.core.http_auth import (
    URLNotOnBaseURL,
    apply_http_auth,
    hide_key,
    is_url_on_base_url,
    join_url,
    normalize_base_url,
)
from baserow.contrib.integrations.core.integration_types import (
    HTTPAuthIntegrationType,
)
from baserow.contrib.integrations.core.models import HTTPAuthIntegration
from baserow.contrib.integrations.utils import _check_redirect_stays_on_base_url
from baserow.core.registries import ImportExportConfig
from baserow.core.services.exceptions import RedirectNotAllowedDispatchException

BASE_URL = "https://api.example.com/v1"


@pytest.mark.parametrize(
    "url,expected",
    [
        ("/users", f"{BASE_URL}/users"),
        ("users", f"{BASE_URL}/users"),
        ("users?page=2", f"{BASE_URL}/users?page=2"),
        ("?page=2", f"{BASE_URL}?page=2"),
        ("", BASE_URL),
        (f"{BASE_URL}/users", f"{BASE_URL}/users"),
        (BASE_URL, BASE_URL),
        (
            "https://api.example.com:443/v1/users",
            "https://api.example.com:443/v1/users",
        ),
        ("https://API.example.com/v1/users", "https://API.example.com/v1/users"),
        ("search?q=hello world", f"{BASE_URL}/search?q=hello%20world"),
        (f"{BASE_URL}/my files", f"{BASE_URL}/my%20files"),
    ],
)
def test_join_url_keeps_the_request_on_the_base_url(url, expected):
    assert join_url(url, BASE_URL) == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.com/v1/users",
        "https://api.example.com/v2/users",
        "https://api.example.com/v1x",
        "http://api.example.com/v1/users",
        "https://api.example.com:8443/v1/users",
        "https://api.example.com/v1/../admin",
        "https://api.example.com/v1/%2e%2e/admin",
        "https://api.example.com/v1/..;/admin",
        "https://api.example.com/v1/..%3bx/admin",
        "/..;/admin",
        "/../admin",
        "../admin",
        "//evil.example.com/v1",
        "https://api.example.com@evil.example.com/v1",
        "https://user:pass@api.example.com/v1",
        "https://api.example.com\\@evil.example.com/v1",
        "https://api.example.com /v1",
        "https://api.example.com/v1/users\tx",
        "ftp://api.example.com/v1",
    ],
)
def test_join_url_refuses_a_url_off_the_base_url(url):
    with pytest.raises(URLNotOnBaseURL):
        join_url(url, BASE_URL)


def test_a_base_url_without_a_path_accepts_any_path_on_its_host():
    assert is_url_on_base_url("https://api.example.com/x/y", "https://api.example.com")
    assert not is_url_on_base_url(
        "https://other.example.com/", "https://api.example.com"
    )
    assert not is_url_on_base_url("https://api.example.com/x", "")


@pytest.mark.parametrize(
    "value,expected",
    [
        ("https://api.example.com/v1/", "https://api.example.com/v1"),
        (" https://api.example.com ", "https://api.example.com"),
        ("HTTPS://api.example.com/v1", "https://api.example.com/v1"),
        ("", ""),
    ],
)
def test_normalize_base_url(value, expected):
    assert normalize_base_url(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "api.example.com",
        "ftp://api.example.com",
        "https://user:pass@api.example.com",
        "https://api.example.com/v1?key=1",
        "https://api.example.com/v1#top",
        "https://api.example.com/v1/../v2",
        "https://api.example.com:99999",
        "https://api.example.com/ v1",
    ],
)
def test_normalize_base_url_refuses_invalid_values(value):
    with pytest.raises(ValueError):
        normalize_base_url(value)


def _integration(**kwargs):
    return Mock(
        **{
            "key": "secret",
            "key_name": "",
            "username": "",
            "auth_type": "bearer",
            "scheme": "Bearer",
            "key_as_username": False,
            "basic_password": "",
        }
        | kwargs
    )


def test_apply_bearer_auth_replaces_an_authorization_header():
    url, headers, params = apply_http_auth(
        _integration(), f"{BASE_URL}/x", {"authorization": "Bearer typed"}, {}
    )
    assert headers == {"Authorization": "Bearer secret"}
    assert url == f"{BASE_URL}/x"
    assert params == {}


def test_apply_header_auth():
    _, headers, _ = apply_http_auth(
        _integration(auth_type="header", key_name="X-API-Key"),
        BASE_URL,
        {"x-api-key": "typed", "Accept": "json"},
        {},
    )
    assert headers == {"Accept": "json", "X-API-Key": "secret"}


def test_apply_query_auth_replaces_a_param_of_the_same_name():
    url, _, params = apply_http_auth(
        _integration(auth_type="query", key_name="api_key"),
        f"{BASE_URL}/x?api_key=typed&page=2",
        {},
        {"api_key": "typed", "q": "a"},
    )
    assert url == f"{BASE_URL}/x?page=2"
    assert params == {"q": "a", "api_key": "secret"}


def test_apply_basic_auth():
    _, headers, _ = apply_http_auth(
        _integration(auth_type="basic", username="ada"), BASE_URL, {}, {}
    )
    assert headers == {
        "Authorization": "Basic " + base64.b64encode(b"ada:secret").decode()
    }


def _redirect(location, url=f"{BASE_URL}/users"):
    response = Mock(url=url, headers={"location": location})
    return response


def test_a_redirect_below_the_base_url_is_followed():
    _check_redirect_stays_on_base_url(_redirect("/v1/people"), BASE_URL)
    _check_redirect_stays_on_base_url(_redirect("people/1"), BASE_URL)


@pytest.mark.parametrize(
    "location",
    ["https://evil.example.com/v1", "/v2/users", "http://api.example.com/v1/users"],
)
def test_a_redirect_off_the_base_url_is_refused(location):
    response = _redirect(location)
    with pytest.raises(RedirectNotAllowedDispatchException):
        _check_redirect_stays_on_base_url(response, BASE_URL)
    response.close.assert_called_once()


@pytest.mark.django_db
def test_the_key_is_encrypted_at_rest(data_fixture):
    integration = data_fixture.create_http_auth_integration(key="plain-secret")

    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT key FROM {HTTPAuthIntegration._meta.db_table} "  # nosec B608
            "WHERE integration_ptr_id = %s",
            [integration.id],
        )
        (stored,) = cursor.fetchone()

    assert stored and "plain-secret" not in stored
    integration.refresh_from_db()
    assert integration.key == "plain-secret"


@pytest.mark.django_db
def test_create_http_auth_integration_never_returns_the_key(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    url = reverse("api:integrations:list", kwargs={"application_id": application.id})
    response = api_client.post(
        url,
        {
            "type": "http_auth",
            "name": "My API",
            "base_url": "https://api.example.com/v1/",
            "auth_type": "header",
            "key_name": "X-API-Key",
            "key": "secret",
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK, response.json()
    created = response.json()
    assert "key" not in created
    assert created["has_key"] is True
    assert created["base_url"] == "https://api.example.com/v1"
    assert created["key_name"] == "X-API-Key"

    response = api_client.get(url, format="json", HTTP_AUTHORIZATION=f"JWT {token}")
    assert "key" not in response.json()[0]
    assert "secret" not in json.dumps(response.json())


@pytest.mark.django_db
@pytest.mark.parametrize(
    "values,field",
    [
        ({"base_url": "api.example.com"}, "base_url"),
        ({"base_url": "https://api.example.com?k=1"}, "base_url"),
        ({"auth_type": "header", "key_name": ""}, "key_name"),
        ({"auth_type": "query"}, "key_name"),
        ({"auth_type": "header", "key_name": "X API Key"}, "key_name"),
        ({"key": "a\r\nX-Other: 1"}, "key"),
        ({"auth_type": "basic", "username": "a:b"}, "username"),
        ({"scheme": "Bearer token"}, "scheme"),
    ],
)
def test_create_http_auth_integration_validates_its_values(
    api_client, data_fixture, values, field
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    response = api_client.post(
        reverse("api:integrations:list", kwargs={"application_id": application.id}),
        {"type": "http_auth", "name": "API", "base_url": BASE_URL, **values},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert field in json.dumps(response.json())


@pytest.mark.django_db
@pytest.mark.parametrize(
    "change",
    [
        {"base_url": "https://evil.example.com"},
        {"auth_type": "query", "key_name": "api_key"},
        {"key_name": "X-Other"},
    ],
)
def test_changing_where_the_key_goes_requires_the_key_again(
    api_client, data_fixture, change
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_http_auth_integration(
        application=application,
        auth_type="header",
        key_name="X-API-Key",
        key="secret",
    )
    url = reverse("api:integrations:item", kwargs={"integration_id": integration.id})

    response = api_client.patch(
        url, change, format="json", HTTP_AUTHORIZATION=f"JWT {token}"
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_INTEGRATION_CREDENTIAL_REQUIRED"
    integration.refresh_from_db()
    assert integration.base_url == BASE_URL
    assert integration.key_name == "X-API-Key"

    response = api_client.patch(
        url, {**change, "key": "new"}, format="json", HTTP_AUTHORIZATION=f"JWT {token}"
    )

    assert response.status_code == HTTP_200_OK, response.json()
    integration.refresh_from_db()
    assert integration.key == "new"


@pytest.mark.django_db
def test_renaming_or_changing_the_username_keeps_the_key(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_http_auth_integration(
        application=application, auth_type="basic", username="ada", key="secret"
    )

    response = api_client.patch(
        reverse("api:integrations:item", kwargs={"integration_id": integration.id}),
        # What the form sends back when only these changed.
        {
            "name": "Renamed",
            "base_url": BASE_URL,
            "auth_type": "basic",
            "key_name": "",
            "username": "grace",
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK, response.json()
    integration.refresh_from_db()
    assert integration.username == "grace"
    assert integration.key == "secret"


@pytest.mark.django_db
def test_export_leaves_out_only_the_key(data_fixture):
    integration = data_fixture.create_http_auth_integration(
        auth_type="query", key_name="api_key", key="secret"
    )
    integration_type = HTTPAuthIntegrationType()

    serialized = json.loads(
        json.dumps(
            integration_type.export_serialized(
                integration,
                import_export_config=ImportExportConfig(
                    include_permission_data=False,
                    reduce_disk_space_usage=False,
                    exclude_sensitive_data=True,
                ),
            )
        )
    )

    assert serialized["key"] is None
    assert serialized["base_url"] == BASE_URL
    assert serialized["auth_type"] == "query"
    assert serialized["key_name"] == "api_key"

    application = data_fixture.create_builder_application()
    imported = integration_type.import_serialized(
        application, serialized, {}, lambda x, d: x
    )

    assert imported.key == ""
    assert imported.base_url == BASE_URL
    assert imported.key_name == "api_key"


@pytest.mark.django_db
def test_duplicate_keeps_the_key(data_fixture):
    integration = data_fixture.create_http_auth_integration(key="secret")
    integration_type = HTTPAuthIntegrationType()

    serialized = integration_type.export_serialized(
        integration,
        import_export_config=ImportExportConfig(
            include_permission_data=True,
            reduce_disk_space_usage=False,
            exclude_sensitive_data=False,
        ),
    )
    imported = integration_type.import_serialized(
        data_fixture.create_builder_application(), serialized, {}, lambda x, d: x
    )

    assert imported.key == "secret"


@pytest.mark.parametrize(
    "auth_type,key,message",
    [
        ("query", "s3cr et/+", "GET /v1/x?api_key=s3cr+et%2F%2B failed"),
        ("query", "s3cr et/+", "GET /v1/x?api_key=s3cr%20et%2F%2B failed"),
        ("bearer", "plain-key", "Bearer plain-key was refused"),
        ("basic", "pw", "Basic YWRhOnB3 was refused"),
    ],
)
def test_hide_key_removes_every_form_of_the_key(auth_type, key, message):
    integration = _integration(auth_type=auth_type, key=key, username="ada")

    hidden = hide_key(message, integration)

    assert "[hidden]" in hidden
    assert key not in hidden
    assert "s3cr" not in hidden
    assert "YWRhOnB3" not in hidden


@pytest.mark.parametrize(
    "scheme,expected",
    [("Token", "Token secret"), ("", "secret"), ("  ", "secret")],
)
def test_apply_auth_with_another_scheme_or_none(scheme, expected):
    # Like Baserow's own database tokens: `Authorization: Token <key>`.
    _, headers, _ = apply_http_auth(_integration(scheme=scheme), BASE_URL, {}, {})
    assert headers == {"Authorization": expected}


@pytest.mark.django_db
def test_the_scheme_is_saved_and_changing_it_keeps_the_key(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_http_auth_integration(
        application=application, key="secret"
    )

    response = api_client.patch(
        reverse("api:integrations:item", kwargs={"integration_id": integration.id}),
        {"scheme": " Token "},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK, response.json()
    assert response.json()["scheme"] == "Token"
    integration.refresh_from_db()
    assert integration.scheme == "Token"
    assert integration.key == "secret"


def test_apply_basic_auth_with_the_key_as_the_username():
    # Like Stripe: the secret key is the username and the password is empty.
    _, headers, _ = apply_http_auth(
        _integration(auth_type="basic", key_as_username=True, username="ignored"),
        BASE_URL,
        {},
        {},
    )
    assert headers == {
        "Authorization": "Basic " + base64.b64encode(b"secret:").decode()
    }

    _, headers, _ = apply_http_auth(
        _integration(auth_type="basic", key_as_username=True, basic_password="X"),
        BASE_URL,
        {},
        {},
    )
    assert headers == {
        "Authorization": "Basic " + base64.b64encode(b"secret:X").decode()
    }


def test_hide_key_removes_basic_credentials_with_the_key_as_the_username():
    integration = _integration(auth_type="basic", key_as_username=True)
    encoded = base64.b64encode(b"secret:").decode()

    assert encoded not in hide_key(f"Basic {encoded} refused", integration)


@pytest.mark.django_db
def test_a_key_sent_as_the_username_cant_contain_a_colon(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    url = reverse("api:integrations:list", kwargs={"application_id": application.id})

    response = api_client.post(
        url,
        {
            "type": "http_auth",
            "name": "Stripe",
            "base_url": BASE_URL,
            "auth_type": "basic",
            "key_as_username": True,
            "key": "a:b",
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert "key" in json.dumps(response.json())

    response = api_client.post(
        url,
        {
            "type": "http_auth",
            "name": "Stripe",
            "base_url": BASE_URL,
            "auth_type": "basic",
            "key_as_username": True,
            "basic_password": "X",
            "key": "sk_test",
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK, response.json()
    assert response.json()["key_as_username"] is True
    assert response.json()["basic_password"] == "X"
    assert "key" not in response.json()
