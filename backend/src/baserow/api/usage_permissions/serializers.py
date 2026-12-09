from typing import Any

from rest_framework import serializers

from baserow.api.mixins import UnknownFieldRaisesExceptionSerializerMixin
from baserow.core.usage_permissions.handler import USAGE_SUBJECT_TYPES
from baserow.core.usage_permissions.types import UsagePolicy


class UsageSubjectSerializer(
    UnknownFieldRaisesExceptionSerializerMixin, serializers.Serializer
):
    subject_type = serializers.ChoiceField(choices=sorted(USAGE_SUBJECT_TYPES))
    subject_id = serializers.IntegerField(min_value=1)
    subject_name = serializers.CharField(read_only=True)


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

    def get_attribute(self, instance):
        if self.read_only and hasattr(instance, "usage_permissions_for_response"):
            return instance.usage_permissions_for_response
        return super().get_attribute(instance)

    def to_representation(self, value: UsagePolicy) -> UsagePolicy:
        """Keep Everyone normalized while formatting already named policy data."""
        return super().to_representation(value) if value else None


class UsageSubjectParamsSerializer(serializers.Serializer):
    search = serializers.CharField(required=False, default="", allow_blank=True)
    page = serializers.IntegerField(required=False, min_value=1)
    size = serializers.IntegerField(required=False, min_value=1, max_value=200)
