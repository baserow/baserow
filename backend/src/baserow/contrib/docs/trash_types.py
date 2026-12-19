from typing import Any, Optional

from django.utils.translation import gettext

from baserow.contrib.docs.models import DocsPage
from baserow.contrib.docs.operations import RestoreDocsPageOperationType
from baserow.core.models import TrashEntry
from baserow.core.signals import application_updated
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
        from baserow.contrib.docs.notification_types import (
            DocsPageMentionNotificationType,
            delete_comment_notifications,
        )

        DocsPageMentionNotificationType.delete_page_notifications([trashed_item.id])
        delete_comment_notifications(page_ids=[trashed_item.id])
        trashed_item.delete()

    def get_restore_operation_type(self) -> str:
        return RestoreDocsPageOperationType.type

    def get_restore_operation_context(self, trash_entry, trashed_item: DocsPage):
        # Pages have no permission scope of their own, the docs is checked.
        return trashed_item.docs
