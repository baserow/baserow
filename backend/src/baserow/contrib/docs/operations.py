from abc import ABC

from baserow.core.registries import OperationType


class DocsOperationType(OperationType, ABC):
    context_scope_name = "docs"


class ReadDocsPagesOperationType(DocsOperationType):
    type = "docs.read_pages"


class CreateDocsPageOperationType(DocsOperationType):
    type = "docs.create_page"


class UpdateDocsPageOperationType(DocsOperationType):
    """Renames a page and edits its content."""

    type = "docs.update_page"


class DeleteDocsPageOperationType(DocsOperationType):
    type = "docs.delete_page"


class RestoreDocsPageOperationType(DocsOperationType):
    type = "docs.restore_page"


class OrderDocsPagesOperationType(DocsOperationType):
    type = "docs.order_pages"
