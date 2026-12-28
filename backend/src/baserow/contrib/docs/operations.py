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


class ReadDocsCommentsOperationType(DocsOperationType):
    type = "docs.read_comments"


class CreateDocsCommentOperationType(DocsOperationType):
    """Starts a comment thread and replies to one."""

    type = "docs.create_comment"


class UpdateDocsCommentOperationType(DocsOperationType):
    """Edits one's own comments and resolves or reopens threads."""

    type = "docs.update_comment"


class DeleteDocsCommentOperationType(DocsOperationType):
    """Deletes one's own comments."""

    type = "docs.delete_comment"


class RestoreDocsCommentOperationType(DocsOperationType):
    """Restores one's own comments from the trash."""

    type = "docs.restore_comment"
