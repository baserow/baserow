from collections import defaultdict

from django.conf import settings
from django.contrib.auth.models import AbstractUser

from baserow.core.cache import local_cache
from baserow.core.feature_flags import FF_USAGE_PERMISSIONS, feature_flag_is_enabled
from baserow.core.models import Workspace
from baserow.core.registries import PermissionManagerType, subject_type_registry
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
        with_cache: bool = False,
        role_uids=None,
        team_subjects=None,
        team_memberships=None,
    ) -> bool:
        """Evaluate a policy using current workspace and team membership.

        Empty policies allow everyone; callers enforce general access separately.
        Explicit policies require an active authenticated workspace member, either
        named directly or included in a selected team. Workspace administrators
        always have access. Optional request-local caching reuses actor roles;
        default callers read current membership.

        :param policy: The restriction to evaluate, or None for Everyone.
        :param user: The actor requesting access, if one is available.
        :param workspace: The workspace owning the delegated resource.
        :param with_cache: Reuse role data within the current request.
        :return: Whether this policy permits the actor.
        """
        if not feature_flag_is_enabled(FF_USAGE_PERMISSIONS):
            return True
        if not policy:
            return True
        if (
            not isinstance(user, AbstractUser)
            or not user.is_authenticated
            or not user.is_active
        ):
            return False
        user_type = subject_type_registry.get("auth.User")

        def get_role() -> str | None:
            return user_type.get_workspace_role_uids([user], workspace).get(user.id)

        role_uid = (
            role_uids.get((user.id, workspace.id))
            if role_uids is not None
            else local_cache.get(f"usage_role_{user.id}_{workspace.id}", get_role)
            if with_cache
            else get_role()
        )
        if role_uid is None:
            return False
        if role_uid == "ADMIN":
            return True
        if with_cache and team_subjects is None:
            UsagePermissions.prepare_usage_permissions([policy])
        for entry in policy:
            if entry["subject_type"] == "auth.User":
                if entry["subject_id"] == user.id:
                    return True
            elif entry["subject_type"] == "baserow_enterprise.Team":
                subject_type = subject_type_registry.registry.get(entry["subject_type"])
                if subject_type is None:
                    continue
                if team_subjects is not None:
                    team = team_subjects.get(entry["subject_id"])
                    if (
                        team is not None
                        and team.workspace_id == workspace.id
                        and user.id in team_memberships.get(team.id, set())
                    ):
                        return True
                    continue
                if with_cache and settings.BASEROW_USE_LOCAL_CACHE:
                    team = UsagePermissions.subjects([entry], with_cache=True).get(
                        (entry["subject_type"], entry["subject_id"])
                    )
                    if team is None:
                        continue
                    user_ids = local_cache.get_if_cached(
                        f"usage_members_{entry['subject_type']}_{entry['subject_id']}"
                    )
                    if user_ids is not None:
                        if team.workspace_id == workspace.id and user.id in user_ids:
                            return True
                        continue
                team = (
                    subject_type.get_queryset().filter(pk=entry["subject_id"]).first()
                )
                if (
                    team is not None
                    and subject_type.is_in_workspace(team, workspace)
                    and user in subject_type.get_users_included_in_subject(team)
                ):
                    return True
        return False

    def check_multiple_permissions(self, checks, workspace=None, include_trash=False):
        """Deny policy-ineligible associations, leaving ordinary membership checks intact."""
        from baserow.core.exceptions import PermissionDenied
        from baserow.core.identities.operations import AssociateIdentityOperationType
        from baserow.core.identities.usage_permissions import (
            IdentityUsagePermissionsHandler,
        )
        from baserow.core.integrations.handler import IntegrationHandler
        from baserow.core.integrations.models import Integration
        from baserow.core.integrations.operations import (
            AssociateIntegrationOperationType,
        )
        from baserow.core.user.identity import is_identity

        supported = [
            check
            for check in checks
            if check.operation_name
            in {
                AssociateIdentityOperationType.type,
                AssociateIntegrationOperationType.type,
            }
        ]
        if workspace is None or not supported:
            return {}
        integration_checks = [
            check
            for check in supported
            if check.operation_name == AssociateIntegrationOperationType.type
        ]
        identity_checks = [
            check
            for check in supported
            if check.operation_name == AssociateIdentityOperationType.type
        ]
        integrations = (
            {
                integration.id: integration
                for integration in IntegrationHandler().get_integrations(
                    base_queryset=Integration.objects_and_trash.filter(
                        pk__in=[check.context.id for check in integration_checks]
                    ),
                    with_cache=False,
                )
            }
            if integration_checks
            else {}
        )
        from baserow.core.handler import CoreHandler

        references = {}
        for integration_id, integration in integrations.items():
            fields = integration.get_type().usage_subject_fields
            if fields is not None:
                reference = tuple(getattr(integration, field) for field in fields)
                if reference[0] and reference[1] is not None:
                    references[integration_id] = reference
        resolved = CoreHandler.get_subjects(references.values(), include_trash=True)
        subjects = {
            integration_id: resolved.get(reference)
            for integration_id, reference in references.items()
        }
        identity_ids = {check.context.user_id for check in identity_checks}
        identity_ids.update(
            subject.id for subject in subjects.values() if is_identity(subject)
        )
        memberships = defaultdict(list)
        for membership in IdentityUsagePermissionsHandler._get_memberships(
            identity_ids
        ).select_related("user__profile"):
            memberships[membership.user_id].append(membership)
        enabled = feature_flag_is_enabled(FF_USAGE_PERMISSIONS)
        # These maps belong only to this batch, so disabled LocalCache never
        # turns policy roles or team membership into per-object queries.
        policies = [
            integration.usage_permissions for integration in integrations.values()
        ]
        policies.extend(
            IdentityUsagePermissionsHandler.get(row.user)
            for rows in memberships.values()
            for row in rows
        )
        role_uids = {}
        if enabled and any(policies):
            workspaces = {workspace.id: workspace}
            workspaces.update(
                (row.workspace_id, row.workspace)
                for rows in memberships.values()
                for row in rows
            )
            actors = list(
                {
                    check.actor
                    for check in supported
                    if isinstance(check.actor, AbstractUser)
                }
            )
            user_type = subject_type_registry.get("auth.User")
            for policy_workspace in workspaces.values():
                roles = user_type.get_workspace_role_uids(actors, policy_workspace)
                role_uids.update(
                    ((actor.id, policy_workspace.id), roles.get(actor.id))
                    for actor in actors
                )
        team_entries = (
            [
                entry
                for policy in policies
                if policy
                for entry in policy
                if entry["subject_type"] == "baserow_enterprise.Team"
            ]
            if enabled
            else []
        )
        team_subjects = {
            subject.id: subject
            for subject in UsagePermissions.subjects(
                team_entries, with_cache=True
            ).values()
        }
        team_type = subject_type_registry.registry.get("baserow_enterprise.Team")
        if settings.BASEROW_USE_LOCAL_CACHE:
            UsagePermissions.prepare_usage_permissions(policies)
            team_memberships = {
                subject_id: local_cache.get_if_cached(
                    f"usage_members_{team_type.type}_{subject_id}", set()
                )
                for subject_id in team_subjects
            }
        else:
            team_memberships = (
                team_type.get_user_ids_included_in_subjects(
                    list(team_subjects.values())
                )
                if team_subjects
                else {}
            )
        policy_data = dict(
            role_uids=role_uids,
            team_subjects=team_subjects,
            team_memberships=team_memberships,
        )
        result = {}
        for check in supported:
            identity_id = None
            if check.operation_name == AssociateIntegrationOperationType.type:
                integration = integrations.get(check.context.id)
                valid = (
                    integration is not None
                    and integration.application.workspace_id == workspace.id
                )
                if (
                    valid
                    and enabled
                    and IntegrationHandler().is_shared_application(
                        integration.application
                    )
                ):
                    valid = self._allows_policy(
                        integration.usage_permissions,
                        check.actor,
                        workspace,
                        **policy_data,
                    )
                subject = subjects.get(check.context.id)
                if is_identity(subject):
                    identity_id = subject.id
            else:
                identity_id = check.context.user_id
                valid = check.context.workspace_id == workspace.id
            if identity_id is not None:
                rows = memberships[identity_id]
                valid = valid and len(rows) == 1
                if len(rows) == 1:
                    membership = rows[0]
                    valid = valid and is_identity(membership.user)
                    if check.operation_name == AssociateIdentityOperationType.type:
                        valid = valid and membership.workspace_id == workspace.id
                    if valid and enabled:
                        valid = self._allows_policy(
                            IdentityUsagePermissionsHandler.get(membership.user),
                            check.actor,
                            membership.workspace,
                            **policy_data,
                        )
            if not valid:
                result[check] = PermissionDenied(check.actor)
        return result

    def filter_queryset(self, actor, operation_name, queryset, workspace=None):
        """Apply eligibility constraints only; subsequent managers retain base checks."""
        from baserow.core.types import PermissionCheck

        if workspace is None or operation_name not in {
            "identity.associate",
            "application.integration.associate",
        }:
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
