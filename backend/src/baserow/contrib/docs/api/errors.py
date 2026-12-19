from rest_framework.status import (
    HTTP_400_BAD_REQUEST,
    HTTP_404_NOT_FOUND,
    HTTP_409_CONFLICT,
)

ERROR_DOCS_DOES_NOT_EXIST = (
    "ERROR_DOCS_DOES_NOT_EXIST",
    HTTP_404_NOT_FOUND,
    "The requested docs application does not exist.",
)
ERROR_DOCS_PAGE_DOES_NOT_EXIST = (
    "ERROR_DOCS_PAGE_DOES_NOT_EXIST",
    HTTP_404_NOT_FOUND,
    "The requested docs page does not exist.",
)
ERROR_DOCS_PAGE_CONTENT_TOO_LARGE = (
    "ERROR_DOCS_PAGE_CONTENT_TOO_LARGE",
    HTTP_400_BAD_REQUEST,
    "The page content would become too large.",
)
ERROR_DOCS_PAGE_NOT_IN_DOCS = (
    "ERROR_DOCS_PAGE_NOT_IN_DOCS",
    HTTP_400_BAD_REQUEST,
    "The page {e.page_id} does not belong to the docs application.",
)
ERROR_INVALID_DOCS_PAGE_UPDATE = (
    "ERROR_INVALID_DOCS_PAGE_UPDATE",
    HTTP_400_BAD_REQUEST,
    "The provided content is not a valid Yjs update.",
)
ERROR_DOCS_PAGE_UPDATE_OUT_OF_SYNC = (
    "ERROR_DOCS_PAGE_UPDATE_OUT_OF_SYNC",
    HTTP_409_CONFLICT,
    "The update builds on edits the page doesn't have. Reload the page.",
)
ERROR_DOCS_LAST_PAGE_CANNOT_BE_DELETED = (
    "ERROR_DOCS_LAST_PAGE_CANNOT_BE_DELETED",
    HTTP_400_BAD_REQUEST,
    "The last page of a docs application can't be deleted.",
)
ERROR_DOCS_COMMENT_THREAD_DOES_NOT_EXIST = (
    "ERROR_DOCS_COMMENT_THREAD_DOES_NOT_EXIST",
    HTTP_404_NOT_FOUND,
    "The requested comment thread does not exist.",
)
ERROR_DOCS_COMMENT_DOES_NOT_EXIST = (
    "ERROR_DOCS_COMMENT_DOES_NOT_EXIST",
    HTTP_404_NOT_FOUND,
    "The requested comment does not exist.",
)
ERROR_INVALID_DOCS_COMMENT = (
    "ERROR_INVALID_DOCS_COMMENT",
    HTTP_400_BAD_REQUEST,
    "The comment is not valid, or mentions a user outside the workspace.",
)
ERROR_USER_NOT_DOCS_COMMENT_AUTHOR = (
    "ERROR_USER_NOT_DOCS_COMMENT_AUTHOR",
    HTTP_400_BAD_REQUEST,
    "Only the author of a comment can change or delete it.",
)
