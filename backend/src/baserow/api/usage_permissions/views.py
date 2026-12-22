from drf_spectacular.utils import extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from baserow.api.decorators import map_exceptions, validate_query_parameters
from baserow.api.errors import ERROR_GROUP_DOES_NOT_EXIST
from baserow.api.pagination import PageNumberPagination
from baserow.api.serializers import get_example_pagination_serializer_class
from baserow.core.exceptions import WorkspaceDoesNotExist
from baserow.core.handler import CoreHandler
from baserow.core.usage_permissions.service import UsagePermissionsService
from baserow.core.usage_permissions.types import UsageSubjectQueryParams

from .serializers import UsageSubjectParamsSerializer, UsageSubjectSerializer


class UsageSubjectsView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(
        tags=["Workspaces"],
        operation_id="list_usage_permissions_subjects",
        parameters=[UsageSubjectParamsSerializer],
        responses={
            200: get_example_pagination_serializer_class(UsageSubjectSerializer)
        },
    )
    @validate_query_parameters(UsageSubjectParamsSerializer)
    @map_exceptions({WorkspaceDoesNotExist: ERROR_GROUP_DOES_NOT_EXIST})
    def get(
        self, request: Request, workspace_id: int, query_params: UsageSubjectQueryParams
    ) -> Response:
        """List eligible delegates for administrators and integration editors."""
        workspace = CoreHandler().get_workspace(workspace_id)
        queryset = UsagePermissionsService().list_subjects(
            request.user,
            workspace,
            search=query_params["search"],
            application_id=query_params.get("application_id"),
            integration_id=query_params.get("integration_id"),
        )
        paginator = PageNumberPagination(limit_page_size=200)
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(
            UsageSubjectSerializer(page, many=True).data
        )
