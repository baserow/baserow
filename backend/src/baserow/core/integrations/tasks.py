from collections.abc import Sequence, Set
from typing import Any, Dict, Optional

from django.contrib.auth.models import AbstractUser

from baserow.config.celery import app
from baserow.core.integrations.usage_permissions import (
    IntegrationUsagePermissionsHandler,
)
from baserow.core.models import Workspace


@app.task(bind=True)
def broadcast_to_workspace_integration_users(
    self,
    workspace_id: int,
    payload: Dict[str, Any],
    ignore_web_socket_id: Optional[str] = None,
    integration_type: Optional[str] = None,
):
    """
    Broadcasts a realtime event about a workspace integration to everyone who can
    see it: the members who may list the workspace integrations in the workspace
    settings, and those who may list the integrations of at least one application
    of the workspace that can use an integration of its type, since those
    applications offer it, see `ApplicationType.can_use_workspace_integration_type`.

    :param workspace_id: The workspace of the integration.
    :param payload: The event.
    :param ignore_web_socket_id: The web socket that made the change, which isn't
        sent the event.
    :param integration_type: The type of the integration. Without it, every
        application of the workspace counts.
    """

    from django.contrib.contenttypes.models import ContentType
    from django.db import DEFAULT_DB_ALIAS

    from baserow.config.db_routers import set_db_alias
    from baserow.core.handler import CoreHandler
    from baserow.core.integrations.operations import (
        ListIntegrationsApplicationOperationType,
        ListIntegrationsWorkspaceOperationType,
    )
    from baserow.core.integrations.registries import integration_type_registry
    from baserow.core.models import Application, Workspace, WorkspaceUser
    from baserow.core.registries import application_type_registry
    from baserow.core.types import PermissionCheck

    set_db_alias(DEFAULT_DB_ALIAS)
    try:
        workspace = Workspace.objects.get(id=workspace_id)
    except Workspace.DoesNotExist:
        return  # trashed in the meantime

    handler = CoreHandler()
    members = [
        workspace_user.user
        for workspace_user in WorkspaceUser.objects.filter(
            workspace=workspace
        ).select_related("user")
    ]

    permitted = handler.check_permission_for_multiple_actors(
        members,
        ListIntegrationsWorkspaceOperationType.type,
        workspace,
        context=workspace,
    )
    permitted_ids = {user.id for user in permitted}
    remaining = [user for user in members if user.id not in permitted_ids]

    # The members not permitted yet are checked on every application in one call, so
    # that the queries don't grow with the number of applications.
    if remaining:
        applications = Application.objects_without_shared.filter(workspace=workspace)
        if integration_type is not None:
            integration_type_instance = integration_type_registry.get(integration_type)
            using_models = [
                application_type.model_class
                for application_type in application_type_registry.get_all()
                if application_type.can_use_workspace_integration_type(
                    integration_type_instance
                )
            ]
            applications = applications.filter(
                content_type__in=list(
                    ContentType.objects.get_for_models(*using_models).values()
                )
            )
        # The permission check walks from each application up to its workspace.
        checks = [
            PermissionCheck(
                user, ListIntegrationsApplicationOperationType.type, application
            )
            for application in applications.select_related("workspace")
            for user in remaining
        ]
        results = handler.check_multiple_permissions(checks, workspace)
        permitted_ids |= {
            check.actor.id for check, allowed in results.items() if allowed is True
        }

    broadcast_usage_filtered_integration(
        workspace, members, permitted_ids, payload, ignore_web_socket_id
    )


def broadcast_usage_filtered_integration(
    workspace: Workspace,
    members: Sequence[AbstractUser],
    permitted_ids: Set[int],
    payload: dict[str, Any],
    ignore_web_socket_id: str | None = None,
) -> None:
    """Send current metadata to delegates/admins and remove revoked picker entries.

    Reload the integration before checking grants and serializing its binding.
    Drop stale events for missing or moved integrations. Recipients who have
    lost delegation receive only an event removing their picker entry.

    :param workspace: The authoritative workspace for this event.
    :param members: Workspace members eligible for recipient checks.
    :param permitted_ids: Members passing the general integration permissions.
    :param payload: The queued integration event, refreshed before delivery.
    :param ignore_web_socket_id: The originating connection to skip.
    """
    from baserow.api.integrations.serializers import IntegrationSerializer
    from baserow.core.handler import CoreHandler
    from baserow.core.integrations.models import Integration
    from baserow.core.integrations.operations import (
        CreateIntegrationWorkspaceOperationType,
    )
    from baserow.core.integrations.registries import integration_type_registry
    from baserow.ws.tasks import broadcast_to_users

    data = payload.get("integration")
    integration = (
        Integration.objects.filter(id=data["id"], application__workspace=workspace)
        .select_related("application__workspace")
        .first()
        if data
        else None
    )
    if data and integration is None:
        return
    if integration is not None:
        if (
            data.get("application_id", integration.application_id)
            != integration.application_id
        ):
            # The integration moved since this event; its move has a separate event.
            return
        # Authorize and serialize the same current binding, never the queued snapshot.
        payload = {
            **payload,
            "integration": integration_type_registry.get_serializer(
                integration, IntegrationSerializer
            ).data,
        }
    denied_ids = set()
    if integration is not None and IntegrationUsagePermissionsHandler.is_restricted(
        integration
    ):
        managers = CoreHandler().check_permission_for_multiple_actors(
            members,
            CreateIntegrationWorkspaceOperationType.type,
            workspace,
            context=workspace,
        )
        manager_ids = {user.id for user in managers}
        denied_ids = {
            user.id
            for user in members
            if user.id in permitted_ids
            and user.id not in manager_ids
            and not IntegrationUsagePermissionsHandler.allows_usage(integration, user)
        }
    allowed_ids = set(permitted_ids) - denied_ids
    if allowed_ids:
        broadcast_to_users(
            list(allowed_ids), payload, ignore_web_socket_id=ignore_web_socket_id
        )
    if denied_ids:
        broadcast_to_users(
            list(denied_ids),
            {
                "type": "integration_deleted",
                "integration_id": integration.id,
                "application_id": integration.application_id,
            },
            ignore_web_socket_id=ignore_web_socket_id,
        )


@app.task(bind=True)
def broadcast_to_application_integration_users(
    self,
    workspace_id: int,
    integration_id: int,
    payload: dict[str, Any],
    ignore_web_socket_id: str | None = None,
) -> None:
    """Apply current delegation to application-integration realtime events.

    Reload the integration from the primary database and check read access
    before passing the event through delegation filtering. Missing or moved
    integrations produce no event for this workspace.

    :param workspace_id: The authoritative workspace when the event was queued.
    :param integration_id: The integration whose current access is checked.
    :param payload: The queued event whose metadata will be refreshed.
    :param ignore_web_socket_id: The originating connection to skip.
    """
    from django.db import DEFAULT_DB_ALIAS

    from baserow.config.db_routers import set_db_alias
    from baserow.core.handler import CoreHandler
    from baserow.core.integrations.models import Integration
    from baserow.core.integrations.operations import ReadIntegrationOperationType
    from baserow.core.models import WorkspaceUser

    set_db_alias(DEFAULT_DB_ALIAS)
    integration = (
        Integration.objects.select_related("application__workspace")
        .filter(id=integration_id, application__workspace_id=workspace_id)
        .first()
    )
    if integration is None:
        return
    workspace = integration.application.workspace
    members = [
        membership.user
        for membership in WorkspaceUser.objects.filter(
            workspace=workspace
        ).select_related("user")
    ]
    permitted = CoreHandler().check_permission_for_multiple_actors(
        members, ReadIntegrationOperationType.type, workspace, context=integration
    )
    broadcast_usage_filtered_integration(
        workspace,
        members,
        {user.id for user in permitted},
        payload,
        ignore_web_socket_id,
    )
