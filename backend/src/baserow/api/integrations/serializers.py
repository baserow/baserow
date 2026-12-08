from django.utils.functional import cached_property, lazy

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from baserow.api.applications.serializers import (
    PolymorphicApplicationResponseSerializer,
)
from baserow.api.polymorphic import PolymorphicSerializer
from baserow.api.usage_permissions.serializers import UsagePermissionsField
from baserow.core.integrations.models import Integration
from baserow.core.integrations.registries import integration_type_registry
from baserow.core.integrations.usage_permissions import (
    IntegrationUsagePermissionsHandler,
)


class IntegrationSerializer(serializers.ModelSerializer):
    """
    Basic integration serializer mostly for returned values.
    """

    usage_permissions = UsagePermissionsField(read_only=True)
    can_associate = serializers.SerializerMethodField()

    @cached_property
    def _association_permissions(self) -> dict[int, bool]:
        return {}

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_can_associate(self, instance: Integration) -> bool:
        """Reuse the serializer's decision for minimization and field rendering."""
        if instance.id not in self._association_permissions:
            user = self.context.get("user")
            self._association_permissions[instance.id] = (
                user is not None
                and IntegrationUsagePermissionsHandler.allows_association(
                    instance, user, with_cache=True
                )
            )
        return self._association_permissions[instance.id]

    def to_representation(self, instance: Integration) -> dict:
        """Minimize selector references and omit actor-specific realtime fields."""
        if "user" in self.context and not self.get_can_associate(instance):
            return {"id": instance.id, "can_associate": False}
        data = super().to_representation(instance)
        if "user" not in self.context:
            data.pop("can_associate", None)
        return data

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


class PolymorphicIntegrationSerializer(PolymorphicSerializer):
    """
    Polymorphic serializer for the integrations.
    """

    base_class = IntegrationSerializer
    registry = integration_type_registry
    request = False

    def to_representation(self, instance: Integration) -> dict:
        data = super().to_representation(instance)
        if data.get("can_associate") is False:
            return {"id": data["id"], "can_associate": False}
        return data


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
    usage_permissions = UsagePermissionsField()
    before_id = serializers.IntegerField(
        required=False,
        help_text="If provided, creates the integration before the integration with "
        "the given id.",
    )

    class Meta:
        model = Integration
        fields = ("before_id", "type", "name", "usage_permissions")


class UpdateIntegrationSerializer(serializers.ModelSerializer):
    usage_permissions = UsagePermissionsField()
    application_id = serializers.IntegerField(
        required=False,
        help_text="Moves the integration to this application, which can only be the "
        "shared application of its workspace: the integration becomes a workspace "
        "integration, usable by every application of the workspace.",
    )

    class Meta:
        model = Integration
        fields = ("name", "application_id", "usage_permissions")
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
