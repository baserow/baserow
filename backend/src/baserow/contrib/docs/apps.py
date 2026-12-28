from django.apps import AppConfig


class DocsConfig(AppConfig):
    name = "baserow.contrib.docs"

    def ready(self):
        from baserow.core.registries import (
            application_type_registry,
            object_scope_type_registry,
            operation_type_registry,
        )
        from baserow.ws.registries import page_registry, presence_focus_type_registry

        from .application_types import DocsApplicationType
        from .object_scopes import DocsObjectScopeType
        from .operations import (
            CreateDocsCommentOperationType,
            CreateDocsPageOperationType,
            DeleteDocsCommentOperationType,
            DeleteDocsPageOperationType,
            OrderDocsPagesOperationType,
            ReadDocsCommentsOperationType,
            ReadDocsPagesOperationType,
            RestoreDocsCommentOperationType,
            RestoreDocsPageOperationType,
            UpdateDocsCommentOperationType,
            UpdateDocsPageOperationType,
        )
        from .ws.pages import DocsPageType
        from .ws.presence_focus_types import DocsPageFocusType

        application_type_registry.register(DocsApplicationType())
        object_scope_type_registry.register(DocsObjectScopeType())
        operation_type_registry.register(ReadDocsPagesOperationType())
        operation_type_registry.register(CreateDocsPageOperationType())
        operation_type_registry.register(UpdateDocsPageOperationType())
        operation_type_registry.register(DeleteDocsPageOperationType())
        operation_type_registry.register(OrderDocsPagesOperationType())
        operation_type_registry.register(RestoreDocsPageOperationType())
        operation_type_registry.register(ReadDocsCommentsOperationType())
        operation_type_registry.register(CreateDocsCommentOperationType())
        operation_type_registry.register(UpdateDocsCommentOperationType())
        operation_type_registry.register(DeleteDocsCommentOperationType())
        operation_type_registry.register(RestoreDocsCommentOperationType())
        page_registry.register(DocsPageType())
        presence_focus_type_registry.register(DocsPageFocusType())

        from baserow.core.action.registries import action_type_registry
        from baserow.core.trash.registries import trash_item_type_registry

        from .actions import (
            CreateDocsCommentActionType,
            CreateDocsCommentThreadActionType,
            CreateDocsPageActionType,
            DeleteDocsCommentActionType,
            DeleteDocsPageActionType,
            OrderDocsPagesActionType,
            UpdateDocsCommentActionType,
            UpdateDocsCommentThreadActionType,
            UpdateDocsPageActionType,
        )
        from .trash_types import (
            DocsCommentTrashableItemType,
            DocsPageTrashableItemType,
        )

        trash_item_type_registry.register(DocsPageTrashableItemType())
        trash_item_type_registry.register(DocsCommentTrashableItemType())
        action_type_registry.register(CreateDocsPageActionType())
        action_type_registry.register(UpdateDocsPageActionType())
        action_type_registry.register(DeleteDocsPageActionType())
        action_type_registry.register(OrderDocsPagesActionType())
        action_type_registry.register(CreateDocsCommentThreadActionType())
        action_type_registry.register(UpdateDocsCommentThreadActionType())
        action_type_registry.register(CreateDocsCommentActionType())
        action_type_registry.register(UpdateDocsCommentActionType())
        action_type_registry.register(DeleteDocsCommentActionType())

        from baserow.core.notifications.registries import notification_type_registry

        from .notification_types import (
            DocsCommentMentionNotificationType,
            DocsCommentNotificationType,
            DocsPageMentionNotificationType,
        )

        notification_type_registry.register(DocsPageMentionNotificationType())
        notification_type_registry.register(DocsCommentMentionNotificationType())
        notification_type_registry.register(DocsCommentNotificationType())

        from baserow.core.search.registries import workspace_search_registry

        from .search_types import DocsPageSearchType

        workspace_search_registry.register(DocsPageSearchType())

        import baserow.contrib.docs.receivers  # noqa: F401
