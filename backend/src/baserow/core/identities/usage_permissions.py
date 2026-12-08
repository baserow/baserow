from django.contrib.auth.models import AbstractUser
from django.db.models import Prefetch, Q, QuerySet, prefetch_related_objects

from baserow.core.cache import local_cache
from baserow.core.identities.models import IdentityUsagePermissions
from baserow.core.models import User, Workspace, WorkspaceUser
from baserow.core.types import Subject
from baserow.core.usage_permissions.handler import UsagePermissions


class IdentityUsagePermissionsHandler(UsagePermissions):
    """Configure identity policy storage and filter selectable identities."""

    policy_model = IdentityUsagePermissions

    @classmethod
    def prepare_subjects(cls, subjects: list[Subject]) -> None:
        """Load policy and authoritative workspace data for the referenced identities.

        Discard ORM relation snapshots after extracting values: another instance
        may change the policy or membership later in this same request.
        """
        from baserow.core.identities.handler import IdentityHandler
        from baserow.core.user.identity import is_identity

        subjects = [subject for subject in subjects if is_identity(subject)]
        for subject in subjects:
            subject._state.fields_cache.pop("identity_usage_permissions", None)
            getattr(subject, "_prefetched_objects_cache", {}).pop(
                "workspaceuser_set", None
            )
        prefetch_related_objects(
            subjects,
            Prefetch(
                "workspaceuser_set",
                queryset=WorkspaceUser.objects_and_identities_and_trash.select_related(
                    "workspace", "user__identity_usage_permissions"
                ),
            ),
        )
        policies = []
        for subject in subjects:
            membership = IdentityHandler.get_workspace_user(subject)
            local_cache.get(
                f"identity_usage_workspace_{subject.id}", membership.workspace
            )
            manager = cls.policy_model.objects
            policy = manager.get_for(membership.user)
            policies.append(policy)
            local_cache.get(manager.cache_key(subject.id), policy)
            subject._state.fields_cache.pop("identity_usage_permissions", None)
            subject._prefetched_objects_cache.pop("workspaceuser_set", None)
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
        from baserow.core.identities.handler import IdentityHandler

        if not with_cache:
            # Domain checks must not inherit a previous owner instance snapshot.
            identity._state.fields_cache.pop("identity_usage_permissions", None)
        workspace = (
            local_cache.get(
                f"identity_usage_workspace_{identity.id}",
                lambda: IdentityHandler.get_workspace(identity),
            )
            if with_cache
            else IdentityHandler.get_workspace(identity)
        )
        return cls.allows(
            cls.get(identity, with_cache=with_cache),
            user,
            workspace,
            with_cache=with_cache,
        )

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
