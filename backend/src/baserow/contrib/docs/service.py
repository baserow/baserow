import base64
from datetime import datetime

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractUser
from django.db import transaction
from django.db.models import DateTimeField, Func

from baserow.core.action.handler import is_replaying_action
from baserow.core.feature_flags import FF_DOCS, feature_flag_is_enabled
from baserow.core.handler import CoreHandler
from baserow.core.models import Workspace
from baserow.core.signals import application_updated
from baserow.core.trash.handler import TrashHandler
from baserow.ws.registries import page_registry
from baserow.ws.tasks import broadcast_to_channel_group

from .exceptions import DocsLastPageCannotBeDeleted, UserNotDocsCommentAuthor
from .handler import THREAD_HAS_COMMENTS, DocsHandler
from .models import Docs, DocsComment, DocsCommentThread, DocsPage
from .notification_types import (
    DocsCommentMentionNotificationType,
    DocsCommentNotificationType,
    DocsPageMentionNotificationType,
)
from .operations import (
    CreateDocsCommentOperationType,
    CreateDocsPageOperationType,
    DeleteDocsCommentOperationType,
    DeleteDocsPageOperationType,
    OrderDocsPagesOperationType,
    ReadDocsCommentsOperationType,
    ReadDocsPagesOperationType,
    UpdateDocsCommentOperationType,
    UpdateDocsPageOperationType,
)
from .trash_types import DocsCommentTrashableItemType, DocsPageTrashableItemType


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

    # Comments

    def thread_changed(
        self, user: AbstractUser | None, thread: DocsCommentThread
    ) -> DocsCommentThread:
        """
        Loads the thread with its comments, as the API returns it, and sends it
        to everyone else who has the docs open, once the change is saved. A
        thread without comments left is gone.

        :param user: The user who changed it. Without one, everybody gets it.
        :param thread: The changed thread, with its page.
        :return: The thread with its comments and page.
        """

        from .api.serializers import DocsCommentThreadSerializer

        page = thread.page
        docs_id = page.docs_id
        # Every change moves `updated_on` on. The update waits for the row lock
        # of any other change to the thread, and takes the time after it, so
        # clients can tell an older copy that arrives late from a newer one.
        DocsCommentThread.objects.filter(id=thread.id).update(
            updated_on=Func(function="CLOCK_TIMESTAMP", output_field=DateTimeField())
        )
        thread = self.handler.get_comment_threads().get(id=thread.id)
        thread.page = page
        payload = {
            "type": "docs_comment_thread_updated",
            "docs_id": docs_id,
            "page_id": page.id,
            "thread": DocsCommentThreadSerializer(thread).data,
        }
        web_socket_id = getattr(user, "web_socket_id", None)
        group_name = page_registry.get("docs").get_group_name(docs_id=docs_id)
        transaction.on_commit(
            lambda: broadcast_to_channel_group.delay(group_name, payload, web_socket_id)
        )
        return thread

    def _get_comment_thread(
        self, user: AbstractUser, thread_id: int, operation: str
    ) -> DocsCommentThread:
        # Locked, so a reply can't land in a thread that's being deleted for good
        # with its last comment.
        thread = self.handler.get_comment_thread(
            thread_id,
            base_queryset=DocsCommentThread.objects.select_for_update(of=("self",)),
        )
        docs = thread.page.docs
        self.check_access(user, operation, docs.workspace, docs)
        return thread

    def _get_own_comment(
        self, user: AbstractUser, comment_id: int, operation: str
    ) -> DocsComment:
        """
        :raises UserNotDocsCommentAuthor: If someone else wrote the comment.
        """

        comment = self.handler.get_comment(comment_id)
        docs = comment.thread.page.docs
        self.check_access(user, operation, docs.workspace, docs)
        if comment.user_id != user.id:
            raise UserNotDocsCommentAuthor
        return comment

    def list_comment_threads(
        self, user: AbstractUser, page_id: int
    ) -> list[DocsCommentThread]:
        """
        :return: Every comment thread of the page, resolved ones included, with
            their comments.
        """

        page = self._get_page(user, page_id, ReadDocsCommentsOperationType.type)
        return list(
            self.handler.get_comment_threads().filter(THREAD_HAS_COMMENTS, page=page)
        )

    def create_comment_thread(
        self,
        user: AbstractUser,
        page_id: int,
        message: dict,
        quote: str = "",
        anchor: str = "",
    ) -> DocsCommentThread:
        """
        Starts a comment thread on a page and notifies the users it mentions.

        :return: The thread with its first comment.
        """

        page = self._get_page(user, page_id, CreateDocsCommentOperationType.type)
        thread, comment, mentions = self.handler.create_comment_thread(
            user, page, message, quote=quote, anchor=anchor
        )
        DocsCommentMentionNotificationType.notify_users(
            user, comment, {mention.id for mention in mentions}
        )
        return self.thread_changed(user, thread)

    def create_comment(
        self, user: AbstractUser, thread_id: int, message: dict
    ) -> tuple[DocsCommentThread, DocsComment]:
        """
        Replies to a comment thread. The users the reply mentions get a mention
        notification, and the others taking part in the thread a reply one.

        :return: The thread with all its comments, and the reply.
        """

        thread = self._get_comment_thread(
            user, thread_id, CreateDocsCommentOperationType.type
        )
        comment, mentions = self.handler.create_comment(user, thread, message)
        mentioned_ids = {mention.id for mention in mentions}
        DocsCommentMentionNotificationType.notify_users(user, comment, mentioned_ids)
        participant_ids = set(
            thread.comments.exclude(user=None).values_list("user_id", flat=True)
        )
        if thread.created_by_id is not None:
            participant_ids.add(thread.created_by_id)
        DocsCommentNotificationType.notify_users(
            user, comment, participant_ids - mentioned_ids
        )
        return self.thread_changed(user, thread), comment

    def update_comment(
        self, user: AbstractUser, comment_id: int, message: dict
    ) -> tuple[DocsCommentThread, DocsComment]:
        """
        Changes the message of one's own comment, and notifies only the users
        the edit newly mentions.

        :return: The thread with all its comments, and the edited one.
        """

        comment = self._get_own_comment(
            user, comment_id, UpdateDocsCommentOperationType.type
        )
        comment, new_mentions = self.handler.update_comment(comment, message)
        # Undo and redo bring back mentions that were already notified.
        if not is_replaying_action():
            DocsCommentMentionNotificationType.notify_users(
                user, comment, {mention.id for mention in new_mentions}
            )
        return self.thread_changed(user, comment.thread), comment

    def resolve_comment_thread(
        self,
        user: AbstractUser,
        thread_id: int,
        resolved: bool,
        original_resolver_id: int | None = None,
        original_resolved_on: datetime | None = None,
    ) -> DocsCommentThread:
        """
        Resolves or reopens a comment thread.

        :param original_resolver_id: Undoing a reopen brings back who resolved
            the thread, rather than the user who undoes it.
        :param original_resolved_on: When they resolved it. Without it, the user
            resolves the thread now.
        :return: The thread with all its comments.
        """

        thread = self._get_comment_thread(
            user, thread_id, UpdateDocsCommentOperationType.type
        )
        resolver = user
        if original_resolved_on is not None:
            # Their account may be deleted by now.
            resolver = (
                get_user_model()
                .objects_and_identities.filter(id=original_resolver_id)
                .first()
            )
        thread = self.handler.resolve_comment_thread(
            resolver, thread, resolved, original_resolved_on
        )
        return self.thread_changed(user, thread)

    def delete_comment(
        self, user: AbstractUser, comment_id: int
    ) -> tuple[DocsCommentThread, DocsComment]:
        """
        Moves one's own comment to the trash, with its notifications.

        :return: The thread with the comments left in it, and the deleted one.
        """

        comment = self._get_own_comment(
            user, comment_id, DeleteDocsCommentOperationType.type
        )
        docs = comment.thread.page.docs
        TrashHandler.trash(user, docs.workspace, docs, comment)
        return self.thread_changed(user, comment.thread), comment

    def restore_comment(self, user: AbstractUser, comment_id: int) -> None:
        """
        Restores one's own comment from the trash, for undo and redo. The trash
        checks the restore permission and the author.
        """

        feature_flag_is_enabled(FF_DOCS, user=user, raise_if_disabled=True)
        TrashHandler.restore_item(user, DocsCommentTrashableItemType.type, comment_id)
