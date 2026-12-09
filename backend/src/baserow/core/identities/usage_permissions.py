from collections import defaultdict
from collections.abc import Iterable

from django.db.models import QuerySet

from baserow.core.cache import local_cache
from baserow.core.feature_flags import FF_USAGE_PERMISSIONS, feature_flag_is_enabled
from baserow.core.identities.exceptions import IdentityDoesNotExist
from baserow.core.identities.models import IdentityUsagePermissions
from baserow.core.models import WorkspaceUser
from baserow.core.types import Subject
from baserow.core.usage_permissions.handler import UsagePermissions


class IdentityUsagePermissionsHandler(UsagePermissions):
    """Load identity usage policy and authoritative workspace data."""

    policy_model = IdentityUsagePermissions

    @staticmethod
    def _get_memberships(identity_ids: Iterable[int]) -> QuerySet[WorkspaceUser]:
        """Read authoritative identity memberships and policies together."""
        return WorkspaceUser.objects_and_identities_and_trash.filter(
            user_id__in=identity_ids
        ).select_related("workspace", "user__identity_usage_permissions")

    @classmethod
    def prepare_subjects(cls, subjects: list[Subject]) -> None:
        """Load current policy and workspace data without changing subject snapshots."""
        if not feature_flag_is_enabled(FF_USAGE_PERMISSIONS):
            return
        from baserow.core.user.identity import is_identity

        identity_ids = {subject.id for subject in subjects if is_identity(subject)}
        memberships = defaultdict(list)
        for membership in cls._get_memberships(identity_ids):
            memberships[membership.user_id].append(membership)
        policies = []
        for identity_id in identity_ids:
            if len(memberships[identity_id]) != 1:
                raise IdentityDoesNotExist()
            membership = memberships[identity_id][0]
            local_cache.get(
                f"identity_usage_workspace_{identity_id}", membership.workspace
            )
            manager = cls.policy_model.objects
            policy = manager.get_for(membership.user)
            policies.append(policy)
            local_cache.get(manager.cache_key(identity_id), policy)
        cls.prepare_usage_permissions(policies)
