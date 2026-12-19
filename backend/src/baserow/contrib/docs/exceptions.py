class DocsDoesNotExist(Exception):
    """Raised when the docs application doesn't exist."""


class DocsPageDoesNotExist(Exception):
    """Raised when the docs page doesn't exist."""


class InvalidDocsPageUpdate(Exception):
    """Raised when an update can't be merged into the content of a page."""


class DocsPageUpdateOutOfSync(Exception):
    """Raised when an update builds on edits the page doesn't have."""


class DocsPageContentTooLarge(Exception):
    """Raised when an update would make the content of a page too large."""


class DocsPageNotInDocs(Exception):
    """Raised when a page to order doesn't belong to the docs application."""

    def __init__(self, page_id=None, *args, **kwargs):
        self.page_id = page_id
        super().__init__(f"The page {page_id} does not belong to the docs.", *args)


class DocsLastPageCannotBeDeleted(Exception):
    """Raised when deleting the only page left in a docs application."""


class DocsCommentThreadDoesNotExist(Exception):
    """Raised when the comment thread doesn't exist, or its page is gone."""


class DocsCommentDoesNotExist(Exception):
    """Raised when the comment doesn't exist, or its page is gone."""


class InvalidDocsComment(Exception):
    """
    Raised when a comment isn't a valid ProseMirror document, or mentions
    someone outside the workspace.
    """


class UserNotDocsCommentAuthor(Exception):
    """Raised when someone edits or deletes a comment they didn't write."""
