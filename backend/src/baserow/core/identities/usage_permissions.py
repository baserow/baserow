from collections import defaultdict
from collections.abc import Iterable
from functools import partial

from baserow.core.cache import local_cache
from baserow.core.identities.models import IdentityUsagePermissions
from baserow.core.models import WorkspaceUser
from baserow.core.usage_permissions.handler import UsagePermissions


class IdentityUsagePermissionsHandler(UsagePermissions):
    """Load identity usage policy and authoritative workspace data."""

    policy_model = IdentityUsagePermissions

    @staticmethod
    def get_memberships(identity_ids: Iterable[int]) -> dict[int, list[WorkspaceUser]]:
        """Load current identity memberships and policies together on the first miss.

        Preserve missing and duplicate memberships so permission checks can deny both.
        """
        ids = set(identity_ids)
        rows = None

        def load(identity_id):
            nonlocal rows
            if rows is None:
                rows = defaultdict(list)
                for row in WorkspaceUser.objects_and_identities_and_trash.filter(
                    user_id__in=ids
                ).select_related(
                    "workspace", "user__identity_usage_permissions", "user__profile"
                ):
                    rows[row.user_id].append(row)
            return rows[identity_id]

        return {
            identity_id: local_cache.get(
                f"usage_memberships_{identity_id}", partial(load, identity_id)
            )
            for identity_id in ids
        }
