from django.apps import AppConfig


class DocsConfig(AppConfig):
    name = "baserow.contrib.docs"

    def ready(self):
        from baserow.core.registries import (
            application_type_registry,
            object_scope_type_registry,
            operation_type_registry,
        )
        from baserow.ws.registries import page_registry

        from .application_types import DocsApplicationType
        from .object_scopes import DocsObjectScopeType
        from .operations import (
            CreateDocsPageOperationType,
            DeleteDocsPageOperationType,
            OrderDocsPagesOperationType,
            ReadDocsPagesOperationType,
            UpdateDocsPageOperationType,
        )
        from .ws.pages import DocsPageType

        application_type_registry.register(DocsApplicationType())
        object_scope_type_registry.register(DocsObjectScopeType())
        operation_type_registry.register(ReadDocsPagesOperationType())
        operation_type_registry.register(CreateDocsPageOperationType())
        operation_type_registry.register(UpdateDocsPageOperationType())
        operation_type_registry.register(DeleteDocsPageOperationType())
        operation_type_registry.register(OrderDocsPagesOperationType())
        page_registry.register(DocsPageType())

        from baserow.core.notifications.registries import notification_type_registry

        from .notification_types import DocsPageMentionNotificationType

        notification_type_registry.register(DocsPageMentionNotificationType())

        import baserow.contrib.docs.receivers  # noqa: F401
