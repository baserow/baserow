import pytest

from baserow.api.usage_permissions.serializers import (
    UsagePermissionsField,
    UsageSubjectSerializer,
)
from baserow.core.registries import subject_type_registry
from baserow.core.usage_permissions.handler import (
    UsagePermissions,
    get_usage_subject_types,
)


def test_usage_subject_types_come_from_registered_capabilities():
    """Only installed types that support delegation are offered."""
    expected = sorted(
        subject.type
        for subject in subject_type_registry.get_all()
        if subject.can_be_usage_delegate
    )
    assert "auth.User" in expected
    assert [t.type for t in get_usage_subject_types()] == expected

    serializer = UsageSubjectSerializer(
        data={"subject_type": "database.Token", "subject_id": 1}
    )
    assert not serializer.is_valid()
    assert "subject_type" in serializer.errors
    assert list(UsageSubjectSerializer().fields["subject_type"].choices) == expected


@pytest.mark.django_db
def test_uninstalled_delegate_type_preserves_restriction(data_fixture):
    """Removing a plugin must never turn a restricted policy into Everyone."""
    from baserow.core.integrations.service import IntegrationService

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    grant = {"subject_type": "missing.Group", "subject_id": member.id}
    integration = data_fixture.create_smtp_integration(
        application=data_fixture.create_shared_application(workspace=workspace),
        usage_permissions=[grant],
    )

    assert not IntegrationService.can_associate(member, integration)
    assert IntegrationService.can_associate(admin, integration)
    assert UsagePermissionsField(read_only=True).to_representation(
        integration.usage_permissions
    ) == [{**grant, "subject_name": str(member.id)}]
    assert not UsageSubjectSerializer(data=grant).is_valid()


@pytest.mark.django_db
def test_policy_read_back_names_match_subject_options(data_fixture):
    """A saved delegate reads back under the same name the subjects picker shows."""
    workspace = data_fixture.create_workspace()
    named = data_fixture.create_user(first_name="Reader", workspace=workspace)
    nameless = data_fixture.create_user(
        first_name="", email="blank@example.com", workspace=workspace
    )
    policy = [
        {"subject_type": "auth.User", "subject_id": named.id},
        {"subject_type": "auth.User", "subject_id": nameless.id},
    ]

    representation = UsagePermissionsField(read_only=True).to_representation(policy)

    read_back = [entry["subject_name"] for entry in representation]
    assert read_back == ["Reader", "blank@example.com"]
    picker_names = {
        option["subject_id"]: option["subject_name"]
        for option in UsagePermissions.list_subjects(workspace)
    }
    assert read_back == [picker_names[named.id], picker_names[nameless.id]]


@pytest.mark.django_db
def test_registered_delegate_type_resolves_members_in_its_workspace(
    data_fixture, monkeypatch, mocker
):
    """A new delegate type can represent another user without changing the manager."""
    from baserow.core.integrations.service import IntegrationService
    from baserow.core.models import User
    from baserow.core.registries import SubjectType

    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    other = data_fixture.create_workspace(user=admin, members=[member])

    class ProxySubjectType(SubjectType):
        type = "test.Proxy"
        model_class = User
        can_be_usage_delegate = True

        def get_queryset(self, include_trash=False):
            return User.objects.all()

        def are_in_workspace(self, subjects, owner, include_trash=False):
            return [owner == workspace for subject in subjects]

        def get_users_included_in_subject(self, subject):
            return [member]

        def get_serializer(self, model_instance, **kwargs):
            raise NotImplementedError

    proxy = ProxySubjectType()
    monkeypatch.setitem(subject_type_registry.registry, proxy.type, proxy)
    resolve = mocker.spy(proxy, "get_user_ids_included_in_subjects")

    def create(application, kind):
        return data_fixture.create_smtp_integration(
            application=application,
            usage_permissions=[{"subject_type": kind, "subject_id": admin.id}],
        )

    shared = data_fixture.create_shared_application(workspace=workspace)
    delegated = create(shared, proxy.type)
    direct = create(shared, "auth.User")
    foreign = create(
        data_fixture.create_shared_application(workspace=other), proxy.type
    )
    assert IntegrationService.get_association_permissions(
        member, [delegated, direct]
    ) == {delegated.id: True, direct.id: False}
    resolve.assert_called_once_with([admin])
    assert not IntegrationService.can_associate(member, foreign)


@pytest.mark.django_db
def test_usage_roles_refresh_after_membership_changes(
    data_fixture, django_assert_num_queries
):
    """A cached role is invalidated when membership changes in the same request."""
    from baserow.core.cache import local_cache
    from baserow.core.models import WorkspaceUser

    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(members=[member])
    membership = WorkspaceUser.objects.get(workspace=workspace, user=member)
    with local_cache.context():
        assert (
            UsagePermissions.get_roles([member], workspace)[member, workspace.id]
            == "MEMBER"
        )
        with django_assert_num_queries(0):
            assert (
                UsagePermissions.get_roles([member], workspace)[member, workspace.id]
                == "MEMBER"
            )
        membership.permissions = "ADMIN"
        membership.save()
        assert (
            UsagePermissions.get_roles([member], workspace)[member, workspace.id]
            == "ADMIN"
        )
