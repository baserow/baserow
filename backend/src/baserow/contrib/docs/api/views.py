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
from baserow.api.schemas import get_error_schema
from baserow.api.trash.errors import ERROR_CANNOT_DELETE_ALREADY_DELETED_ITEM
from baserow.contrib.docs.actions import (
    CreateDocsPageActionType,
    DeleteDocsPageActionType,
    OrderDocsPagesActionType,
    UpdateDocsPageActionType,
)
from baserow.contrib.docs.exceptions import (
    DocsDoesNotExist,
    DocsLastPageCannotBeDeleted,
    DocsPageContentTooLarge,
    DocsPageDoesNotExist,
    DocsPageNotInDocs,
    DocsPageUpdateOutOfSync,
    InvalidDocsPageUpdate,
)
from baserow.contrib.docs.handler import get_image_urls
from baserow.contrib.docs.service import DocsService
from baserow.core.action.registries import action_type_registry
from baserow.core.exceptions import UserNotInWorkspace
from baserow.core.trash.exceptions import CannotDeleteAlreadyDeletedItem

from .errors import (
    ERROR_DOCS_DOES_NOT_EXIST,
    ERROR_DOCS_LAST_PAGE_CANNOT_BE_DELETED,
    ERROR_DOCS_PAGE_CONTENT_TOO_LARGE,
    ERROR_DOCS_PAGE_DOES_NOT_EXIST,
    ERROR_DOCS_PAGE_NOT_IN_DOCS,
    ERROR_DOCS_PAGE_UPDATE_OUT_OF_SYNC,
    ERROR_INVALID_DOCS_PAGE_UPDATE,
)
from .serializers import (
    CreateDocsPageSerializer,
    DocsPageContentResponseSerializer,
    DocsPageContentSerializer,
    DocsPageSerializer,
    OrderDocsPagesSerializer,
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
        content = bytes(page.content)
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
