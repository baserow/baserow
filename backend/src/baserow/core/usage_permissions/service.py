from django.contrib.auth.models import AbstractUser
from django.db.models import Model, QuerySet

from baserow.core.feature_flags import FF_USAGE_PERMISSIONS, feature_flag_is_enabled
from baserow.core.handler import CoreHandler
from baserow.core.identities.operations import UpdateIdentityOperationType
from baserow.core.models import Workspace
from baserow.core.usage_permissions.handler import UsagePermissions
from baserow.core.usage_permissions.types import UsageSubject


class UsagePermissionsService:
    def list_subjects(
        self, user: AbstractUser, workspace: Workspace, search: str = ""
    ) -> QuerySet[Model, UsageSubject]:
        """List eligible delegates after checking workspace administration access.

        :param user: The actor editing delegation settings.
        :param workspace: The workspace whose people and teams should be listed.
        :param search: Optional text matched by the registered subject types.
        :return: A lazy queryset of subject references and display names.
        :raises PermissionException: If the actor cannot update workspace identities.
        """
        feature_flag_is_enabled(FF_USAGE_PERMISSIONS, raise_if_disabled=True)
        CoreHandler().check_permissions(
            user,
            UpdateIdentityOperationType.type,
            workspace=workspace,
            context=workspace,
        )
        return UsagePermissions.list_subjects(workspace, search=search)
