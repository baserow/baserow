from baserow.core.feature_flags import FF_USAGE_PERMISSIONS, feature_flag_is_enabled
from baserow.core.identities.operations import AssociateIdentityOperationType
from baserow.core.integrations.operations import (
    AssociateIntegrationOperationType,
    DeleteIntegrationOperationType,
    DeleteWorkspaceIntegrationOperationType,
    RestoreIntegrationOperationType,
    RestoreWorkspaceIntegrationOperationType,
    UpdateIntegrationOperationType,
    UpdateWorkspaceIntegrationOperationType,
)
from baserow.core.models import User, Workspace
from baserow.core.registries import PermissionManagerType
from baserow.core.usage_permissions.handler import UsagePermissions
from baserow.core.usage_permissions.types import UsagePolicy


class UsagePermissionsPermissionManagerType(PermissionManagerType):
    """Apply delegation constraints without granting access to consumer operations."""

    type = "usage_permissions"

    def actor_is_supported(self, actor):
        """Include every actor so open policies cannot bypass membership checks."""
        return True

    @staticmethod
    def _allows_policy(
        policy: UsagePolicy,
        user: User,
        workspace: Workspace,
        *,
        role_uids,
        delegate_members,
    ) -> bool:
        """Evaluate one restriction using the same inputs for single and batch checks."""
        if not policy:
            return True
        if not user.is_authenticated or not user.is_active:
            return False
        role = role_uids.get((user, workspace.id))
        if role is None:
            return False
        if role == "ADMIN":
            return True
        return any(
            user.id
            in delegate_members.get(
                (workspace.id, entry["subject_type"], entry["subject_id"]), ()
            )
            for entry in policy
        )

    association_operations = {
        AssociateIntegrationOperationType.type,
        AssociateIdentityOperationType.type,
    }

    edit_operations = {
        UpdateIntegrationOperationType.type,
        DeleteIntegrationOperationType.type,
        UpdateWorkspaceIntegrationOperationType.type,
        DeleteWorkspaceIntegrationOperationType.type,
        RestoreIntegrationOperationType.type,
        RestoreWorkspaceIntegrationOperationType.type,
    }

    @classmethod
    def allows_edit_policy(
        cls, user: User, workspace: Workspace, policy: UsagePolicy
    ) -> bool:
        """Check the proposed editors, including indirect grants, before saving."""
        return cls._allows_policy(
            policy,
            user,
            workspace,
            role_uids=UsagePermissions.get_roles({user}, workspace),
            delegate_members=UsagePermissions.get_delegate_members(
                [policy], workspace, {user}
            ),
        )

    def _check_identities(self, checks, integrations, workspace, enabled):
        """Check both direct identity associations and bindings used by integrations.

        A binding can belong to a different workspace. Resolve its membership and
        delegates there before checking the integration's own access policy.
        """
        from baserow.core.identities.usage_permissions import (
            IdentityUsagePermissionsHandler,
        )
        from baserow.core.integrations.handler import IntegrationHandler
        from baserow.core.user.identity import is_identity

        association_ids = {
            check.context.id
            for check in checks
            if check.operation_name == AssociateIntegrationOperationType.type
        }
        subjects = IntegrationHandler.get_usage_subjects(
            [integrations[pk] for pk in association_ids if pk in integrations]
        )
        identities = {}
        for check in checks:
            if check.operation_name == AssociateIdentityOperationType.type:
                identities[check] = check.context.user_id
            elif check.operation_name == AssociateIntegrationOperationType.type:
                subject = subjects.get(check.context.id)
                if is_identity(subject):
                    identities[check] = subject.id

        if not identities:
            return {}

        memberships = IdentityUsagePermissionsHandler.get_memberships(
            identities.values()
        )
        actors = {check.actor for check in identities if isinstance(check.actor, User)}
        role_uids = {}
        delegate_members = {}
        if enabled:
            policies_by_workspace = {}
            for rows in memberships.values():
                for row in rows:
                    policy = IdentityUsagePermissionsHandler.get(row.user)
                    if policy:
                        policies_by_workspace.setdefault(row.workspace, []).append(
                            policy
                        )
            for owner, policies in policies_by_workspace.items():
                role_uids.update(UsagePermissions.get_roles(actors, owner))
                delegate_members.update(
                    UsagePermissions.get_delegate_members(policies, owner, actors)
                )

        decisions = {}
        for check, identity_id in identities.items():
            rows = memberships[identity_id]
            valid = (
                check.actor in actors and len(rows) == 1 and is_identity(rows[0].user)
            )
            if valid and check.operation_name == AssociateIdentityOperationType.type:
                valid = (
                    check.context.workspace_id == rows[0].workspace_id == workspace.id
                )
            if valid and enabled:
                valid = self._allows_policy(
                    IdentityUsagePermissionsHandler.get(rows[0].user),
                    check.actor,
                    rows[0].workspace,
                    role_uids=role_uids,
                    delegate_members=delegate_members,
                )
            decisions[check] = valid
        return decisions

    def check_multiple_permissions(self, checks, workspace=None, include_trash=False):
        """Restrict edits before RBAC and allow association for effective editors."""
        from baserow.core.exceptions import PermissionDenied
        from baserow.core.handler import CoreHandler
        from baserow.core.integrations.handler import IntegrationHandler
        from baserow.core.integrations.usage_permissions import (
            IntegrationUsagePermissionsHandler,
        )
        from baserow.core.types import PermissionCheck

        enabled = feature_flag_is_enabled(FF_USAGE_PERMISSIONS)
        supported = [
            check
            for check in checks
            if check.operation_name in self.association_operations
            or (enabled and check.operation_name in self.edit_operations)
        ]
        if not supported:
            return {}
        if workspace is None:
            return {check: PermissionDenied(check.actor) for check in supported}
        integrations = IntegrationUsagePermissionsHandler.get_integrations(
            check.context.id
            for check in supported
            if check.operation_name != AssociateIdentityOperationType.type
        )
        policies = [
            policy
            for item in integrations.values()
            for policy in (item.usage_permissions, item.edit_permissions)
        ]
        actors = {check.actor for check in supported if isinstance(check.actor, User)}
        role_uids = {}
        delegate_members = {}
        if enabled and actors:
            role_uids = UsagePermissions.get_roles(actors, workspace)
            delegate_members = UsagePermissions.get_delegate_members(
                policies, workspace, actors
            )

        identity_decisions = self._check_identities(
            supported, integrations, workspace, enabled
        )
        result = {}
        editor_checks = {}
        for check in supported:
            if (
                check.operation_name == AssociateIdentityOperationType.type
                or not identity_decisions.get(check, True)
            ):
                result[check] = (
                    True if identity_decisions[check] else PermissionDenied(check.actor)
                )
                continue
            integration = integrations.get(check.context.id)
            if (
                check.actor not in actors
                or integration is None
                or integration.application.workspace_id != workspace.id
            ):
                result[check] = PermissionDenied(check.actor)
                continue
            editing = check.operation_name in self.edit_operations
            policy = (
                integration.edit_permissions
                if editing
                else integration.usage_permissions
            )
            if not enabled or self._allows_policy(
                policy,
                check.actor,
                workspace,
                role_uids=role_uids,
                delegate_members=delegate_members,
            ):
                # Editing still requires a grant from the normal role managers.
                if not editing:
                    result[check] = True
            elif editing:
                result[check] = PermissionDenied(check.actor)
            else:
                operation = IntegrationHandler().get_update_operation(integration)
                editor_checks[PermissionCheck(check.actor, operation, integration)] = (
                    check
                )

        # These checks can only deny or fall through to RBAC, never recurse into association.
        if editor_checks:
            decisions = CoreHandler().check_multiple_permissions(
                list(editor_checks),
                workspace=workspace,
                include_trash=include_trash,
                return_permissions_exceptions=True,
            )
            result.update(
                {check: decisions[edit] for edit, check in editor_checks.items()}
            )
        return result

    def filter_queryset(self, actor, operation_name, queryset, workspace=None):
        """Stop for association checks, but let role managers further restrict edits."""
        from baserow.core.types import PermissionCheck

        association = operation_name in self.association_operations
        if not association and (
            operation_name not in self.edit_operations
            or not feature_flag_is_enabled(FF_USAGE_PERMISSIONS)
        ):
            return None
        if workspace is None:
            return queryset.none(), True

        checks = [
            PermissionCheck(actor, operation_name, context) for context in queryset
        ]
        decisions = self.check_multiple_permissions(checks, workspace=workspace)
        denied_ids = [
            check.context.pk
            for check in checks
            if decisions.get(check, True) is not True
        ]
        if denied_ids:
            queryset = queryset.exclude(pk__in=denied_ids)
        return queryset, association

    def get_permissions_object(self, actor, workspace=None):
        """Leave per-integration access flags to the integration serializer."""
        return None
