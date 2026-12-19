from django.db import models

from baserow.core.mixins import (
    CreatedAndUpdatedOnMixin,
    OrderableMixin,
    TrashableModelMixin,
)
from baserow.core.models import Application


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
