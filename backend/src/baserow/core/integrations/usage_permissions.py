from django.contrib.auth.models import AbstractUser

from baserow.core.exceptions import PermissionDenied
from baserow.core.identities.usage_permissions import IdentityUsagePermissionsHandler
from baserow.core.integrations.models import Integration, IntegrationUsagePermissions
from baserow.core.usage_permissions.handler import UsagePermissions


class IntegrationUsagePermissionsHandler(UsagePermissions):
    """Configure integration policies and intersect them with identity delegation."""

    policy_model = IntegrationUsagePermissions

    @staticmethod
    def is_restricted(integration: Integration) -> bool:
        """Determine whether realtime metadata needs delegation filtering.

        :param integration: The integration whose current binding is inspected.
        :return: True if its workspace policy or linked identity is restricted.
        """
        from baserow.core.integrations.handler import IntegrationHandler
        from baserow.core.user.identity import is_identity

        if (
            IntegrationHandler().is_shared_application(integration.application)
            and integration.usage_permissions is not None
        ):
            return True
        subject = integration.get_type().get_usage_subject(integration)
        return (
            is_identity(subject)
            and IdentityUsagePermissionsHandler.get(subject) is not None
        )

    @classmethod
    def allows_usage(cls, integration: Integration, user: AbstractUser | None) -> bool:
        """Intersect the workspace integration's policy with its identity's policy.

        Application integrations have no policy of their own. Published copies
        retain their existing execution behavior; this guards configuration only.

        :param integration: The integration and current authorization binding.
        :param user: The actor requesting access, if one is available.
        :return: Whether both applicable policies permit configuration access.
        """
        from baserow.core.integrations.handler import IntegrationHandler
        from baserow.core.user.identity import is_identity

        workspace = integration.application.workspace
        if workspace is None:
            return True
        if IntegrationHandler().is_shared_application(integration.application):
            if not cls.allows(integration.usage_permissions, user, workspace):
                return False
        subject = integration.get_type().get_usage_subject(integration)
        return not is_identity(subject) or cls.allows(
            IdentityUsagePermissionsHandler.get(subject), user, workspace
        )

    @classmethod
    def check_usage(cls, integration: Integration, user: AbstractUser | None) -> None:
        """Reject configuration access unless every applicable policy allows it.

        :param integration: The integration whose delegation is enforced.
        :param user: The actor requesting access, if one is available.
        :raises PermissionDenied: If an applicable policy excludes the actor.
        """
        if not cls.allows_usage(integration, user):
            raise PermissionDenied(user)
