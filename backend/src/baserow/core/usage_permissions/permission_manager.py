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
        """Owner operations register their constraints in the consumer integration."""
        return {}

    def get_permissions_object(self, actor, workspace=None):
        return None
