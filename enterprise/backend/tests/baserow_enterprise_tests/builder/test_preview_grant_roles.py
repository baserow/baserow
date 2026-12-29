from django.test.utils import override_settings
from django.urls import reverse

import pytest
from rest_framework.status import HTTP_200_OK, HTTP_401_UNAUTHORIZED

from baserow_enterprise.role.handler import RoleAssignmentHandler
from baserow_enterprise.role.models import Role


@pytest.mark.django_db
@override_settings(DEBUG=True)
@pytest.mark.parametrize(
    "role_uid,status_code",
    [
        ("BUILDER", HTTP_200_OK),
        ("EDITOR", HTTP_401_UNAUTHORIZED),
        ("VIEWER", HTTP_401_UNAUTHORIZED),
        ("NO_ACCESS", HTTP_401_UNAUTHORIZED),
    ],
)
def test_only_roles_that_can_update_the_builder_can_preview_it(
    api_client, enterprise_data_fixture, synced_roles, role_uid, status_code
):
    enterprise_data_fixture.enable_enterprise()
    admin = enterprise_data_fixture.create_user()
    member, token = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=admin, members=[member])
    builder = enterprise_data_fixture.create_builder_application(workspace=workspace)
    RoleAssignmentHandler().assign_role(
        member, workspace, role=Role.objects.get(uid=role_uid), scope=workspace
    )

    response = api_client.post(
        reverse("api:builder:preview:grant", kwargs={"builder_id": builder.id}),
        {"path": "/"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == status_code
