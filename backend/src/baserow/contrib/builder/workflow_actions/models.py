from django.contrib.contenttypes.models import ContentType
from django.db import models

from django_cte import CTEManager

from baserow.contrib.builder.elements.models import Element, NavigationElementMixin
from baserow.contrib.builder.pages.models import Page
from baserow.core.formula.field import FormulaField
from baserow.core.managers import NoTrashManager, TrashOnlyManager
from baserow.core.mixins import OrderableMixin
from baserow.core.registry import ModelRegistryMixin
from baserow.core.services.models import Service
from baserow.core.workflow_actions.models import WorkflowAction


class EventTypes(models.TextChoices):
    CLICK = "click"
    CHANGE = "change"
    SUBMIT = "submit"
    AFTER_LOGIN = "after_login"


class BuilderWorkflowActionManager(NoTrashManager):
    """
    By default, we only return workflow actions that are not themselves trashed
    (inherited from `NoTrashManager`) and that aren't associated with a trashed
    element.
    """

    def get_queryset(self):
        # `exclude` rather than `filter(element__trashed=False)` so that
        # page-scoped actions, whose `element` is NULL, are still returned.
        # An `element__trashed=False` filter is an inner join that would
        # silently drop those NULL-element rows.
        return super().get_queryset().exclude(element__trashed=True)


class BuilderWorkflowAction(
    WorkflowAction,
    OrderableMixin,
):
    order = models.PositiveIntegerField()
    content_type = models.ForeignKey(
        ContentType,
        verbose_name="content type",
        related_name="builder_workflow_actions",
        on_delete=models.CASCADE,
    )
    event = models.CharField(
        max_length=60,
        help_text="The event that triggers the execution",
    )
    page = models.ForeignKey(Page, on_delete=models.CASCADE)
    element = models.ForeignKey(
        Element, on_delete=models.CASCADE, null=True, default=None
    )

    # Overrides `TrashableModelMixin.trashed` solely to add `db_default` so the
    # column keeps a database-level default.
    trashed = models.BooleanField(default=False, db_default=False, db_index=True)

    # The default manager hides actions that are trashed themselves or whose element
    # has been trashed. `trash`/`objects_and_trash` come from `TrashableModelMixin` and
    # are used for the workflow action's own trash/restore. Use
    # `objects_including_trashed_elements` in the rare places that must operate on
    # actions regardless of their element's trash state, such as cleaning them up when
    # the element is permanently deleted.
    objects = BuilderWorkflowActionManager()
    trash = TrashOnlyManager()
    objects_and_trash = CTEManager()
    objects_including_trashed_elements = models.Manager()

    @classmethod
    def is_dynamic_event(cls, event: str) -> bool:
        """
        :return: Whether the given event is dynamically generated.
        """

        default_event_types = [e.value for e in EventTypes]
        return event and event not in default_event_types

    @classmethod
    def get_event_type(cls, event: str) -> str:
        """
        :return: The kind of event, without the uid that a dynamic event, like a
            click on a table button (`{uid}_click`), starts with.
        """

        if cls.is_dynamic_event(event):
            return event.rsplit("_", 1)[-1]
        return event

    @staticmethod
    def get_type_registry() -> ModelRegistryMixin:
        from baserow.contrib.builder.workflow_actions.registries import (
            builder_workflow_action_type_registry,
        )

        return builder_workflow_action_type_registry

    def get_parent(self):
        return self.page

    @classmethod
    def get_last_order_element_scope(cls, element: Element):
        queryset = BuilderWorkflowAction.objects.filter(element=element)
        return cls.get_highest_order_of_queryset(queryset) + 1

    @classmethod
    def get_last_order_page_scope(cls, page: Page):
        queryset = BuilderWorkflowAction.objects.filter(page=page, element=None)
        return cls.get_highest_order_of_queryset(queryset) + 1

    class Meta:
        ordering = ("order", "id")


class NotificationWorkflowAction(BuilderWorkflowAction):
    title = FormulaField(default="")
    description = FormulaField(default="")


class OpenPageWorkflowAction(BuilderWorkflowAction, NavigationElementMixin):
    pass


class LogoutWorkflowAction(BuilderWorkflowAction):
    pass


class CloseModalWorkflowAction(BuilderWorkflowAction):
    """Closes the modal the page of the triggering element is displayed in."""

    pass


class RefreshDataSourceWorkflowAction(BuilderWorkflowAction):
    data_source = models.ForeignKey(
        "builder.DataSource",
        null=True,
        on_delete=models.SET_NULL,
        help_text="The data source we want to refresh for this action.",
    )


class BuilderWorkflowServiceAction(BuilderWorkflowAction):
    service = models.ForeignKey(
        Service,
        help_text="The service which this action is associated with.",
        on_delete=models.CASCADE,
    )

    class Meta:
        abstract = True


class LocalBaserowCreateRowWorkflowAction(BuilderWorkflowServiceAction): ...


class LocalBaserowCreateRowsWorkflowAction(BuilderWorkflowServiceAction): ...


class LocalBaserowUpdateRowWorkflowAction(BuilderWorkflowServiceAction): ...


class LocalBaserowUpdateRowsWorkflowAction(BuilderWorkflowServiceAction): ...


class LocalBaserowDeleteRowWorkflowAction(BuilderWorkflowServiceAction): ...


class CoreHTTPRequestWorkflowAction(BuilderWorkflowServiceAction): ...


class CoreSMTPEmailWorkflowAction(BuilderWorkflowServiceAction): ...


class CoreCSVFileReaderWorkflowAction(BuilderWorkflowServiceAction): ...


class CoreStartWorkflowWorkflowAction(BuilderWorkflowServiceAction): ...


class AIAgentWorkflowAction(BuilderWorkflowServiceAction): ...


class SlackWriteMessageWorkflowAction(BuilderWorkflowServiceAction): ...


class GoogleGmailSendEmailWorkflowAction(BuilderWorkflowServiceAction): ...


class GoogleDriveListFilesWorkflowAction(BuilderWorkflowServiceAction): ...


class GoogleDriveGetFileWorkflowAction(BuilderWorkflowServiceAction): ...


class GoogleDriveDownloadFileWorkflowAction(BuilderWorkflowServiceAction): ...


class GoogleDriveExportFileWorkflowAction(BuilderWorkflowServiceAction): ...


class GoogleDriveUploadFileWorkflowAction(BuilderWorkflowServiceAction): ...


class GoogleDriveCopyFileWorkflowAction(BuilderWorkflowServiceAction): ...


class GoogleDriveCreateFolderWorkflowAction(BuilderWorkflowServiceAction): ...


class GoogleDocsCreateDocumentWorkflowAction(BuilderWorkflowServiceAction): ...


class GoogleDocsAppendTextWorkflowAction(BuilderWorkflowServiceAction): ...


class GoogleDocsReplaceTextWorkflowAction(BuilderWorkflowServiceAction): ...


class GoogleDocsCreateFromTemplateWorkflowAction(BuilderWorkflowServiceAction): ...
