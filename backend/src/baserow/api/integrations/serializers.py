from django.utils.functional import lazy

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from baserow.api.applications.serializers import (
    PolymorphicApplicationResponseSerializer,
)
from baserow.api.polymorphic import PolymorphicSerializer
from baserow.api.usage_permissions.serializers import UsagePermissionsField
from baserow.core.feature_flags import FF_USAGE_PERMISSIONS, feature_flag_is_enabled
from baserow.core.integrations.models import Integration
from baserow.core.integrations.registries import integration_type_registry
from baserow.core.integrations.service import IntegrationService


class IntegrationAssociationMixin:
    """Check access once, before either serializer can expose the integration type."""

    def to_representation(self, instance: Integration) -> dict:
        """Keep only the reference and eligibility flag when access is denied."""
        user = self.context.get("user")
        if not IntegrationService.can_associate(user, instance):
            return {"id": instance.id, "can_associate": False}
        data = {**super().to_representation(instance), "can_associate": True}
        if user is not None and feature_flag_is_enabled(FF_USAGE_PERMISSIONS):
            data["can_edit"] = IntegrationService.can_edit(user, instance)
        return data


class IntegrationFieldsSerializer(serializers.ModelSerializer):
    """Fields shared by the direct and polymorphic integration responses."""

    edit_permissions = UsagePermissionsField(read_only=True)
    can_edit = serializers.BooleanField(read_only=True, required=False)
    usage_permissions = UsagePermissionsField(read_only=True)
    can_associate = serializers.BooleanField(read_only=True)
    type = serializers.SerializerMethodField(help_text="The type of the integration.")

    @extend_schema_field(OpenApiTypes.STR)
    def get_type(self, instance):
        return integration_type_registry.get_by_model(instance.specific_class).type

    class Meta:
        model = Integration
        fields = (
            "id",
            "application_id",
            "type",
            "name",
            "order",
            "edit_permissions",
            "can_edit",
            "usage_permissions",
            "can_associate",
        )
        extra_kwargs = {
            "id": {"read_only": True},
            "application_id": {"read_only": True},
            "type": {"read_only": True},
            "name": {"read_only": True},
            "order": {"read_only": True, "help_text": "Lowest first."},
        }


class IntegrationSerializer(IntegrationAssociationMixin, IntegrationFieldsSerializer):
    @classmethod
    def for_user(cls, user, integration: Integration):
        """Serialize one typed integration with the caller's association decision."""
        return integration_type_registry.get_serializer(
            integration, cls, context={"user": user}
        )


class PolymorphicIntegrationSerializer(
    IntegrationAssociationMixin, PolymorphicSerializer
):
    """
    Polymorphic serializer for the integrations.
    """

    base_class = IntegrationFieldsSerializer
    registry = integration_type_registry
    request = False


class CreateIntegrationSerializer(serializers.ModelSerializer):
    """
    This serializer allow to set the type of an integration and the integration id
    before which we want to insert the new integration.
    """

    type = serializers.ChoiceField(
        choices=lazy(integration_type_registry.get_types, list)(),
        required=True,
        help_text="The type of the integration.",
    )
    edit_permissions = UsagePermissionsField()
    usage_permissions = UsagePermissionsField()
    before_id = serializers.IntegerField(
        required=False,
        help_text="If provided, creates the integration before the integration with "
        "the given id.",
    )

    class Meta:
        model = Integration
        fields = ("before_id", "type", "name", "usage_permissions", "edit_permissions")


class UpdateIntegrationSerializer(serializers.ModelSerializer):
    edit_permissions = UsagePermissionsField()
    usage_permissions = UsagePermissionsField()
    application_id = serializers.IntegerField(
        required=False,
        help_text="Moves the integration to this application, which can only be the "
        "shared application of its workspace: the integration becomes a workspace "
        "integration, usable by every application of the workspace.",
    )

    class Meta:
        model = Integration
        fields = ("name", "application_id", "usage_permissions", "edit_permissions")
        extra_kwargs = {
            "name": {"required": False},
        }


class MoveIntegrationSerializer(serializers.Serializer):
    before_id = serializers.IntegerField(
        allow_null=True,
        required=False,
        help_text=(
            "If provided, the integration is moved before the integration with this Id. "
            "Otherwise the integration is placed at the end of the page."
        ),
    )


class WorkspaceIntegrationsSerializer(serializers.Serializer):
    shared_application = PolymorphicApplicationResponseSerializer(
        allow_null=True,
        help_text=(
            "The hidden application of the workspace that owns its workspace "
            "integrations, or null when the workspace doesn't have one."
        ),
    )
    integration_types = serializers.ListField(
        child=serializers.CharField(),
        help_text=(
            "The integration types the application can use from the workspace. "
            "The integrations are of these types only."
        ),
    )
    integrations = PolymorphicIntegrationSerializer(
        many=True,
        help_text="The workspace integrations the application can use.",
    )
