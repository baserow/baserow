"""Custom Entra clients use the shared OAuth flow and credential protections."""

from urllib.parse import parse_qs, urlparse

from django.db import connection
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

import pytest

from baserow.contrib.integrations.microsoft.models import MicrosoftIntegration
from baserow.contrib.integrations.microsoft.provider import MicrosoftProvider
from baserow.contrib.integrations.oauth_account.exceptions import ReconnectRequired
from baserow.contrib.integrations.oauth_account.handler import OAuthAccountHandler
from baserow.contrib.integrations.oauth_account.providers import OAuthClient
from baserow.core.handler import CoreHandler
from baserow.core.integrations.registries import integration_type_registry
from baserow.core.registries import ImportExportConfig

from .test_microsoft_integration import post
from .utils import MICROSOFT_SETTINGS, PROVIDER_REQUEST, token_response

pytestmark = pytest.mark.django_db
CUSTOM = OAuthClient("custom-id", "custom-secret")


def create_custom(api_client, token, application):
    """Create through the public integration API, so secret handling is exercised."""

    response = api_client.post(
        reverse("api:integrations:list", kwargs={"application_id": application.id}),
        {
            "type": "microsoft",
            "name": "Custom Microsoft",
            "client_mode": "custom",
            "client_id": CUSTOM.client_id,
            "client_secret": CUSTOM.client_secret,
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == 200, response.json()
    assert response.json()["has_client_secret"] is True
    assert "client_secret" not in response.json()
    return MicrosoftIntegration.objects.get(id=response.json()["id"])


@override_settings(
    **{
        **MICROSOFT_SETTINGS,
        "INTEGRATIONS_MICROSOFT_CLIENT_ID": "",
        "INTEGRATIONS_MICROSOFT_CLIENT_SECRET": "",
    }
)
def test_custom_client_sign_in_and_refresh_without_instance_client(
    api_client, data_fixture, mocker
):
    user, token = data_fixture.create_user_and_token()
    app = data_fixture.create_builder_application(user=user)
    integration = create_custom(api_client, token, app)
    response = post(api_client, token, "start", {"integration_id": integration.id})
    assert response.status_code == 200, response.json()
    params = parse_qs(urlparse(response.json()["authorization_url"]).query)
    assert params["client_id"] == [CUSTOM.client_id]
    request = mocker.patch(PROVIDER_REQUEST, return_value=token_response())
    response = post(
        api_client, token, "complete", {"state": params["state"][0], "code": "code"}
    )
    assert response.status_code == 200, response.json()
    integration.refresh_from_db()
    assert integration.connected
    assert integration.connected_client == MicrosoftProvider.connection_fingerprint(
        CUSTOM
    )
    assert request.call_args.kwargs["data"]["client_secret"] == CUSTOM.client_secret
    integration.expires_at = timezone.now()
    integration.save()
    assert (
        OAuthAccountHandler(
            integration_type_registry.get("microsoft")
        ).get_access_token(integration, [])
        == "new-access"
    )
    assert request.call_args.kwargs["data"]["client_id"] == CUSTOM.client_id

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT client_secret FROM integrations_microsoftintegration WHERE integration_ptr_id = %s",
            [integration.id],
        )
        assert cursor.fetchone()[0] != CUSTOM.client_secret
    exported = integration_type_registry.get("microsoft").export_serialized(
        integration,
        ImportExportConfig(include_permission_data=False, exclude_sensitive_data=True),
    )
    assert CUSTOM.client_secret not in str(exported)
    clone = CoreHandler().duplicate_application(user, app)
    copied = MicrosoftIntegration.objects.get(application=clone)
    assert copied.connected
    assert MicrosoftProvider().get_client(copied) == CUSTOM


@override_settings(**MICROSOFT_SETTINGS)
def test_custom_client_never_falls_back_to_instance(data_fixture):
    integration = data_fixture.create_microsoft_integration(
        client_mode="custom", client_id=CUSTOM.client_id, client_secret=""
    )
    assert MicrosoftProvider().get_client(integration) is None
    assert not integration.connected


@override_settings(**MICROSOFT_SETTINGS)
def test_client_changes_invalidate_tokens_and_pending_sign_in(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    app = data_fixture.create_builder_application(user=user)
    integration = create_custom(api_client, token, app)
    integration.refresh_token = "old-refresh"
    integration.access_token = "old-access"
    integration.connected_client = CUSTOM.fingerprint
    integration.save()
    response = post(api_client, token, "start", {"integration_id": integration.id})
    state = parse_qs(urlparse(response.json()["authorization_url"]).query)["state"][0]
    item_url = reverse(
        "api:integrations:item", kwargs={"integration_id": integration.id}
    )
    # Changing the client ID requires its own secret, rather than reusing the old one.
    response = api_client.patch(
        item_url,
        {"client_id": "new-id"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == 400
    response = api_client.patch(
        item_url,
        {"client_id": "new-id", "client_secret": "new-secret"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == 200, response.json()
    integration.refresh_from_db()
    assert not integration.connected
    assert integration.refresh_token == ""
    assert integration.generation == 1
    response = post(api_client, token, "complete", {"state": state, "code": "code"})
    assert response.status_code == 400
    response = api_client.patch(
        item_url,
        {"client_mode": "default"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == 200, response.json()
    integration.refresh_from_db()
    assert integration.client_secret == ""
    assert MicrosoftProvider().get_client(integration) == OAuthClient(
        "client-id", "client-secret"
    )


@override_settings(**MICROSOFT_SETTINGS)
@pytest.mark.parametrize(
    "setting, value, stays_connected",
    [
        ("INTEGRATIONS_MICROSOFT_CLIENT_SECRET", "rotated-secret", True),
        ("INTEGRATIONS_MICROSOFT_CLIENT_ID", "different-client", False),
    ],
)
def test_instance_connection_binds_to_client_id_not_secret(
    api_client, data_fixture, mocker, setting, value, stays_connected
):
    """Use a real sign-in binding, then refresh with the current instance settings."""

    user, token = data_fixture.create_user_and_token()
    app = data_fixture.create_builder_application(user=user)
    response = post(api_client, token, "start", {"application_id": app.id})
    assert response.status_code == 200, response.json()
    state = parse_qs(urlparse(response.json()["authorization_url"]).query)["state"][0]
    request = mocker.patch(PROVIDER_REQUEST, return_value=token_response())
    response = post(api_client, token, "complete", {"state": state, "code": "code"})
    assert response.status_code == 200, response.json()
    integration = MicrosoftIntegration.objects.get(
        id=response.json()["integration"]["id"]
    )
    integration.expires_at = timezone.now()
    integration.save()
    request.reset_mock()
    handler = OAuthAccountHandler(integration_type_registry.get("microsoft"))

    with override_settings(**{setting: value}):
        integration.refresh_from_db()
        assert integration.connected is stays_connected
        if stays_connected:
            assert handler.get_access_token(integration, []) == "new-access"
            assert request.call_args.kwargs["data"]["client_secret"] == value
            assert request.call_args.kwargs["data"]["client_id"] == "client-id"
        else:
            with pytest.raises(ReconnectRequired):
                handler.get_access_token(integration, [])
            request.assert_not_called()


@override_settings(**MICROSOFT_SETTINGS)
def test_rotating_instance_secret_rejects_an_existing_pending_sign_in(
    api_client, data_fixture, mocker
):
    """Persistent token binding must not weaken pending-state credential checks."""

    user, token = data_fixture.create_user_and_token()
    app = data_fixture.create_builder_application(user=user)
    response = post(api_client, token, "start", {"application_id": app.id})
    assert response.status_code == 200, response.json()
    state = parse_qs(urlparse(response.json()["authorization_url"]).query)["state"][0]
    request = mocker.patch(PROVIDER_REQUEST)

    with override_settings(INTEGRATIONS_MICROSOFT_CLIENT_SECRET="rotated-secret"):
        response = post(api_client, token, "complete", {"state": state, "code": "code"})

    assert response.status_code == 400
    assert response.json()["error"] == "ERROR_OAUTH_STATE_INVALID"
    request.assert_not_called()
    assert not MicrosoftIntegration.objects.filter(application=app).exists()


@override_settings(**MICROSOFT_SETTINGS)
@pytest.mark.parametrize(
    "legacy_binding", ["", OAuthClient("client-id", "client-secret").fingerprint]
)
def test_legacy_instance_connections_remain_connected(data_fixture, legacy_binding):
    integration = data_fixture.create_microsoft_integration(
        connected_client=legacy_binding
    )

    assert integration.connected
    if legacy_binding:
        with override_settings(INTEGRATIONS_MICROSOFT_CLIENT_ID="different-client"):
            assert not integration.connected
        with override_settings(INTEGRATIONS_MICROSOFT_CLIENT_SECRET="rotated-secret"):
            assert not integration.connected
