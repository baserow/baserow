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
