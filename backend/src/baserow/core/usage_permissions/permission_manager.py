from django.contrib.auth.models import AbstractUser

from baserow.core.feature_flags import FF_USAGE_PERMISSIONS, feature_flag_is_enabled
from baserow.core.models import Workspace
from baserow.core.registries import PermissionManagerType
from baserow.core.usage_permissions.handler import UsagePermissions
from baserow.core.usage_permissions.types import UsagePolicy


class UsagePermissionsPermissionManagerType(PermissionManagerType):
    """Apply delegation constraints without granting access to consumer operations."""

    type = "usage_permissions"

    def actor_is_supported(self, actor):
        return True

    @staticmethod
    def _allows_policy(
        policy: UsagePolicy,
        user: AbstractUser | None,
        workspace: Workspace,
        *,
        role_uids,
        team_members,
    ) -> bool:
        """Evaluate one restriction using the same inputs for single and batch checks."""
        if not policy:
            return True
        if (
            not isinstance(user, AbstractUser)
            or not user.is_authenticated
            or not user.is_active
        ):
            return False
        role = role_uids.get((user.id, workspace.id))
        if role is None:
            return False
        if role == "ADMIN":
            return True
        for entry in policy:
            kind, subject_id = entry["subject_type"], entry["subject_id"]
            if kind == "auth.User" and subject_id == user.id:
                return True
            if kind == "baserow_enterprise.Team" and user.id in team_members.get(
                (workspace.id, subject_id), ()
            ):
                return True
        return False

    def check_multiple_permissions(self, checks, workspace=None, include_trash=False):
        """Deny policy-ineligible associations, leaving ordinary membership checks intact."""
        from baserow.core.exceptions import PermissionDenied
        from baserow.core.integrations.handler import IntegrationHandler
        from baserow.core.integrations.operations import (
            AssociateIntegrationOperationType,
        )
        from baserow.core.integrations.usage_permissions import (
            IntegrationUsagePermissionsHandler,
        )

        supported = [
            check
            for check in checks
            if check.operation_name == AssociateIntegrationOperationType.type
        ]
        if workspace is None or not supported:
            return {}
        integrations = IntegrationUsagePermissionsHandler.get_integrations(
            check.context.id for check in supported
        )
        enabled = feature_flag_is_enabled(FF_USAGE_PERMISSIONS)
        policies = [
            integration.usage_permissions for integration in integrations.values()
        ]
        role_uids = {}
        team_members = {}
        if enabled and any(policies):
            actors = {
                check.actor
                for check in supported
                if isinstance(check.actor, AbstractUser)
            }
            role_uids = UsagePermissions.get_roles(actors, workspace)
            team_members = UsagePermissions.get_team_members(policies)

        result = {}
        for check in supported:
            integration = integrations.get(check.context.id)
            valid = (
                integration is not None
                and integration.application.workspace_id == workspace.id
            )
            if (
                valid
                and enabled
                and IntegrationHandler().is_shared_application(integration.application)
            ):
                valid = self._allows_policy(
                    integration.usage_permissions,
                    check.actor,
                    workspace,
                    role_uids=role_uids,
                    team_members=team_members,
                )
            if not valid:
                result[check] = PermissionDenied(check.actor)
        return result

    def filter_queryset(self, actor, operation_name, queryset, workspace=None):
        """Apply eligibility constraints only; subsequent managers retain base checks."""
        from baserow.core.types import PermissionCheck

        if workspace is None or operation_name != "application.integration.associate":
            return None
        checks = [
            PermissionCheck(actor, operation_name, context) for context in queryset
        ]
        denied = self.check_multiple_permissions(checks, workspace=workspace)
        return (
            queryset.exclude(pk__in=[check.context.pk for check in denied])
            if denied
            else queryset
        )

    def get_permissions_object(self, actor, workspace=None):
        return None
