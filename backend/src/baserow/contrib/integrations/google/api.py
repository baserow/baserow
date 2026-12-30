"""Calendar choices for the Google event action forms."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from baserow.api.decorators import map_exceptions
from baserow.api.errors import ERROR_USER_NOT_IN_GROUP
from baserow.api.integrations.errors import ERROR_INTEGRATION_DOES_NOT_EXIST
from baserow.api.schemas import get_error_schema
from baserow.core.exceptions import UserNotInWorkspace
from baserow.core.integrations.exceptions import IntegrationDoesNotExist
from baserow.core.integrations.service import IntegrationService
from baserow.core.services.exceptions import DispatchException
from baserow.core.services.registries import service_type_registry

from .calendar_service_types import GoogleCalendarListCalendarsServiceType
from .models import GoogleCalendarListCalendarsService, GoogleIntegration


class GoogleCalendarChoiceSerializer(serializers.Serializer):
    id = serializers.CharField()
    name = serializers.CharField()


class GoogleCalendarsView(APIView):
    @extend_schema(
        tags=["Integrations"],
        operation_id="list_google_calendar_choices",
        description="Lists up to 250 calendars for the connected Google account.",
        responses={
            200: GoogleCalendarChoiceSerializer(many=True),
            400: get_error_schema(
                ["ERROR_USER_NOT_IN_GROUP", "ERROR_GOOGLE_CALENDARS"]
            ),
            404: get_error_schema(["ERROR_INTEGRATION_DOES_NOT_EXIST"]),
        },
    )
    @map_exceptions(
        {
            IntegrationDoesNotExist: ERROR_INTEGRATION_DOES_NOT_EXIST,
            UserNotInWorkspace: ERROR_USER_NOT_IN_GROUP,
            DispatchException: (
                "ERROR_GOOGLE_CALENDARS",
                400,
                "Could not load Google calendars.",
            ),
        }
    )
    def get(self, request, integration_id: int):
        """Check reader access before listing calendars with the owner's grants."""
        integration = (
            IntegrationService().get_integration(request.user, integration_id).specific
        )
        if not isinstance(
            integration, GoogleIntegration
        ) or not integration.get_type().is_enabled(request.user):
            raise IntegrationDoesNotExist()

        service = GoogleCalendarListCalendarsService(
            integration=integration, page_size=250
        )
        kind = service_type_registry.get(GoogleCalendarListCalendarsServiceType.type)
        page = kind.dispatch_data(service, {}, None)
        choices = [
            {
                "id": item["id"],
                "name": item.get("summaryOverride")
                or item.get("summary")
                or item["id"],
            }
            for item in page["items"]
            if item["id"]
        ]
        return Response(GoogleCalendarChoiceSerializer(choices, many=True).data)
