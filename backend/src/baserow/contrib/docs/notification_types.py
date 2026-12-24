import itertools
from dataclasses import asdict, dataclass

from django.contrib.auth.models import AbstractUser
from django.db import transaction
from django.db.models import QuerySet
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
from baserow.ws.tasks import broadcast_to_users_individual_payloads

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
    ) -> list[NotificationRecipient]:
        """
        Notifies the given users who can read the comments of the docs. The
        sender and users outside the workspace are skipped, so a notification
        can't show a comment to someone who may not read it.

        :param sender: The user who wrote the comment.
        :param comment: The comment, with its thread, page and docs.
        :param user_ids: The ids of the users to notify.
        :return: The notifications of the users who got one.
        """

        docs = comment.thread.page.docs
        workspace = docs.workspace
        candidates = workspace.users.filter(id__in=user_ids - {sender.id})
        checks = [
            PermissionCheck(user, ReadDocsCommentsOperationType.type, docs)
            for user in candidates
        ]
        if not checks:
            return []
        allowed = CoreHandler().check_multiple_permissions(checks, workspace)
        recipients = [check.actor for check in checks if allowed[check] is True]
        if not recipients:
            return []

        return NotificationHandler.create_direct_notification_for_users(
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

# Keeps a message well below the 1 MB every channel layer accepts.
DELETED_NOTIFICATIONS_BATCH_SIZE = 5000


def _delete_notifications(notifications: QuerySet[Notification]):
    """
    Deletes the notifications, also from the lists and unread counts of open
    browsers.
    """

    recipients = NotificationRecipient.objects.filter(
        notification__in=notifications, queued=False
    )
    deleted = list(
        recipients.values_list(
            "recipient_id", "notification_id", "workspace_id", "read"
        )
    )
    notifications.delete()

    def broadcast():
        # In batches, as a whole docs can have more than fits in one message.
        for batch in itertools.batched(deleted, DELETED_NOTIFICATIONS_BATCH_SIZE):
            payloads = {}
            for user_id, notification_id, workspace_id, read in batch:
                payload = payloads.setdefault(
                    str(user_id),
                    {"type": "notifications_deleted", "notifications": []},
                )
                payload["notifications"].append(
                    {
                        "id": notification_id,
                        "workspace_id": workspace_id,
                        "unread": not read,
                    }
                )
            broadcast_to_users_individual_payloads.delay(payloads)

    transaction.on_commit(broadcast)


def delete_comment_notifications(comment_id: int):
    """
    Removes the notifications about a deleted comment, so none points at a comment
    that can't be found anymore.
    """

    _delete_notifications(
        Notification.objects.filter(
            type__in=DOCS_COMMENT_NOTIFICATION_TYPES,
            data__contains={"comment_id": comment_id},
        )
    )


def get_unread_comment_notifications(comment_id: int) -> dict[str, list]:
    """
    :return: The users who haven't read their notification about the comment, by
        notification type, as pairs of their id and whether it still has to be
        e-mailed. It's kept in the trash as JSON.
    """

    recipients = NotificationRecipient.objects.filter(
        notification__type__in=DOCS_COMMENT_NOTIFICATION_TYPES,
        notification__data__contains={"comment_id": comment_id},
        read=False,
    ).values_list("notification__type", "recipient_id", "email_scheduled")
    unread = {}
    for notification_type, user_id, email_scheduled in recipients:
        unread.setdefault(notification_type, []).append((user_id, email_scheduled))
    return unread


def restore_comment_notifications(comment: DocsComment, unread: dict[str, list]):
    """
    Notifies the users again who hadn't read their notification when the comment
    was deleted, without a second e-mail.

    :param comment: The restored comment, with its thread, page and docs.
    :param unread: What `get_unread_comment_notifications` returned back then.
    """

    for notification_type in (
        DocsCommentMentionNotificationType,
        DocsCommentNotificationType,
    ):
        email_scheduled = dict(unread.get(notification_type.type, []))
        recipients = notification_type.notify_users(
            comment.user, comment, set(email_scheduled)
        )
        NotificationRecipient.objects.filter(
            id__in=[r.id for r in recipients if not email_scheduled[r.recipient_id]]
        ).update(email_scheduled=False)


def delete_page_notifications(page_ids: list[int]):
    """
    Removes the notifications about pages that are gone for good and their
    comments, so none points at a page that can't be opened anymore.
    """

    _delete_notifications(
        Notification.objects.filter(
            type__in=[
                DocsPageMentionNotificationType.type,
                *DOCS_COMMENT_NOTIFICATION_TYPES,
            ],
            data__page_id__in=page_ids,
        )
    )
