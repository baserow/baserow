from baserow.api.usage_permissions.serializers import UsageSubjectSerializer
from baserow.core.registries import subject_type_registry
from baserow.core.usage_permissions.handler import get_usage_subject_types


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
