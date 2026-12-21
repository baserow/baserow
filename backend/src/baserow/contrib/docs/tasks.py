from collections import defaultdict

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

from baserow.config.celery import app
from baserow.contrib.docs.models import Docs
from baserow.contrib.docs.object_scopes import DocsObjectScopeType
from baserow.contrib.docs.operations import ReadDocsPagesOperationType
from baserow.contrib.docs.ws.pages import DocsPageType
from baserow.core.exceptions import PermissionException
from baserow.core.models import Workspace
from baserow.core.object_scopes import (
    ApplicationObjectScopeType,
    WorkspaceObjectScopeType,
)
from baserow.core.registries import (
    PermissionManagerType,
    object_scope_type_registry,
    subject_type_registry,
)
from baserow.core.subjects import UserSubjectType
from baserow.ws.tasks import send_messages_to_channel_group
from baserow.ws.types import ChannelGroupMessage


def unsubscribe_subject_from_docs(
    subject_id: int,
    subject_type_name: str,
    scope_id: int,
    scope_type_name: str,
    workspace_id: int,
    permission_manager: PermissionManagerType | None = None,
):
    """
    Closes the docs pages that the users of a subject have open within a scope,
    so their sockets stop receiving edits. With a permission manager, only users
    who can no longer read the docs are removed.

    :param subject_id: The id of the subject, such as a user or a team.
    :param subject_type_name: The name of the subject type.
    :param scope_id: The id of the scope they lost access to.
    :param scope_type_name: The name of the scope type.
    :param workspace_id: The id of the workspace of the scope.
    :param permission_manager: Checks who still has access, if given.
    """

    scope_type = object_scope_type_registry.get(scope_type_name)
    # A role on a database or a table doesn't reach any docs.
    if scope_type_name not in (
        WorkspaceObjectScopeType.type,
        ApplicationObjectScopeType.type,
        DocsObjectScopeType.type,
    ):
        return

    subject_type = subject_type_registry.get(subject_type_name)
    subject = subject_type_registry.get_subject(
        subject_type_name, subject_id, include_trash=True
    )
    model = scope_type.model_class
    # The docs may have been trashed since the role changed.
    scope = getattr(model, "objects_and_trash", model.objects).get(pk=scope_id)
    users = subject_type.get_users_included_in_subject(subject)
    # Trashed docs too: one restored later would otherwise reach them again.
    all_docs = Docs.objects_and_trash.filter(
        DocsObjectScopeType().get_filter_for_scope_type(scope_type, [scope])
    )
    workspace = Workspace.objects.get(id=workspace_id)

    page_type = DocsPageType()
    user_ids_per_group = defaultdict(set)
    for docs in all_docs:
        group_name = page_type.get_permission_channel_group_name(docs.id)
        for user in users:
            if permission_manager is not None:
                try:
                    permission_manager.check_permissions(
                        user,
                        ReadDocsPagesOperationType.type,
                        workspace=workspace,
                        context=docs,
                    )
                    continue
                except PermissionException:
                    pass
            user_ids_per_group[group_name].add(user.id)

    async_to_sync(send_messages_to_channel_group)(
        get_channel_layer(),
        [
            ChannelGroupMessage(
                group_name,
                {
                    "type": "users_removed_from_permission_group",
                    "user_ids_to_remove": list(user_ids),
                    "permission_group_name": group_name,
                },
            )
            for group_name, user_ids in user_ids_per_group.items()
        ],
    )


@app.task(bind=True)
def unsubscribe_user_from_docs_of_workspace(self, user_id: int, workspace_id: int):
    """
    Closes the docs pages a user has open in a workspace they were removed from,
    so their sockets stop receiving the edits.

    :param user_id: The id of the removed user.
    :param workspace_id: The id of the workspace they were removed from.
    """

    unsubscribe_subject_from_docs(
        user_id,
        UserSubjectType.type,
        workspace_id,
        WorkspaceObjectScopeType.type,
        workspace_id,
    )
