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
    """Only installed people and team types are offered as delegates."""
    expected = ["auth.User"]
    if "baserow_enterprise.Team" in subject_type_registry.registry:
        expected.append("baserow_enterprise.Team")

    assert [t.type for t in get_usage_subject_types()] == expected

    serializer = UsageSubjectSerializer(
        data={"subject_type": "database.Token", "subject_id": 1}
    )
    assert not serializer.is_valid()
    assert "subject_type" in serializer.errors
    assert list(UsageSubjectSerializer().fields["subject_type"].choices) == expected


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
