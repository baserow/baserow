from django.contrib.auth.models import AbstractUser
from django.db.models import Q, QuerySet

from baserow.core.identities.models import IdentityUsagePermissions
from baserow.core.models import User, Workspace
from baserow.core.usage_permissions.handler import UsagePermissions


class IdentityUsagePermissionsHandler(UsagePermissions):
    """Configure identity policy storage and filter selectable identities."""

    policy_model = IdentityUsagePermissions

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
        allowed_ids = [
            identity.id
            for identity in queryset.filter(
                identity_usage_permissions__isnull=False
            ).select_related("identity_usage_permissions")
            if cls.allows(cls.get(identity), user, workspace)
        ]
        return queryset.filter(
            Q(identity_usage_permissions__isnull=True) | Q(id__in=allowed_ids)
        )
