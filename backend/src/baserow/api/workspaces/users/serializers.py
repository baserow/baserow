from django.contrib.auth import get_user_model

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from baserow.api.mixins import UnknownFieldRaisesExceptionSerializerMixin
from baserow.api.two_factor_auth.serializers import TwoFactorAuthSerializer
from baserow.api.user.registries import member_data_registry
from baserow.core.ai_provider.registries import (
    ai_provider_model_feature_type_registry,
)
from baserow.core.ai_provider.resolution import get_ai_provider_state
from baserow.core.generative_ai.registries import generative_ai_model_type_registry
from baserow.core.handler import CoreHandler
from baserow.core.models import WorkspaceUser

User = get_user_model()


class WorkspaceUserSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField(help_text="User defined name.")
    email = serializers.SerializerMethodField(help_text="User email.")
    to_be_deleted = serializers.BooleanField(
        source="user.profile.to_be_deleted",
        help_text="True if user account is pending deletion.",
    )
    two_factor_auth = serializers.SerializerMethodField()
    role_uid = serializers.SerializerMethodField(
        help_text="The resolved workspace role UID; permissions retains its stored value."
    )

    class Meta:
        model = WorkspaceUser
        fields = (
            "id",
            "name",
            "email",
            "workspace",
            "permissions",
            "role_uid",
            "created_on",
            "user_id",
            "to_be_deleted",
            "two_factor_auth",
        )

    @extend_schema_field(OpenApiTypes.STR)
    def get_name(self, object):
        return object.user.first_name

    @extend_schema_field(OpenApiTypes.STR)
    def get_email(self, object):
        return object.user.email

    @extend_schema_field(OpenApiTypes.STR)
    def get_role_uid(self, workspace_user):
        """Expose the resolved role without changing legacy permissions."""

        if "role_uids" in self.context:
            return self.context["role_uids"][workspace_user.id]
        return CoreHandler().get_workspace_user_role_uid(workspace_user)

    def get_two_factor_auth(self, object):
        try:
            provider = object.user.two_factor_auth_provider
        except User.two_factor_auth_provider.RelatedObjectDoesNotExist:
            provider = None

        return TwoFactorAuthSerializer(provider).data


def get_member_data_types_request_serializer():
    """
    Responsible for iterating over all data types registered to `MemberDataRegistry`,
    building a dictionary of `data_type.type` and the data type's serializer field,
    and creating a new serializer with those attributes.

    The resulting serializer will be inherited by
    `ListWorkspaceUsersWithMemberDataSerializer`.
    """

    attrs = {}

    for data_type in member_data_registry.get_all():
        field = data_type.get_request_serializer_field()
        if isinstance(field, serializers.Field):
            attrs[data_type.type] = field
        else:
            for key, field in field.items():
                attrs[key] = field

    class Meta:
        fields = tuple(attrs.keys())

    attrs["Meta"] = Meta

    return type(
        "MemberDataTypeSerializer",
        (UnknownFieldRaisesExceptionSerializerMixin, serializers.Serializer),
        attrs,
    )


def get_list_workspace_user_serializer():
    """
    Returns a list serializer for the `WorkspaceUser` model.

    It's dynamically generated so that we can include fields via the
    `MemberDataRegistry`.
    """

    MemberDataTypeSerializer = get_member_data_types_request_serializer()

    class ListWorkspaceUsersWithMemberDataSerializer(
        MemberDataTypeSerializer, WorkspaceUserSerializer
    ):
        class Meta(WorkspaceUserSerializer.Meta):
            fields = (
                WorkspaceUserSerializer.Meta.fields
                + MemberDataTypeSerializer.Meta.fields
            )

    return ListWorkspaceUsersWithMemberDataSerializer


class WorkspaceUserWorkspaceSerializer(serializers.Serializer):
    """
    This serializers includes relevant fields of the Workspace model, but also
    some WorkspaceUser specific fields related to the workspace user relation.

    Additionally, the list of users are included for each workspace.
    """

    # Workspace fields
    id = serializers.IntegerField(
        source="workspace.id", read_only=True, help_text="Workspace id."
    )
    name = serializers.CharField(
        source="workspace.name", read_only=True, help_text="Workspace name."
    )
    users = WorkspaceUserSerializer(
        many=True,
        source="workspace.workspaceuser_set",
        required=False,
        read_only=True,
        help_text="List of all workspace users.",
    )
    identities = serializers.SerializerMethodField(
        help_text="The identities that can be assigned or mentioned in the workspace."
    )
    identities_count = serializers.SerializerMethodField(
        help_text="The number of identities in the workspace."
    )

    # WorkspaceUser fields
    order = serializers.IntegerField(
        read_only=True,
        help_text="The requesting user's order within the workspace users.",
    )
    permissions = serializers.CharField(
        read_only=True, help_text="The requesting user's permissions for the workspace."
    )
    unread_notifications_count = serializers.IntegerField(
        read_only=True,
        help_text="The number of unread notifications for the requesting user.",
    )
    generative_ai_models_enabled = serializers.SerializerMethodField(
        read_only=True, help_text="Generative AI models available in this workspace."
    )
    ai_features = serializers.SerializerMethodField(read_only=True)

    def get_identities(self, workspace_user):
        """Return the prefetched assignable identities, or query them when absent."""

        workspace = workspace_user.workspace
        memberships = getattr(workspace, "collaborator_identity_memberships", None)
        if memberships is None:
            identities = (
                CoreHandler()
                .get_workspace_collaborators(workspace, include_identities=True)
                .filter(profile__user_type="identity")
            )
        else:
            identities = [membership.user for membership in memberships]
        return [
            {"id": identity.id, "name": identity.first_name, "user_type": "identity"}
            for identity in identities
        ]

    def get_identities_count(self, workspace_user):
        """Return the annotated identity count without issuing another query."""

        return getattr(workspace_user, "workspace_identity_count", 0)

    def _get_ai_provider_state(self, workspace_user):
        """
        Resolve this workspace's AI provider state once for both AI fields.

        ``WorkspacesView`` loads every scope up front and passes them in the
        context; serializing without that would resolve each workspace separately,
        so a scope resolved here is memoized in the same context.

        :param workspace_user: The workspace user being serialized.
        :return: The provider state of the scope.
        """

        states = self.context.setdefault("ai_provider_states", {})
        if workspace_user.workspace_id not in states:
            states[workspace_user.workspace_id] = get_ai_provider_state(
                workspace_user.workspace
            )
        return states[workspace_user.workspace_id]

    def get_generative_ai_models_enabled(self, object):
        return generative_ai_model_type_registry.get_enabled_models_per_type(
            workspace=object.workspace, state=self._get_ai_provider_state(object)
        )

    def get_ai_features(self, object):
        return ai_provider_model_feature_type_registry.get_workspace_availability(
            object.workspace, state=self._get_ai_provider_state(object)
        )


class UpdateWorkspaceUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkspaceUser
        fields = ("permissions",)


class GetWorkspaceUsersViewParamsSerializer(serializers.Serializer):
    search = serializers.CharField(required=False, allow_null=True, default=None)
    sorts = serializers.CharField(required=False, allow_null=True, default=None)
