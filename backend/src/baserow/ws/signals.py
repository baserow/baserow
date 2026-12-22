from typing import Any

from django.contrib.auth.models import AbstractUser
from django.db import transaction
from django.dispatch import receiver

from baserow.api.applications.serializers import (
    PolymorphicApplicationResponseSerializer,
)
from baserow.api.identities.serializers import IdentitySerializer
from baserow.api.user.serializers import PublicUserSerializer
from baserow.api.workspaces.invitations.serializers import (
    UserWorkspaceInvitationSerializer,
)
from baserow.api.workspaces.serializers import (
    WorkspaceSerializer,
    WorkspaceUserSerializer,
    WorkspaceUserWorkspaceSerializer,
)
from baserow.core import signals
from baserow.core.ai_provider.signals import ai_provider_updated
from baserow.core.db import specific_iterator
from baserow.core.handler import CoreHandler
from baserow.core.identities import signals as identity_signals
from baserow.core.identities.handler import IdentityHandler
from baserow.core.identities.operations import ListIdentitiesWorkspaceOperationType
from baserow.core.jobs import signals as jobs_signals
from baserow.core.last_viewed.handler import LastViewedHandler
from baserow.core.models import Application, Workspace, WorkspaceUser
from baserow.core.operations import (
    ListApplicationsWorkspaceOperationType,
    ReadApplicationOperationType,
)
from baserow.core.registries import object_scope_type_registry
from baserow.core.user import signals as user_signals
from baserow.core.utils import generate_hash

from .tasks import (
    broadcast_ai_provider_update,
    broadcast_application_created,
    broadcast_application_pending_counts,
    broadcast_to_group,
    broadcast_to_groups,
    broadcast_to_permitted_users,
    broadcast_to_users,
    force_disconnect_users,
)


@receiver(ai_provider_updated)
def broadcast_ai_provider_updated(
    sender: type,
    model_availability_updated: bool,
    workspace: Workspace | None = None,
    **kwargs: Any,
) -> None:
    """
    Queue the changed scope's realtime snapshot once the transaction commits.

    :param sender: The service class that sent the signal.
    :param model_availability_updated: Whether the change can alter which models
        are available.
    :param workspace: The workspace whose providers changed, or None for the
        instance scope.
    :param kwargs: The remaining signal arguments, which this receiver ignores.
    """

    workspace_id = workspace.id if workspace is not None else None
    transaction.on_commit(
        lambda: broadcast_ai_provider_update.delay(
            workspace_id, model_availability_updated
        )
    )


@receiver(signals.user_updated)
def user_updated(sender, performed_by, user, **kwargs):
    workspace_ids = list(
        WorkspaceUser.objects.filter(user=user).values_list("workspace_id", flat=True)
    )

    transaction.on_commit(
        lambda: broadcast_to_groups.delay(
            workspace_ids,
            {"type": "user_updated", "user": PublicUserSerializer(user).data},
            getattr(performed_by, "web_socket_id", None),
        )
    )


@receiver(signals.user_deleted)
def user_deleted(sender, performed_by, user, **kwargs):
    workspace_ids = list(
        WorkspaceUser.objects.filter(user=user).values_list("workspace_id", flat=True)
    )

    transaction.on_commit(
        lambda: broadcast_to_groups.delay(
            workspace_ids,
            {"type": "user_deleted", "user": PublicUserSerializer(user).data},
        )
    )


@receiver(signals.user_restored)
def user_restored(sender, performed_by, user, **kwargs):
    workspace_ids = list(
        WorkspaceUser.objects.filter(user=user).values_list("workspace_id", flat=True)
    )

    transaction.on_commit(
        lambda: broadcast_to_groups.delay(
            workspace_ids,
            {"type": "user_restored", "user": PublicUserSerializer(user).data},
        )
    )


@receiver(signals.user_permanently_deleted)
def user_permanently_deleted(sender, user_id, workspace_ids, **kwargs):
    transaction.on_commit(
        lambda: broadcast_to_groups.delay(
            workspace_ids, {"type": "user_permanently_deleted", "user_id": user_id}
        )
    )


@receiver(signals.workspace_created)
def workspace_created(sender, workspace, user, **kwargs):
    # The creator's other tabs add this to their workspaces, so it needs the same
    # data, including the users, as the create workspace response.
    workspace_user = (
        CoreHandler()
        .get_workspaceuser_workspace_queryset()
        .get(workspace=workspace, user=user)
    )
    # Sent only to the creator, because it holds their own permissions and order.
    transaction.on_commit(
        lambda: broadcast_to_users.delay(
            [user.id],
            {
                "type": "group_created",
                "workspace": WorkspaceUserWorkspaceSerializer(workspace_user).data,
            },
            getattr(user, "web_socket_id", None),
        )
    )


@receiver(signals.workspace_updated)
def workspace_updated(sender, workspace, user, updated_fields=None, **kwargs):
    updated_fields = updated_fields or []
    transaction.on_commit(
        lambda: broadcast_to_group.delay(
            workspace.id,
            {
                "type": "group_updated",
                "workspace_id": workspace.id,
                "workspace": WorkspaceSerializer(workspace).data,
                "updated_fields": updated_fields,
            },
            getattr(user, "web_socket_id", None),
        )
    )


@receiver(signals.workspace_deleted)
def workspace_deleted(
    sender, workspace_id, workspace, workspace_users, user=None, **kwargs
):
    transaction.on_commit(
        lambda: broadcast_to_users.delay(
            [u.id for u in workspace_users],
            {
                "type": "group_deleted",
                "workspace_id": workspace_id,
            },
            getattr(user, "web_socket_id", None),
        )
    )


@receiver(signals.workspace_user_added)
def workspace_user_added(sender, workspace_user, user, **kwargs):
    transaction.on_commit(
        lambda: broadcast_to_group.delay(
            workspace_user.workspace_id,
            {
                "type": "group_user_added",
                "id": workspace_user.id,
                "workspace_id": workspace_user.workspace_id,
                "workspace_user": WorkspaceUserSerializer(workspace_user).data,
            },
            getattr(user, "web_socket_id", None),
        )
    )


@receiver(signals.workspace_user_updated)
def workspace_user_updated(sender, workspace_user, user, **kwargs):
    transaction.on_commit(
        lambda: broadcast_to_group.delay(
            workspace_user.workspace_id,
            {
                "type": "group_user_updated",
                "id": workspace_user.id,
                "workspace_id": workspace_user.workspace_id,
                "workspace_user": WorkspaceUserSerializer(workspace_user).data,
            },
            getattr(user, "web_socket_id", None),
        )
    )


@receiver(signals.workspace_user_deleted)
def workspace_user_deleted(sender, workspace_user_id, workspace_user, user, **kwargs):
    def broadcast_to_workspace_and_removed_user():
        payload = {
            "type": "group_user_deleted",
            "id": workspace_user_id,
            "workspace_id": workspace_user.workspace_id,
            "workspace_user": WorkspaceUserSerializer(workspace_user).data,
        }
        broadcast_to_group.delay(
            workspace_user.workspace_id,
            payload,
            getattr(user, "web_socket_id", None),
        )
        broadcast_to_users.delay(
            [workspace_user.user_id],
            payload,
            getattr(user, "web_socket_id", None),
        )

    transaction.on_commit(broadcast_to_workspace_and_removed_user)


@receiver(signals.workspace_restored)
def workspace_restored(sender, workspace_user, user, **kwargs):
    workspaceuser_workspaces = (
        CoreHandler().get_workspaceuser_workspace_queryset().get(id=workspace_user.id)
    )

    applications_qs = workspace_user.workspace.application_set.select_related(
        "content_type", "workspace"
    ).all()
    applications_qs = CoreHandler().filter_queryset(
        workspace_user.user,
        ListApplicationsWorkspaceOperationType.type,
        applications_qs,
        workspace=workspace_user.workspace,
    )
    applications_qs = list(specific_iterator(applications_qs))
    context = {
        "user": workspace_user.user,
        "last_viewed_per_application": (
            LastViewedHandler.get_last_viewed_per_application(
                workspace_user.user, [a.id for a in applications_qs]
            )
        ),
        "pending_count_per_application": (
            CoreHandler()
            .get_pending_counts_per_user_and_application(
                [workspace_user.user], applications_qs
            )
            .get(workspace_user.user.id, {})
        ),
    }
    applications = [
        PolymorphicApplicationResponseSerializer(application, context=context).data
        for application in applications_qs
    ]

    transaction.on_commit(
        lambda: broadcast_to_users.delay(
            [workspace_user.user_id],
            {
                "type": "group_restored",
                "workspace_id": workspace_user.workspace_id,
                "workspace": WorkspaceUserWorkspaceSerializer(
                    workspaceuser_workspaces
                ).data,
                "applications": applications,
            },
            getattr(user, "web_socket_id", None),
        )
    )


@receiver(signals.workspaces_reordered)
def workspaces_reordered(sender, workspace_ids, user, **kwargs):
    transaction.on_commit(
        lambda: broadcast_to_users.delay(
            [user.id],
            {
                "type": "groups_reordered",
                "workspace_ids": workspace_ids,
            },
            getattr(user, "web_socket_id", None),
        )
    )


@receiver(signals.application_created)
def application_created(sender, application, user, **kwargs):
    transaction.on_commit(
        lambda: broadcast_application_created.delay(
            application.id, getattr(user, "web_socket_id", None)
        )
    )


@receiver(signals.application_updated)
def application_updated(sender, application: Application, user: AbstractUser, **kwargs):
    scope_type = object_scope_type_registry.get_by_model(application.specific)

    transaction.on_commit(
        lambda: broadcast_to_permitted_users.delay(
            application.workspace_id,
            ReadApplicationOperationType.type,
            scope_type.type,
            application.id,
            {
                "type": "application_updated",
                "application_id": application.id,
                "application": PolymorphicApplicationResponseSerializer(
                    application
                ).data,
            },
            getattr(user, "web_socket_id", None),
        )
    )


@receiver(signals.application_deleted)
def application_deleted(sender, application_id, application, user, **kwargs):
    scope_type = object_scope_type_registry.get_by_model(application.specific)

    transaction.on_commit(
        lambda: broadcast_to_permitted_users.delay(
            application.workspace_id,
            ReadApplicationOperationType.type,
            scope_type.type,
            application.id,
            {"type": "application_deleted", "application_id": application_id},
            getattr(user, "web_socket_id", None),
        )
    )


@receiver(signals.applications_reordered)
def applications_reordered(sender, workspace, order, user, **kwargs):
    # Hashing all values here to not expose real ids of applications a user might not
    # have access to
    order = [generate_hash(o) for o in order]
    transaction.on_commit(
        lambda: broadcast_to_group.delay(
            workspace.id,
            {
                "type": "applications_reordered",
                "workspace_id": workspace.id,
                "order": order,
            },
            getattr(user, "web_socket_id", None),
        )
    )


@receiver(signals.application_pending_count_updated)
def application_pending_count_updated(
    sender: Any, application: Application, user_ids: list[int] | None, **kwargs: Any
) -> None:
    """
    Once the change is committed, sends each user their new pending count of the
    application. Every tab gets it, the one that made the change included, because
    the response of that change does not carry the count.

    :param sender: What sent the signal.
    :param application: The application whose pending counts changed.
    :param user_ids: The ids of the users whose count changed, or None when it
        may have changed for everyone who can read the application.
    :param kwargs: The remaining signal arguments, which this receiver ignores.
    """

    transaction.on_commit(
        lambda: broadcast_application_pending_counts.delay(application.id, user_ids)
    )


def _broadcast_to_identity_listers(identity, user, get_payload) -> None:
    """
    Sends an identity event, once the transaction commits, to the users who may
    list the identities of its workspace.

    :param identity: The identity the event is about.
    :param user: The user who caused the event, whose own connection is skipped.
    :param get_payload: Returns the event payload, called after the commit.
    """

    def broadcast():
        workspace_id = IdentityHandler().get_workspace(identity).id
        broadcast_to_permitted_users.delay(
            workspace_id,
            ListIdentitiesWorkspaceOperationType.type,
            "workspace",
            workspace_id,
            {"workspace_id": workspace_id, **get_payload()},
            getattr(user, "web_socket_id", None),
        )

    transaction.on_commit(broadcast)


def _broadcast_workspace_identity(identity) -> None:
    """
    Tells every member of the workspace, once the transaction commits, whether the
    identity can be assigned or mentioned and which name to show for it.

    :param identity: The identity that was created, changed or trashed.
    """

    workspace_id = IdentityHandler().get_workspace(identity).id
    is_collaborator = (
        CoreHandler()
        .get_workspace_collaborators(workspace_id, include_identities=True)
        .filter(id=identity.id)
        .exists()
    )
    if is_collaborator:
        payload = {
            "type": "workspace_identity_updated",
            "workspace_id": workspace_id,
            "identity": {
                "id": identity.id,
                "name": identity.first_name,
                "user_type": "identity",
            },
        }
    else:
        payload = {
            "type": "workspace_identity_deleted",
            "workspace_id": workspace_id,
            "identity_id": identity.id,
        }
    transaction.on_commit(lambda: broadcast_to_group.delay(workspace_id, payload))


@receiver(identity_signals.identity_created)
def identity_created(sender, identity, user=None, **kwargs):
    """Notify permitted users when an identity is created or restored."""

    _broadcast_workspace_identity(identity)
    _broadcast_to_identity_listers(
        identity,
        user,
        lambda: {
            "type": "identity_created",
            "identity": IdentitySerializer(
                IdentityHandler.get_identities([identity])[0]
            ).data,
        },
    )


@receiver(identity_signals.identity_updated)
def identity_updated(sender, identity, user, updated_fields=(), **kwargs):
    """Notify users who can list identities about updated identity details."""

    # Role and team changes alter neither the name nor who can be assigned.
    if "name" in updated_fields:
        _broadcast_workspace_identity(identity)
    _broadcast_to_identity_listers(
        identity,
        user,
        lambda: {
            "type": "identity_updated",
            "identity": IdentitySerializer(
                IdentityHandler.get_identities([identity])[0]
            ).data,
        },
    )


@receiver(identity_signals.identity_deleted)
def identity_deleted(sender, identity, user, **kwargs):
    """Notify users who can list identities that an identity was deleted."""

    _broadcast_workspace_identity(identity)
    _broadcast_to_identity_listers(
        identity,
        user,
        lambda: {"type": "identity_deleted", "identity_id": identity.id},
    )


@receiver(signals.workspace_invitation_updated_or_created)
def notify_workspace_invitation_created(
    sender, invitation, invited_user=None, **kwargs
):
    if invited_user is not None:
        serialized_data = UserWorkspaceInvitationSerializer(invitation).data
        transaction.on_commit(
            lambda: broadcast_to_users.delay(
                [invited_user.id],
                {
                    "type": "workspace_invitation_updated_or_created",
                    "invitation": serialized_data,
                },
            )
        )


@receiver(signals.workspace_invitation_accepted)
def notify_workspace_invitation_accepted(sender, invitation, user, **kwargs):
    # invitation will be deleted on commit, so serialize it now to have the id
    serialized_data = UserWorkspaceInvitationSerializer(invitation).data
    transaction.on_commit(
        lambda: broadcast_to_users.delay(
            [user.id],
            {
                "type": "workspace_invitation_accepted",
                "invitation": serialized_data,
            },
        )
    )


@receiver(signals.workspace_invitation_rejected)
def notify_workspace_invitation_rejected(sender, invitation, user, **kwargs):
    # invitation will be deleted on commit, so serialize it now to have the id
    serialized_data = UserWorkspaceInvitationSerializer(invitation).data
    transaction.on_commit(
        lambda: broadcast_to_users.delay(
            [user.id],
            {
                "type": "workspace_invitation_rejected",
                "invitation": serialized_data,
            },
        )
    )


@receiver(user_signals.user_password_changed)
def user_password_changed(sender, user, ignore_web_socket_id=None, **kwargs):
    transaction.on_commit(
        lambda: force_disconnect_users.delay(
            [user.id],
            [ignore_web_socket_id],
        )
    )


@receiver(jobs_signals.job_started)
def user_job_started(sender, job, user, **kwargs):
    from baserow.api.jobs.serializers import JobSerializer
    from baserow.core.jobs.registries import job_type_registry

    serializer = job_type_registry.get_serializer(job, JobSerializer)
    broadcast_to_users.delay(
        [user.id],
        {
            "type": "job_started",
            "job": serializer.data,
        },
        getattr(user, "web_socket_id", None),
    )
