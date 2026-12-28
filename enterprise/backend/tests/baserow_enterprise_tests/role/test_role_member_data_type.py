from django.db import connection
from django.shortcuts import reverse
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

import pytest
from baserow_enterprise_tests.role.test_role_permission_manager import (
    _populate_test_data,
)

from baserow.core.models import WorkspaceUser
from baserow_enterprise.features import RBAC
from baserow_enterprise.license_types import EnterpriseLicenseType
from baserow_enterprise.role.handler import RoleAssignmentHandler
from baserow_enterprise.role.member_data_types import EnterpriseRolesDataType
from baserow_premium.license.license_types import PremiumLicenseType
from baserow_premium.license.plugin import LicensePlugin
from baserow_premium.plugins import PremiumPlugin


@pytest.fixture(autouse=True)
def enable_enterprise_for_all_tests_here(enable_enterprise):
    pass


@pytest.mark.django_db
@pytest.mark.parametrize(
    "rbac_configured,licensed", [(True, True), (False, True), (True, False)]
)
def test_workspace_users_expose_resolved_roles_without_changing_permissions(
    api_client,
    data_fixture,
    enterprise_data_fixture,
    synced_roles,
    rbac_configured,
    licensed,
):
    """Workspace payloads normalize RBAC aliases but retain basic permissions."""

    admin, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=admin)
    member = data_fixture.create_user_workspace(
        workspace=workspace, permissions="MEMBER"
    )
    viewer = data_fixture.create_user_workspace(
        workspace=workspace, permissions="VIEWER"
    )
    if not licensed:
        enterprise_data_fixture.delete_all_licenses()
    managers = ["core", "role", "basic"] if rbac_configured else ["core", "basic"]

    with override_settings(PERMISSION_MANAGERS=managers):
        response = api_client.get(
            reverse("api:workspaces:list"), HTTP_AUTHORIZATION=f"JWT {token}"
        )

    assert response.status_code == 200
    users = {user["id"]: user for user in response.json()[0]["users"]}
    assert users[member.id]["permissions"] == "MEMBER"
    assert users[member.id]["role_uid"] == (
        "BUILDER" if rbac_configured and licensed else "MEMBER"
    )
    assert users[viewer.id]["permissions"] == "VIEWER"
    assert users[viewer.id]["role_uid"] == "VIEWER"
    assert users[workspace.workspaceuser_set.get(user=admin).id]["role_uid"] == "ADMIN"

    with override_settings(PERMISSION_MANAGERS=managers):
        response = api_client.patch(
            reverse(
                "api:workspaces:users:item", kwargs={"workspace_user_id": member.id}
            ),
            {"permissions": "ADMIN"},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == 200
    assert response.json()["permissions"] == "ADMIN"
    assert response.json()["role_uid"] == "ADMIN"


@pytest.mark.django_db
@pytest.mark.parametrize("licensed", [True, False])
def test_listing_workspaces_queries_do_not_grow_with_workspaces(
    api_client,
    data_fixture,
    enterprise_data_fixture,
    synced_roles,
    settings,
    licensed,
):
    settings.BASEROW_USE_LOCAL_CACHE = False
    if not licensed:
        enterprise_data_fixture.delete_all_licenses()

    def count_queries(workspace_count):
        user, token = data_fixture.create_user_and_token()
        for _ in range(workspace_count):
            data_fixture.create_workspace(user=user)
        headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
        api_client.get(reverse("api:workspaces:list"), **headers)
        with CaptureQueriesContext(connection) as queries:
            response = api_client.get(reverse("api:workspaces:list"), **headers)
        assert len(response.json()) == workspace_count
        return len(queries.captured_queries)

    assert count_queries(5) == count_queries(1)


class OneByOneLicensePlugin(LicensePlugin):
    def __init__(self, license_types):
        super().__init__()
        self.license_types = license_types

    def get_active_instance_wide_license_types(self, user):
        return iter(())

    def get_active_workspace_licenses(self, workspace):
        yield from self.license_types.get(workspace.id, [])


class BulkLicensePlugin(OneByOneLicensePlugin):
    def __init__(self, license_types):
        super().__init__(license_types)
        self.bulk_lookups = 0

    def get_active_workspace_licenses(self, workspace):
        raise AssertionError("The licenses must be looked up in bulk.")

    def get_active_licenses_for_workspaces(self, workspaces):
        self.bulk_lookups += 1
        assert self.bulk_lookups == 1
        return {
            workspace.id: self.license_types[workspace.id]
            for workspace in workspaces
            if workspace.id in self.license_types
        }


@pytest.mark.django_db
@pytest.mark.parametrize("plugin_class", [OneByOneLicensePlugin, BulkLicensePlugin])
def test_listing_workspaces_resolves_roles_by_the_license_of_each_workspace(
    api_client, data_fixture, synced_roles, monkeypatch, plugin_class
):
    user, token = data_fixture.create_user_and_token()
    licensed, unlicensed, without_roles, other_licensed = [
        data_fixture.create_user_workspace(
            workspace=data_fixture.create_workspace(user=user), permissions="MEMBER"
        )
        for _ in range(4)
    ]
    plugin = plugin_class(
        {
            licensed.workspace_id: [EnterpriseLicenseType()],
            without_roles.workspace_id: [PremiumLicenseType()],
            other_licensed.workspace_id: [EnterpriseLicenseType()],
        }
    )
    monkeypatch.setattr(PremiumPlugin, "get_license_plugin", lambda *a, **kw: plugin)

    response = api_client.get(
        reverse("api:workspaces:list"), HTTP_AUTHORIZATION=f"JWT {token}"
    )

    roles = {u["id"]: u["role_uid"] for w in response.json() for u in w["users"]}
    assert roles[licensed.id] == "BUILDER"
    assert roles[unlicensed.id] == "MEMBER"
    assert roles[without_roles.id] == "MEMBER"
    assert roles[other_licensed.id] == "BUILDER"


@pytest.mark.django_db
def test_default_bulk_license_lookup_stops_at_the_first_license_with_the_feature(
    data_fixture,
):
    class StopsAtFirstMatchPlugin(OneByOneLicensePlugin):
        def get_active_workspace_licenses(self, workspace):
            yield from super().get_active_workspace_licenses(workspace)
            raise AssertionError("No license should be looked up after a match.")

    workspace = data_fixture.create_workspace()
    plugin = StopsAtFirstMatchPlugin({workspace.id: [EnterpriseLicenseType()]})

    assert plugin.get_workspace_ids_with_feature(RBAC, [workspace]) == {workspace.id}


@pytest.mark.django_db
@override_settings(
    PERMISSION_MANAGERS=["core", "staff", "member", "basic", "role"],
)
def test_roles_member_data_type(data_fixture, enterprise_data_fixture, synced_roles):
    (
        admin,
        builder,
        editor,
        viewer,
        viewer_plus,
        builder_less,
        no_access,
        workspace_1,
        workspace_2,
        database_1,
        database_2,
        database_3,
        table_1_1,
        table_1_2,
        table_2_1,
        table_2_2,
    ) = _populate_test_data(data_fixture, enterprise_data_fixture)

    users = [admin, builder, editor, viewer, viewer_plus, builder_less, no_access]

    result = EnterpriseRolesDataType().annotate_serialized_workspace_members_data(
        workspace_1,
        [
            {
                "user_id": u.id,
                "permissions": RoleAssignmentHandler()
                .get_current_role_assignment(u, workspace_1)
                .role.uid,
            }
            for u in users
        ],
        admin,
    )
    assert result == [
        {
            "permissions": "ADMIN",
            "role_uid": "ADMIN",
            "user_id": admin.id,
            "highest_role_uid": "ADMIN",
        },
        {
            "permissions": "BUILDER",
            "role_uid": "BUILDER",
            "user_id": builder.id,
            "highest_role_uid": "BUILDER",
        },
        {
            "permissions": "EDITOR",
            "role_uid": "EDITOR",
            "user_id": editor.id,
            "highest_role_uid": "EDITOR",
        },
        {
            "permissions": "VIEWER",
            "role_uid": "VIEWER",
            "user_id": viewer.id,
            "highest_role_uid": "VIEWER",
        },
        {
            "permissions": "VIEWER",
            "role_uid": "VIEWER",
            "user_id": viewer_plus.id,
            "highest_role_uid": "BUILDER",
        },
        {
            "permissions": "BUILDER",
            "role_uid": "BUILDER",
            "user_id": builder_less.id,
            "highest_role_uid": "BUILDER",
        },
        {
            "permissions": "NO_ACCESS",
            "role_uid": "NO_ACCESS",
            "user_id": no_access.id,
            "highest_role_uid": "NO_ACCESS",
        },
    ]

    result = EnterpriseRolesDataType().annotate_serialized_workspace_members_data(
        workspace_2,
        [
            {
                "user_id": u.id,
                "permissions": RoleAssignmentHandler()
                .get_current_role_assignment(u, workspace_2)
                .role.uid,
            }
            for u in users
        ],
        WorkspaceUser.objects.get(permissions="ADMIN", workspace=workspace_2).user,
    )
    assert result == [
        {
            "permissions": "NO_ACCESS",
            "role_uid": "NO_ACCESS",
            "user_id": admin.id,
            "highest_role_uid": "NO_ACCESS",
        },
        {
            "permissions": "NO_ACCESS",
            "role_uid": "NO_ACCESS",
            "user_id": builder.id,
            "highest_role_uid": "BUILDER",
        },
        {
            "permissions": "NO_ACCESS",
            "role_uid": "NO_ACCESS",
            "user_id": editor.id,
            "highest_role_uid": "NO_ACCESS",
        },
        {
            "permissions": "NO_ACCESS",
            "role_uid": "NO_ACCESS",
            "user_id": viewer.id,
            "highest_role_uid": "NO_ACCESS",
        },
        {
            "permissions": "NO_ACCESS",
            "role_uid": "NO_ACCESS",
            "user_id": viewer_plus.id,
            "highest_role_uid": "NO_ACCESS",
        },
        {
            "permissions": "NO_ACCESS",
            "role_uid": "NO_ACCESS",
            "user_id": builder_less.id,
            "highest_role_uid": "NO_ACCESS",
        },
        {
            "permissions": "NO_ACCESS",
            "role_uid": "NO_ACCESS",
            "user_id": no_access.id,
            "highest_role_uid": "NO_ACCESS",
        },
    ]


@pytest.mark.django_db
@override_settings(
    PERMISSION_MANAGERS=["core", "staff", "member", "basic", "role"],
)
def test_roles_member_data_type_doesnt_expose_to_users_without_read_role(
    data_fixture, enterprise_data_fixture, synced_roles
):
    (
        admin,
        builder,
        editor,
        viewer,
        viewer_plus,
        builder_less,
        no_access,
        workspace_1,
        workspace_2,
        database_1,
        database_2,
        database_3,
        table_1_1,
        table_1_2,
        table_2_1,
        table_2_2,
    ) = _populate_test_data(data_fixture, enterprise_data_fixture)

    users = [admin, builder, editor, viewer, viewer_plus, builder_less, no_access]

    serialized_users_pre_annotation = [
        {
            "user_id": u.id,
            "permissions": RoleAssignmentHandler()
            .get_current_role_assignment(u, workspace_1)
            .role.uid,
        }
        for u in users
    ]
    result = EnterpriseRolesDataType().annotate_serialized_workspace_members_data(
        workspace_1,
        list(serialized_users_pre_annotation),
        viewer,
    )
    assert result == serialized_users_pre_annotation
