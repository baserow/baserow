from unittest.mock import patch

from django.db import DEFAULT_DB_ALIAS
from django.shortcuts import reverse

import httpx2
import pytest
import sentry_sdk
from google.genai import errors as google_errors
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_201_CREATED,
    HTTP_204_NO_CONTENT,
    HTTP_400_BAD_REQUEST,
    HTTP_401_UNAUTHORIZED,
    HTTP_404_NOT_FOUND,
)

from baserow.core.ai_provider.constants import (
    AI_PROVIDER_FEATURE_AI_AGENT,
    AI_PROVIDER_FEATURE_AI_FIELDS,
    AI_PROVIDER_TEST_MAX_TOKENS,
    AI_PROVIDER_TEST_TIMEOUT_SECONDS,
)
from baserow.core.ai_provider.models import (
    AIProviderConfig,
    AIProviderFeatureSetting,
    AIProviderModel,
    AIProviderWorkspaceOverride,
)
from baserow.test_utils.sentry import make_openai_connection_error

AI_PROVIDER_API_CASES = (
    ("get", "list"),
    ("post", "list"),
    ("get", "types"),
    ("get", "features"),
    ("put", "feature_item"),
    ("patch", "item"),
    ("delete", "item"),
    ("post", "create_model"),
    ("get", "discover_models"),
    ("post", "test_models"),
    ("patch", "model_item"),
    ("delete", "model_item"),
    ("get", "model_usage"),
)


@pytest.fixture
def staff_headers(data_fixture):
    _, token = data_fixture.create_user_and_token(is_staff=True)
    return {"HTTP_AUTHORIZATION": f"JWT {token}"}


@pytest.mark.django_db
def test_instance_provider_exclusions_can_be_created_replaced_and_removed(
    api_client, data_fixture, staff_headers
):
    first = data_fixture.create_workspace(name="Excluded workspace")
    second = data_fixture.create_workspace(name="Another workspace")
    response = api_client.post(
        reverse("api:ai_provider:list"),
        {
            "provider_type": "openai",
            "api_key": "instance-secret",
            "excluded_workspace_ids": [first.id, first.id],
        },
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_201_CREATED
    assert response.json()["excluded_workspaces"] == [
        {"id": first.id, "name": first.name}
    ]
    provider_id = response.json()["id"]
    url = reverse("api:ai_provider:item", kwargs={"provider_id": provider_id})
    with patch("baserow.core.ai_provider.service.ai_provider_updated.send") as updated:
        response = api_client.patch(
            url,
            {"excluded_workspace_ids": [second.id]},
            format="json",
            **staff_headers,
        )
    assert response.status_code == HTTP_200_OK
    assert response.json()["excluded_workspaces"] == [
        {"id": second.id, "name": second.name}
    ]
    assert updated.call_args.kwargs["model_availability_updated"] is True
    assert updated.call_args.kwargs["workspace"] is None
    response = api_client.get(reverse("api:ai_provider:list"), **staff_headers)
    assert response.json()[0]["excluded_workspaces"] == [
        {"id": second.id, "name": second.name}
    ]
    with patch("baserow.core.ai_provider.service.ai_provider_updated.send") as updated:
        response = api_client.patch(
            url,
            {"api_key": "replacement", "excluded_workspace_ids": [second.id]},
            format="json",
            **staff_headers,
        )
    assert response.status_code == HTTP_200_OK
    assert updated.call_args.kwargs["model_availability_updated"] is False
    with patch("baserow.core.ai_provider.service.ai_provider_updated.send") as updated:
        response = api_client.patch(
            url,
            {"api_key": "another-replacement"},
            format="json",
            **staff_headers,
        )
    assert response.status_code == HTTP_200_OK
    assert response.json()["excluded_workspaces"] == [
        {"id": second.id, "name": second.name}
    ]
    assert list(
        AIProviderConfig.objects.get(id=provider_id).excluded_workspaces.all()
    ) == [second]
    assert updated.call_args.kwargs["model_availability_updated"] is False

    response = api_client.patch(
        url,
        {"excluded_workspace_ids": []},
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["excluded_workspaces"] == []
    assert not AIProviderConfig.objects.get(id=provider_id).excluded_workspaces.exists()


@pytest.mark.django_db
def test_instance_provider_exclusions_reject_unknown_workspaces_without_changes(
    api_client, data_fixture, staff_headers
):
    workspace = data_fixture.create_workspace()
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")
    provider.excluded_workspaces.add(workspace)
    for invalid, status in [
        ([0], HTTP_400_BAD_REQUEST),
        (["invalid"], HTTP_400_BAD_REQUEST),
        ([workspace.id + 1000], HTTP_404_NOT_FOUND),
    ]:
        response = api_client.patch(
            reverse("api:ai_provider:item", kwargs={"provider_id": provider.id}),
            {"excluded_workspace_ids": invalid, "is_active": False},
            format="json",
            **staff_headers,
        )
        assert response.status_code == status
        provider.refresh_from_db()
        assert provider.is_active is True
        assert list(provider.excluded_workspaces.all()) == [workspace]


@pytest.mark.django_db
def test_excluded_workspace_cannot_see_enable_test_or_select_instance_provider(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    other = data_fixture.create_workspace()
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")
    provider.excluded_workspaces.add(workspace, other)
    model = AIProviderModel.objects.create(
        provider_config=provider, model_identifier="gpt-5", feature_types=["kuma"]
    )
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    query = f"?workspace_id={workspace.id}"
    response = api_client.get(reverse("api:ai_provider:list") + query, **headers)
    assert response.status_code == HTTP_200_OK
    assert response.json() == []
    response = api_client.patch(
        reverse("api:ai_provider:item", kwargs={"provider_id": provider.id}) + query,
        {"is_active": True},
        format="json",
        **headers,
    )
    assert response.status_code == HTTP_404_NOT_FOUND
    response = api_client.post(
        reverse("api:ai_provider:test_models") + query,
        {"model_ids": [model.id]},
        format="json",
        **headers,
    )
    assert response.status_code == HTTP_404_NOT_FOUND
    response = api_client.put(
        reverse("api:ai_provider:feature_item", kwargs={"feature_type": "kuma"})
        + query,
        {"mode": "model", "model_id": model.id},
        format="json",
        **headers,
    )
    assert response.status_code == HTTP_404_NOT_FOUND
    assert set(provider.excluded_workspaces.all()) == {workspace, other}


@pytest.mark.django_db
def test_workspace_admin_cannot_configure_exclusions_or_see_other_workspace_names(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    other = data_fixture.create_workspace()
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")
    provider.excluded_workspaces.add(other)
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    query = f"?workspace_id={workspace.id}"
    response = api_client.get(reverse("api:ai_provider:list") + query, **headers)
    assert response.status_code == HTTP_200_OK
    assert "excluded_workspaces" not in response.json()[0]
    response = api_client.post(
        reverse("api:ai_provider:list") + query,
        {
            "provider_type": "openai",
            "api_key": "own-secret",
            "excluded_workspace_ids": [],
        },
        format="json",
        **headers,
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_AI_PROVIDER_IS_READ_ONLY"
    own_provider = AIProviderConfig.objects.create(
        provider_type="openai", workspace=workspace, api_key="own-secret"
    )
    for target in [provider, own_provider]:
        url = reverse("api:ai_provider:item", kwargs={"provider_id": target.id}) + query
        for workspace_id in [other.id, 999999999]:
            response = api_client.patch(
                url,
                {"excluded_workspace_ids": [workspace_id]},
                format="json",
                **headers,
            )
            assert response.status_code == HTTP_400_BAD_REQUEST
            assert response.json()["error"] == "ERROR_AI_PROVIDER_IS_READ_ONLY"


@pytest.mark.django_db
def test_exclusions_survive_editing_a_provider_while_the_workspace_is_trashed(
    api_client, data_fixture, staff_headers
):
    workspace = data_fixture.create_workspace(name="Temporarily trashed")
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")
    provider.excluded_workspaces.add(workspace)
    workspace.trashed = True
    workspace.save(update_fields=["trashed"])

    response = api_client.get(reverse("api:ai_provider:list"), **staff_headers)
    assert response.json()[0]["excluded_workspaces"] == [
        {"id": workspace.id, "name": workspace.name}
    ]
    response = api_client.patch(
        reverse("api:ai_provider:item", kwargs={"provider_id": provider.id}),
        {"api_key": "replacement", "excluded_workspace_ids": [workspace.id]},
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["excluded_workspaces"] == [
        {"id": workspace.id, "name": workspace.name}
    ]

    workspace.trashed = False
    workspace.save(update_fields=["trashed"])
    assert provider.excluded_workspaces.filter(id=workspace.id).exists()

    workspace.trashed = True
    workspace.save(update_fields=["trashed"])
    response = api_client.patch(
        reverse("api:ai_provider:item", kwargs={"provider_id": provider.id}),
        {"excluded_workspace_ids": []},
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["excluded_workspaces"] == []
    workspace.trashed = False
    workspace.save(update_fields=["trashed"])
    assert not provider.excluded_workspaces.filter(id=workspace.id).exists()


def _request_ai_provider_api(api_client, case, headers):
    method, url_name = case
    provider = AIProviderConfig.objects.create(
        provider_type="mistral", api_key="secret"
    )
    model = AIProviderModel.objects.create(
        provider_config=provider, model_identifier="mistral-large"
    )
    kwargs = {}
    data = None
    if url_name == "list" and method == "post":
        data = {
            "provider_type": "openai",
            "api_key": "secret",
            "models": [{"model_identifier": "gpt-5"}],
        }
    elif url_name == "item":
        kwargs = {"provider_id": provider.id}
        if method == "patch":
            data = {"is_active": False}
    elif url_name == "feature_item":
        kwargs = {"feature_type": "kuma"}
        data = {"mode": "disabled"}
    elif url_name == "create_model":
        kwargs = {"provider_id": provider.id}
        data = {"model_identifier": "mistral-small"}
    elif url_name == "discover_models":
        data = {"provider_type": "openai"}
    elif url_name == "test_models":
        data = {"model_ids": [model.id]}
    elif url_name in ("model_item", "model_usage"):
        kwargs = {"model_id": model.id}
        if method == "patch":
            data = {"is_enabled": False}

    url = reverse(f"api:ai_provider:{url_name}", kwargs=kwargs)
    request = getattr(api_client, method)
    if data is None:
        return request(url, **headers)
    return request(url, data, format="json", **headers)


@pytest.mark.django_db
@pytest.mark.parametrize("case", AI_PROVIDER_API_CASES)
def test_every_ai_provider_api_method_is_staff_only(api_client, data_fixture, case):
    _, token = data_fixture.create_user_and_token()

    response = _request_ai_provider_api(
        api_client, case, {"HTTP_AUTHORIZATION": f"JWT {token}"}
    )

    assert response.status_code == HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
@pytest.mark.parametrize("case", AI_PROVIDER_API_CASES)
def test_staff_can_access_every_ai_provider_api_method(api_client, data_fixture, case):
    _, token = data_fixture.create_user_and_token(is_staff=True)

    with patch(
        "baserow.core.ai_provider.handler.AIProviderHandler.test_models",
        return_value=[],
    ):
        response = _request_ai_provider_api(
            api_client, case, {"HTTP_AUTHORIZATION": f"JWT {token}"}
        )

    expected_status = (
        HTTP_204_NO_CONTENT
        if case[0] == "delete"
        else HTTP_201_CREATED
        if case in {("post", "list"), ("post", "create_model")}
        else HTTP_200_OK
    )
    assert response.status_code == expected_status


@pytest.mark.django_db
def test_workspace_admin_manages_owned_and_inherited_providers(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    workspace_query = f"?workspace_id={workspace.id}"
    instance_provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="instance-secret"
    )
    AIProviderModel.objects.create(
        provider_config=instance_provider, model_identifier="instance-model"
    )

    response = api_client.get(
        reverse("api:ai_provider:list") + workspace_query, **headers
    )

    assert response.status_code == HTTP_200_OK
    inherited = response.json()[0]
    assert inherited["read_only"] is True
    assert inherited["workspace_enabled"] is True
    assert "api_key" not in inherited

    response = api_client.patch(
        reverse("api:ai_provider:item", kwargs={"provider_id": instance_provider.id})
        + workspace_query,
        {"is_active": False},
        format="json",
        **headers,
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["workspace_enabled"] is False
    assert response.json()["is_active"] is False
    assert AIProviderWorkspaceOverride.objects.filter(
        workspace=workspace, provider_config=instance_provider
    ).exists()

    response = api_client.patch(
        reverse("api:ai_provider:item", kwargs={"provider_id": instance_provider.id})
        + workspace_query,
        {"api_key": "replacement"},
        format="json",
        **headers,
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_AI_PROVIDER_IS_READ_ONLY"

    response = api_client.post(
        reverse("api:ai_provider:list") + workspace_query,
        {
            "provider_type": "openai",
            "api_key": "workspace-secret",
            "models": [{"model_identifier": "workspace-model"}],
        },
        format="json",
        **headers,
    )
    assert response.status_code == HTTP_201_CREATED
    workspace_provider_id = response.json()["id"]
    assert response.json()["read_only"] is False
    assert response.json()["models"][0]["model_identifier"] == "workspace-model"
    workspace_model_id = response.json()["models"][0]["id"]

    response = api_client.patch(
        reverse("api:ai_provider:model_item", kwargs={"model_id": workspace_model_id})
        + workspace_query,
        {"is_enabled": False},
        format="json",
        **headers,
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["is_enabled"] is False

    response = api_client.patch(
        reverse(
            "api:ai_provider:model_item",
            kwargs={"model_id": instance_provider.models.get().id},
        )
        + workspace_query,
        {"is_enabled": False},
        format="json",
        **headers,
    )
    assert response.status_code == HTTP_404_NOT_FOUND

    response = api_client.get(
        reverse("api:ai_provider:list") + workspace_query, **headers
    )
    assert len(response.json()) == 2
    assert {provider["id"] for provider in response.json()} == {
        instance_provider.id,
        workspace_provider_id,
    }

    with patch(
        "baserow.core.ai_provider.handler.AIProviderHandler.test_models",
        return_value=[],
    ) as test_models:
        response = api_client.post(
            reverse("api:ai_provider:test_models") + workspace_query,
            {
                "model_ids": [
                    instance_provider.models.get().id,
                    workspace_model_id,
                ]
            },
            format="json",
            **headers,
        )
        assert response.status_code == HTTP_404_NOT_FOUND
        assert response.json()["error"] == "ERROR_AI_PROVIDER_MODEL_DOES_NOT_EXIST"
        test_models.assert_not_called()

        response = api_client.post(
            reverse("api:ai_provider:test_models") + workspace_query,
            {"model_ids": [workspace_model_id]},
            format="json",
            **headers,
        )
    assert response.status_code == HTTP_200_OK
    assert {model.id for model in test_models.call_args.args[0]} == {workspace_model_id}

    response = api_client.delete(
        reverse("api:ai_provider:item", kwargs={"provider_id": workspace_provider_id})
        + workspace_query,
        **headers,
    )
    assert response.status_code == HTTP_204_NO_CONTENT
    response = api_client.get(
        reverse("api:ai_provider:list") + workspace_query, **headers
    )
    assert response.json()[0]["id"] == instance_provider.id
    assert response.json()[0]["workspace_enabled"] is False


@pytest.mark.django_db
def test_workspace_provider_api_requires_workspace_admin_permission(
    api_client, data_fixture
):
    owner = data_fixture.create_user()
    member, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=owner)
    data_fixture.create_user_workspace(
        user=member, workspace=workspace, permissions="MEMBER"
    )

    response = api_client.get(
        reverse("api:ai_provider:list") + f"?workspace_id={workspace.id}",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_USER_INVALID_GROUP_PERMISSIONS"


@pytest.mark.django_db
def test_workspace_never_sees_instance_disabled_providers_and_models(
    api_client, data_fixture, staff_headers
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    workspace_query = f"?workspace_id={workspace.id}"

    inactive_provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="instance-secret", is_active=False
    )
    model_of_inactive_provider = AIProviderModel.objects.create(
        provider_config=inactive_provider, model_identifier="gpt-5"
    )
    active_provider = AIProviderConfig.objects.create(
        provider_type="mistral", api_key="instance-secret"
    )
    enabled_model = AIProviderModel.objects.create(
        provider_config=active_provider, model_identifier="mistral-small"
    )
    disabled_model = AIProviderModel.objects.create(
        provider_config=active_provider,
        model_identifier="mistral-large",
        is_enabled=False,
    )

    response = api_client.get(
        reverse("api:ai_provider:list") + workspace_query, **headers
    )
    assert response.status_code == HTTP_200_OK
    assert [provider["id"] for provider in response.json()] == [active_provider.id]
    assert [model["id"] for model in response.json()[0]["models"]] == [enabled_model.id]

    with patch(
        "baserow.core.ai_provider.handler.AIProviderHandler.test_models",
        return_value=[],
    ) as test_models:
        for model in (model_of_inactive_provider, disabled_model):
            response = api_client.post(
                reverse("api:ai_provider:test_models") + workspace_query,
                {"model_ids": [model.id]},
                format="json",
                **headers,
            )
            assert response.status_code == HTTP_404_NOT_FOUND
            assert response.json()["error"] == "ERROR_AI_PROVIDER_MODEL_DOES_NOT_EXIST"

        response = api_client.patch(
            reverse(
                "api:ai_provider:item", kwargs={"provider_id": inactive_provider.id}
            )
            + workspace_query,
            {"is_active": True},
            format="json",
            **headers,
        )
        assert response.status_code == HTTP_404_NOT_FOUND
        assert response.json()["error"] == "ERROR_AI_PROVIDER_DOES_NOT_EXIST"
        assert not AIProviderWorkspaceOverride.objects.exists()

        response = api_client.patch(
            reverse("api:ai_provider:item", kwargs={"provider_id": active_provider.id})
            + workspace_query,
            {"is_active": False},
            format="json",
            **headers,
        )
        assert response.status_code == HTTP_200_OK
        assert [model["id"] for model in response.json()["models"]] == [
            enabled_model.id
        ]

        response = api_client.post(
            reverse("api:ai_provider:test_models"),
            {"model_ids": [model_of_inactive_provider.id, disabled_model.id]},
            format="json",
            **staff_headers,
        )

    assert response.status_code == HTTP_200_OK
    assert test_models.call_count == 1


@pytest.mark.django_db
def test_workspace_never_spends_the_instance_credentials(
    api_client, data_fixture, staff_headers
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    workspace_query = f"?workspace_id={workspace.id}"

    instance_provider = AIProviderConfig.objects.create(
        provider_type="openai",
        api_key="instance-secret",
        extra_settings={"base_url": "https://internal.instance.example"},
    )
    inherited_model = AIProviderModel.objects.create(
        provider_config=instance_provider, model_identifier="gpt-5"
    )

    response = api_client.get(
        reverse("api:ai_provider:list") + workspace_query, **headers
    )
    assert response.status_code == HTTP_200_OK
    inherited = response.json()[0]
    assert inherited["read_only"] is True
    assert inherited["extra_settings"] == {}
    assert "internal.instance.example" not in response.content.decode()

    # A workspace still owns, and can read back, its own connection settings.
    response = api_client.post(
        reverse("api:ai_provider:list") + workspace_query,
        {
            "provider_type": "openai",
            "api_key": "workspace-secret",
            "extra_settings": {"base_url": "https://workspace.example"},
            "models": [{"model_identifier": "gpt-5"}],
        },
        format="json",
        **headers,
    )
    assert response.status_code == HTTP_201_CREATED
    assert response.json()["read_only"] is False
    assert response.json()["extra_settings"] == {
        "base_url": "https://workspace.example"
    }

    response = api_client.get(
        reverse("api:ai_provider:list") + workspace_query, **headers
    )
    owned = [p for p in response.json() if not p["read_only"]][0]
    assert owned["extra_settings"] == {"base_url": "https://workspace.example"}

    with patch(
        "baserow.core.ai_provider.handler.AIProviderHandler.test_models",
        return_value=[],
    ) as test_models:
        response = api_client.post(
            reverse("api:ai_provider:test_models") + workspace_query,
            {"model_ids": [inherited_model.id]},
            format="json",
            **headers,
        )
    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_AI_PROVIDER_MODEL_DOES_NOT_EXIST"
    test_models.assert_not_called()

    inherited_model.refresh_from_db()
    assert inherited_model.last_test_status is None
    assert inherited_model.last_test_at is None

    response = api_client.get(reverse("api:ai_provider:list"), **staff_headers)
    assert response.status_code == HTTP_200_OK
    assert response.json()[0]["extra_settings"] == {
        "base_url": "https://internal.instance.example"
    }


@pytest.mark.django_db
def test_workspace_models_cannot_reuse_instance_provider_credentials(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    workspace_query = f"?workspace_id={workspace.id}"
    instance_provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="instance-secret"
    )

    response = api_client.post(
        reverse(
            "api:ai_provider:create_model",
            kwargs={"provider_id": instance_provider.id},
        )
        + workspace_query,
        {"model_identifier": "expensive-workspace-model"},
        format="json",
        **headers,
    )

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_AI_PROVIDER_DOES_NOT_EXIST"

    response = api_client.post(
        reverse("api:ai_provider:list") + workspace_query,
        {
            "provider_type": "openai",
            "models": [{"model_identifier": "expensive-workspace-model"}],
        },
        format="json",
        **headers,
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert "api_key" in response.json()["detail"]
    assert not AIProviderConfig.objects.filter(workspace=workspace).exists()
    assert not instance_provider.models.exists()


@pytest.mark.django_db
def test_provider_crud_never_returns_api_key(api_client, staff_headers):
    response = api_client.post(
        reverse("api:ai_provider:list"),
        {
            "provider_type": "openai",
            "api_key": "secret-key",
            "extra_settings": {"organization": "org-1"},
            "models": [{"model_identifier": "gpt-4o"}],
        },
        format="json",
        **staff_headers,
    )

    assert response.status_code == HTTP_201_CREATED
    assert response.json() == {
        "id": response.json()["id"],
        "provider_type": "openai",
        "extra_settings": {"organization": "org-1"},
        "is_active": True,
        "excluded_workspaces": [],
        "models": [
            {
                "id": response.json()["models"][0]["id"],
                "model_identifier": "gpt-4o",
                "is_enabled": True,
                "feature_types": ["ai_fields", "ai_agent"],
                "last_test_at": None,
                "last_test_status": None,
                "last_test_error": "",
                "last_test_feature_results": [],
            }
        ],
    }
    provider = AIProviderConfig.objects.get()
    assert provider.api_key == "secret-key"

    response = api_client.patch(
        reverse("api:ai_provider:item", kwargs={"provider_id": provider.id}),
        {"is_active": False},
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["is_active"] is False
    assert "api_key" not in response.json()

    response = api_client.patch(
        reverse("api:ai_provider:item", kwargs={"provider_id": provider.id}),
        {"api_key": ""},
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    provider.refresh_from_db()
    assert provider.api_key == "secret-key"

    response = api_client.delete(
        reverse("api:ai_provider:item", kwargs={"provider_id": provider.id}),
        **staff_headers,
    )
    assert response.status_code == HTTP_204_NO_CONTENT
    assert not AIProviderConfig.objects.exists()


@pytest.mark.django_db
def test_kuma_feature_setting_api_supports_workspace_inherit_override_and_disable(
    api_client, data_fixture
):
    instance_user, instance_token = data_fixture.create_user_and_token(is_staff=True)
    workspace_user, workspace_token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=workspace_user)
    instance_provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="instance-key"
    )
    instance_model = AIProviderModel.objects.create(
        provider_config=instance_provider,
        model_identifier="instance-model",
        feature_types=["kuma"],
    )
    workspace_provider = AIProviderConfig.objects.create(
        workspace=workspace,
        provider_type="anthropic",
        api_key="workspace-key",
    )
    workspace_model = AIProviderModel.objects.create(
        provider_config=workspace_provider,
        model_identifier="workspace-model",
        feature_types=["kuma"],
    )
    instance_headers = {"HTTP_AUTHORIZATION": f"JWT {instance_token}"}
    workspace_headers = {"HTTP_AUTHORIZATION": f"JWT {workspace_token}"}
    feature_url = reverse(
        "api:ai_provider:feature_item", kwargs={"feature_type": "kuma"}
    )

    response = api_client.put(
        feature_url,
        {"mode": "model", "model_id": instance_model.id},
        format="json",
        **instance_headers,
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["state"] == "configured"

    workspace_query = f"?workspace_id={workspace.id}"
    response = api_client.get(
        reverse("api:ai_provider:features") + workspace_query,
        **workspace_headers,
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()[0]["state"] == "inherited"
    assert response.json()[0]["model"]["id"] == instance_model.id

    response = api_client.put(
        feature_url + workspace_query,
        {"mode": "model", "model_id": workspace_model.id},
        format="json",
        **workspace_headers,
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["state"] == "overridden"
    assert response.json()["model"]["id"] == workspace_model.id

    response = api_client.put(
        feature_url + workspace_query,
        {"mode": "disabled"},
        format="json",
        **workspace_headers,
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["state"] == "disabled"

    response = api_client.put(
        feature_url + workspace_query,
        {"mode": "inherit"},
        format="json",
        **workspace_headers,
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["state"] == "inherited"
    assert not AIProviderFeatureSetting.objects.filter(workspace=workspace).exists()

    response = api_client.put(
        feature_url,
        {"mode": "legacy"},
        format="json",
        **instance_headers,
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["mode"] == "legacy"
    assert response.json()["state"] == "unconfigured"
    assert not AIProviderFeatureSetting.objects.filter(workspace__isnull=True).exists()


@pytest.mark.django_db
def test_reset_workspace_override_while_instance_provider_is_excluded(
    api_client, data_fixture, settings
):
    settings.BASEROW_ENTERPRISE_ASSISTANT_LLM_MODEL = "openai:legacy-model"
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    instance_provider = AIProviderConfig.objects.create(provider_type="openai")
    instance_model = AIProviderModel.objects.create(
        provider_config=instance_provider,
        model_identifier="shared",
        feature_types=["kuma"],
    )
    AIProviderFeatureSetting.objects.create(feature_type="kuma", model=instance_model)
    local_provider = AIProviderConfig.objects.create(
        provider_type="openai", workspace=workspace
    )
    local_model = AIProviderModel.objects.create(
        provider_config=local_provider, model_identifier="local", feature_types=["kuma"]
    )
    override = AIProviderFeatureSetting.objects.create(
        feature_type="kuma", workspace=workspace, model=local_model
    )
    instance_provider.excluded_workspaces.add(workspace)
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    query = f"?workspace_id={workspace.id}"
    list_url = reverse("api:ai_provider:features") + query
    reset_url = (
        reverse("api:ai_provider:feature_item", kwargs={"feature_type": "kuma"}) + query
    )

    # A broken instance selection still blocks a reset, even with an exclusion.
    instance_model.is_enabled = False
    instance_model.save(update_fields=["is_enabled"])
    assert api_client.get(list_url, **headers).json()[0]["can_inherit"] is False
    rejected = api_client.put(reset_url, {"mode": "inherit"}, format="json", **headers)
    assert rejected.status_code == HTTP_400_BAD_REQUEST
    assert rejected.json()["error"] == "ERROR_AI_PROVIDER_FEATURE_MODEL_NOT_AVAILABLE"
    override.refresh_from_db()
    assert override.model_id == local_model.id

    instance_model.is_enabled = True
    instance_model.save(update_fields=["is_enabled"])
    current = api_client.get(list_url, **headers).json()[0]
    assert current["can_inherit"] is True
    assert current["model"]["id"] == local_model.id
    assert current["inherited_model"] is None
    assert current["inherited_state"] == "invalid"

    reset = api_client.put(reset_url, {"mode": "inherit"}, format="json", **headers)
    assert reset.status_code == HTTP_200_OK
    assert reset.json()["mode"] == "inherit"
    assert reset.json()["state"] == "invalid"
    assert reset.json()["model"] is None
    assert not AIProviderFeatureSetting.objects.filter(pk=override.pk).exists()
    workspace_url = reverse("api:workspaces:list")
    assert api_client.get(workspace_url, **headers).json()[0]["ai_features"][
        "kuma"
    ] == {
        "is_enabled": False,
        "state": "invalid",
    }

    instance_provider.excluded_workspaces.remove(workspace)
    restored = api_client.get(list_url, **headers).json()[0]
    assert restored["state"] == "inherited"
    assert restored["model"]["id"] == instance_model.id


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("mode", "workspace_scoped"),
    [("disabled", False), ("legacy", False), ("inherit", True)],
)
def test_feature_setting_api_rejects_model_id_outside_model_mode(
    api_client,
    data_fixture,
    mode,
    workspace_scoped,
):
    user, token = data_fixture.create_user_and_token(is_staff=True)
    workspace = data_fixture.create_workspace(user=user)
    provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="instance-key"
    )
    model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="instance-model",
        feature_types=["kuma"],
    )
    url = reverse("api:ai_provider:feature_item", kwargs={"feature_type": "kuma"})
    if workspace_scoped:
        url += f"?workspace_id={workspace.id}"

    response = api_client.put(
        url,
        {"mode": mode, "model_id": model.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json() == {
        "error": "ERROR_REQUEST_BODY_VALIDATION",
        "detail": {
            "model_id": [
                {
                    "error": "A model can only be provided in model mode.",
                    "code": "invalid",
                }
            ]
        },
    }
    assert not AIProviderFeatureSetting.objects.exists()


@pytest.mark.django_db
def test_provider_connection_settings_are_required(api_client, staff_headers):
    url = reverse("api:ai_provider:list")
    response = api_client.post(
        url,
        {"provider_type": "openai"},
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert "api_key" in response.json()["detail"]

    response = api_client.post(
        url,
        {"provider_type": "ollama"},
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert "host" in response.json()["detail"]

    for invalid_host in ("127.0.0.1:11434", "ftp://ollama:11434", "http://["):
        response = api_client.post(
            url,
            {
                "provider_type": "ollama",
                "extra_settings": {"host": invalid_host},
            },
            format="json",
            **staff_headers,
        )
        assert response.status_code == HTTP_400_BAD_REQUEST
        assert "http:// or https://" in response.json()["detail"]

    response = api_client.post(
        url,
        {
            "provider_type": "ollama",
            "extra_settings": {"host": "http://ollama:11434/"},
        },
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_201_CREATED
    assert response.json()["extra_settings"]["host"] == "http://ollama:11434"


@pytest.mark.django_db
def test_blank_optional_provider_settings_are_not_stored(api_client, staff_headers):
    response = api_client.post(
        reverse("api:ai_provider:list"),
        {
            "provider_type": "openai",
            "api_key": "secret",
            "extra_settings": {"organization": "", "base_url": ""},
        },
        format="json",
        **staff_headers,
    )

    assert response.status_code == HTTP_201_CREATED
    assert response.json()["extra_settings"] == {}
    assert AIProviderConfig.objects.get().extra_settings == {}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("provider_type", "model_identifier"),
    [
        ("google", "gemini-2.5-flash"),
        ("groq", "openai/gpt-oss-120b"),
    ],
)
def test_google_and_groq_providers_can_be_created(
    api_client,
    staff_headers,
    provider_type,
    model_identifier,
):
    response = api_client.post(
        reverse("api:ai_provider:list"),
        {
            "provider_type": provider_type,
            "api_key": f"{provider_type}-key",
            "models": [{"model_identifier": model_identifier}],
        },
        format="json",
        **staff_headers,
    )

    assert response.status_code == HTTP_201_CREATED
    assert response.json()["provider_type"] == provider_type
    assert response.json()["models"][0]["model_identifier"] == model_identifier
    provider = AIProviderConfig.objects.get(provider_type=provider_type)
    assert provider.api_key == f"{provider_type}-key"
    assert provider.api_key not in response.content.decode()


@pytest.mark.django_db
def test_provider_type_metadata_marks_required_connection_settings(
    api_client, staff_headers
):
    response = api_client.get(reverse("api:ai_provider:types"), **staff_headers)

    assert response.status_code == HTTP_200_OK
    provider_types = {item["type"]: item for item in response.json()}
    assert provider_types["openai"]["uses_api_key"] is True
    assert {
        "name": "base_url",
        "required": False,
        "allow_blank": True,
        "is_address": True,
    } in provider_types["openai"]["extra_fields"]
    assert provider_types["google"] == {
        "type": "google",
        "name": "Google Gemini",
        "uses_api_key": True,
        "extra_fields": [],
    }
    assert provider_types["groq"] == {
        "type": "groq",
        "name": "Groq",
        "uses_api_key": True,
        "extra_fields": [],
    }
    assert provider_types["bedrock"] == {
        "type": "bedrock",
        "name": "Amazon Bedrock",
        "uses_api_key": True,
        "extra_fields": [
            {
                "name": "region",
                "required": True,
                "allow_blank": False,
                "is_address": False,
            },
            {
                "name": "access_key_id",
                "required": False,
                "allow_blank": True,
                "is_address": False,
            },
        ],
    }
    assert provider_types["xai"] == {
        "type": "xai",
        "name": "xAI",
        "uses_api_key": True,
        "extra_fields": [],
    }
    assert provider_types["zai"] == {
        "type": "zai",
        "name": "Z.ai",
        "uses_api_key": True,
        "extra_fields": [],
    }
    assert provider_types["ollama"]["uses_api_key"] is False
    assert provider_types["ollama"]["extra_fields"] == [
        {"name": "host", "required": True, "allow_blank": False, "is_address": True}
    ]


@pytest.mark.django_db
def test_provider_and_model_uniqueness_errors_are_mapped(api_client, staff_headers):
    url = reverse("api:ai_provider:list")
    payload = {
        "provider_type": "anthropic",
        "api_key": "secret",
        "models": [{"model_identifier": "claude-sonnet"}],
    }

    assert (
        api_client.post(url, payload, format="json", **staff_headers).status_code == 201
    )
    response = api_client.post(url, payload, format="json", **staff_headers)
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_AI_PROVIDER_TYPE_ALREADY_CONFIGURED"

    provider = AIProviderConfig.objects.get()
    response = api_client.post(
        reverse("api:ai_provider:create_model", kwargs={"provider_id": provider.id}),
        {"model_identifier": "claude-sonnet"},
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_AI_PROVIDER_MODEL_ALREADY_CONFIGURED"


@pytest.mark.django_db
def test_models_can_be_created_updated_disabled_and_deleted(api_client, staff_headers):
    provider = AIProviderConfig.objects.create(
        provider_type="mistral", api_key="secret"
    )
    response = api_client.post(
        reverse("api:ai_provider:create_model", kwargs={"provider_id": provider.id}),
        {"model_identifier": "mistral-large"},
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_201_CREATED
    model_id = response.json()["id"]

    response = api_client.patch(
        reverse("api:ai_provider:model_item", kwargs={"model_id": model_id}),
        {"model_identifier": "mistral-small", "is_enabled": False},
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["model_identifier"] == "mistral-small"
    assert response.json()["is_enabled"] is False

    response = api_client.delete(
        reverse("api:ai_provider:model_item", kwargs={"model_id": model_id}),
        **staff_headers,
    )
    assert response.status_code == HTTP_204_NO_CONTENT
    assert not AIProviderModel.objects.exists()


@pytest.mark.django_db
def test_model_usage_reports_every_per_consumer_feature(api_client, staff_headers):
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")
    model = AIProviderModel.objects.create(
        provider_config=provider, model_identifier="gpt-5"
    )

    response = api_client.get(
        reverse("api:ai_provider:model_usage", kwargs={"model_id": model.id}),
        **staff_headers,
    )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {
        "usage": [
            {"feature_type": AI_PROVIDER_FEATURE_AI_AGENT, "count": 0},
            {"feature_type": AI_PROVIDER_FEATURE_AI_FIELDS, "count": 0},
        ]
    }


@pytest.mark.django_db
def test_model_usage_omits_default_model_features_which_the_error_reports(
    api_client, staff_headers
):
    provider = AIProviderConfig.objects.create(provider_type="openai", api_key="secret")
    model = AIProviderModel.objects.create(
        provider_config=provider, model_identifier="gpt-5", feature_types=["kuma"]
    )
    response = api_client.put(
        reverse("api:ai_provider:feature_item", kwargs={"feature_type": "kuma"}),
        {"mode": "model", "model_id": model.id},
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_200_OK

    response = api_client.get(
        reverse("api:ai_provider:model_usage", kwargs={"model_id": model.id}),
        **staff_headers,
    )

    assert response.status_code == HTTP_200_OK
    usage = response.json()["usage"]
    assert "kuma" not in [entry["feature_type"] for entry in usage]
    assert all(entry["count"] == 0 for entry in usage)

    response = api_client.delete(
        reverse("api:ai_provider:model_item", kwargs={"model_id": model.id}),
        **staff_headers,
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_AI_PROVIDER_MODEL_IN_USE"
    assert "kuma" in response.json()["detail"]


@pytest.mark.django_db
def test_model_usage_is_scoped_like_the_other_model_endpoints(
    api_client, data_fixture, staff_headers
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    workspace_query = f"?workspace_id={workspace.id}"
    instance_provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="instance-secret"
    )
    instance_model = AIProviderModel.objects.create(
        provider_config=instance_provider, model_identifier="gpt-5"
    )
    workspace_provider = AIProviderConfig.objects.create(
        provider_type="mistral", api_key="workspace-secret", workspace=workspace
    )
    workspace_model = AIProviderModel.objects.create(
        provider_config=workspace_provider, model_identifier="mistral-large"
    )

    response = api_client.get(
        reverse("api:ai_provider:model_usage", kwargs={"model_id": workspace_model.id})
        + workspace_query,
        **headers,
    )
    assert response.status_code == HTTP_200_OK
    assert [entry["feature_type"] for entry in response.json()["usage"]] == [
        AI_PROVIDER_FEATURE_AI_AGENT,
        AI_PROVIDER_FEATURE_AI_FIELDS,
    ]

    response = api_client.get(
        reverse("api:ai_provider:model_usage", kwargs={"model_id": instance_model.id})
        + workspace_query,
        **headers,
    )
    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_AI_PROVIDER_MODEL_DOES_NOT_EXIST"

    response = api_client.get(
        reverse("api:ai_provider:model_usage", kwargs={"model_id": workspace_model.id}),
        **staff_headers,
    )
    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_AI_PROVIDER_MODEL_DOES_NOT_EXIST"


@pytest.mark.django_db
def test_model_usage_requires_workspace_admin_permission(api_client, data_fixture):
    owner = data_fixture.create_user()
    member, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=owner)
    data_fixture.create_user_workspace(
        user=member, workspace=workspace, permissions="MEMBER"
    )
    provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="secret", workspace=workspace
    )
    model = AIProviderModel.objects.create(
        provider_config=provider, model_identifier="gpt-5"
    )

    response = api_client.get(
        reverse("api:ai_provider:model_usage", kwargs={"model_id": model.id})
        + f"?workspace_id={workspace.id}",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_USER_INVALID_GROUP_PERMISSIONS"


@pytest.mark.django_db
def test_model_usage_of_an_unknown_model_returns_not_found(api_client, staff_headers):
    response = api_client.get(
        reverse("api:ai_provider:model_usage", kwargs={"model_id": 999999}),
        **staff_headers,
    )

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_AI_PROVIDER_MODEL_DOES_NOT_EXIST"


@pytest.mark.django_db
def test_saved_models_are_tested_in_one_request_and_results_are_persisted(
    api_client, staff_headers
):
    provider = AIProviderConfig.objects.create(
        provider_type="mistral", api_key="never-return-this"
    )
    first = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="mistral-large",
        feature_types=[AI_PROVIDER_FEATURE_AI_FIELDS],
    )
    second = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="mistral-small",
        is_enabled=False,
        feature_types=[AI_PROVIDER_FEATURE_AI_FIELDS],
    )

    with patch(
        "baserow.core.generative_ai.generative_ai_model_types."
        "MistralGenerativeAIModelType.prompt",
        side_effect=["OK", Exception("bad credential never-return-this")],
    ) as prompt:
        response = api_client.post(
            reverse("api:ai_provider:test_models"),
            {"model_ids": [first.id, second.id]},
            format="json",
            **staff_headers,
        )

    assert response.status_code == HTTP_200_OK
    results = response.json()["results"]
    assert [result["model_id"] for result in results] == [first.id, second.id]
    assert [result["status"] for result in results] == ["success", "failure"]
    assert results[0]["feature_results"] == [
        {"feature_type": "ai_fields", "status": "success", "error": ""}
    ]
    assert results[1]["error"] == "bad credential [redacted]"
    assert "never-return-this" not in response.content.decode()
    assert prompt.call_count == 2
    prompt.assert_any_call(
        "mistral-small",
        "OK",
        settings_override={
            "api_key": "never-return-this",
            "models": ["mistral-large", "mistral-small"],
        },
        model_settings_override={
            "max_tokens": AI_PROVIDER_TEST_MAX_TOKENS,
            "timeout": AI_PROVIDER_TEST_TIMEOUT_SECONDS,
        },
        timeout_seconds=AI_PROVIDER_TEST_TIMEOUT_SECONDS,
    )
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.last_test_status == "success"
    assert second.last_test_status == "failure"
    assert first.last_test_capabilities == {"text": {"status": "success", "error": ""}}
    assert second.last_test_capabilities == {
        "text": {"status": "failure", "error": "bad credential [redacted]"}
    }

    response = api_client.get(reverse("api:ai_provider:list"), **staff_headers)
    saved_models = response.json()[0]["models"]
    assert saved_models[0]["last_test_feature_results"] == [
        {"feature_type": "ai_fields", "status": "success", "error": ""}
    ]


def _google_server_error():
    return google_errors.ServerError(
        504, {"error": {"message": "Deadline expired before operation could complete."}}
    )


def _google_connect_error():
    # google-genai doesn't wrap transport failures in its own errors.
    return httpx2.ConnectError("[Errno 8] nodename nor servname provided")


def _google_read_timeout():
    return httpx2.ReadTimeout("The read operation timed out")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make_error,reported",
    [
        (make_openai_connection_error, False),
        (_google_server_error, False),
        (_google_connect_error, False),
        (_google_read_timeout, False),
        # An error that doesn't come from the provider is still reported.
        (lambda: TypeError("unexpected keyword argument 'timeout'"), True),
    ],
)
def test_failing_model_test_reports_only_non_provider_errors_to_sentry(
    api_client, staff_headers, sentry_events, make_error, reported
):
    provider = AIProviderConfig.objects.create(provider_type="mistral", api_key="key")
    model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="mistral-large",
        feature_types=[AI_PROVIDER_FEATURE_AI_FIELDS],
    )
    error = make_error()

    def prompt_failing_provider(*args, **kwargs):
        # Like the Sentry AI client integrations, which capture the client error
        # before re-raising it to the caller.
        sentry_sdk.capture_exception(error)
        raise error

    with patch(
        "baserow.core.generative_ai.generative_ai_model_types."
        "MistralGenerativeAIModelType.prompt",
        side_effect=prompt_failing_provider,
    ):
        response = api_client.post(
            reverse("api:ai_provider:test_models"),
            {"model_ids": [model.id]},
            format="json",
            **staff_headers,
        )

    assert response.status_code == HTTP_200_OK
    [result] = response.json()["results"]
    assert result["status"] == "failure"
    assert [event["exception"]["values"][-1]["type"] for event in sentry_events] == (
        [type(error).__name__] if reported else []
    )


@pytest.mark.django_db
def test_testing_models_pins_provider_reads_to_primary(api_client, staff_headers):
    with (
        patch("baserow.api.ai_provider.views.set_db_alias") as set_db_alias,
        patch(
            "baserow.api.ai_provider.views.AIProviderService.test_models",
            return_value=[],
        ),
    ):
        response = api_client.post(
            reverse("api:ai_provider:test_models"),
            {"model_ids": [1]},
            format="json",
            **staff_headers,
        )

    assert response.status_code == HTTP_200_OK
    set_db_alias.assert_called_once_with(DEFAULT_DB_ALIAS)


@pytest.mark.django_db
def test_a_single_saved_model_uses_the_same_test_endpoint(api_client, staff_headers):
    provider = AIProviderConfig.objects.create(
        provider_type="mistral", api_key="secret"
    )
    model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="mistral-large",
        feature_types=[AI_PROVIDER_FEATURE_AI_FIELDS],
    )

    with patch(
        "baserow.core.generative_ai.generative_ai_model_types."
        "MistralGenerativeAIModelType.prompt",
        return_value="OK",
    ):
        response = api_client.post(
            reverse("api:ai_provider:test_models"),
            {"model_ids": [model.id]},
            format="json",
            **staff_headers,
        )

    assert response.status_code == HTTP_200_OK
    assert response.json()["results"][0]["model_id"] == model.id
    assert response.json()["results"][0]["status"] == "success"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"model_ids": []},
        {"model_ids": [1, 1]},
    ],
)
def test_model_test_request_validation(api_client, staff_headers, payload):
    response = api_client.post(
        reverse("api:ai_provider:test_models"),
        payload,
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_testing_an_unknown_saved_model_returns_not_found(api_client, staff_headers):
    response = api_client.post(
        reverse("api:ai_provider:test_models"),
        {"model_ids": [999999]},
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_AI_PROVIDER_MODEL_DOES_NOT_EXIST"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("provider_type", "expected_model"),
    [
        ("openai", "gpt-6.2-sol"),
        ("anthropic", "claude-fable-5-2"),
        ("bedrock", "global.openai.gpt-6.1-terra"),
        ("google", "gemini-4-carbon"),
        ("groq", "openai/gpt-oss-120b"),
        ("mistral", "ministral-14b-latest"),
        ("xai", "grok-4.7"),
        ("zai", "glm-5.3-flashx"),
    ],
)
def test_model_discovery_returns_pydantic_ai_known_models(
    api_client,
    staff_headers,
    provider_type,
    expected_model,
):
    response = api_client.get(
        reverse("api:ai_provider:discover_models"),
        {"provider_type": provider_type},
        **staff_headers,
    )

    assert response.status_code == HTTP_200_OK
    assert response.json()["supported"] is True
    assert expected_model in response.json()["models"]


@pytest.mark.django_db
def test_model_discovery_handles_unsupported_catalogs_and_types(
    api_client, staff_headers
):
    url = reverse("api:ai_provider:discover_models")
    response = api_client.get(url, {"provider_type": "ollama"}, **staff_headers)
    assert response.status_code == HTTP_200_OK
    assert response.json() == {"models": [], "supported": False}

    response = api_client.get(url, {"provider_type": "unknown"}, **staff_headers)
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_AI_PROVIDER_TYPE_NOT_SUPPORTED"


@pytest.mark.django_db
def test_groq_model_discovery_excludes_non_chat_models(api_client, staff_headers):
    response = api_client.get(
        reverse("api:ai_provider:discover_models"),
        {"provider_type": "groq"},
        **staff_headers,
    )

    assert response.status_code == HTTP_200_OK
    assert "openai/gpt-oss-120b" in response.json()["models"]
    assert "whisper-large-v3" not in response.json()["models"]
    assert "whisper-large-v3-turbo" not in response.json()["models"]
    assert "playai-tts" not in response.json()["models"]
    assert "playai-tts-arabic" not in response.json()["models"]
    assert "meta-llama/llama-guard-4-12b" not in response.json()["models"]
    assert "openai/gpt-oss-safeguard-20b" not in response.json()["models"]
    assert (
        "meta-llama/llama-4-maverick-17b-128e-instruct" not in response.json()["models"]
    )
    assert "llama-3.1-8b-instant" not in response.json()["models"]
    assert "llama-3.3-70b-versatile" not in response.json()["models"]


@pytest.mark.django_db
def test_xai_model_discovery_keeps_only_current_grok_4_models(
    api_client, staff_headers
) -> None:
    response = api_client.get(
        reverse("api:ai_provider:discover_models"),
        {"provider_type": "xai"},
        **staff_headers,
    )

    assert response.status_code == HTTP_200_OK
    models = response.json()["models"]
    assert "grok-4.3" in models
    assert "grok-4.7" in models
    assert all(model.startswith("grok-4.") for model in models)
    assert not any("multi-agent" in model for model in models)
    for retired_or_unverified in (
        "grok-4",
        "grok-4-latest",
        "grok-4-0709",
        "grok-4-1-fast-reasoning",
        "grok-4-fast-non-reasoning",
        "grok-3",
        "grok-3-mini",
        "grok-code-fast-1",
    ):
        assert retired_or_unverified not in models


@pytest.mark.django_db
def test_xai_provider_create_and_update_never_return_the_api_key(
    api_client, staff_headers
) -> None:
    response = api_client.post(
        reverse("api:ai_provider:list"),
        {
            "provider_type": "xai",
            "api_key": "xai-secret",
            "models": [
                {"model_identifier": "grok-4.3"},
                {"model_identifier": "grok-4.7"},
            ],
        },
        format="json",
        **staff_headers,
    )

    assert response.status_code == HTTP_201_CREATED
    assert response.json()["provider_type"] == "xai"
    assert response.json()["extra_settings"] == {}
    assert [model["model_identifier"] for model in response.json()["models"]] == [
        "grok-4.3",
        "grok-4.7",
    ]
    assert "xai-secret" not in response.content.decode()
    provider = AIProviderConfig.objects.get(provider_type="xai")
    assert provider.api_key == "xai-secret"

    item_url = reverse("api:ai_provider:item", kwargs={"provider_id": provider.id})
    response = api_client.patch(
        item_url, {"api_key": "xai-rotated"}, format="json", **staff_headers
    )

    assert response.status_code == HTTP_200_OK
    assert "api_key" not in response.json()
    assert "xai-rotated" not in response.content.decode()
    provider.refresh_from_db()
    assert provider.api_key == "xai-rotated"

    response = api_client.patch(
        item_url,
        {"extra_settings": {"base_url": "https://attacker.example.com/v1"}},
        format="json",
        **staff_headers,
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    provider.refresh_from_db()
    assert provider.extra_settings == {}


@pytest.mark.django_db
def test_zai_model_discovery_excludes_unsuitable_models(
    api_client, staff_headers
) -> None:
    response = api_client.get(
        reverse("api:ai_provider:discover_models"),
        {"provider_type": "zai"},
        **staff_headers,
    )

    assert response.status_code == HTTP_200_OK
    models = response.json()["models"]
    assert "glm-5.3" in models
    assert "glm-4.6v" in models
    for excluded in (
        "autoglm-phone-multilingual",
        "glm-5-turbo",
        "glm-5v-turbo",
        "glm-4-32b-0414-128k",
    ):
        assert excluded not in models


@pytest.mark.django_db
def test_zai_provider_create_and_update_never_return_the_api_key(
    api_client, staff_headers
) -> None:
    response = api_client.post(
        reverse("api:ai_provider:list"),
        {
            "provider_type": "zai",
            "api_key": "zai-id.zai-secret",
            "models": [
                {"model_identifier": "glm-5.2"},
                {"model_identifier": "glm-4.6v"},
            ],
        },
        format="json",
        **staff_headers,
    )

    assert response.status_code == HTTP_201_CREATED
    assert response.json()["provider_type"] == "zai"
    assert response.json()["extra_settings"] == {}
    assert [model["model_identifier"] for model in response.json()["models"]] == [
        "glm-5.2",
        "glm-4.6v",
    ]
    assert "zai-secret" not in response.content.decode()
    provider = AIProviderConfig.objects.get(provider_type="zai")
    assert provider.api_key == "zai-id.zai-secret"

    item_url = reverse("api:ai_provider:item", kwargs={"provider_id": provider.id})
    response = api_client.patch(
        item_url, {"api_key": "zai-id.zai-rotated"}, format="json", **staff_headers
    )

    assert response.status_code == HTTP_200_OK
    assert "api_key" not in response.json()
    assert "zai-rotated" not in response.content.decode()
    provider.refresh_from_db()
    assert provider.api_key == "zai-id.zai-rotated"

    response = api_client.patch(
        item_url,
        {"extra_settings": {"base_url": "https://attacker.example.com/v4"}},
        format="json",
        **staff_headers,
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    provider.refresh_from_db()
    assert provider.extra_settings == {}


@pytest.mark.django_db
def test_google_model_discovery_excludes_image_output_models(api_client, staff_headers):
    response = api_client.get(
        reverse("api:ai_provider:discover_models"),
        {"provider_type": "google"},
        **staff_headers,
    )

    assert response.status_code == HTTP_200_OK
    assert "gemini-3.1-flash-lite" in response.json()["models"]
    assert "gemini-3.1-flash-lite-image" not in response.json()["models"]
    assert "gemini-3-pro-image" not in response.json()["models"]
    assert "gemini-2.0-flash" not in response.json()["models"]
    assert "gemini-2.0-flash-lite" not in response.json()["models"]
    assert "gemini-2.5-flash-preview-09-2025" not in response.json()["models"]
    assert "gemini-3-pro-preview" not in response.json()["models"]


@pytest.mark.django_db
def test_discovery_filters_do_not_reject_manual_groq_model_identifiers(
    api_client, staff_headers
):
    response = api_client.post(
        reverse("api:ai_provider:list"),
        {
            "provider_type": "groq",
            "api_key": "groq-key",
            "models": [
                {"model_identifier": "whisper-large-v3"},
                {"model_identifier": "future-custom-chat-model"},
            ],
        },
        format="json",
        **staff_headers,
    )

    assert response.status_code == HTTP_201_CREATED
    assert [model["model_identifier"] for model in response.json()["models"]] == [
        "whisper-large-v3",
        "future-custom-chat-model",
    ]


@pytest.mark.django_db
def test_discovery_filters_do_not_reject_manual_google_model_identifiers(
    api_client, staff_headers
):
    response = api_client.post(
        reverse("api:ai_provider:list"),
        {
            "provider_type": "google",
            "api_key": "google-key",
            "models": [
                {"model_identifier": "gemini-2.0-flash"},
                {"model_identifier": "gemini-future-custom-model"},
            ],
        },
        format="json",
        **staff_headers,
    )

    assert response.status_code == HTTP_201_CREATED
    assert [model["model_identifier"] for model in response.json()["models"]] == [
        "gemini-2.0-flash",
        "gemini-future-custom-model",
    ]


@pytest.mark.django_db
def test_model_in_use_error_names_the_model_and_the_features_using_it(
    api_client, staff_headers
):
    provider = AIProviderConfig.objects.create(
        provider_type="openai", api_key="instance-key"
    )
    model = AIProviderModel.objects.create(
        provider_config=provider,
        model_identifier="glm5.2:cloud",
        feature_types=["kuma"],
    )
    api_client.put(
        reverse("api:ai_provider:feature_item", kwargs={"feature_type": "kuma"}),
        {"mode": "model", "model_id": model.id},
        format="json",
        **staff_headers,
    )

    response = api_client.patch(
        reverse("api:ai_provider:model_item", kwargs={"model_id": model.id}),
        {"feature_types": []},
        format="json",
        **staff_headers,
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_AI_PROVIDER_MODEL_IN_USE"
    assert "glm5.2:cloud" in response.json()["detail"]
    assert "kuma" in response.json()["detail"]


@pytest.mark.django_db
def test_bedrock_provider_can_be_created_without_returning_the_secret(
    api_client, staff_headers
):
    response = api_client.post(
        reverse("api:ai_provider:list"),
        {
            "provider_type": "bedrock",
            "api_key": "bedrock-secret-access-key",
            "extra_settings": {
                "region": "eu-central-1",
                "access_key_id": "AKIAIOSFODNN7EXAMPLE",
            },
            "models": [
                {"model_identifier": "eu.anthropic.claude-sonnet-4-5-20250929-v1:0"}
            ],
        },
        format="json",
        **staff_headers,
    )

    assert response.status_code == HTTP_201_CREATED
    assert response.json()["extra_settings"] == {
        "region": "eu-central-1",
        "access_key_id": "AKIAIOSFODNN7EXAMPLE",
    }
    assert "bedrock-secret-access-key" not in response.content.decode()


@pytest.mark.django_db
def test_bedrock_provider_rejects_a_region_that_is_not_an_aws_region(
    api_client, staff_headers
):
    response = api_client.post(
        reverse("api:ai_provider:list"),
        {
            "provider_type": "bedrock",
            "api_key": "bedrock-api-key",
            "extra_settings": {"region": "attacker.example.com"},
            "models": [{"model_identifier": "eu.amazon.nova-pro-v1:0"}],
        },
        format="json",
        **staff_headers,
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert "region" in response.json()["detail"]


@pytest.mark.django_db
def test_bedrock_provider_rejects_an_api_key_with_an_embedded_newline(
    api_client, staff_headers
):
    response = api_client.post(
        reverse("api:ai_provider:list"),
        {
            "provider_type": "bedrock",
            "api_key": "bedrock-secretA\nbedrock-secretB",
            "extra_settings": {"region": "eu-central-1"},
            "models": [{"model_identifier": "eu.amazon.nova-pro-v1:0"}],
        },
        format="json",
        **staff_headers,
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    content = response.content.decode()
    assert "bedrock-secretA" not in content
    assert "bedrock-secretB" not in content
    assert "api_key" in response.json()["detail"]


@pytest.mark.django_db
def test_bedrock_provider_accepts_short_term_api_keys_up_to_4096_characters(
    api_client, staff_headers
):
    # Short-term Bedrock API keys are presigned URLs of about 2,500 characters.
    short_term_key = "bedrock-api-key-" + "a" * 2524
    response = api_client.post(
        reverse("api:ai_provider:list"),
        {
            "provider_type": "bedrock",
            "api_key": short_term_key,
            "extra_settings": {"region": "eu-central-1"},
            "models": [{"model_identifier": "eu.amazon.nova-pro-v1:0"}],
        },
        format="json",
        **staff_headers,
    )
    assert response.status_code == HTTP_201_CREATED
    provider = AIProviderConfig.objects.get(provider_type="bedrock")
    assert provider.api_key == short_term_key

    item_url = reverse("api:ai_provider:item", kwargs={"provider_id": provider.id})
    longest_key = "k" * 4096
    response = api_client.patch(
        item_url, {"api_key": longest_key}, format="json", **staff_headers
    )
    assert response.status_code == HTTP_200_OK
    provider.refresh_from_db()
    assert provider.api_key == longest_key

    response = api_client.patch(
        item_url, {"api_key": "k" * 4097}, format="json", **staff_headers
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    provider.refresh_from_db()
    assert provider.api_key == longest_key
