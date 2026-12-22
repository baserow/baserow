from django.contrib.auth import get_user_model
from django.db import models

from baserow.core.mixins import (
    CreatedAndUpdatedOnMixin,
    OrderableMixin,
    TrashableModelMixin,
)
from baserow.core.models import Application

User = get_user_model()


class Docs(Application):
    """
    An application holding a list of rich text pages that several people can
    edit at the same time.
    """

    def get_parent(self):
        return self.application_ptr


class DocsPage(
    TrashableModelMixin, CreatedAndUpdatedOnMixin, OrderableMixin, models.Model
):
    docs = models.ForeignKey(Docs, on_delete=models.CASCADE, related_name="pages")
    title = models.CharField(max_length=255, blank=True, default="")
    order = models.PositiveIntegerField()
    content = models.BinaryField(
        default=bytes,
        help_text="The Yjs document of the page, every edit merged into one state. "
        "The editor in the browser reads and writes this format.",
    )
    text = models.TextField(
        blank=True,
        default="",
        db_default="",
        help_text="The plain text of the page, kept in sync with the content so "
        "the page can be searched.",
    )

    class Meta:
        ordering = ("order", "id")

    @classmethod
    def get_last_order(cls, docs: Docs) -> int:
        # Trashed pages keep their place, so a restored page comes back where it was.
        queryset = cls.objects_and_trash.filter(docs=docs)
        return cls.get_highest_order_of_queryset(queryset) + 1


class DocsCommentThread(CreatedAndUpdatedOnMixin, models.Model):
    """
    A discussion about a part of a page, or about the whole page. The editor
    remembers which text it's about with `anchor`, so the page content doesn't
    refer to comments. A thread whose comments are all in the trash is hidden, and
    comes back when one of them is restored.
    """

    page = models.ForeignKey(
        DocsPage, on_delete=models.CASCADE, related_name="comment_threads"
    )
    anchor = models.TextField(
        blank=True,
        default="",
        db_default="",
        help_text="Where the commented text is, as the editor encodes it. Empty "
        "for comments on the whole page.",
    )
    quote = models.TextField(
        blank=True, default="", help_text="The commented text when the thread began."
    )
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    resolved_on = models.DateTimeField(null=True)
    resolved_by = models.ForeignKey(
        User, null=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ("created_on", "id")


class DocsComment(TrashableModelMixin, CreatedAndUpdatedOnMixin, models.Model):
    thread = models.ForeignKey(
        DocsCommentThread, on_delete=models.CASCADE, related_name="comments"
    )
    user = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    message = models.JSONField(help_text="The comment as a ProseMirror document.")
    mentions = models.ManyToManyField(
        User, related_name="docs_comment_mentions", blank=True
    )
    edited_on = models.DateTimeField(
        null=True,
        help_text="When the message was last edited. `updated_on` changes for "
        "other reasons too.",
    )

    class Meta:
        ordering = ("created_on", "id")
