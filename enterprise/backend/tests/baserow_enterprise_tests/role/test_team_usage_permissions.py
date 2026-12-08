import pytest
from rest_framework.exceptions import ValidationError

from baserow.core.trash.handler import TrashHandler
from baserow.core.usage_permissions.handler import UsagePermissions


@pytest.mark.django_db
def test_team_usage_tracks_live_membership(enterprise_data_fixture, enable_enterprise):
    fixture = enterprise_data_fixture
    admin = fixture.create_user()
    member = fixture.create_user()
    workspace = fixture.create_workspace(user=admin, members=[member])
    team = fixture.create_team(workspace=workspace)
    policy = [{"subject_type": "baserow_enterprise.Team", "subject_id": team.id}]
    UsagePermissions.validate(policy, workspace)
    assert UsagePermissions.allows(policy, admin, workspace)
    assert not UsagePermissions.allows(policy, member, workspace)
    membership = fixture.create_subject(team=team, subject=member)
    assert UsagePermissions.allows(policy, member, workspace)
    membership.delete()
    assert not UsagePermissions.allows(policy, member, workspace)
    fixture.create_subject(team=team, subject=member)
    assert UsagePermissions.allows(policy, member, workspace)
    TrashHandler.trash(admin, workspace, None, team)
    assert not UsagePermissions.allows(policy, member, workspace)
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

    from baserow.core.identities.usage_permissions import (
        IdentityUsagePermissionsHandler,
    )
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
    assert not UsagePermissions.allows(policy, member, workspace)
    assert UsagePermissions.allows(policy, admin, workspace)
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
