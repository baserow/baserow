from typing import Any

from rest_framework import serializers

from baserow.api.mixins import UnknownFieldRaisesExceptionSerializerMixin
from baserow.core.registries import subject_type_registry
from baserow.core.usage_permissions.handler import (
    UsagePermissions,
    get_usage_subject_types,
)
from baserow.core.usage_permissions.types import UsagePolicy


class UsageSubjectSerializer(
    UnknownFieldRaisesExceptionSerializerMixin, serializers.Serializer
):
    subject_type = serializers.ChoiceField(choices=[])
    subject_id = serializers.IntegerField(min_value=1)
    subject_name = serializers.CharField(read_only=True)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Offer the delegate types registered once all apps are ready."""
        super().__init__(*args, **kwargs)
        self.fields["subject_type"].choices = [
            subject_type.type for subject_type in get_usage_subject_types()
        ]


class UsagePermissionsField(serializers.ListField):
    """Null or an empty list allows everyone; nonempty lists restrict usage."""

    def __init__(self, **kwargs: Any) -> None:
        """Configure an optional, bounded list of delegate references."""
        super().__init__(
            child=UsageSubjectSerializer(),
            allow_null=True,
            required=False,
            max_length=1000,
            **kwargs,
        )

    def run_validation(self, data: Any = serializers.empty) -> UsagePolicy:
        """Validate delegate references and normalize an empty list to Everyone."""
        value = super().run_validation(data)
        return None if value == [] else value

    def to_representation(self, value: UsagePolicy) -> UsagePolicy:
        """Format delegate names from the subjects preloaded by response handlers."""
        if not value:
            return None
        if not self.read_only:
            return super().to_representation(value)
        subjects = UsagePermissions.subjects(value, with_cache=True)
        named = []
        for entry in value:
            subject = subjects.get((entry["subject_type"], entry["subject_id"]))
            subject_type = subject_type_registry.registry.get(entry["subject_type"])
            named.append(
                {
                    **entry,
                    "subject_name": subject_type.get_usage_delegate_name(subject)
                    if subject is not None
                    else str(entry["subject_id"]),
                }
            )
        return super().to_representation(named)


class UsageSubjectParamsSerializer(serializers.Serializer):
    application_id = serializers.IntegerField(required=False, min_value=1)
    integration_id = serializers.IntegerField(required=False, min_value=1)
    search = serializers.CharField(required=False, default="", allow_blank=True)
    page = serializers.IntegerField(required=False, min_value=1)
    size = serializers.IntegerField(required=False, min_value=1, max_value=200)
