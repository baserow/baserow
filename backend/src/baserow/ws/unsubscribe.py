from collections import defaultdict
from collections.abc import Callable, Iterable
from typing import Any

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

from baserow.core.exceptions import PermissionException
from baserow.core.models import Workspace
from baserow.core.registries import (
    PermissionManagerType,
    object_scope_type_registry,
    subject_type_registry,
)
from baserow.ws.registries import PageType
from baserow.ws.tasks import send_messages_to_channel_group
from baserow.ws.types import ChannelGroupMessage


def unsubscribe_subject_from_pages(
    subject_id: int,
    subject_type_name: str,
    scope_id: int,
    scope_type_name: str,
    workspace_id: int,
    get_objects: Callable[[Any], Iterable],
    page_type: PageType,
    operation_type_name: str,
    permission_manager: PermissionManagerType | None = None,
):
    """
    Closes the realtime pages that the users of a subject have open within a scope,
    so their sockets stop receiving events. With a permission manager, only users
    who can no longer read the object of the page are removed.

    :param subject_id: The id of the subject, such as a user or a team.
    :param subject_type_name: The name of the subject type.
    :param scope_id: The id of the scope they lost access to.
    :param scope_type_name: The name of the scope type.
    :param workspace_id: The id of the workspace of the scope.
    :param get_objects: Returns the objects in the given scope that have a page of
        `page_type`, such as its tables.
    :param page_type: The page type to unsubscribe from.
    :param operation_type_name: The operation someone needs to keep the page open.
    :param permission_manager: Checks who still has access, if given.
    """

    workspace = Workspace.objects.get(pk=workspace_id)
    subject_type = subject_type_registry.get(subject_type_name)
    subject = subject_type_registry.get_subject(
        subject_type_name, subject_id, include_trash=True
    )
    model = object_scope_type_registry.get(scope_type_name).model_class
    # The scope may have been trashed since the role changed.
    scope = getattr(model, "objects_and_trash", model.objects).get(pk=scope_id)
    users = subject_type.get_users_included_in_subject(subject)

    user_ids_per_group = defaultdict(set)
    for obj in get_objects(scope):
        group_name = page_type.get_permission_channel_group_name(obj.id)
        for user in users:
            if permission_manager is not None:
                try:
                    permission_manager.check_permissions(
                        user, operation_type_name, workspace=workspace, context=obj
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
