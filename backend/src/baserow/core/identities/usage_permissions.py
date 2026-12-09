from collections import defaultdict
from collections.abc import Iterable

from django.contrib.auth.models import AbstractUser
from django.db.models import Q, QuerySet

from baserow.core.cache import local_cache
from baserow.core.feature_flags import FF_USAGE_PERMISSIONS, feature_flag_is_enabled
from baserow.core.identities.exceptions import IdentityDoesNotExist
from baserow.core.identities.models import IdentityUsagePermissions
from baserow.core.models import User, Workspace, WorkspaceUser
from baserow.core.types import Subject
from baserow.core.usage_permissions.handler import UsagePermissions


class IdentityUsagePermissionsHandler(UsagePermissions):
    """Configure identity policy storage and filter selectable identities."""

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

    @classmethod
    def allows_association(
        cls,
        identity: User,
        user: AbstractUser | None,
        *,
        with_cache: bool = False,
    ) -> bool:
        """Evaluate identity delegation using its authoritative workspace.

        Request-local data can be preloaded by list handlers. Permission decisions
        are always evaluated; standalone callers read current state.
        """
        if not feature_flag_is_enabled(FF_USAGE_PERMISSIONS):
            return True
        from baserow.core.user.identity import is_identity

        def get_membership():
            memberships = list(cls._get_memberships([identity.id])[:2])
            if not is_identity(identity) or len(memberships) != 1:
                raise IdentityDoesNotExist()
            return memberships[0]

        if with_cache:
            workspace = local_cache.get(
                f"identity_usage_workspace_{identity.id}",
                lambda: get_membership().workspace,
            )
            policy = cls.get(identity, with_cache=True)
        else:
            membership = get_membership()
            workspace = membership.workspace
            policy = cls.policy_model.objects.get_for(membership.user)
        return cls.allows(policy, user, workspace, with_cache=with_cache)

    @classmethod
    def filter_queryset(
        cls, queryset: QuerySet[User], user: AbstractUser, workspace: Workspace
    ) -> QuerySet[User]:
        """Restrict selectable identities to those the actor may use.

        Only identities with explicit policies are evaluated in Python. Open
        identities remain in the returned queryset without materializing them.

        :param queryset: Workspace identities already filtered for general access.
        :param user: The actor choosing an identity.
        :param workspace: The workspace owning those identities.
        :return: A queryset preserving the original filters and ordering.
        """
        if not feature_flag_is_enabled(FF_USAGE_PERMISSIONS):
            return queryset
        restricted = list(
            queryset.filter(identity_usage_permissions__isnull=False).select_related(
                "identity_usage_permissions"
            )
        )
        cls.prepare_usage_permissions([cls.get(identity) for identity in restricted])
        allowed_ids = [
            identity.id
            for identity in restricted
            if cls.allows(cls.get(identity), user, workspace, with_cache=True)
        ]
        return queryset.filter(
            Q(identity_usage_permissions__isnull=True) | Q(id__in=allowed_ids)
        )
