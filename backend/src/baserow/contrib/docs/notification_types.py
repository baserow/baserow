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
from baserow.core.types import PermissionCheck

from .handler import get_mention_snippets
from .models import DocsPage
from .operations import ReadDocsPagesOperationType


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
