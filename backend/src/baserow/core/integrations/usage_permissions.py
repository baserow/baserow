from django.contrib.auth.models import AbstractUser

from baserow.core.exceptions import PermissionDenied
from baserow.core.feature_flags import FF_USAGE_PERMISSIONS, feature_flag_is_enabled
from baserow.core.identities.usage_permissions import IdentityUsagePermissionsHandler
from baserow.core.integrations.models import Integration, IntegrationUsagePermissions
from baserow.core.usage_permissions.handler import UsagePermissions


class IntegrationUsagePermissionsHandler(UsagePermissions):
    """Configure integration policies and intersect them with identity delegation."""

    policy_model = IntegrationUsagePermissions

    @classmethod
    def allows_association(
        cls,
        integration: Integration,
        user: AbstractUser | None,
        *,
        with_cache: bool = False,
    ) -> bool:
        """Intersect the workspace integration's policy with its identity's policy.

        Application integrations have no policy of their own. This check applies
        only when creating or changing an association, not when reading data or
        retaining an integration already configured on an application.

        :param integration: The integration and current authorization binding.
        :param user: The actor requesting access, if one is available.
        :return: Whether both applicable policies permit a new association.
        """
        if not feature_flag_is_enabled(FF_USAGE_PERMISSIONS):
            return True
        from baserow.core.integrations.handler import IntegrationHandler
        from baserow.core.user.identity import is_identity

        workspace = integration.application.workspace
        if workspace is None:
            return True
        if IntegrationHandler().is_shared_application(integration.application):
            if not cls.allows(
                integration.usage_permissions, user, workspace, with_cache=with_cache
            ):
                return False
        subject = integration.get_type().get_usage_subject(integration)
        return not is_identity(
            subject
        ) or IdentityUsagePermissionsHandler.allows_association(
            subject, user, with_cache=with_cache
        )

    @classmethod
    def check_association(
        cls, integration: Integration, user: AbstractUser | None
    ) -> None:
        """Reject a new association unless every applicable policy allows it.

        :param integration: The integration whose delegation is enforced.
        :param user: The actor requesting access, if one is available.
        :raises PermissionDenied: If an applicable policy excludes the actor.
        """
        if not cls.allows_association(integration, user):
            raise PermissionDenied(user)
