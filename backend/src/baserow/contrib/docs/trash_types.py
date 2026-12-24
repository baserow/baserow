from typing import Any, Optional

from django.contrib.auth.models import AbstractUser
from django.utils.translation import gettext

from baserow.contrib.docs.models import DocsComment, DocsCommentThread, DocsPage
from baserow.contrib.docs.operations import (
    RestoreDocsCommentOperationType,
    RestoreDocsPageOperationType,
)
from baserow.core.exceptions import TrashItemDoesNotExist
from baserow.core.models import TrashEntry
from baserow.core.signals import application_updated
from baserow.core.trash.exceptions import CannotRestoreItemNotOwnedByUser
from baserow.core.trash.registries import TrashableItemType


class DocsPageTrashableItemType(TrashableItemType):
    type = "docs_page"
    model_class = DocsPage

    def get_parent(self, trashed_item: DocsPage) -> Optional[Any]:
        return trashed_item.docs

    def get_name(self, trashed_item: DocsPage) -> str:
        title = trashed_item.title or gettext("Untitled")
        return f"{title} ({trashed_item.id})"

    def trash(self, item_to_trash: DocsPage, requesting_user, trash_entry: TrashEntry):
        super().trash(item_to_trash, requesting_user, trash_entry)
        # The pages are part of the serialized docs, so this updates the list.
        application_updated.send(
            self, application=item_to_trash.docs, user=requesting_user
        )

    def restore(self, trashed_item: DocsPage, trash_entry: TrashEntry):
        super().restore(trashed_item, trash_entry)
        application_updated.send(self, application=trashed_item.docs, user=None)

    def permanently_delete_item(
        self, trashed_item: DocsPage, trash_item_lookup_cache=None
    ):
        from baserow.contrib.docs.notification_types import delete_page_notifications

        delete_page_notifications([trashed_item.id])
        trashed_item.delete()

    def get_restore_operation_type(self) -> str:
        return RestoreDocsPageOperationType.type

    def get_restore_operation_context(self, trash_entry, trashed_item: DocsPage):
        # Pages have no permission scope of their own, the docs is checked.
        return trashed_item.docs


class DocsCommentTrashableItemType(TrashableItemType):
    type = "docs_comment"
    model_class = DocsComment

    def lookup_trashed_item(self, trashed_entry, trash_item_lookup_cache=None):
        # The content of the page can be megabytes, and isn't needed.
        try:
            return (
                DocsComment.trash.select_related("thread__page__docs__workspace")
                .defer("thread__page__content", "thread__page__text")
                .get(id=trashed_entry.trash_item_id)
            )
        except DocsComment.DoesNotExist:
            raise TrashItemDoesNotExist()

    def get_parent(self, trashed_item: DocsComment) -> Optional[Any]:
        return trashed_item.thread.page

    def get_name(self, trashed_item: DocsComment) -> str:
        # Without the text: everyone can see the entry once the author's account
        # is deleted.
        return ""

    def get_owner(self, trashed_item: DocsComment) -> Optional[AbstractUser]:
        # Only the author sees the comment in the trash and can restore it.
        return trashed_item.user

    def get_additional_restoration_data(self, trashed_item: DocsComment) -> dict:
        from baserow.contrib.docs.notification_types import (
            get_unread_comment_notifications,
        )

        return {
            "unread_notifications": get_unread_comment_notifications(trashed_item.id)
        }

    def trash(
        self, item_to_trash: DocsComment, requesting_user, trash_entry: TrashEntry
    ):
        from baserow.contrib.docs.notification_types import (
            delete_comment_notifications,
        )

        super().trash(item_to_trash, requesting_user, trash_entry)
        delete_comment_notifications(item_to_trash.id)

    def restore(self, trashed_item: DocsComment, trash_entry: TrashEntry):
        from baserow.contrib.docs.notification_types import (
            restore_comment_notifications,
        )
        from baserow.contrib.docs.service import DocsService

        # The trash lets anyone restore an item whose owner was deleted.
        if trashed_item.user_id is None:
            raise CannotRestoreItemNotOwnedByUser()
        super().restore(trashed_item, trash_entry)
        restore_comment_notifications(
            trashed_item,
            trash_entry.additional_restoration_data.get("unread_notifications", {}),
        )
        # Without a user, so whoever restores it gets the update too.
        DocsService().thread_changed(None, trashed_item.thread)

    def permanently_delete_item(
        self, trashed_item: DocsComment, trash_item_lookup_cache=None
    ):
        trashed_item.delete()
        # Locked, so nobody can reply while the thread goes with its last comment.
        # After the comment, in the order a restore locks them too.
        thread = DocsCommentThread.objects.select_for_update().get(
            id=trashed_item.thread_id
        )
        if not DocsComment.objects_and_trash.filter(thread=thread).exists():
            thread.delete()

    def get_restore_operation_type(self) -> str:
        return RestoreDocsCommentOperationType.type

    def get_restore_operation_context(self, trash_entry, trashed_item: DocsComment):
        return trashed_item.thread.page.docs
