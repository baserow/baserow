import inspect
from typing import NamedTuple

from django.db.models import Prefetch

import pytest

from baserow.core.models import User, UserProfile, Workspace, WorkspaceUser
from baserow.core.registries import subject_type_registry
from baserow.core.subjects import (
    HumanSubjectType,
    IdentitySubjectType,
    UserSubjectType,
)
from baserow.core.usage_permissions.handler import UsagePermissions


@pytest.mark.django_db
def test_user_subject_type_is_in_workspace(data_fixture):
    workspace = data_fixture.create_workspace()
    user_not_in_workspace = data_fixture.create_user()
    user_in_workspace = data_fixture.create_user(workspace=workspace)
    inactive_user = data_fixture.create_user(workspace=workspace, is_active=False)
    to_be_deleted_user = data_fixture.create_user(
        workspace=workspace, to_be_deleted=True
    )

    class FakeUser(NamedTuple):
        id: int

    fake_user = FakeUser(9999999)

    specific_type = subject_type_registry.get_specific_type(user_in_workspace)
    assert specific_type.is_interactive_user
    assert UserSubjectType().is_in_workspace(user_not_in_workspace, workspace) is False
    assert UserSubjectType().is_in_workspace(user_in_workspace, workspace) is True
    assert UserSubjectType().is_in_workspace(fake_user, workspace) is False
    assert UserSubjectType().is_in_workspace(inactive_user, workspace) is False
    assert UserSubjectType().is_in_workspace(to_be_deleted_user, workspace) is False

    assert UserSubjectType().are_in_workspace(
        [
            user_not_in_workspace,
            user_in_workspace,
            fake_user,
            inactive_user,
            to_be_deleted_user,
        ],
        workspace,
    ) == [False, True, False, False, False]


@pytest.mark.django_db
def test_user_subject_type_uses_prefetched_workspace_memberships(
    data_fixture, django_assert_num_queries
):
    workspace = data_fixture.create_workspace()
    member = data_fixture.create_user(workspace=workspace)
    inactive_member = data_fixture.create_user(workspace=workspace, is_active=False)
    deleted_member = data_fixture.create_user(workspace=workspace, to_be_deleted=True)
    workspace = Workspace.objects.prefetch_related("workspaceuser_set").get(
        id=workspace.id
    )
    users_by_id = User.objects.select_related("profile").in_bulk(
        [member.id, inactive_member.id, deleted_member.id]
    )
    subjects = [
        users_by_id[member.id],
        users_by_id[inactive_member.id],
        users_by_id[deleted_member.id],
    ]

    with django_assert_num_queries(0):
        assert UserSubjectType().are_in_workspace(subjects, workspace) == [
            True,
            False,
            False,
        ]


@pytest.mark.django_db
def test_user_subject_type_never_answers_for_an_identity_from_the_prefetch(
    data_fixture, django_assert_num_queries
):
    workspace = data_fixture.create_workspace()
    member = data_fixture.create_user(workspace=workspace)
    identity = data_fixture.create_identity(workspace=workspace)
    workspace = Workspace.objects.prefetch_related("workspaceuser_set").get(
        id=workspace.id
    )
    subjects = [member, identity]

    with django_assert_num_queries(1):
        assert UserSubjectType().are_in_workspace(subjects, workspace) == [True, True]

    WorkspaceUser.objects.filter(workspace=workspace, user=member).delete()
    UserProfile.objects.filter(user_id=identity.id).update(to_be_deleted=True)

    with django_assert_num_queries(1):
        assert UserSubjectType().are_in_workspace(subjects, workspace) == [True, False]


@pytest.mark.django_db
def test_user_subject_type_checks_members_missing_from_prefetch(
    data_fixture, django_assert_num_queries
):
    workspace = data_fixture.create_workspace()
    workspace = Workspace.objects.prefetch_related("workspaceuser_set").get(
        id=workspace.id
    )
    member = data_fixture.create_user(workspace=workspace)
    non_member = data_fixture.create_user()

    # Missing subjects are verified together because the prefetch cache might be
    # stale, regardless of how many subjects are missing.
    with django_assert_num_queries(1):
        assert UserSubjectType().are_in_workspace([member, non_member], workspace) == [
            True,
            False,
        ]


@pytest.mark.django_db
def test_user_subject_get_users_included_in_subject(data_fixture):
    user = data_fixture.create_user()
    assert UserSubjectType().get_users_included_in_subject(user) == [user]


@pytest.mark.django_db
def test_user_subject_type_can_include_trashed_workspace_membership(data_fixture):
    workspace = data_fixture.create_workspace()
    user = data_fixture.create_user(workspace=workspace)
    workspace.trashed = True
    workspace.save(update_fields=("trashed",))

    subject_type = UserSubjectType()

    assert not subject_type.is_in_workspace(user, workspace)
    assert subject_type.is_in_workspace(user, workspace, include_trash=True)


@pytest.mark.parametrize("specific_type", [HumanSubjectType, IdentitySubjectType])
def test_specific_user_subject_types_override_every_forwarded_method(specific_type):
    forwarded = [
        name
        for name, method in vars(UserSubjectType).items()
        if callable(method)
        and name != "_ask_specific_types"
        and "_specific_type" in inspect.getsource(method)
    ]

    # A forwarded method that is not overridden would call itself forever.
    assert forwarded
    assert [name for name in forwarded if name not in vars(specific_type)] == []


@pytest.mark.django_db
def test_user_subject_type_get_workspace_role_uids_uses_prefetched_memberships(
    data_fixture, django_assert_num_queries
):
    workspace = data_fixture.create_workspace()
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    data_fixture.create_user_workspace(
        workspace=workspace, user=admin, permissions="ADMIN"
    )
    data_fixture.create_user_workspace(
        workspace=workspace, user=member, permissions="MEMBER"
    )
    workspace = Workspace.objects.prefetch_related("workspaceuser_set").get(
        id=workspace.id
    )

    with django_assert_num_queries(0):
        assert UserSubjectType().get_workspace_role_uids(
            [admin, member], workspace
        ) == {admin.id: "ADMIN", member.id: "MEMBER"}


@pytest.mark.django_db
def test_user_subject_type_get_workspace_role_uids_queries_missing_from_prefetch(
    data_fixture, django_assert_num_queries
):
    workspace = data_fixture.create_workspace()
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    non_member = data_fixture.create_user()
    data_fixture.create_user_workspace(
        workspace=workspace, user=admin, permissions="ADMIN"
    )
    data_fixture.create_user_workspace(
        workspace=workspace, user=member, permissions="MEMBER"
    )
    # A prefetch filtered on one user, like a listing of that user's workspaces does.
    workspace = Workspace.objects.prefetch_related(
        Prefetch("workspaceuser_set", queryset=WorkspaceUser.objects.filter(user=admin))
    ).get(id=workspace.id)

    with django_assert_num_queries(1):
        assert UserSubjectType().get_workspace_role_uids(
            [admin, member, non_member], workspace
        ) == {admin.id: "ADMIN", member.id: "MEMBER"}


@pytest.mark.django_db
def test_user_subject_type_get_workspace_role_uids_skips_trashed_users_in_prefetch(
    data_fixture,
):
    workspace = data_fixture.create_workspace()
    admin = data_fixture.create_user()
    trashed = data_fixture.create_user()
    data_fixture.create_user_workspace(
        workspace=workspace, user=admin, permissions="ADMIN"
    )
    data_fixture.create_user_workspace(
        workspace=workspace, user=trashed, permissions="MEMBER"
    )
    UserProfile.objects.filter(user=trashed).update(trashed=True)
    trashed.refresh_from_db()
    workspace = Workspace.objects.prefetch_related("workspaceuser_set").get(
        id=workspace.id
    )

    assert UserSubjectType().get_workspace_role_uids([admin, trashed], workspace) == {
        admin.id: "ADMIN"
    }


@pytest.mark.django_db
def test_user_subject_type_get_workspace_role_uids_ignores_prefetch_with_trash(
    data_fixture, django_assert_num_queries
):
    workspace = data_fixture.create_workspace()
    admin = data_fixture.create_user()
    data_fixture.create_user_workspace(
        workspace=workspace, user=admin, permissions="ADMIN"
    )
    workspace = Workspace.objects.prefetch_related("workspaceuser_set").get(
        id=workspace.id
    )
    workspace.trashed = True
    workspace.save(update_fields=("trashed",))

    with django_assert_num_queries(1):
        assert UserSubjectType().get_workspace_role_uids(
            [admin], workspace, include_trash=True
        ) == {admin.id: "ADMIN"}


@pytest.mark.django_db
def test_human_options_exclude_identities_without_changing_generic_options(
    data_fixture,
):
    """Human selection stays narrow while generic and historical options retain identities."""
    person = data_fixture.create_user(first_name="Reader")
    workspace = data_fixture.create_workspace(user=person)
    identity = data_fixture.create_identity(workspace=workspace, name="Reader identity")
    inactive = data_fixture.create_user(workspace=workspace, is_active=False)
    scheduled = data_fixture.create_user(workspace=workspace, to_be_deleted=True)
    data_fixture.create_user()

    generic = UserSubjectType()
    humans = generic.get_human_subject_type()
    assert set(
        generic.get_options_queryset(workspace).values_list("subject_id", flat=True)
    ) == {person.id, identity.id}
    assert list(
        humans.get_options_queryset(workspace).values_list("subject_id", flat=True)
    ) == [person.id]
    assert set(
        humans.get_historical_options_queryset(workspace).values_list(
            "subject_id", flat=True
        )
    ) == {person.id, inactive.id, scheduled.id}
    assert identity.id in generic.get_historical_options_queryset(
        workspace
    ).values_list("subject_id", flat=True)


@pytest.mark.django_db
@pytest.mark.parametrize("search", ["Reader", "reader@example.com", "missing"])
def test_usage_options_combine_humans_and_teams_lazily(
    data_fixture, django_assert_num_queries, search
):
    """The subject types supply filtered options with shared search and ordering."""
    team_type = subject_type_registry.registry.get("baserow_enterprise.Team")
    if team_type is None:
        pytest.skip("Teams are not installed.")
    person = data_fixture.create_user(first_name="Reader", email="reader@example.com")
    workspace = data_fixture.create_workspace(user=person)
    data_fixture.create_identity(workspace=workspace, name="Reader")
    team = team_type.model_class.objects.create(workspace=workspace, name="Reader")
    team_type.model_class.objects.create(
        workspace=data_fixture.create_workspace(), name="Reader"
    )

    with django_assert_num_queries(0):
        options = UsagePermissions.list_subjects(workspace, search=search)
    with django_assert_num_queries(1):
        rows = list(options)
    expected = []
    if search != "missing":
        expected.append(
            {
                "subject_type": "auth.User",
                "subject_id": person.id,
                "subject_name": "Reader",
            }
        )
    if search == "Reader":
        expected.append(
            {
                "subject_type": team_type.type,
                "subject_id": team.id,
                "subject_name": "Reader",
            }
        )
    assert rows == expected
