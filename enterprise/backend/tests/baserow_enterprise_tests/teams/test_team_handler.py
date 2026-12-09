from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext

import pytest

from baserow.core.cache import local_cache
from baserow.core.usage_permissions.permission_manager import (
    UsagePermissionsPermissionManagerType,
)
from baserow_enterprise.role.handler import RoleAssignmentHandler
from baserow_enterprise.role.models import Role
from baserow_enterprise.teams.exceptions import (
    TeamNameNotUnique,
    TeamSubjectBadRequest,
    TeamSubjectBulkDoesNotExist,
    TeamSubjectDoesNotExist,
    TeamSubjectNotInGroup,
    TeamSubjectTypeUnsupported,
)
from baserow_enterprise.teams.handler import TeamHandler


@pytest.fixture(autouse=True)
def enable_enterprise_and_roles_for_all_tests_here(enable_enterprise, synced_roles):
    pass


@pytest.mark.django_db
def test_create_team(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    role = Role.objects.get(uid="BUILDER")
    team = TeamHandler().create_team(user, "Engineering", workspace, default_role=role)
    assert team.name == "Engineering"
    assert team.default_role_uid == "BUILDER"


@pytest.mark.django_db
def test_bulk_create_subjects(data_fixture):
    user_a = data_fixture.create_user()
    user_b = data_fixture.create_user()
    user_c = data_fixture.create_user()
    workspace = data_fixture.create_workspace(users=[user_a, user_b, user_c])
    team = TeamHandler().create_team(user_a, "Engineering", workspace)
    subjects = TeamHandler().bulk_create_subjects(
        team,
        [
            {"subject_id": user_a.id, "subject_type": "auth.User"},
            {"subject_id": user_b.id, "subject_type": "auth.User"},
            {"subject_id": user_c.id, "subject_type": "auth.User"},
        ],
    )
    assert len(subjects) == 3


@pytest.mark.django_db
def test_bulk_create_subjects_has_bounded_queries(enterprise_data_fixture):
    query_counts = []
    for member_count in (1, 25):
        team = enterprise_data_fixture.create_team()
        users = [
            enterprise_data_fixture.create_user_workspace(workspace=team.workspace).user
            for _ in range(member_count)
        ]
        identifiers = [
            {"subject_id": user.id, "subject_type": "auth.User"} for user in users
        ]

        with local_cache.context(), CaptureQueriesContext(connection) as queries:
            memberships = TeamHandler().bulk_create_subjects(team, identifiers)

        assert {membership.subject_id for membership in memberships} == {
            user.id for user in users
        }
        query_counts.append(len(queries))

    assert query_counts[1] <= query_counts[0]


@pytest.mark.django_db
def test_bulk_create_subjects_specific_pk(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    team = TeamHandler().create_team(user, "Engineering", workspace)
    subjects = TeamHandler().bulk_create_subjects(
        team,
        [
            {"pk": 5, "subject_id": user.id, "subject_type": "auth.User"},
        ],
    )
    assert len(subjects) == 1
    subject = subjects[0]
    assert subject.id == 5


@pytest.mark.django_db
def test_bulk_create_subjects_raise_on_missing_does_not_exist(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    team = TeamHandler().create_team(user, "Engineering", workspace)
    with pytest.raises(TeamSubjectBulkDoesNotExist) as exc_info:
        TeamHandler().bulk_create_subjects(
            team,
            [
                {"subject_id": user.id, "subject_type": "auth.User"},
                {"subject_id": 100000001, "subject_type": "auth.User"},
            ],
        )
    assert exc_info.value.missing_subjects == [
        {"subject_id": 100000001, "subject_type": "auth.User"}
    ]


@pytest.mark.django_db
def test_bulk_create_subjects_raise_on_missing_not_workspace_member(data_fixture):
    user_a = data_fixture.create_user()
    user_b = data_fixture.create_user()
    user_c = data_fixture.create_user()  # Not a workspace member!
    workspace = data_fixture.create_workspace(users=[user_a, user_b])
    team = TeamHandler().create_team(user_a, "Engineering", workspace)
    with pytest.raises(TeamSubjectBulkDoesNotExist) as exc_info:
        TeamHandler().bulk_create_subjects(
            team,
            [
                {"subject_id": user_a.id, "subject_type": "auth.User"},
                {"subject_id": user_b.id, "subject_type": "auth.User"},
                {"subject_id": user_c.id, "subject_type": "auth.User"},
            ],
        )
    assert exc_info.value.missing_subjects == [
        {"subject_id": user_c.id, "subject_type": "auth.User"}
    ]


@pytest.mark.django_db
def test_create_team_non_unique_name(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    TeamHandler().create_team(user, "Engineering", workspace)
    with pytest.raises(TeamNameNotUnique):
        TeamHandler().create_team(user, "Engineering", workspace)


@pytest.mark.django_db
def test_create_team_with_subjects(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    team = TeamHandler().create_team(
        user,
        "Engineering",
        workspace,
        [{"subject_id": user.id, "subject_type": "auth.User"}],
    )
    subject = team.subjects.all()[0]
    assert subject.subject_id == user.id


@pytest.mark.django_db
def test_list_teams_in_workspace(data_fixture, enterprise_data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    sales = enterprise_data_fixture.create_team(workspace=workspace)
    engineering = enterprise_data_fixture.create_team(workspace=workspace)
    sales_subj = enterprise_data_fixture.create_subject(team=sales, subject=user)
    teams_qs = TeamHandler().list_teams_in_workspace(user, workspace.id).order_by("id")
    assert teams_qs[0].id == sales.id
    assert teams_qs[0].subject_count == 1
    assert teams_qs[0].subject_sample == [
        {
            "team_subject_id": sales_subj.id,
            "subject_id": sales_subj.subject_id,
            "subject_type": sales_subj.subject_type_natural_key,
            "subject_label": user.get_full_name().strip(),
            "user_type": "human",
        }
    ]
    assert teams_qs[1].id == engineering.id
    assert teams_qs[1].subject_count == 0
    assert teams_qs[1].subject_sample == []


@pytest.mark.django_db
def test_update_team(data_fixture, enterprise_data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    role_viewer = Role.objects.get(uid="VIEWER")
    role_builder = Role.objects.get(uid="BUILDER")
    team = TeamHandler().create_team(
        user, "Engineering", workspace, default_role=role_viewer
    )
    assert team.default_role_uid == "VIEWER"
    team = TeamHandler().update_team(user, team, "Sales", default_role=role_builder)
    assert team.name == "Sales"
    assert team.default_role_uid == "BUILDER"


@pytest.mark.django_db
def test_update_team_non_unique_name(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    TeamHandler().create_team(user, "Engineering", workspace)
    team = TeamHandler().create_team(user, "Sales", workspace)
    with pytest.raises(TeamNameNotUnique):
        TeamHandler().update_team(user, team, "Engineering")


@pytest.mark.django_db
def test_update_team_subjects(data_fixture, enterprise_data_fixture):
    user = data_fixture.create_user()
    userb = data_fixture.create_user()
    userc = data_fixture.create_user()
    workspace = data_fixture.create_workspace(users=[user, userb, userc])
    team = enterprise_data_fixture.create_team(workspace=workspace)
    assert team.subjects.count() == 0

    # Add `user`
    team = TeamHandler().update_team(
        user, team, "Sales", [{"subject_id": user.id, "subject_type": "auth.User"}]
    )
    assert team.subject_count == 1

    # Add `userb`
    team = TeamHandler().update_team(
        user,
        team,
        "Sales",
        [
            {"subject_id": user.id, "subject_type": "auth.User"},
            {"subject_id": userb.id, "subject_type": "auth.User"},
        ],
    )
    assert team.subject_count == 2

    # Remove `userb`, add `userc`
    team = TeamHandler().update_team(
        user,
        team,
        "Sales",
        [
            {"subject_id": user.id, "subject_type": "auth.User"},
            {"subject_id": userc.id, "subject_type": "auth.User"},
        ],
    )
    assert team.subject_count == 2

    # Rename only, the members stay
    team = TeamHandler().update_team(user, team, "Marketing")
    assert team.name == "Marketing"
    assert team.subject_count == 2

    # Remove everyone
    team = TeamHandler().update_team(user, team, "Sales", [])
    assert team.subject_count == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "user_type,with_identity",
    [("human", False), ("human", True), ("identity", True)],
)
def test_update_team_removes_all_duplicate_memberships(
    data_fixture, enterprise_data_fixture, user_type, with_identity
):
    """Remove every membership and inherited role without mixing subject types."""
    subject_type = "auth.User"
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin)
    data_fixture.create_user_workspace(
        user=member, workspace=workspace, permissions="NO_ROLE_LOW_PRIORITY"
    )
    team = enterprise_data_fixture.create_team(workspace=workspace)
    handler = TeamHandler()
    role_handler = RoleAssignmentHandler()
    builder = role_handler.get_role_by_uid("BUILDER")
    role_handler.assign_role(team, workspace, builder)
    subject = member
    retained = []
    if with_identity:
        identity = data_fixture.create_identity(
            workspace=workspace,
            name="Identity",
            role_uid="NO_ROLE_LOW_PRIORITY",
        )
        subject = identity if user_type == "identity" else member
        retained_type = "auth.User"
        retained_subject = member if user_type == "identity" else identity
        retained_membership = handler.create_subject(
            admin, {"id": retained_subject.id}, retained_type, team
        )
        retained = [{"subject_id": retained_subject.id, "subject_type": retained_type}]

    for _ in range(2):
        handler.create_subject(admin, {"id": subject.id}, subject_type, team)
    assert builder in role_handler.get_roles_per_scope(workspace, subject)[0][1]

    handler.update_team(admin, team, team.name, subjects=retained, default_role=builder)

    assert list(team.subjects.values_list("id", flat=True)) == (
        [retained_membership.id] if with_identity else []
    )
    assert builder not in role_handler.get_roles_per_scope(workspace, subject)[0][1]


@pytest.mark.django_db
def test_delete_team(data_fixture, enterprise_data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace()
    data_fixture.create_user_workspace(
        workspace=workspace, user=user, permissions="ADMIN"
    )
    team = enterprise_data_fixture.create_team(name="Engineering", workspace=workspace)
    TeamHandler().delete_team(user, team)


@patch(
    "baserow_enterprise.teams.handler.TeamHandler.is_supported_subject_type",
    return_value=False,
)
def test_create_subject_unsupported_type(
    is_supported_subject_type, enterprise_data_fixture
):
    team = enterprise_data_fixture.create_team()
    with pytest.raises(TeamSubjectTypeUnsupported):
        TeamHandler().create_subject(User(), {"pk": 123}, "foo_bar", team)


@pytest.mark.django_db
def test_create_subject_unknown_subject(data_fixture, enterprise_data_fixture):
    user = data_fixture.create_user()
    team = enterprise_data_fixture.create_team()
    assert not User.objects.filter(pk=999999).exists()
    with pytest.raises(TeamSubjectDoesNotExist):
        TeamHandler().create_subject(user, {"pk": 999999}, "auth.User", team)


@pytest.mark.django_db
def test_create_subject_with_unsupported_lookup(data_fixture, enterprise_data_fixture):
    user = data_fixture.create_user()
    team = enterprise_data_fixture.create_team()
    with pytest.raises(TeamSubjectBadRequest):
        TeamHandler().create_subject(user, {"username": "baserow"}, "auth.User", team)


@pytest.mark.django_db
def test_create_identity_subject_with_email_lookup_is_rejected(
    data_fixture, enterprise_data_fixture
):
    user = data_fixture.create_user()
    team = enterprise_data_fixture.create_team()

    identity = data_fixture.create_identity(workspace=team.workspace)
    with pytest.raises(TeamSubjectBadRequest):
        TeamHandler().create_subject(user, {"email": identity.email}, "auth.User", team)


@pytest.mark.django_db
def test_create_subject_from_different_workspace_to_team(
    data_fixture, enterprise_data_fixture
):
    user = data_fixture.create_user()
    data_fixture.create_workspace(user=user)
    team = enterprise_data_fixture.create_team()
    with pytest.raises(TeamSubjectNotInGroup):
        TeamHandler().create_subject(user, {"pk": user.id}, "auth.User", team)


@pytest.mark.django_db
def test_create_subject_by_id(data_fixture, enterprise_data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    team = enterprise_data_fixture.create_team(workspace=workspace)
    subject = TeamHandler().create_subject(user, {"pk": user.id}, "auth.User", team)
    assert subject.team_id == team.id
    assert subject.subject_id == user.id
    assert isinstance(user, subject.subject_type.model_class())


@pytest.mark.django_db
def test_create_subject_by_email(data_fixture, enterprise_data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    team = enterprise_data_fixture.create_team(workspace=workspace)
    subject = TeamHandler().create_subject(
        user, {"email": user.email}, "auth.User", team
    )
    assert subject.team_id == team.id
    assert subject.subject_id == user.id
    assert isinstance(user, subject.subject_type.model_class())


@pytest.mark.django_db
def test_list_subjects_in_team(data_fixture, enterprise_data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    sales = enterprise_data_fixture.create_team(workspace=workspace)
    engineering = enterprise_data_fixture.create_team(workspace=workspace)
    enterprise_data_fixture.create_subject(team=engineering)
    sales_subject_1 = enterprise_data_fixture.create_subject(team=sales)
    sales_subject_2 = enterprise_data_fixture.create_subject(team=sales)
    qs = TeamHandler().list_subjects_in_team(sales.id)
    assert qs.count() == 2
    assert sales_subject_1 in qs
    assert sales_subject_2 in qs


@pytest.mark.django_db
def test_an_identity_joins_a_team_by_id_and_never_by_email(data_fixture):
    admin = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin)
    identity = data_fixture.create_identity(workspace=workspace)
    team = TeamHandler().create_team(admin, "Team", workspace)

    with pytest.raises(TeamSubjectBadRequest):
        TeamHandler().create_subject(
            admin, {"email": identity.email}, "auth.User", team
        )

    membership = TeamHandler().create_subject(
        admin, {"id": identity.id}, "auth.User", team
    )
    assert membership.subject_id == identity.id


@pytest.mark.django_db
@pytest.mark.parametrize("count", [1, 20])
@pytest.mark.parametrize("distinct_teams", [False, True])
def test_usage_policies_batch_team_data(
    enterprise_data_fixture, django_assert_num_queries, count, distinct_teams
):
    """Repeated and distinct team policies use one team and one membership query."""
    from baserow.api.usage_permissions.serializers import UsagePermissionsField
    from baserow.core.usage_permissions.handler import UsagePermissions

    admin = enterprise_data_fixture.create_user()
    member = enterprise_data_fixture.create_user()
    workspace = enterprise_data_fixture.create_workspace(user=admin, members=[member])
    teams = [
        enterprise_data_fixture.create_team(workspace=workspace)
        for _ in range(count if distinct_teams else 1)
    ]
    for team in teams:
        enterprise_data_fixture.create_subject(team=team, subject=member)
    policies = [
        [
            {
                "subject_type": "baserow_enterprise.Team",
                "subject_id": teams[i % len(teams)].id,
            }
        ]
        for i in range(count)
    ]
    field = UsagePermissionsField(read_only=True)
    with local_cache.context(), django_assert_num_queries(3):
        UsagePermissions.prepare_subject_names(policies)
        UsagePermissions.prepare_usage_permissions(policies)
        assert all(
            UsagePermissionsPermissionManagerType._allows_policy(
                policy, member, workspace, with_cache=True
            )
            for policy in policies
        )
        payloads = [
            field.to_representation(UsagePermissions.get_named_policy(policy))
            for policy in policies
        ]
    assert [payload[0]["subject_name"] for payload in payloads] == [
        teams[i % len(teams)].name for i in range(count)
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("cache_enabled", [True, False])
def test_usage_team_data_refreshes_after_mutations(
    enterprise_data_fixture, settings, cache_enabled
):
    """Request-local inputs follow membership writes, team trash and workspace moves."""
    from baserow.api.usage_permissions.serializers import UsagePermissionsField
    from baserow.core.usage_permissions.handler import UsagePermissions

    settings.BASEROW_USE_LOCAL_CACHE = cache_enabled
    admin = enterprise_data_fixture.create_user()
    member = enterprise_data_fixture.create_user()
    workspace = enterprise_data_fixture.create_workspace(user=admin, members=[member])
    other_workspace = enterprise_data_fixture.create_workspace(user=admin)
    identity = enterprise_data_fixture.create_identity(workspace=workspace)
    team = enterprise_data_fixture.create_team(workspace=workspace)
    membership = enterprise_data_fixture.create_subject(team=team, subject=member)
    enterprise_data_fixture.create_subject(team=team, subject=identity)
    policy = [{"subject_type": "baserow_enterprise.Team", "subject_id": team.id}]
    with local_cache.context():
        UsagePermissions.prepare_usage_permissions([policy])
        assert UsagePermissionsPermissionManagerType._allows_policy(
            policy, member, workspace, with_cache=True
        )
        assert not UsagePermissionsPermissionManagerType._allows_policy(
            policy, identity, workspace, with_cache=True
        )
        membership.delete()
        assert not UsagePermissionsPermissionManagerType._allows_policy(
            policy, member, workspace, with_cache=True
        )
        assert not UsagePermissionsPermissionManagerType._allows_policy(
            policy, member, workspace
        )
        TeamHandler().bulk_create_subjects(
            team, [{"subject_id": member.id, "subject_type": "auth.User"}]
        )
        assert UsagePermissionsPermissionManagerType._allows_policy(
            policy, member, workspace, with_cache=True
        )
        team.name = "Updated team"
        team.save()
        assert (
            UsagePermissionsField(read_only=True).to_representation(
                UsagePermissions.get_named_policy(policy)
            )[0]["subject_name"]
            == "Updated team"
        )
        team.workspace = other_workspace
        team.save()
        assert not UsagePermissionsPermissionManagerType._allows_policy(
            policy, member, workspace, with_cache=True
        )
        team.workspace = workspace
        team.trashed = True
        team.save()
        assert not UsagePermissionsPermissionManagerType._allows_policy(
            policy, member, workspace, with_cache=True
        )
        # Direct workspace admins keep their bypass even for an unavailable team.
        assert UsagePermissionsPermissionManagerType._allows_policy(
            policy, admin, workspace, with_cache=True
        )


@pytest.mark.django_db
@pytest.mark.parametrize("count", [1, 20])
@pytest.mark.parametrize("distinct_teams", [False, True])
def test_workspace_integration_lists_batch_teams_and_refresh_next_request(
    enterprise_data_fixture, api_client, count, distinct_teams
):
    """List responses share membership SQL and observe a subsequent revocation."""
    admin = enterprise_data_fixture.create_user()
    member, token = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=admin, members=[member])
    consumer = enterprise_data_fixture.create_builder_application(workspace=workspace)
    shared = enterprise_data_fixture.create_shared_application(workspace=workspace)
    teams = [
        enterprise_data_fixture.create_team(workspace=workspace)
        for _ in range(count if distinct_teams else 1)
    ]
    memberships = [
        enterprise_data_fixture.create_subject(team=team, subject=member)
        for team in teams
    ]
    integrations = [
        enterprise_data_fixture.create_smtp_integration(
            application=shared,
            usage_permissions=[
                {
                    "subject_type": "baserow_enterprise.Team",
                    "subject_id": teams[i % len(teams)].id,
                }
            ],
        )
        for i in range(count)
    ]
    url = f"/api/application/{consumer.id}/workspace-integrations/"
    with CaptureQueriesContext(connection) as queries:
        response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")
    assert response.status_code == 200
    assert len(response.json()["integrations"]) == count
    assert all(item["can_associate"] for item in response.json()["integrations"])
    membership_queries = [
        query
        for query in queries.captured_queries
        if '"baserow_enterprise_teamsubject"."subject_id" IN (SELECT' in query["sql"]
    ]
    assert len(membership_queries) == 1
    for membership in memberships:
        membership.delete()
    denied = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")
    assert denied.status_code == 200
    assert denied.json()["integrations"] == [
        {"id": integration.id, "can_associate": False} for integration in integrations
    ]
