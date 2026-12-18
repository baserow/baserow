from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

from baserow.config.celery import app
from baserow.contrib.docs.models import Docs
from baserow.contrib.docs.ws.pages import DocsPageType
from baserow.ws.tasks import send_messages_to_channel_group
from baserow.ws.types import ChannelGroupMessage


@app.task(bind=True)
def unsubscribe_user_from_docs_of_workspace(self, user_id: int, workspace_id: int):
    """
    Closes the docs pages a user has open in a workspace they were removed from,
    so their sockets stop receiving the edits.

    :param user_id: The id of the removed user.
    :param workspace_id: The id of the workspace they were removed from.
    """

    page_type = DocsPageType()
    group_names = [
        page_type.get_permission_channel_group_name(docs_id)
        for docs_id in Docs.objects_and_trash.filter(
            workspace_id=workspace_id
        ).values_list("id", flat=True)
    ]
    async_to_sync(send_messages_to_channel_group)(
        get_channel_layer(),
        [
            ChannelGroupMessage(
                group_name,
                {
                    "type": "users_removed_from_permission_group",
                    "user_ids_to_remove": [user_id],
                    "permission_group_name": group_name,
                },
            )
            for group_name in group_names
        ],
    )
