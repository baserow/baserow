"""Permission-checked worksheet discovery for the Sheets configuration form."""

from types import SimpleNamespace

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from baserow.api.decorators import map_exceptions
from baserow.contrib.integrations.oauth_account.api.views import EXCEPTIONS
from baserow.contrib.integrations.oauth_account.service import (
    OAuthAccountService,
    get_oauth_account_integration_type,
)
from baserow.core.feature_flags import FF_GOOGLE_INTEGRATION, feature_flag_is_enabled
from baserow.core.services.exceptions import DispatchException

from .sheets_service_types import (
    GoogleSheetsAPIDisabled,
    GoogleSheetsListWorksheetsServiceType,
)


class WorksheetQuerySerializer(serializers.Serializer):
    spreadsheet = serializers.CharField(max_length=2048)


class WorksheetSerializer(serializers.Serializer):
    sheetId = serializers.IntegerField()
    title = serializers.CharField()


class GoogleSheetsWorksheetsView(APIView):
    @extend_schema(
        tags=["Integrations"],
        operation_id="list_google_sheets_worksheets",
        parameters=[WorksheetQuerySerializer],
        responses={200: WorksheetSerializer(many=True)},
    )
    @map_exceptions(EXCEPTIONS)
    def get(self, request, integration_id):
        """List tab IDs and titles without exposing cell data or credentials."""
        query = WorksheetQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        integration_type = get_oauth_account_integration_type("google", request.user)
        integration = OAuthAccountService(integration_type).get_integration_for_update(
            request.user, integration_id
        )
        if not feature_flag_is_enabled(
            FF_GOOGLE_INTEGRATION, user=integration.connected_by
        ):
            raise ValidationError("Google integrations are disabled.")
        service = SimpleNamespace(
            integration_id=integration.id, integration=integration
        )
        try:
            result = GoogleSheetsListWorksheetsServiceType().dispatch_data(
                service, query.validated_data, None
            )
        except GoogleSheetsAPIDisabled as exc:
            return Response(
                {"error": "ERROR_GOOGLE_SHEETS_API_DISABLED", "detail": str(exc)},
                status=400,
            )
        except DispatchException as exc:
            raise ValidationError(str(exc)) from exc
        return Response(WorksheetSerializer(result["worksheets"], many=True).data)
