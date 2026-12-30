from io import BytesIO
from unittest.mock import patch

from django.db import transaction
from django.shortcuts import reverse

import pytest
from rest_framework.status import HTTP_200_OK, HTTP_400_BAD_REQUEST

from baserow.contrib.builder.domains.handler import DomainHandler
from baserow.core.action.handler import ActionHandler
from baserow.core.action.models import Action
from baserow.core.action.scopes import ApplicationActionScopeType
from baserow.core.app_auth_providers.registries import app_auth_provider_type_registry
from baserow.core.handler import CoreHandler
from baserow.core.registries import ImportExportConfig
from baserow_enterprise.integrations.common.sso.oauth2.models import (
    OpenIdConnectAppAuthProviderModel,
)

from ...local_baserow.helpers import populate_local_baserow_test_data


@pytest.fixture(autouse=True)
def enable_enterprise_for_all_tests_here(enable_enterprise):
    pass


def create_oidc_app_auth_provider(data_fixture, user_source):
    return data_fixture.create_app_auth_provider(
        OpenIdConnectAppAuthProviderModel,
        user_source=user_source,
        name="oidc",
        base_url="https://idp.example.com",
        client_id="clientid",
        secret="SUPERSECRET",
    )


@pytest.mark.django_db(transaction=True)
def test_oidc_app_auth_provider_workspace_export_excludes_the_secret(data_fixture):
    """
    A workspace export can leave the installation, so it must not carry the client
    secret of the OIDC provider, and the stripped export must still import.
    """

    # The test data publishes the builder, which locks the domain.
    with transaction.atomic():
        data = populate_local_baserow_test_data(data_fixture)
    user = data["user"]
    user_source = data["unpublished_user_source"]
    create_oidc_app_auth_provider(data_fixture, user_source)
    workspace = user_source.application.workspace
    imported_workspace = data_fixture.create_workspace(user=user)

    core_handler = CoreHandler()
    exported = core_handler.export_workspace_applications(
        workspace,
        BytesIO(),
        ImportExportConfig(include_permission_data=False, exclude_sensitive_data=True),
    )

    assert "SUPERSECRET" not in str(exported)
    (exported_builder,) = [app for app in exported if app["type"] == "builder"]
    (exported_provider,) = [
        ap
        for ap in exported_builder["user_sources"][0]["auth_providers"]
        if ap["type"] == "openid_connect"
    ]
    assert exported_provider["secret"] is None
    assert exported_provider["client_id"] == "clientid"

    core_handler.import_applications_to_workspace(
        imported_workspace,
        exported,
        BytesIO(),
        ImportExportConfig(include_permission_data=False),
        None,
    )

    imported_provider = OpenIdConnectAppAuthProviderModel.objects.get(
        user_source__application__workspace=imported_workspace
    )
    assert imported_provider.secret == ""
    assert imported_provider.client_id == "clientid"
    assert imported_provider.base_url == "https://idp.example.com"


@pytest.mark.django_db
def test_oidc_app_auth_provider_duplicate_keeps_the_secret(data_fixture):
    data = populate_local_baserow_test_data(data_fixture)
    user_source = data["unpublished_user_source"]
    create_oidc_app_auth_provider(data_fixture, user_source)

    duplicated_builder = CoreHandler().duplicate_application(
        data["user"], user_source.application
    )

    duplicated_provider = OpenIdConnectAppAuthProviderModel.objects.get(
        user_source__application=duplicated_builder
    )
    assert duplicated_provider.secret == "SUPERSECRET"


@pytest.mark.django_db
def test_oidc_app_auth_provider_publish_keeps_the_secret(data_fixture):
    data = populate_local_baserow_test_data(data_fixture)
    create_oidc_app_auth_provider(data_fixture, data["unpublished_user_source"])

    domain = DomainHandler().publish(data["domain"])

    published_provider = OpenIdConnectAppAuthProviderModel.objects.get(
        user_source__application=domain.published_to
    )
    assert published_provider.secret == "SUPERSECRET"


@pytest.fixture
def update_oidc_provider(data_fixture, api_client):
    """
    Creates a user source with an OIDC provider, and returns the provider and a
    function that updates the user source with other values for it.
    """

    user, token = data_fixture.create_user_and_token(session_id="session")
    application = data_fixture.create_builder_application(user=user)
    user_source = data_fixture.create_user_source_with_first_type(
        user=user, application=application
    )
    provider = create_oidc_app_auth_provider(data_fixture, user_source)

    def update(**values):
        return api_client.patch(
            reverse("api:user_sources:item", kwargs={"user_source_id": user_source.id}),
            {
                "auth_providers": [
                    {
                        "type": "openid_connect",
                        "name": provider.name,
                        "base_url": provider.base_url,
                        "client_id": provider.client_id,
                        **values,
                    }
                ]
            },
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
            HTTP_CLIENTSESSIONID="session",
        )

    with app_auth_provider_type_registry.get("openid_connect").apply_patch_pytest():
        yield provider, update


@pytest.mark.django_db(transaction=True)
@patch("baserow.core.user_sources.ws.signals.broadcast_to_permitted_users")
def test_oidc_secret_is_write_only(mock_broadcast, synced_roles, update_oidc_provider):
    _, update = update_oidc_provider

    response = update(name="renamed", secret="NEWSECRET")

    assert response.status_code == HTTP_200_OK, response.json()
    stored = OpenIdConnectAppAuthProviderModel.objects.get()
    assert (stored.name, stored.secret) == ("renamed", "NEWSECRET")

    (provider,) = response.json()["auth_providers"]
    assert provider["has_secret"] is True
    assert "secret" not in provider
    action = Action.objects.get()
    assert action.params["user_source_new_params"]["auth_providers"][0]["name"] == (
        "renamed"
    )
    for copy in [action.params, mock_broadcast.delay.call_args]:
        assert "SECRET" not in str(copy)


@pytest.mark.django_db
def test_oidc_secret_is_kept_only_for_the_same_provider(update_oidc_provider):
    _, update = update_oidc_provider

    assert update(name="renamed").status_code == HTTP_200_OK
    assert OpenIdConnectAppAuthProviderModel.objects.get().secret == "SUPERSECRET"

    for target in [{"base_url": "https://other.example.com"}, {"client_id": "other"}]:
        response = update(**target)
        assert response.status_code == HTTP_400_BAD_REQUEST
        (error,) = response.json()["detail"]["auth_providers"]
        assert error["secret"]["code"] == "required"

    stored = OpenIdConnectAppAuthProviderModel.objects.get()
    assert stored.base_url == "https://idp.example.com"
    assert update(secret="").status_code == HTTP_400_BAD_REQUEST


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_undo_and_redo_never_change_the_oidc_secret(update_oidc_provider):
    provider, update = update_oidc_provider
    user = provider.user_source.application.workspace.users.get()
    scopes = [
        ApplicationActionScopeType.value(provider.user_source.application_id),
    ]

    assert update(name="renamed", secret="NEWSECRET").status_code == HTTP_200_OK

    for step, name in [(ActionHandler.undo, "oidc"), (ActionHandler.redo, "renamed")]:
        (action,) = step(user, scopes, "session")
        assert not action.has_error()
        stored = OpenIdConnectAppAuthProviderModel.objects.get()
        assert (stored.name, stored.secret) == (name, "NEWSECRET")

    other = {"base_url": "https://other.example.com", "secret": "OTHERSECRET"}
    assert update(name="other", **other).status_code == HTTP_200_OK

    (action,) = ActionHandler.undo(user, scopes, "session")
    assert action.has_error()
    stored = OpenIdConnectAppAuthProviderModel.objects.get()
    assert (stored.name, stored.base_url, stored.secret) == ("other", *other.values())
