from dataclasses import asdict, dataclass

from django.contrib.auth.models import AbstractUser
from django.utils.translation import gettext as _

from baserow.core.handler import CoreHandler
from baserow.core.notifications.handler import NotificationHandler
from baserow.core.notifications.models import Notification, NotificationRecipient
from baserow.core.notifications.registries import (
    EmailNotificationTypeMixin,
    NotificationType,
)
from baserow.core.prosemirror.utils import prosemirror_doc_to_plain_text
from baserow.core.types import PermissionCheck

from .handler import get_mention_snippets
from .models import DocsComment, DocsPage
from .operations import ReadDocsCommentsOperationType, ReadDocsPagesOperationType


@dataclass
class DocsPageMentionNotificationData:
    docs_id: int
    docs_name: str
    page_id: int
    page_title: str
    # The text of the paragraph the mention is in, shown in the email.
    snippet: str = ""


class DocsPageMentionNotificationType(EmailNotificationTypeMixin, NotificationType):
    type = "docs_page_mention"
    has_web_frontend_route = True

    @classmethod
    def notify_mentioned_users(
        cls, sender: AbstractUser, page: DocsPage, user_ids: set[int]
    ):
        """
        Notifies the mentioned users who can open the page. The sender and users
        without access to the docs, or outside its workspace, are skipped, so a
        mention can't point someone at a page they can't read.

        :param sender: The user who mentioned the others.
        :param page: The page they were mentioned on.
        :param user_ids: The ids of the mentioned users.
        """

        docs = page.docs
        workspace = docs.workspace
        candidates = workspace.users.filter(id__in=user_ids - {sender.id})
        checks = [
            PermissionCheck(user, ReadDocsPagesOperationType.type, docs)
            for user in candidates
        ]
        allowed = CoreHandler().check_multiple_permissions(checks, workspace)
        recipients = [check.actor for check in checks if allowed[check] is True]
        # Someone who still has an unread mention on this page isn't notified
        # again, for example when an undo brings a removed mention back.
        already_notified = set(
            NotificationRecipient.objects.filter(
                recipient__in=recipients,
                read=False,
                cleared=False,
                notification__type=cls.type,
                notification__data__page_id=page.id,
            ).values_list("recipient_id", flat=True)
        )
        recipients = [r for r in recipients if r.id not in already_notified]
        if not recipients:
            return

        snippets = get_mention_snippets(bytes(page.content))
        for recipient in recipients:
            data = DocsPageMentionNotificationData(
                docs_id=docs.id,
                docs_name=docs.name,
                page_id=page.id,
                page_title=page.title,
                snippet=snippets.get(recipient.id, ""),
            )
            NotificationHandler.create_direct_notification_for_users(
                notification_type=cls.type,
                recipients=[recipient],
                data=asdict(data),
                sender=sender,
                workspace=workspace,
            )

    @classmethod
    def delete_page_notifications(cls, page_ids: list[int]):
        """
        Removes the mentions of pages that are gone for good, so no notification
        points at a page that can't be opened anymore.
        """

        Notification.objects.filter(type=cls.type, data__page_id__in=page_ids).delete()

    @classmethod
    def get_notification_title_for_email(cls, notification, context):
        return _("%(sender)s mentioned you in %(page_title)s in %(docs_name)s.") % {
            "sender": notification.sender.first_name
            if notification.sender
            else _("An unknown user"),
            "page_title": notification.data["page_title"] or _("Untitled"),
            "docs_name": notification.data["docs_name"],
        }

    @classmethod
    def get_notification_description_for_email(cls, notification, context):
        return notification.data.get("snippet") or None


@dataclass
class DocsCommentNotificationData:
    docs_id: int
    docs_name: str
    page_id: int
    page_title: str
    thread_id: int
    comment_id: int
    # The ProseMirror document of the comment.
    message: dict

    @classmethod
    def from_comment(cls, comment: DocsComment) -> "DocsCommentNotificationData":
        thread = comment.thread
        page = thread.page
        return cls(
            docs_id=page.docs_id,
            docs_name=page.docs.name,
            page_id=page.id,
            page_title=page.title,
            thread_id=thread.id,
            comment_id=comment.id,
            message=comment.message,
        )


class DocsCommentNotificationTypeMixin(EmailNotificationTypeMixin):
    has_web_frontend_route = True

    @classmethod
    def notify_users(
        cls, sender: AbstractUser, comment: DocsComment, user_ids: set[int]
    ):
        """
        Notifies the given users who can read the comments of the docs. The
        sender and users outside the workspace are skipped, so a notification
        can't show a comment to someone who may not read it.

        :param sender: The user who wrote the comment.
        :param comment: The comment, with its thread, page and docs.
        :param user_ids: The ids of the users to notify.
        """

        docs = comment.thread.page.docs
        workspace = docs.workspace
        candidates = workspace.users.filter(id__in=user_ids - {sender.id})
        checks = [
            PermissionCheck(user, ReadDocsCommentsOperationType.type, docs)
            for user in candidates
        ]
        if not checks:
            return
        allowed = CoreHandler().check_multiple_permissions(checks, workspace)
        recipients = [check.actor for check in checks if allowed[check] is True]
        if not recipients:
            return

        NotificationHandler.create_direct_notification_for_users(
            notification_type=cls.type,
            recipients=recipients,
            data=asdict(DocsCommentNotificationData.from_comment(comment)),
            sender=sender,
            workspace=workspace,
        )

    @classmethod
    def get_notification_description_for_email(cls, notification, context):
        return prosemirror_doc_to_plain_text(notification.data["message"])

    @classmethod
    def _email_title_values(cls, notification) -> dict:
        return {
            "sender": notification.sender.first_name
            if notification.sender
            else _("An unknown user"),
            "page_title": notification.data["page_title"] or _("Untitled"),
            "docs_name": notification.data["docs_name"],
        }


class DocsCommentMentionNotificationType(
    DocsCommentNotificationTypeMixin, NotificationType
):
    type = "docs_comment_mention"

    @classmethod
    def get_notification_title_for_email(cls, notification, context):
        return _(
            "%(sender)s mentioned you in a comment on %(page_title)s in %(docs_name)s."
        ) % cls._email_title_values(notification)


class DocsCommentNotificationType(DocsCommentNotificationTypeMixin, NotificationType):
    """Tells the people taking part in a comment thread about a reply."""

    type = "docs_comment"

    @classmethod
    def get_notification_title_for_email(cls, notification, context):
        return _(
            "%(sender)s replied to a comment on %(page_title)s in %(docs_name)s."
        ) % cls._email_title_values(notification)


DOCS_COMMENT_NOTIFICATION_TYPES = [
    DocsCommentMentionNotificationType.type,
    DocsCommentNotificationType.type,
]


def delete_comment_notifications(
    comment_id: int | None = None,
    thread_id: int | None = None,
    page_ids: list[int] | None = None,
):
    """
    Removes the notifications about comments that are gone, so none points at a
    comment that can't be found anymore.

    :param comment_id: The id of a deleted comment.
    :param thread_id: The id of a deleted thread.
    :param page_ids: The ids of pages deleted for good.
    """

    queryset = Notification.objects.filter(type__in=DOCS_COMMENT_NOTIFICATION_TYPES)
    if comment_id is not None:
        queryset = queryset.filter(data__comment_id=comment_id)
    elif thread_id is not None:
        queryset = queryset.filter(data__thread_id=thread_id)
    else:
        queryset = queryset.filter(data__page_id__in=page_ids)
    queryset.delete()
