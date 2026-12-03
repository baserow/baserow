from typing import Any, Callable, Dict

from django.contrib.auth.models import AbstractUser
from django.db import transaction
from django.dispatch import receiver

from baserow.api.integrations.serializers import IntegrationSerializer
from baserow.core.integrations import signals as integration_signals
from baserow.core.integrations.handler import IntegrationHandler
from baserow.core.integrations.models import Integration
from baserow.core.integrations.object_scopes import IntegrationObjectScopeType
from baserow.core.integrations.operations import (
    ListIntegrationsApplicationOperationType,
    ReadIntegrationOperationType,
)
from baserow.core.integrations.registries import integration_type_registry
from baserow.core.integrations.tasks import (
    broadcast_to_application_integration_users,
    broadcast_to_workspace_integration_users,
)
from baserow.core.models import Application
from baserow.core.object_scopes import ApplicationObjectScopeType
from baserow.ws.tasks import broadcast_to_permitted_users


def _broadcast_on_commit(
    application: Application,
    user: AbstractUser,
    get_payload: Callable[[], Dict[str, Any]],
    operation_type: str,
    scope_name: str,
    scope_id: int,
    integration_type: str | None,
    previous_application: Application | None = None,
    integration: Integration | None = None,
):
    """
    Broadcasts an event about an integration of the given application once the
    transaction commits, to the users permitted the operation on the scope. The
    event of a workspace integration goes instead to everyone who can see it from
    an application that can use its type, see
    `broadcast_to_workspace_integration_users`. So does the event of one that just
    left the workspace, like after the undo of a promotion, so that it leaves
    their lists too: those who can see it in its application are among them.

    :param application: The application that holds the integration.
    :param user: The user who made the change, whose web socket is skipped.
    :param get_payload: Returns the event, called when the transaction commits.
    :param operation_type: The operation the recipients are permitted.
    :param scope_name: The scope type the operation is checked on.
    :param scope_id: The id of the scope.
    :param integration_type: The type of the integration, which decides who sees
        a workspace integration. None when the sender doesn't say.
    :param previous_application: The application that held the integration
        before this change moved it, if it did.
    """

    workspace_id = application.workspace_id
    handler = IntegrationHandler()
    is_workspace_integration = handler.is_shared_application(application) or (
        previous_application is not None
        and handler.is_shared_application(previous_application)
    )
    web_socket_id = getattr(user, "web_socket_id", None)

    def broadcast():
        if is_workspace_integration:
            broadcast_to_workspace_integration_users.delay(
                workspace_id,
                get_payload(),
                web_socket_id,
                integration_type=integration_type,
            )
        elif integration is not None:
            broadcast_to_application_integration_users.delay(
                workspace_id, integration.id, get_payload(), web_socket_id
            )
        else:
            broadcast_to_permitted_users.delay(
                workspace_id,
                operation_type,
                scope_name,
                scope_id,
                get_payload(),
                web_socket_id,
            )

    transaction.on_commit(broadcast)


def integration_created(
    sender, integration: Integration, user: AbstractUser, before_id=None, **kwargs
):
    serializer = integration_type_registry.get_serializer(
        integration, IntegrationSerializer
    )
    _broadcast_on_commit(
        integration.application,
        user,
        lambda: {
            "type": "integration_created",
            "integration": serializer.data,
            "before_id": before_id,
        },
        ReadIntegrationOperationType.type,
        IntegrationObjectScopeType.type,
        integration.id,
        integration.get_type().type,
        integration=integration,
    )


def integration_updated(
    sender,
    integration: Integration,
    user: AbstractUser,
    previous_application: Application | None = None,
    **kwargs,
):
    serializer = integration_type_registry.get_serializer(
        integration, IntegrationSerializer
    )
    _broadcast_on_commit(
        integration.application,
        user,
        lambda: {
            "type": "integration_updated",
            "integration": serializer.data,
        },
        ReadIntegrationOperationType.type,
        IntegrationObjectScopeType.type,
        integration.id,
        integration.get_type().type,
        previous_application=previous_application,
        integration=integration,
    )


def integration_deleted(
    sender,
    integration_id: int,
    application: Application,
    user: AbstractUser,
    integration_type: str | None = None,
    **kwargs,
):
    _broadcast_on_commit(
        application,
        user,
        lambda: {
            "type": "integration_deleted",
            "integration_id": integration_id,
            "application_id": application.id,
        },
        ListIntegrationsApplicationOperationType.type,
        ApplicationObjectScopeType.type,
        application.id,
        integration_type,
    )


@receiver(integration_signals.integration_changed)
def broadcast_integration_changed(sender, change_type: str, **kwargs):
    """Keep existing websocket payloads while sharing the lifecycle notification."""
    handlers = {
        "created": integration_created,
        "updated": integration_updated,
        "deleted": integration_deleted,
    }
    handlers[change_type](sender, **kwargs)
