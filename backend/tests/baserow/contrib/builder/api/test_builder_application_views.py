from django.db import connection
from django.shortcuts import reverse
from django.test.utils import CaptureQueriesContext

import pytest
from rest_framework.status import HTTP_200_OK, HTTP_404_NOT_FOUND

from baserow.api.actions.serializers import UndoRedoResultCodeField
from baserow.api.user_files.serializers import UserFileSerializer
from baserow.contrib.builder.pages.models import Page
from baserow.test_utils.helpers import without_shared_applications


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_undo_redo_create_builder_with_starter_pages(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    api_client.credentials(
        HTTP_AUTHORIZATION=f"JWT {token}", HTTP_CLIENTSESSIONID="test"
    )
    scopes = {"scopes": {"workspace": workspace.id}}

    created = api_client.post(
        reverse("api:applications:list", kwargs={"workspace_id": workspace.id}),
        {"type": "builder", "name": "Site", "init_with_data": True},
        format="json",
    )
    assert created.status_code == HTTP_200_OK
    builder = created.json()
    assert any(not page["shared"] for page in builder["pages"])
    url = reverse("api:applications:item", kwargs={"application_id": builder["id"]})

    undone = api_client.patch(reverse("api:user:undo"), scopes, format="json")
    assert undone.status_code == HTTP_200_OK
    assert undone.json()["result_code"] == UndoRedoResultCodeField.SUCCESS
    assert api_client.get(url).status_code == HTTP_404_NOT_FOUND

    redone = api_client.patch(reverse("api:user:redo"), scopes, format="json")
    assert redone.status_code == HTTP_200_OK
    assert redone.json()["result_code"] == UndoRedoResultCodeField.SUCCESS
    restored = api_client.get(url)
    assert restored.status_code == HTTP_200_OK
    assert restored.json()["pages"] == builder["pages"]


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_undo_redo_builder_favicon_update(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    original = data_fixture.create_user_file(is_image=True)
    replacement = data_fixture.create_user_file(is_image=True)
    builder = data_fixture.create_builder_application(
        workspace=workspace, favicon_file=original
    )
    api_client.credentials(HTTP_AUTHORIZATION=f"JWT {token}")
    url = reverse("api:applications:item", kwargs={"application_id": builder.id})
    scopes = {"scopes": {"workspace": workspace.id}}

    updated = api_client.patch(
        url,
        {"favicon_file": {"name": replacement.name}},
        format="json",
        HTTP_CLIENTSESSIONID="test",
    )
    assert updated.status_code == HTTP_200_OK
    assert updated.json()["favicon_file"]["name"] == replacement.name

    renamed = api_client.patch(
        url,
        {"name": "Renamed in another session"},
        format="json",
        HTTP_CLIENTSESSIONID="other",
    )
    assert renamed.status_code == HTTP_200_OK

    for command, expected in [("undo", original), ("redo", replacement)]:
        response = api_client.patch(
            reverse(f"api:user:{command}"),
            scopes,
            format="json",
            HTTP_CLIENTSESSIONID="test",
        )
        assert response.status_code == HTTP_200_OK
        assert response.json()["result_code"] == UndoRedoResultCodeField.SUCCESS
        builder.refresh_from_db()
        assert builder.favicon_file_id == expected.id
        assert builder.name == "Renamed in another session"


@pytest.mark.django_db
def test_list_builder_applications_theme_config_block_created_number_of_queries(
    api_client,
    data_fixture,
):
    user, token = data_fixture.create_user_and_token(
        email="test@test.nl", password="password", first_name="Test1"
    )
    workspace = data_fixture.create_workspace(user=user)
    data_fixture.create_builder_application(workspace=workspace, order=1)
    data_fixture.create_builder_application(workspace=workspace, order=2)

    url = reverse("api:applications:list", kwargs={"workspace_id": workspace.id})

    with CaptureQueriesContext(connection) as queries_request_1:
        response = api_client.get(
            url,
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_200_OK

    with CaptureQueriesContext(connection) as queries_request_2:
        response = api_client.get(
            url,
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_200_OK

    # The first request executed more queries because the `MainThemeConfigBlockType`
    # entries had to be automatically created.
    assert len(queries_request_2.captured_queries) < len(
        queries_request_1.captured_queries
    )


@pytest.mark.django_db
def test_list_builder_applications_equal_number_of_queries_n_builders(
    api_client, data_fixture, bypass_check_permissions
):
    user, token = data_fixture.create_user_and_token(
        email="test@test.nl", password="password", first_name="Test1"
    )
    workspace = data_fixture.create_workspace(user=user)

    url = reverse("api:applications:list", kwargs={"workspace_id": workspace.id})

    # Making first call to make sure that the settings object is created so we can
    # accurately measure the queries later on.
    api_client.get(
        url,
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    data_fixture.create_builder_application(workspace=workspace, order=1)
    data_fixture.create_builder_application(workspace=workspace, order=2)

    # Force the `ThemeConfigBlockType` and other stuff to be created first.
    response = api_client.get(
        url,
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    with CaptureQueriesContext(connection) as queries_request_1:
        response = api_client.get(
            url,
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_200_OK

    # Force the `ThemeConfigBlockType` and other stuff to be created first.
    response = api_client.get(
        url,
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    with CaptureQueriesContext(connection) as queries_request_2:
        response = api_client.get(
            url,
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_200_OK

    # The number of queries should not increase because another builder application
    # is added, with its own theme.
    assert len(queries_request_2.captured_queries) == len(
        queries_request_1.captured_queries
    )


@pytest.mark.django_db
def test_list_builder_applications_theme(
    api_client, data_fixture, django_assert_num_queries
):
    user, token = data_fixture.create_user_and_token(
        email="test@test.nl", password="password", first_name="Test1"
    )
    workspace = data_fixture.create_workspace(user=user)
    application_1 = data_fixture.create_builder_application(
        workspace=workspace, order=1
    )
    data_fixture.create_builder_application(workspace=workspace, order=2)

    application_1.colorthemeconfigblock.primary_color = "#ccccccff"
    application_1.colorthemeconfigblock.save()

    url = reverse("api:applications:list", kwargs={"workspace_id": workspace.id})

    response = api_client.get(
        url,
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    response_json = without_shared_applications(response.json())

    assert response_json[0]["theme"]["primary_color"] == "#ccccccff"
    assert response_json[0]["theme"]["secondary_color"] == "#0eaa42ff"
    assert response_json[1]["theme"]["primary_color"] == "#5190efff"


@pytest.mark.django_db
def test_get_builder_application(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token(
        email="test@test.nl", password="password", first_name="Test1"
    )
    workspace = data_fixture.create_workspace(user=user)
    favicon_file = data_fixture.create_user_file(original_extension=".png")
    application = data_fixture.create_builder_application(
        workspace=workspace,
        order=1,
        favicon_file=favicon_file,
    )

    url = reverse("api:applications:item", kwargs={"application_id": application.id})

    response = api_client.get(
        url,
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    response_json = response.json()

    # Check we have the theme but don't want to check every single property
    assert response_json["theme"]["body_text_color"] == "#070810ff"
    del response_json["theme"]

    assert (
        response_json["favicon_file"]
        == UserFileSerializer(application.favicon_file).data
    )
    assert response_json["workspace"] == {
        "id": workspace.id,
        "name": workspace.name,
        "generative_ai_models_enabled": {},
    }
    assert response_json["pages"] == [
        {
            "id": application.shared_page.id,
            "builder_id": application.id,
            "order": 1,
            "name": "__shared__",
            "path": "__shared__",
            "path_params": [],
            "query_params": [],
            "shared": True,
            "visibility": Page.VISIBILITY_TYPES.ALL.value,
            "role_type": Page.ROLE_TYPES.ALLOW_ALL.value,
            "roles": [],
            "graph": {},
        },
    ]
    assert response_json["login_page_id"] is None
    assert response_json["type"] == "builder"


@pytest.mark.django_db
def test_list_builder_applications(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token(
        email="test@test.nl", password="password", first_name="Test1"
    )
    workspace = data_fixture.create_workspace(user=user)
    favicon_file = data_fixture.create_user_file(original_extension=".png")
    application = data_fixture.create_builder_application(
        workspace=workspace,
        order=1,
        favicon_file=favicon_file,
    )

    url = reverse("api:applications:list", kwargs={"workspace_id": workspace.id})

    response = api_client.get(
        url,
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    response_json = without_shared_applications(response.json())

    # Check we have the theme but don't want to check every single property
    assert response_json[0]["theme"]["body_text_color"] == "#070810ff"
    del response_json[0]["theme"]

    assert (
        response_json[0]["favicon_file"]
        == UserFileSerializer(application.favicon_file).data
    )
    assert response_json[0]["workspace"] == {
        "id": workspace.id,
        "name": workspace.name,
        "generative_ai_models_enabled": {},
    }
    assert response_json[0]["pages"] == [
        {
            "id": application.shared_page.id,
            "builder_id": application.id,
            "order": 1,
            "name": "__shared__",
            "path": "__shared__",
            "path_params": [],
            "query_params": [],
            "shared": True,
            "visibility": Page.VISIBILITY_TYPES.ALL.value,
            "role_type": Page.ROLE_TYPES.ALLOW_ALL.value,
            "roles": [],
            "graph": {},
        },
    ]
    assert response_json[0]["login_page_id"] is None
    assert response_json[0]["type"] == "builder"


@pytest.mark.django_db
def test_application_content_can_be_explicitly_trusted(api_client, data_fixture):
    """Only an authorized application editor can enable imported active content."""

    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(
        workspace=workspace,
        untrusted_content=True,
        import_report=[{"type": "custom_js"}],
    )
    url = reverse("api:applications:item", kwargs={"application_id": builder.id})
    response = api_client.patch(url, {"untrusted_content": False}, format="json")
    assert response.status_code == 401
    builder.refresh_from_db()
    assert builder.untrusted_content is True

    response = api_client.patch(
        url,
        {"untrusted_content": False, "import_report": []},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == 200
    assert response.json()["untrusted_content"] is False
    builder.refresh_from_db()
    assert builder.untrusted_content is False

    assert builder.import_report == [{"type": "custom_js"}]
