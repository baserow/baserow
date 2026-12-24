import base64
import binascii

from django.db import transaction

from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from baserow.api.decorators import map_exceptions, validate_body
from baserow.api.errors import ERROR_USER_NOT_IN_GROUP
from baserow.api.schemas import CLIENT_SESSION_ID_SCHEMA_PARAMETER, get_error_schema
from baserow.api.trash.errors import ERROR_CANNOT_DELETE_ALREADY_DELETED_ITEM
from baserow.contrib.docs.actions import (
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
from baserow.contrib.docs.exceptions import (
    DocsCommentDoesNotExist,
    DocsCommentThreadDoesNotExist,
    DocsDoesNotExist,
    DocsLastPageCannotBeDeleted,
    DocsPageContentTooLarge,
    DocsPageDoesNotExist,
    DocsPageNotInDocs,
    DocsPageUpdateOutOfSync,
    InvalidDocsComment,
    InvalidDocsPageUpdate,
    UserNotDocsCommentAuthor,
)
from baserow.contrib.docs.handler import EMPTY_PAGE_CONTENT, get_image_urls
from baserow.contrib.docs.service import DocsService
from baserow.core.action.registries import action_type_registry
from baserow.core.exceptions import UserNotInWorkspace
from baserow.core.trash.exceptions import CannotDeleteAlreadyDeletedItem

from .errors import (
    ERROR_DOCS_COMMENT_DOES_NOT_EXIST,
    ERROR_DOCS_COMMENT_THREAD_DOES_NOT_EXIST,
    ERROR_DOCS_DOES_NOT_EXIST,
    ERROR_DOCS_LAST_PAGE_CANNOT_BE_DELETED,
    ERROR_DOCS_PAGE_CONTENT_TOO_LARGE,
    ERROR_DOCS_PAGE_DOES_NOT_EXIST,
    ERROR_DOCS_PAGE_NOT_IN_DOCS,
    ERROR_DOCS_PAGE_UPDATE_OUT_OF_SYNC,
    ERROR_INVALID_DOCS_COMMENT,
    ERROR_INVALID_DOCS_PAGE_UPDATE,
    ERROR_USER_NOT_DOCS_COMMENT_AUTHOR,
)
from .serializers import (
    CreateDocsCommentThreadSerializer,
    CreateDocsPageSerializer,
    DocsCommentMessageSerializer,
    DocsCommentThreadSerializer,
    DocsPageContentResponseSerializer,
    DocsPageContentSerializer,
    DocsPageSerializer,
    OrderDocsPagesSerializer,
    UpdateDocsCommentThreadSerializer,
    UpdateDocsPageSerializer,
)

DOCS_ERRORS = {
    UserNotInWorkspace: ERROR_USER_NOT_IN_GROUP,
    DocsDoesNotExist: ERROR_DOCS_DOES_NOT_EXIST,
    DocsPageDoesNotExist: ERROR_DOCS_PAGE_DOES_NOT_EXIST,
    InvalidDocsPageUpdate: ERROR_INVALID_DOCS_PAGE_UPDATE,
    DocsPageUpdateOutOfSync: ERROR_DOCS_PAGE_UPDATE_OUT_OF_SYNC,
    DocsPageContentTooLarge: ERROR_DOCS_PAGE_CONTENT_TOO_LARGE,
    DocsPageNotInDocs: ERROR_DOCS_PAGE_NOT_IN_DOCS,
    DocsLastPageCannotBeDeleted: ERROR_DOCS_LAST_PAGE_CANNOT_BE_DELETED,
    CannotDeleteAlreadyDeletedItem: ERROR_CANNOT_DELETE_ALREADY_DELETED_ITEM,
    DocsCommentThreadDoesNotExist: ERROR_DOCS_COMMENT_THREAD_DOES_NOT_EXIST,
    DocsCommentDoesNotExist: ERROR_DOCS_COMMENT_DOES_NOT_EXIST,
    InvalidDocsComment: ERROR_INVALID_DOCS_COMMENT,
    UserNotDocsCommentAuthor: ERROR_USER_NOT_DOCS_COMMENT_AUTHOR,
}
ERROR_RESPONSES = {
    400: get_error_schema(
        [
            "ERROR_USER_NOT_IN_GROUP",
            "ERROR_REQUEST_BODY_VALIDATION",
            "ERROR_INVALID_DOCS_PAGE_UPDATE",
            "ERROR_DOCS_PAGE_CONTENT_TOO_LARGE",
            "ERROR_DOCS_PAGE_NOT_IN_DOCS",
            "ERROR_DOCS_LAST_PAGE_CANNOT_BE_DELETED",
            "ERROR_CANNOT_DELETE_ALREADY_DELETED_ITEM",
        ]
    ),
    404: get_error_schema(
        ["ERROR_DOCS_DOES_NOT_EXIST", "ERROR_DOCS_PAGE_DOES_NOT_EXIST"]
    ),
    409: get_error_schema(["ERROR_DOCS_PAGE_UPDATE_OUT_OF_SYNC"]),
}


class DocsPagesView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(
        tags=["Docs"],
        operation_id="create_docs_page",
        parameters=[CLIENT_SESSION_ID_SCHEMA_PARAMETER],
        description="Adds a page at the end of the docs application.",
        request=CreateDocsPageSerializer,
        responses={200: DocsPageSerializer, **ERROR_RESPONSES},
    )
    @transaction.atomic
    @map_exceptions(DOCS_ERRORS)
    @validate_body(CreateDocsPageSerializer, return_validated=True)
    def post(self, request, docs_id: int, data: dict):
        page = action_type_registry.get_by_type(CreateDocsPageActionType).do(
            request.user, docs_id, data["title"]
        )
        return Response(DocsPageSerializer(page).data)


class OrderDocsPagesView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(
        tags=["Docs"],
        operation_id="order_docs_pages",
        parameters=[CLIENT_SESSION_ID_SCHEMA_PARAMETER],
        description="Changes the order of the pages of a docs application.",
        request=OrderDocsPagesSerializer,
        responses={204: None, **ERROR_RESPONSES},
    )
    @transaction.atomic
    @map_exceptions(DOCS_ERRORS)
    @validate_body(OrderDocsPagesSerializer, return_validated=True)
    def post(self, request, docs_id: int, data: dict):
        action_type_registry.get_by_type(OrderDocsPagesActionType).do(
            request.user, docs_id, data["page_ids"]
        )
        return Response(status=204)


class DocsPageView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(
        tags=["Docs"],
        operation_id="update_docs_page",
        parameters=[CLIENT_SESSION_ID_SCHEMA_PARAMETER],
        description="Renames a docs page.",
        request=UpdateDocsPageSerializer,
        responses={200: DocsPageSerializer, **ERROR_RESPONSES},
    )
    @transaction.atomic
    @map_exceptions(DOCS_ERRORS)
    @validate_body(UpdateDocsPageSerializer, return_validated=True)
    def patch(self, request, page_id: int, data: dict):
        page = action_type_registry.get_by_type(UpdateDocsPageActionType).do(
            request.user, page_id, data["title"]
        )
        return Response(DocsPageSerializer(page).data)

    @extend_schema(
        tags=["Docs"],
        operation_id="delete_docs_page",
        parameters=[CLIENT_SESSION_ID_SCHEMA_PARAMETER],
        description="Moves a docs page to the trash.",
        responses={204: None, **ERROR_RESPONSES},
    )
    @transaction.atomic
    @map_exceptions(DOCS_ERRORS)
    def delete(self, request, page_id: int):
        action_type_registry.get_by_type(DeleteDocsPageActionType).do(
            request.user, page_id
        )
        return Response(status=204)


class DocsPageContentView(APIView):
    """
    Reads and edits the content of a page as Yjs data, the format the editor in
    the browser syncs with.
    """

    permission_classes = (IsAuthenticated,)

    @extend_schema(
        tags=["Docs"],
        operation_id="get_docs_page_content",
        description="Returns the Yjs state of a page, base64 encoded, and the "
        "current URL of each image on it.",
        responses={200: DocsPageContentResponseSerializer, **ERROR_RESPONSES},
    )
    @map_exceptions(DOCS_ERRORS)
    def get(self, request, page_id: int):
        page = DocsService().get_page_content(request.user, page_id)
        content = bytes(page.content) or EMPTY_PAGE_CONTENT
        return Response(
            {
                "content": base64.b64encode(content).decode(),
                "image_urls": get_image_urls(content),
            }
        )

    @extend_schema(
        tags=["Docs"],
        operation_id="update_docs_page_content",
        description=(
            "Merges a base64 encoded Yjs update into the page and sends it to "
            "everyone who has the docs application open."
        ),
        request=DocsPageContentSerializer,
        responses={204: None, **ERROR_RESPONSES},
    )
    @transaction.atomic
    @map_exceptions(DOCS_ERRORS)
    @validate_body(DocsPageContentSerializer, return_validated=True)
    def post(self, request, page_id: int, data: dict):
        try:
            update = base64.b64decode(data["content"], validate=True)
        except binascii.Error:
            raise ValidationError({"content": "Not valid base64."})
        DocsService().update_page_content(request.user, page_id, update)
        return Response(status=204)


COMMENT_ERROR_RESPONSES = {
    400: get_error_schema(
        [
            "ERROR_USER_NOT_IN_GROUP",
            "ERROR_REQUEST_BODY_VALIDATION",
            "ERROR_INVALID_DOCS_COMMENT",
            "ERROR_USER_NOT_DOCS_COMMENT_AUTHOR",
            "ERROR_CANNOT_DELETE_ALREADY_DELETED_ITEM",
        ]
    ),
    404: get_error_schema(
        [
            "ERROR_DOCS_PAGE_DOES_NOT_EXIST",
            "ERROR_DOCS_COMMENT_THREAD_DOES_NOT_EXIST",
            "ERROR_DOCS_COMMENT_DOES_NOT_EXIST",
        ]
    ),
}


class DocsPageCommentThreadsView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(
        tags=["Docs"],
        operation_id="list_docs_page_comment_threads",
        description="Lists every comment thread of a page, resolved ones "
        "included, with their comments.",
        responses={
            200: DocsCommentThreadSerializer(many=True),
            **COMMENT_ERROR_RESPONSES,
        },
    )
    @map_exceptions(DOCS_ERRORS)
    def get(self, request, page_id: int):
        threads = DocsService().list_comment_threads(request.user, page_id)
        return Response(DocsCommentThreadSerializer(threads, many=True).data)

    @extend_schema(
        tags=["Docs"],
        operation_id="create_docs_page_comment_thread",
        parameters=[CLIENT_SESSION_ID_SCHEMA_PARAMETER],
        description="Starts a comment thread on a page with its first comment, "
        "and notifies the members it mentions.",
        request=CreateDocsCommentThreadSerializer,
        responses={200: DocsCommentThreadSerializer, **COMMENT_ERROR_RESPONSES},
    )
    @transaction.atomic
    @map_exceptions(DOCS_ERRORS)
    @validate_body(CreateDocsCommentThreadSerializer, return_validated=True)
    def post(self, request, page_id: int, data: dict):
        thread = action_type_registry.get_by_type(CreateDocsCommentThreadActionType).do(
            request.user,
            page_id,
            data["message"],
            quote=data["quote"],
            anchor=data["anchor"],
        )
        return Response(DocsCommentThreadSerializer(thread).data)


class DocsCommentThreadView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(
        tags=["Docs"],
        operation_id="update_docs_comment_thread",
        parameters=[CLIENT_SESSION_ID_SCHEMA_PARAMETER],
        description="Resolves or reopens a comment thread.",
        request=UpdateDocsCommentThreadSerializer,
        responses={200: DocsCommentThreadSerializer, **COMMENT_ERROR_RESPONSES},
    )
    @transaction.atomic
    @map_exceptions(DOCS_ERRORS)
    @validate_body(UpdateDocsCommentThreadSerializer, return_validated=True)
    def patch(self, request, thread_id: int, data: dict):
        thread = action_type_registry.get_by_type(UpdateDocsCommentThreadActionType).do(
            request.user, thread_id, data["resolved"]
        )
        return Response(DocsCommentThreadSerializer(thread).data)


class DocsCommentThreadCommentsView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(
        tags=["Docs"],
        operation_id="create_docs_comment",
        parameters=[CLIENT_SESSION_ID_SCHEMA_PARAMETER],
        description="Replies to a comment thread, and notifies the members it "
        "mentions and the others taking part in the thread.",
        request=DocsCommentMessageSerializer,
        responses={200: DocsCommentThreadSerializer, **COMMENT_ERROR_RESPONSES},
    )
    @transaction.atomic
    @map_exceptions(DOCS_ERRORS)
    @validate_body(DocsCommentMessageSerializer, return_validated=True)
    def post(self, request, thread_id: int, data: dict):
        thread = action_type_registry.get_by_type(CreateDocsCommentActionType).do(
            request.user, thread_id, data["message"]
        )
        return Response(DocsCommentThreadSerializer(thread).data)


class DocsCommentView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(
        tags=["Docs"],
        operation_id="update_docs_comment",
        parameters=[CLIENT_SESSION_ID_SCHEMA_PARAMETER],
        description="Changes the message of one's own comment.",
        request=DocsCommentMessageSerializer,
        responses={200: DocsCommentThreadSerializer, **COMMENT_ERROR_RESPONSES},
    )
    @transaction.atomic
    @map_exceptions(DOCS_ERRORS)
    @validate_body(DocsCommentMessageSerializer, return_validated=True)
    def patch(self, request, comment_id: int, data: dict):
        thread = action_type_registry.get_by_type(UpdateDocsCommentActionType).do(
            request.user, comment_id, data["message"]
        )
        return Response(DocsCommentThreadSerializer(thread).data)

    @extend_schema(
        tags=["Docs"],
        operation_id="delete_docs_comment",
        parameters=[CLIENT_SESSION_ID_SCHEMA_PARAMETER],
        description="Moves one's own comment to the trash, and returns its thread "
        "with the comments left. A thread without comments is hidden until one "
        "is restored.",
        responses={200: DocsCommentThreadSerializer, **COMMENT_ERROR_RESPONSES},
    )
    @transaction.atomic
    @map_exceptions(DOCS_ERRORS)
    def delete(self, request, comment_id: int):
        thread = action_type_registry.get_by_type(DeleteDocsCommentActionType).do(
            request.user, comment_id
        )
        return Response(DocsCommentThreadSerializer(thread).data)
