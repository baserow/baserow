import pytest
from rest_framework.exceptions import ValidationError

from baserow.core.identities.usage_permissions import IdentityUsagePermissionsHandler
from baserow.core.integrations.service import IntegrationService
from baserow.core.trash.handler import TrashHandler
from baserow.core.usage_permissions.handler import UsagePermissions


def association_allowed(owner, user):
    from baserow.core.handler import CoreHandler
    from baserow.core.identities.handler import IdentityHandler
    from baserow.core.integrations.models import Integration

    if isinstance(owner, Integration):
        return IntegrationService.get_association_permissions(user, [owner])[owner.id]
    membership = IdentityHandler.get_workspace_user(owner)
    return CoreHandler().check_permissions(
        user,
        "identity.associate",
        workspace=membership.workspace,
        context=membership,
        raise_permission_exceptions=False,
    )


@pytest.mark.django_db
def test_team_usage_tracks_live_membership(enterprise_data_fixture, enable_enterprise):
    """Membership changes and team deletion take effect on the next check."""
    fixture = enterprise_data_fixture
    admin = fixture.create_user()
    member = fixture.create_user()
    workspace = fixture.create_workspace(user=admin, members=[member])
    team = fixture.create_team(workspace=workspace)
    policy = [{"subject_type": "baserow_enterprise.Team", "subject_id": team.id}]
    UsagePermissions.validate(policy, workspace)
    owner = fixture.create_identity(workspace=workspace)
    IdentityUsagePermissionsHandler.set(owner, policy)
    assert association_allowed(owner, admin)
    assert not association_allowed(owner, member)
    membership = fixture.create_subject(team=team, subject=member)
    assert association_allowed(owner, member)
    membership.delete()
    assert not association_allowed(owner, member)
    fixture.create_subject(team=team, subject=member)
    assert association_allowed(owner, member)
    TrashHandler.trash(admin, workspace, None, team)
    assert not association_allowed(owner, member)
    with pytest.raises(ValidationError):
        UsagePermissions.validate(policy, workspace)


@pytest.mark.django_db
def test_usage_rejects_teams_from_another_workspace(enterprise_data_fixture):
    fixture = enterprise_data_fixture
    workspace = fixture.create_workspace()
    team = fixture.create_team()
    with pytest.raises(ValidationError):
        UsagePermissions.validate(
            [{"subject_type": "baserow_enterprise.Team", "subject_id": team.id}],
            workspace,
        )


@pytest.mark.django_db
@pytest.mark.parametrize("resource", ["identity", "integration"])
def test_metadata_updates_preserve_deleted_team_restrictions(
    enterprise_data_fixture, enable_enterprise, api_client, resource
):
    """A deleted team remains an explicit restriction, while new references validate."""
    from django.urls import reverse

    from baserow.core.integrations.usage_permissions import (
        IntegrationUsagePermissionsHandler,
    )

    fixture = enterprise_data_fixture
    admin, token = fixture.create_user_and_token()
    member = fixture.create_user()
    workspace = fixture.create_workspace(user=admin, members=[member])
    team = fixture.create_team(workspace=workspace)
    policy = [{"subject_type": "baserow_enterprise.Team", "subject_id": team.id}]
    if resource == "identity":
        owner = fixture.create_identity(workspace=workspace)
        handler = IdentityUsagePermissionsHandler
        url = reverse("api:identities:item", kwargs={"identity_id": owner.id})
    else:
        owner = fixture.create_smtp_integration(
            application=fixture.create_shared_application(workspace=workspace)
        )
        handler = IntegrationUsagePermissionsHandler
        url = reverse("api:integrations:item", kwargs={"integration_id": owner.id})
    handler.set(owner, policy)
    team.delete()
    response = api_client.patch(
        url,
        {"name": "Renamed", "usage_permissions": policy},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == 200, response.json()
    assert response.json()["usage_permissions"] == [
        {**policy[0], "subject_name": str(policy[0]["subject_id"])}
    ]
    owner.refresh_from_db()
    assert handler.get(owner) == policy
    assert not association_allowed(owner, member)
    assert association_allowed(owner, admin)
    with pytest.raises(ValidationError):
        UsagePermissions.validate(policy, workspace)
    outside_team = fixture.create_team()
    response = api_client.patch(
        url,
        {
            "usage_permissions": [
                *policy,
                {
                    "subject_type": "baserow_enterprise.Team",
                    "subject_id": outside_team.id,
                },
            ]
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == 400
    owner.refresh_from_db()
    assert handler.get(owner) == policy


@pytest.mark.django_db
def test_handler_bulk_subject_cache_keeps_typed_id_collisions_separate(
    enterprise_data_fixture, django_assert_num_queries
):
    """Different subject types may share the same primary key in the cache."""
    from baserow.core.cache import local_cache
    from baserow.core.handler import CoreHandler

    fixture = enterprise_data_fixture
    user = fixture.create_user()
    team = fixture.create_team(id=user.id)
    user_ref = ("auth.User", user.id)
    team_ref = ("baserow_enterprise.Team", team.id)
    with local_cache.context():
        with django_assert_num_queries(2):
            subjects = CoreHandler().get_subjects([user_ref, team_ref])
        assert subjects[user_ref] == user
        assert subjects[team_ref] == team
        with django_assert_num_queries(0):
            assert CoreHandler().get_subjects([team_ref, user_ref]) == subjects


@pytest.mark.django_db
def test_association_eligibility_preserves_app_only_consumer_access(
    enterprise_data_fixture, enable_enterprise, synced_roles
):
    """A shared integration grant preserves the scope of the application role."""
    from baserow.core.exceptions import PermissionException
    from baserow.core.handler import CoreHandler
    from baserow.core.integrations.models import Integration
    from baserow.core.integrations.operations import AssociateIntegrationOperationType
    from baserow.core.integrations.service import IntegrationService
    from baserow.core.integrations.usage_permissions import (
        IntegrationUsagePermissionsHandler,
    )
    from baserow_enterprise.role.handler import RoleAssignmentHandler
    from baserow_enterprise.role.models import Role

    fixture = enterprise_data_fixture
    admin = fixture.create_user()
    actor = fixture.create_user()
    workspace = fixture.create_workspace(user=admin, members=[actor])
    consumer = fixture.create_builder_application(workspace=workspace)
    unavailable_consumer = fixture.create_builder_application(workspace=workspace)
    shared = fixture.create_shared_application(workspace=workspace)
    integration = fixture.create_smtp_integration(application=shared)
    roles = RoleAssignmentHandler()
    roles.assign_role(
        actor, workspace, role=Role.objects.get(uid="NO_ROLE_LOW_PRIORITY")
    )
    roles.assign_role(
        actor,
        workspace,
        role=Role.objects.get(uid="BUILDER"),
        scope=consumer.application_ptr,
    )

    def visible_ids():
        """List shared integrations eligible for association by this actor."""
        return list(
            CoreHandler()
            .filter_queryset(
                actor,
                AssociateIntegrationOperationType.type,
                Integration.objects.filter(application=shared),
                workspace,
            )
            .values_list("id", flat=True)
        )

    assert visible_ids() == [integration.id]
    service = IntegrationService()
    service.check_can_use_integration(actor, integration, consumer)
    with pytest.raises(PermissionException):
        service.check_can_use_integration(actor, integration, unavailable_consumer)
    IntegrationUsagePermissionsHandler.set(
        integration, [{"subject_type": "auth.User", "subject_id": admin.id}]
    )
    with pytest.raises(PermissionException):
        service.check_can_use_integration(actor, integration, consumer)
    assert visible_ids() == []
    other = fixture.create_smtp_integration(application=shared)
    assert visible_ids() == [other.id]


@pytest.mark.django_db
def test_editor_can_keep_access_through_a_team(
    enterprise_data_fixture, enable_enterprise
):
    """An indirect grant counts for self-exclusion and follows membership changes."""
    from baserow.core.integrations.exceptions import IntegrationEditorSelfExclusion

    fixture = enterprise_data_fixture
    admin = fixture.create_user()
    member = fixture.create_user()
    workspace = fixture.create_workspace(user=admin, members=[member])
    team = fixture.create_team(workspace=workspace)
    app = fixture.create_builder_application(workspace=workspace)
    item = fixture.create_smtp_integration(
        application=app,
        usage_permissions=[{"subject_type": "auth.User", "subject_id": admin.id}],
    )
    policy = [{"subject_type": "baserow_enterprise.Team", "subject_id": team.id}]
    service = IntegrationService()
    with pytest.raises(IntegrationEditorSelfExclusion):
        service.update_integration(member, item, edit_permissions=policy)
    membership = fixture.create_subject(team=team, subject=member)
    service.update_integration(member, item, edit_permissions=policy)
    assert service.can_edit(member, item)
    assert association_allowed(item, member)
    membership.delete()
    assert not service.can_edit(member, item)
    assert not association_allowed(item, member)


@pytest.mark.django_db
def test_explicit_editor_still_requires_role_access(
    enterprise_data_fixture, enable_enterprise, synced_roles
):
    """A policy entry cannot grant a missing application role."""
    from baserow_enterprise.role.handler import RoleAssignmentHandler
    from baserow_enterprise.role.models import Role

    fixture = enterprise_data_fixture
    admin = fixture.create_user()
    member = fixture.create_user()
    workspace = fixture.create_workspace(user=admin, members=[member])
    app = fixture.create_builder_application(workspace=workspace)
    item = fixture.create_smtp_integration(
        application=app,
        usage_permissions=[{"subject_type": "auth.User", "subject_id": admin.id}],
        edit_permissions=[{"subject_type": "auth.User", "subject_id": member.id}],
    )
    roles = RoleAssignmentHandler()
    roles.assign_role(
        member, workspace, role=Role.objects.get(uid="NO_ROLE_LOW_PRIORITY")
    )
    assert not IntegrationService.can_edit(member, item)
    assert not association_allowed(item, member)
    roles.assign_role(
        member,
        workspace,
        role=Role.objects.get(uid="BUILDER"),
        scope=app.application_ptr,
    )
    assert IntegrationService.can_edit(member, item)
    assert association_allowed(item, member)
