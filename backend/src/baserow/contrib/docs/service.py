import base64

from django.contrib.auth.models import AbstractUser
from django.db import transaction

from baserow.core.feature_flags import FF_DOCS, feature_flag_is_enabled
from baserow.core.handler import CoreHandler
from baserow.core.models import Workspace
from baserow.core.signals import application_updated
from baserow.core.trash.handler import TrashHandler
from baserow.ws.registries import page_registry
from baserow.ws.tasks import broadcast_to_channel_group

from .exceptions import DocsLastPageCannotBeDeleted
from .handler import DocsHandler
from .models import Docs, DocsPage
from .notification_types import DocsPageMentionNotificationType
from .operations import (
    CreateDocsPageOperationType,
    DeleteDocsPageOperationType,
    OrderDocsPagesOperationType,
    ReadDocsPagesOperationType,
    UpdateDocsPageOperationType,
)
from .trash_types import DocsPageTrashableItemType


class DocsService:
    """
    Checks the feature flag and permissions before changing docs pages. Changes to
    the list of pages are sent to the workspace with the `application_updated`
    signal, because the pages are part of the serialized application.
    """

    def __init__(self):
        self.handler = DocsHandler()

    def check_access(
        self, user: AbstractUser, operation: str, workspace: Workspace, docs: Docs
    ):
        feature_flag_is_enabled(FF_DOCS, user=user, raise_if_disabled=True)
        CoreHandler().check_permissions(
            user, operation, workspace=workspace, context=docs
        )

    def _get_page(
        self,
        user: AbstractUser,
        page_id: int,
        operation: str,
        with_content: bool = False,
    ) -> DocsPage:
        # The content can be megabytes, so it's only loaded when it's needed.
        base_queryset = DocsPage.objects.defer("text")
        if not with_content:
            base_queryset = base_queryset.defer("content", "text")
        page = self.handler.get_page(page_id, base_queryset=base_queryset)
        self.check_access(user, operation, page.docs.workspace, page.docs)
        return page

    def create_page(self, user: AbstractUser, docs_id: int, title: str) -> DocsPage:
        docs = self.handler.get_docs(docs_id)
        self.check_access(user, CreateDocsPageOperationType.type, docs.workspace, docs)
        page = self.handler.create_page(docs, title)
        application_updated.send(self, application=docs, user=user)
        return page

    def update_page(self, user: AbstractUser, page_id: int, title: str) -> DocsPage:
        page = self._get_page(user, page_id, UpdateDocsPageOperationType.type)
        page = self.handler.update_page(page, title)
        application_updated.send(self, application=page.docs, user=user)
        return page

    def delete_page(self, user: AbstractUser, page_id: int) -> DocsPage:
        """
        Moves a page to the trash. The trash type tells everyone with the docs
        open that it's gone.

        :raises DocsLastPageCannotBeDeleted: If it's the only page left.
        """

        page = self._get_page(user, page_id, DeleteDocsPageOperationType.type)
        # Locks the docs, so two people deleting its last two pages at the same
        # time can't leave it empty.
        self.handler.get_docs(
            page.docs_id, base_queryset=Docs.objects.select_for_update(of=("self",))
        )
        # A docs without pages has nothing to open, so the last one stays.
        if (
            not DocsPage.objects.filter(docs_id=page.docs_id)
            .exclude(id=page.id)
            .exists()
        ):
            raise DocsLastPageCannotBeDeleted
        TrashHandler.trash(user, page.docs.workspace, page.docs, page)
        return page

    def restore_page(self, user: AbstractUser, page_id: int) -> None:
        """
        Restores a page from the trash, for undo and redo. The trash checks the
        restore permission on the docs.
        """

        feature_flag_is_enabled(FF_DOCS, user=user, raise_if_disabled=True)
        TrashHandler.restore_item(user, DocsPageTrashableItemType.type, page_id)

    def order_pages(
        self, user: AbstractUser, docs_id: int, order: list[int]
    ) -> list[int]:
        docs = self.handler.get_docs(docs_id)
        self.check_access(user, OrderDocsPagesOperationType.type, docs.workspace, docs)
        full_order = self.handler.order_pages(docs, order)
        application_updated.send(self, application=docs, user=user)
        return full_order

    def get_page_content(self, user: AbstractUser, page_id: int) -> DocsPage:
        return self._get_page(
            user, page_id, ReadDocsPagesOperationType.type, with_content=True
        )

    def update_page_content(
        self, user: AbstractUser, page_id: int, update: bytes
    ) -> DocsPage:
        """
        Merges a Yjs update into the page, notifies the users it newly mentions,
        then sends it to everyone else who has the docs application open, so
        their editors apply it too.
        """

        page = self._get_page(user, page_id, UpdateDocsPageOperationType.type)
        page, newly_mentioned = self.handler.update_page_content(page.id, update)
        if newly_mentioned:
            DocsPageMentionNotificationType.notify_mentioned_users(
                user, page, newly_mentioned
            )

        payload = {
            "type": "docs_page_content_updated",
            "docs_id": page.docs_id,
            "page_id": page.id,
            "update": base64.b64encode(update).decode(),
        }
        web_socket_id = getattr(user, "web_socket_id", None)
        group_name = page_registry.get("docs").get_group_name(docs_id=page.docs_id)
        # Not kept for replay: open pages fetch their content again after a
        # reconnect, and every few keystrokes would count toward the replay limit.
        transaction.on_commit(
            lambda: broadcast_to_channel_group.delay(
                group_name, payload, web_socket_id, record=False
            )
        )
        return page
