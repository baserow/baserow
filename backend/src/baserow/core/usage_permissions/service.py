from django.contrib.auth.models import AbstractUser
from django.db.models import Model, QuerySet

from baserow.core.exceptions import PermissionDenied
from baserow.core.feature_flags import FF_USAGE_PERMISSIONS, feature_flag_is_enabled
from baserow.core.handler import CoreHandler
from baserow.core.identities.operations import UpdateIdentityOperationType
from baserow.core.integrations.handler import IntegrationHandler
from baserow.core.integrations.models import Integration
from baserow.core.integrations.operations import CreateIntegrationOperationType
from baserow.core.integrations.service import IntegrationService
from baserow.core.models import Application, Workspace
from baserow.core.usage_permissions.handler import UsagePermissions
from baserow.core.usage_permissions.types import UsageSubject


class UsagePermissionsService:
    def list_subjects(
        self,
        user: AbstractUser,
        workspace: Workspace,
        search: str = "",
        *,
        application_id: int | None = None,
        integration_id: int | None = None,
    ) -> QuerySet[Model, UsageSubject]:
        """Limit delegate search to administrators or the editor of the specified resource."""
        feature_flag_is_enabled(FF_USAGE_PERMISSIONS, raise_if_disabled=True)
        if integration_id is not None:
            integration = (
                Integration.objects.select_related("application__workspace")
                .filter(pk=integration_id, application__workspace=workspace)
                .first()
            )
            if integration is None or not IntegrationService.can_edit(
                user, integration
            ):
                raise PermissionDenied(user)
        elif application_id is not None:
            application = Application.objects.filter(
                pk=application_id, workspace=workspace
            ).first()
            if application is None or IntegrationHandler().is_shared_application(
                application
            ):
                raise PermissionDenied(user)
            CoreHandler().check_permissions(
                user,
                CreateIntegrationOperationType.type,
                workspace=workspace,
                context=application,
            )
        else:
            CoreHandler().check_permissions(
                user,
                UpdateIdentityOperationType.type,
                workspace=workspace,
                context=workspace,
            )
        return UsagePermissions.list_subjects(workspace, search=search)
