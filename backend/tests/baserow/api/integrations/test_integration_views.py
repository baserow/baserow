from unittest.mock import patch

from django.urls import reverse

import pytest
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_204_NO_CONTENT,
    HTTP_400_BAD_REQUEST,
    HTTP_401_UNAUTHORIZED,
    HTTP_404_NOT_FOUND,
)

from baserow.api.integrations.serializers import (
    CreateIntegrationSerializer,
    UpdateIntegrationSerializer,
)
from baserow.core.integrations.models import Integration
from baserow.core.integrations.registries import integration_type_registry
from baserow.core.registries import application_type_registry
from baserow.core.trash.handler import TrashHandler


@pytest.mark.django_db
def test_get_integrations(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    application = data_fixture.create_builder_application(workspace=workspace)
    database = data_fixture.create_database_application(workspace=workspace)
    data_fixture.create_database_table(database=database)
    integration1 = data_fixture.create_local_baserow_integration(
        application=application, authorized_user=user
    )
    integration2 = data_fixture.create_local_baserow_integration(
        application=application, authorized_user=user
    )
    integration3 = data_fixture.create_local_baserow_integration(
        application=application, authorized_user=user
    )
    data_fixture.create_local_baserow_integration()

    url = reverse("api:integrations:list", kwargs={"application_id": application.id})
    response = api_client.get(
        url,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert len(response_json) == 3
    assert response_json[0]["id"] == integration1.id
    assert response_json[0]["type"] == "local_baserow"
    assert response_json[0]["context_data"]["databases"][0]["id"] == database.id
    assert response_json[0]["authorized_subject"]["id"] == user.id
    assert response_json[0]["authorized_subject"]["type"] == "auth.User"
    assert response_json[1]["id"] == integration2.id
    assert response_json[1]["type"] == "local_baserow"
    assert response_json[1]["context_data"]["databases"][0]["id"] == database.id
    assert response_json[2]["id"] == integration3.id
    assert response_json[2]["type"] == "local_baserow"
    assert response_json[2]["context_data"]["databases"][0]["id"] == database.id


@pytest.mark.django_db
def test_list_the_workspace_integrations_an_application_can_use(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    application = data_fixture.create_builder_application(workspace=workspace)
    shared_application = data_fixture.create_shared_application(workspace=workspace)
    first = data_fixture.create_local_baserow_integration(
        application=shared_application, user=user
    )
    second = data_fixture.create_smtp_integration(
        application=shared_application, password="secret"
    )
    # Neither the application's own nor another workspace's.
    data_fixture.create_local_baserow_integration(application=application, user=user)
    data_fixture.create_smtp_integration(
        application=data_fixture.create_shared_application(user=user)
    )

    url = reverse(
        "api:integrations:list_workspace", kwargs={"application_id": application.id}
    )
    response = api_client.get(url, format="json", HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert response_json["shared_application"]["id"] == shared_application.id
    assert response_json["shared_application"]["type"] == "shared"
    assert response_json["shared_application"]["workspace"]["id"] == workspace.id
    assert [i["id"] for i in response_json["integrations"]] == [first.id, second.id]
    assert [i["type"] for i in response_json["integrations"]] == [
        "local_baserow",
        "smtp",
    ]
    assert {i["application_id"] for i in response_json["integrations"]} == {
        shared_application.id
    }
    assert {"local_baserow", "smtp"} <= set(response_json["integration_types"])
    # Serialized like the other integration listings, so secrets stay out.
    assert "password" not in response_json["integrations"][1]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "create_application,expected_types",
    [
        # Only what its button actions carry.
        ("create_database_application", ["http_auth", "slack_bot", "smtp"]),
        # Only what its action tools' services use.
        ("create_agent_application", ["http_auth", "slack_bot", "smtp"]),
        # Its data sources always use its own integration.
        ("create_dashboard_application", []),
    ],
)
def test_list_the_workspace_integrations_of_the_types_an_application_can_use(
    api_client, data_fixture, create_application, expected_types
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    application = getattr(data_fixture, create_application)(workspace=workspace)
    shared_application = data_fixture.create_shared_application(workspace=workspace)
    # Lists the tables of the whole workspace, which shouldn't reach anyone
    # through an application that can't use it.
    data_fixture.create_local_baserow_integration(
        application=shared_application, user=user
    )
    smtp = data_fixture.create_smtp_integration(application=shared_application)
    slack_bot = data_fixture.create_slack_bot_integration(
        application=shared_application
    )
    http_auth = data_fixture.create_http_auth_integration(
        application=shared_application
    )

    url = reverse(
        "api:integrations:list_workspace", kwargs={"application_id": application.id}
    )
    response = api_client.get(url, format="json", HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert response_json["shared_application"]["id"] == shared_application.id
    assert sorted(response_json["integration_types"]) == expected_types
    ids_by_type = {
        "smtp": smtp.id,
        "slack_bot": slack_bot.id,
        "http_auth": http_auth.id,
    }
    assert sorted(i["id"] for i in response_json["integrations"]) == sorted(
        ids_by_type[integration_type] for integration_type in expected_types
    )


@pytest.mark.django_db
def test_list_the_workspace_integrations_of_a_workspace_without_shared_application(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    url = reverse(
        "api:integrations:list_workspace", kwargs={"application_id": application.id}
    )
    response = api_client.get(url, format="json", HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert response_json["shared_application"] is None
    assert response_json["integrations"] == []
    # Still says which types the application could use.
    assert "local_baserow" in response_json["integration_types"]


@pytest.mark.django_db
def test_list_the_workspace_integrations_needs_access_to_the_application(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application()
    data_fixture.create_smtp_integration(
        application=data_fixture.create_shared_application(
            workspace=application.workspace
        )
    )

    url = reverse(
        "api:integrations:list_workspace", kwargs={"application_id": application.id}
    )
    response = api_client.get(url, format="json", HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert response.json()["error"] == "PERMISSION_DENIED"

    url = reverse("api:integrations:list_workspace", kwargs={"application_id": 0})
    response = api_client.get(url, format="json", HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_APPLICATION_DOES_NOT_EXIST"


@pytest.mark.django_db
def test_list_the_workspace_integrations_of_a_template(api_client, data_fixture):
    _, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace()
    data_fixture.create_template(workspace=workspace)
    application = data_fixture.create_builder_application(workspace=workspace)
    data_fixture.create_smtp_integration(
        application=data_fixture.create_shared_application(workspace=workspace)
    )

    # The preview of a template lists the integrations of its applications, but
    # not those of its workspace.
    response = api_client.get(
        reverse("api:integrations:list", kwargs={"application_id": application.id}),
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK

    url = reverse(
        "api:integrations:list_workspace", kwargs={"application_id": application.id}
    )
    response = api_client.get(url, format="json", HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert response.json()["error"] == "PERMISSION_DENIED"


@pytest.mark.django_db
def test_create_integration(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    application = data_fixture.create_builder_application(workspace=workspace)
    database = data_fixture.create_database_application(workspace=workspace)
    data_fixture.create_database_table(database=database)

    url = reverse("api:integrations:list", kwargs={"application_id": application.id})
    response = api_client.post(
        url,
        {"type": "local_baserow", "name": "test"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert response_json["type"] == "local_baserow"
    assert response_json["authorized_subject"]["username"] == user.username
    assert response_json["context_data"]["databases"][0]["id"] == database.id

    response = api_client.post(
        url,
        {
            "type": "local_baserow",
            "name": "test",
            "authorized_subject_id": user.id,
            "authorized_subject_type": "auth.User",
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert response_json["authorized_subject"]["username"] == user.username


@pytest.mark.django_db
def test_create_and_update_local_baserow_integration_with_identity(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    application = data_fixture.create_builder_application(workspace=workspace)
    identity = data_fixture.create_identity(workspace=workspace, name="Row writer")
    url = reverse("api:integrations:list", kwargs={"application_id": application.id})

    response = api_client.post(
        url,
        {
            "type": "local_baserow",
            "name": "Identity connection",
            "authorized_subject_id": identity.id,
            "authorized_subject_type": "auth.User",
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json()["authorized_subject"] == {
        "id": identity.id,
        "first_name": "Row writer",
        "user_type": "identity",
        "email": None,
        "username": None,
        "trashed": False,
        "type": "auth.User",
    }

    integration = Integration.objects.get(id=response.json()["id"]).specific
    assert integration.authorized_subject == identity

    item_url = reverse(
        "api:integrations:item", kwargs={"integration_id": integration.id}
    )
    response = api_client.patch(
        item_url,
        {"authorized_subject_id": user.id, "authorized_subject_type": "auth.User"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json()["authorized_subject"]["id"] == user.id
    integration.refresh_from_db()
    assert integration.authorized_subject == user


@pytest.mark.django_db
def test_local_baserow_integration_serializes_a_trashed_identity(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    application = data_fixture.create_builder_application(workspace=workspace)
    identity = data_fixture.create_identity(workspace=workspace, name="Row writer")
    integration = data_fixture.create_local_baserow_integration(
        application=application, user=user, authorized_identity=identity
    )
    TrashHandler.trash(user, workspace, None, identity.profile)

    response = api_client.get(
        reverse("api:integrations:list", kwargs={"application_id": application.id}),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    [response_integration] = [
        item for item in response.json() if item["id"] == integration.id
    ]
    assert response_integration["authorized_subject"] == {
        "id": identity.id,
        "first_name": "Row writer",
        "user_type": "identity",
        "email": None,
        "username": None,
        "trashed": True,
        "type": "auth.User",
    }


@pytest.mark.django_db
def test_local_baserow_integration_rejects_identity_from_another_workspace(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    other_identity = data_fixture.create_identity(
        workspace=data_fixture.create_workspace(), name="Other identity"
    )
    url = reverse("api:integrations:list", kwargs={"application_id": application.id})

    response = api_client.post(
        url,
        {
            "type": "local_baserow",
            "name": "Invalid connection",
            "authorized_subject_id": other_identity.id,
            "authorized_subject_type": "auth.User",
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["authorized_subject_id"] == "The subject does not exist."


@pytest.mark.django_db
def test_create_integration_permission_denied(
    api_client, data_fixture, stub_check_permissions
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    url = reverse("api:integrations:list", kwargs={"application_id": application.id})
    with stub_check_permissions(raise_permission_denied=True):
        response = api_client.post(
            url,
            {"type": "local_baserow", "name": "test"},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert response.json()["error"] == "PERMISSION_DENIED"


@pytest.mark.django_db
def test_create_integration_application_does_not_exist(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()

    url = reverse("api:integrations:list", kwargs={"application_id": 0})
    response = api_client.post(
        url,
        {"type": "local_baserow", "name": "test"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_APPLICATION_DOES_NOT_EXIST"


@pytest.mark.django_db
def test_create_integration_bad_application_type(api_client, data_fixture, monkeypatch):
    # Every registered application type supports integrations now, so the
    # guard is exercised by turning one off. The type has to be one the
    # application would otherwise accept, or the allow-list refuses it either
    # way and the flag is never read.
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_database_application(user=user)
    application_type = application_type_registry.get("database")
    monkeypatch.setattr(application_type, "supports_integrations", False)

    url = reverse("api:integrations:list", kwargs={"application_id": application.id})
    response = api_client.post(
        url,
        {"type": "slack_bot", "name": "test", "token": "xoxb-made-up"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_APPLICATION_OPERATION_NOT_SUPPORTED"


@pytest.mark.django_db
def test_update_integration(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration1 = data_fixture.create_local_baserow_integration(
        application=application
    )

    url = reverse("api:integrations:item", kwargs={"integration_id": integration1.id})
    response = api_client.patch(
        url,
        {},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert (
        response.json()["authorized_subject"]["username"]
        == integration1.authorized_subject.username
    )


@pytest.mark.django_db
@pytest.mark.skip  # No modifiable integration yet
def test_update_integration_bad_request(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration1 = data_fixture.create_local_baserow_integration(
        application=application
    )

    url = reverse("api:integrations:item", kwargs={"integration_id": integration1.id})
    response = api_client.patch(
        url,
        {"modifiable_field": []},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"


@pytest.mark.django_db
def test_update_integration_does_not_exist(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()

    url = reverse("api:integrations:item", kwargs={"integration_id": 0})
    response = api_client.patch(
        url,
        {"value": "test"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_INTEGRATION_DOES_NOT_EXIST"


@pytest.mark.django_db
def test_promote_integration(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    shared_application = data_fixture.create_shared_application(workspace=workspace)
    application = data_fixture.create_builder_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        application=application, user=user
    )

    url = reverse("api:integrations:item", kwargs={"integration_id": integration.id})
    response = api_client.patch(
        url,
        {"application_id": shared_application.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json()["application_id"] == shared_application.id
    assert (
        Integration.objects.get(id=integration.id).application_id
        == shared_application.id
    )


@pytest.mark.django_db
def test_promote_integration_only_to_the_shared_application_of_its_workspace(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    shared_application = data_fixture.create_shared_application(workspace=workspace)
    application = data_fixture.create_builder_application(workspace=workspace)
    other_application = data_fixture.create_builder_application(workspace=workspace)
    other_shared_application = data_fixture.create_shared_application(
        workspace=data_fixture.create_workspace(user=user)
    )
    integration = data_fixture.create_local_baserow_integration(
        application=application, user=user
    )
    workspace_integration = data_fixture.create_local_baserow_integration(
        application=shared_application, user=user
    )

    def patch(integration, application_id):
        return api_client.patch(
            reverse("api:integrations:item", kwargs={"integration_id": integration.id}),
            {"application_id": application_id},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    for moved, application_id in [
        (integration, other_application.id),
        (integration, other_shared_application.id),
        # Only undoing a promotion moves an integration back.
        (workspace_integration, application.id),
    ]:
        response = patch(moved, application_id)
        assert response.status_code == HTTP_400_BAD_REQUEST
        assert (
            response.json()["error"] == "ERROR_INTEGRATION_CANNOT_MOVE_TO_APPLICATION"
        )

    response = patch(integration, 0)
    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_APPLICATION_DOES_NOT_EXIST"

    assert Integration.objects.get(id=integration.id).application_id == application.id
    assert (
        Integration.objects.get(id=workspace_integration.id).application_id
        == shared_application.id
    )


@pytest.mark.django_db
def test_promote_integration_answers_a_non_member_the_same_for_every_target(
    api_client, data_fixture
):
    user = data_fixture.create_user()
    _, outsider_token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    shared_application = data_fixture.create_shared_application(workspace=workspace)
    application = data_fixture.create_builder_application(workspace=workspace)
    other_application = data_fixture.create_builder_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        application=application, user=user
    )

    # The permissions are checked first, so the answer tells nothing about the
    # application: whether it exists, or is the shared application of a workspace.
    for application_id in [0, other_application.id, shared_application.id]:
        response = api_client.patch(
            reverse("api:integrations:item", kwargs={"integration_id": integration.id}),
            {"application_id": application_id},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {outsider_token}",
        )
        assert response.status_code == HTTP_401_UNAUTHORIZED
        assert response.json()["error"] == "PERMISSION_DENIED"

    assert Integration.objects.get(id=integration.id).application_id == application.id


@pytest.mark.django_db
def test_promote_integration_of_a_type_the_workspace_does_not_support(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    shared_application = data_fixture.create_shared_application(workspace=workspace)
    agent = data_fixture.create_agent_application(workspace=workspace)
    server = data_fixture.create_mcp_server_integration(application=agent)

    response = api_client.patch(
        reverse("api:integrations:item", kwargs={"integration_id": server.id}),
        {"application_id": shared_application.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_APPLICATION_OPERATION_NOT_SUPPORTED"
    assert Integration.objects.get(id=server.id).application_id == agent.id


@pytest.mark.django_db
def test_promote_integration_of_a_dashboard(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    shared_application = data_fixture.create_shared_application(workspace=workspace)
    dashboard = data_fixture.create_dashboard_application(workspace=workspace)
    integration = data_fixture.create_local_baserow_integration(
        application=dashboard, user=user
    )

    response = api_client.patch(
        reverse("api:integrations:item", kwargs={"integration_id": integration.id}),
        {"application_id": shared_application.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_APPLICATION_OPERATION_NOT_SUPPORTED"
    assert Integration.objects.get(id=integration.id).application_id == dashboard.id


@pytest.mark.django_db
def test_move_integration_empty_payload(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration1 = data_fixture.create_local_baserow_integration(
        application=application
    )
    integration2 = data_fixture.create_local_baserow_integration(
        application=application
    )
    integration3 = data_fixture.create_local_baserow_integration(
        application=application
    )

    url = reverse("api:integrations:move", kwargs={"integration_id": integration1.id})
    response = api_client.patch(
        url,
        {},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK

    assert Integration.objects.last().id == integration1.id


@pytest.mark.django_db
def test_move_integration_null_before_id(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration1 = data_fixture.create_local_baserow_integration(
        application=application
    )
    integration2 = data_fixture.create_local_baserow_integration(
        application=application
    )
    integration3 = data_fixture.create_local_baserow_integration(
        application=application
    )

    url = reverse("api:integrations:move", kwargs={"integration_id": integration1.id})
    response = api_client.patch(
        url,
        {"before_id": None},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK

    assert Integration.objects.last().id == integration1.id


@pytest.mark.django_db
def test_move_integration_before(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration1 = data_fixture.create_local_baserow_integration(
        application=application
    )
    integration2 = data_fixture.create_local_baserow_integration(
        application=application
    )
    integration3 = data_fixture.create_local_baserow_integration(
        application=application
    )

    url = reverse("api:integrations:move", kwargs={"integration_id": integration3.id})
    response = api_client.patch(
        url,
        {"before_id": integration2.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["id"] == integration3.id

    assert list(Integration.objects.all())[1].id == integration3.id


@pytest.mark.django_db
def test_move_integration_before_not_in_same_application(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    application2 = data_fixture.create_builder_application(user=user)
    integration1 = data_fixture.create_local_baserow_integration(
        application=application
    )
    integration2 = data_fixture.create_local_baserow_integration(
        application=application
    )
    integration3 = data_fixture.create_local_baserow_integration(
        application=application2
    )

    url = reverse("api:integrations:move", kwargs={"integration_id": integration3.id})
    response = api_client.patch(
        url,
        {"before_id": integration2.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_INTEGRATION_NOT_IN_SAME_APPLICATION"


@pytest.mark.django_db
def test_move_integration_bad_before_id(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration1 = data_fixture.create_local_baserow_integration(
        application=application
    )

    url = reverse("api:integrations:move", kwargs={"integration_id": integration1.id})
    response = api_client.patch(
        url,
        {"before_id": 9999},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_delete_integration(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration1 = data_fixture.create_local_baserow_integration(
        application=application
    )

    url = reverse("api:integrations:item", kwargs={"integration_id": integration1.id})
    response = api_client.delete(
        url,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_204_NO_CONTENT


@pytest.mark.django_db
def test_delete_integration_permission_denied(
    api_client, data_fixture, stub_check_permissions
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration1 = data_fixture.create_local_baserow_integration(
        application=application
    )

    url = reverse("api:integrations:item", kwargs={"integration_id": integration1.id})

    with stub_check_permissions(raise_permission_denied=True):
        response = api_client.delete(
            url,
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert response.json()["error"] == "PERMISSION_DENIED"


@pytest.mark.django_db
def test_delete_integration_integration_not_exist(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()

    url = reverse("api:integrations:item", kwargs={"integration_id": 0})
    response = api_client.delete(
        url,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_INTEGRATION_DOES_NOT_EXIST"


@pytest.mark.django_db
def test_get_integrations_context_data_present_when_databases_raises(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    application = data_fixture.create_builder_application(workspace=workspace)
    data_fixture.create_local_baserow_integration(
        application=application, authorized_user=user
    )

    with patch(
        "baserow.contrib.integrations.local_baserow.integration_types"
        ".LocalBaserowIntegrationType.get_local_baserow_databases",
        side_effect=AttributeError("simulated failure"),
    ):
        url = reverse(
            "api:integrations:list", kwargs={"application_id": application.id}
        )
        response = api_client.get(url, format="json", HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert response_json[0]["context_data"] == {"databases": []}


@pytest.mark.django_db
def test_get_integrations_does_not_return_smtp_password(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    data_fixture.create_smtp_integration(
        application=application, password="supersecret"
    )

    url = reverse("api:integrations:list", kwargs={"application_id": application.id})
    response = api_client.get(url, format="json", HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    integration_json = response.json()[0]
    assert "password" not in integration_json
    assert integration_json["has_password"] is True
    assert integration_json["host"] == "smtp.example.com"


@pytest.mark.django_db
def test_get_integrations_has_password_false_when_unset(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    data_fixture.create_smtp_integration(application=application, password="")

    url = reverse("api:integrations:list", kwargs={"application_id": application.id})
    response = api_client.get(url, format="json", HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    assert response.json()[0]["has_password"] is False


@pytest.mark.django_db
def test_get_integrations_does_not_return_slack_token(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    data_fixture.create_slack_bot_integration(
        application=application, token="xoxb-secret"
    )

    url = reverse("api:integrations:list", kwargs={"application_id": application.id})
    response = api_client.get(url, format="json", HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    integration_json = response.json()[0]
    assert "token" not in integration_json
    assert integration_json["has_token"] is True


@pytest.mark.django_db
def test_create_slack_integration_without_a_token_is_rejected(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    url = reverse("api:integrations:list", kwargs={"application_id": application.id})
    response = api_client.post(
        url,
        {"type": "slack_bot", "name": "No token"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"
    assert response.json()["detail"]["token"][0]["code"] == "required"

    # The published create schema must agree with the server.
    serializer_class = integration_type_registry.get("slack_bot").get_serializer_class(
        request_serializer=True, base_class=CreateIntegrationSerializer
    )
    assert serializer_class().fields["token"].required is True


@pytest.mark.django_db
def test_create_slack_integration_with_a_blank_token_is_rejected(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    url = reverse("api:integrations:list", kwargs={"application_id": application.id})
    response = api_client.post(
        url,
        {"type": "slack_bot", "name": "Blank token", "token": ""},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["detail"]["token"][0]["code"] == "blank"


@pytest.mark.django_db
def test_create_smtp_integration_without_a_password_is_allowed(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    # Unlike the Slack token, the SMTP password is blankable: a relay that
    # accepts anonymous mail needs no credential.
    url = reverse("api:integrations:list", kwargs={"application_id": application.id})
    response = api_client.post(
        url,
        {"type": "smtp", "name": "Mailer", "host": "smtp.example.com"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json()["has_password"] is False


@pytest.mark.django_db
def test_create_smtp_integration_with_tls_and_ssl_returns_400(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    url = reverse("api:integrations:list", kwargs={"application_id": application.id})
    response = api_client.post(
        url,
        {
            "type": "smtp",
            "name": "Mailer",
            "host": "smtp.example.com",
            "port": 465,
            "use_tls": True,
            "use_ssl": True,
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert "use_ssl" in response.json()


@pytest.mark.django_db
def test_create_smtp_integration_with_implicit_ssl(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    url = reverse("api:integrations:list", kwargs={"application_id": application.id})
    response = api_client.post(
        url,
        {
            "type": "smtp",
            "name": "Mailer",
            "host": "smtp.example.com",
            "port": 465,
            "use_ssl": True,
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json()["use_ssl"] is True
    assert response.json()["use_tls"] is False


@pytest.mark.django_db
def test_update_smtp_integration_response_omits_password(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_smtp_integration(application=application)

    url = reverse("api:integrations:item", kwargs={"integration_id": integration.id})
    response = api_client.patch(
        url,
        {"password": "newsecret"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert "password" not in response.json()
    assert response.json()["has_password"] is True
    integration.refresh_from_db()
    assert integration.password == "newsecret"


@pytest.mark.django_db
def test_update_slack_integration_without_token_succeeds(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_slack_bot_integration(
        application=application, token="xoxb-secret"
    )

    url = reverse("api:integrations:item", kwargs={"integration_id": integration.id})
    response = api_client.patch(
        url,
        {"name": "Renamed"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    integration.refresh_from_db()
    assert integration.name == "Renamed"
    assert integration.token == "xoxb-secret"


@pytest.mark.django_db
def test_update_slack_integration_with_empty_token_is_rejected(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_slack_bot_integration(
        application=application, token="xoxb-secret"
    )

    url = reverse("api:integrations:item", kwargs={"integration_id": integration.id})
    response = api_client.patch(
        url,
        {"token": ""},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["detail"]["token"][0]["code"] == "blank"
    integration.refresh_from_db()
    assert integration.token == "xoxb-secret"


@pytest.mark.django_db
def test_update_smtp_integration_host_without_password_returns_400(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_smtp_integration(
        application=application, host="smtp.original.com", password="secret"
    )

    url = reverse("api:integrations:item", kwargs={"integration_id": integration.id})
    response = api_client.patch(
        url,
        {"host": "smtp.attacker.com"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_INTEGRATION_CREDENTIAL_REQUIRED"
    integration.refresh_from_db()
    assert integration.host == "smtp.original.com"
    assert integration.password == "secret"


@pytest.mark.django_db
def test_update_smtp_integration_without_password_keeps_the_stored_one(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_smtp_integration(
        application=application, host="smtp.original.com", password="secret"
    )

    url = reverse("api:integrations:item", kwargs={"integration_id": integration.id})
    response = api_client.patch(
        url,
        {"host": "smtp.original.com", "username": "mailer"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    integration.refresh_from_db()
    assert integration.username == "mailer"
    assert integration.password == "secret"


@pytest.mark.django_db
def test_update_smtp_integration_with_empty_password_clears_it(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_smtp_integration(
        application=application, host="smtp.original.com", password="secret"
    )

    url = reverse("api:integrations:item", kwargs={"integration_id": integration.id})
    response = api_client.patch(
        url,
        {"host": "smtp.original.com", "password": ""},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json()["has_password"] is False
    integration.refresh_from_db()
    assert integration.password == ""


def _create_ai_integration_via_api(api_client, token, application):
    url = reverse("api:integrations:list", kwargs={"application_id": application.id})
    return api_client.post(
        url,
        {
            "type": "ai",
            "name": "AI",
            "ai_settings": {
                "openai": {
                    "api_key": "sk-secret",
                    "models": ["gpt-4o"],
                    "base_url": "https://api.openai.com/v1",
                }
            },
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )


@pytest.mark.django_db
def test_ai_integration_responses_do_not_return_the_api_key(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)

    response = _create_ai_integration_via_api(api_client, token, application)

    assert response.status_code == HTTP_200_OK
    assert "sk-secret" not in response.content.decode()
    assert response.json()["ai_settings"] == {
        "openai": {
            "models": ["gpt-4o"],
            "base_url": "https://api.openai.com/v1",
            "has_api_key": True,
        }
    }

    url = reverse("api:integrations:list", kwargs={"application_id": application.id})
    response = api_client.get(url, format="json", HTTP_AUTHORIZATION=f"JWT {token}")
    assert response.status_code == HTTP_200_OK
    assert "sk-secret" not in response.content.decode()
    assert response.json()[0]["ai_settings"]["openai"]["has_api_key"] is True


@pytest.mark.django_db
def test_update_ai_integration_without_api_key_keeps_the_stored_one(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration_id = _create_ai_integration_via_api(
        api_client, token, application
    ).json()["id"]
    url = reverse("api:integrations:item", kwargs={"integration_id": integration_id})

    response = api_client.patch(
        url, {"name": "Renamed"}, format="json", HTTP_AUTHORIZATION=f"JWT {token}"
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["ai_settings"]["openai"]["has_api_key"] is True

    response = api_client.patch(
        url,
        {
            "ai_settings": {
                "openai": {
                    "models": ["gpt-4.1"],
                    "base_url": "https://api.openai.com/v1",
                }
            }
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    assert "sk-secret" not in response.content.decode()

    integration = Integration.objects.get(id=integration_id).specific
    assert integration.ai_settings["openai"] == {
        "api_key": "sk-secret",
        "models": ["gpt-4.1"],
        "base_url": "https://api.openai.com/v1",
    }


@pytest.mark.django_db
def test_update_ai_integration_base_url_without_api_key_returns_400(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    application = data_fixture.create_builder_application(user=user)
    integration_id = _create_ai_integration_via_api(
        api_client, token, application
    ).json()["id"]
    url = reverse("api:integrations:item", kwargs={"integration_id": integration_id})

    response = api_client.patch(
        url,
        {
            "ai_settings": {
                "openai": {"models": ["gpt-4o"], "base_url": "https://other.example"}
            }
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_INTEGRATION_CREDENTIAL_REQUIRED"
    integration = Integration.objects.get(id=integration_id).specific
    assert integration.ai_settings["openai"]["base_url"] == "https://api.openai.com/v1"


@pytest.mark.django_db
def test_secret_request_fields_document_the_write_only_contract():
    for type_name, secret in [("smtp", "password"), ("slack_bot", "token")]:
        serializer_class = integration_type_registry.get(
            type_name
        ).get_serializer_class(
            request_serializer=True, base_class=UpdateIntegrationSerializer
        )
        assert "keep the stored" in serializer_class().fields[secret].help_text

    # The update base class makes `name` optional. That must not leak into the
    # create serializer through the type's shared extra kwargs.
    serializer_class = integration_type_registry.get("smtp").get_serializer_class(
        request_serializer=True, base_class=CreateIntegrationSerializer
    )
    assert serializer_class().fields["name"].required is True


@pytest.mark.django_db
def test_integration_request_schemas_match_the_validation(api_client):
    schema = api_client.get(reverse("api:json_schema")).json()
    components = schema["components"]["schemas"]

    def request_components(path, method):
        body = schema["paths"][path][method]["requestBody"]["content"]
        ref = body["application/json"]["schema"]["$ref"].split("/")[-1]
        return {
            sub["$ref"].split("/")[-1]: components[sub["$ref"].split("/")[-1]]
            for sub in components[ref].get("anyOf", components[ref].get("oneOf", []))
        }

    update = request_components("/api/integration/{integration_id}/", "patch")
    assert update
    # The update validates with `partial=True`, so nothing may be documented as
    # required, the Slack token included.
    assert all(not component.get("required") for component in update.values())

    create = request_components(
        "/api/application/{application_id}/integrations/", "post"
    )
    slack_create = next(c for name, c in create.items() if name.startswith("SlackBot"))
    assert "token" in slack_create["required"]
