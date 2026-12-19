"""Google Calendar v3 actions using the shared Google account and OAuth transport."""

import re
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError

from rest_framework import serializers

from baserow.contrib.integrations.oauth_account.service_types import (
    API_OPERATION_TIMEOUT_SECONDS,
    OAuthAccountServiceTypeMixin,
    quote_path_segments,
)
from baserow.core.feature_flags import FF_GOOGLE_INTEGRATION, feature_flag_is_enabled
from baserow.core.formula.serializers import FormulaSerializerField
from baserow.core.formula.types import BaserowFormulaObject
from baserow.core.formula.validator import ensure_array, ensure_email, ensure_string
from baserow.core.services.exceptions import (
    InvalidContextContentDispatchException,
    RemoteBusyDispatchException,
    RemoteRefusedDispatchException,
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.services.registries import DispatchTypes, ServiceType
from baserow.core.services.types import DispatchResult, FormulaToResolve, ServiceDict

from . import models
from .providers import CALENDAR_EVENTS_SCOPE, CALENDAR_LIST_SCOPE

EVENT_FIELDS = [
    "summary",
    "description",
    "start",
    "end",
    "time_zone",
    "location",
    "attendees",
    "recurrence",
]


def event_schema() -> dict:
    """Describe event fields, including both timed and all-day endpoints."""
    strings = {
        name: {"type": "string", "title": title, "examples": [example]}
        for name, title, example in [
            ("id", "Event ID", "event123"),
            ("summary", "Summary", "Team meeting"),
            ("description", "Description", "Planning"),
            ("location", "Location", "Office"),
            ("status", "Status", "confirmed"),
            ("htmlLink", "Event link", "https://calendar.google.com/"),
            ("recurringEventId", "Recurring series ID", "series123"),
        ]
    }
    endpoint = {
        "type": "object",
        "properties": {
            "date": {"type": "string", "title": "All-day date"},
            "dateTime": {"type": "string", "title": "Date and time"},
            "timeZone": {"type": "string", "title": "Time zone"},
        },
    }
    return {
        "type": "object",
        "properties": {
            **strings,
            "start": endpoint,
            "end": endpoint,
            "originalStartTime": endpoint,
            "attendees": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        name: {"type": "string", "title": name}
                        for name in ["email", "displayName", "responseStatus"]
                    },
                },
            },
            "recurrence": {"type": "array", "items": {"type": "string"}},
        },
    }


def calendar_timestamp(value: str) -> datetime:
    """Require RFC3339 timestamps with offsets for date-range filters."""
    try:
        if not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", value
        ):
            raise ValueError()
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if "T" not in value or parsed.tzinfo is None:
            raise ValueError()
        return parsed
    except (ValueError, TypeError):
        raise InvalidContextContentDispatchException(
            "Use an RFC3339 date and time with a UTC offset."
        ) from None


class GoogleCalendarServiceType(OAuthAccountServiceTypeMixin, ServiceType):
    """One provider request per dispatch; never retry uncertain calendar writes."""

    integration_type = "google"
    required_scopes = [CALENDAR_EVENTS_SCOPE]
    permission_description = "access Google Calendar events"
    dispatch_types = [DispatchTypes.ACTION]
    simple_formula_fields = ["calendar_id"]
    option_fields = []
    operation = ""

    SerializedDict = ServiceDict

    def get_property_names(self) -> list[str]:
        return list(dict.fromkeys([*ServiceDict.__annotations__, *self.allowed_fields]))

    @property
    def allowed_fields(self) -> list[str]:
        return ["integration_id", *self.simple_formula_fields, *self.option_fields]

    @property
    def serializer_field_names(self) -> list[str]:
        return self.allowed_fields

    @property
    def sensitive_fields(self) -> list[str]:
        return self.simple_formula_fields

    public_serializer_field_names = ["integration_id"]

    @property
    def serializer_field_overrides(self) -> dict:
        """Validate settings independently of formulas resolved at dispatch time."""
        fields = {
            "integration_id": serializers.IntegerField(required=False, allow_null=True),
            **{name: FormulaSerializerField() for name in self.simple_formula_fields},
        }
        if "send_updates" in self.option_fields:
            fields["send_updates"] = serializers.ChoiceField(
                choices=["all", "externalOnly", "none"], required=False, default="all"
            )
        if "page_size" in self.option_fields:
            fields["page_size"] = serializers.IntegerField(
                min_value=1, max_value=250, default=100, required=False
            )
        return fields

    @property
    def public_serializer_field_overrides(self) -> dict:
        return {"integration_id": self.serializer_field_overrides["integration_id"]}

    def formulas_to_resolve(self, service: Any) -> list[FormulaToResolve]:
        """Preserve unset update formulas so patches leave existing values intact."""
        return [
            FormulaToResolve(
                name,
                getattr(service, name),
                (lambda value: value),
                f'property "{name}"',
            )
            for name in self.simple_formula_fields
            if BaserowFormulaObject.to_formula(getattr(service, name))["formula"]
        ]

    def event_body(self, service: Any, values: dict) -> dict:
        """Validate event intervals and construct only explicitly supplied fields."""
        body = {}
        for name in ["summary", "description", "location"]:
            if values.get(name) is not None:
                body[name] = ensure_string(values[name])
        zone = ensure_string(values.get("time_zone") or "")
        if zone:
            try:
                ZoneInfo(zone)
            except (ZoneInfoNotFoundError, ValueError):
                raise InvalidContextContentDispatchException(
                    "Use a valid IANA time zone, e.g. Europe/Paris."
                ) from None
        endpoints = [values.get("start"), values.get("end")]
        if self.operation == "create_event" or any(v is not None for v in endpoints):
            if not all(endpoints):
                raise InvalidContextContentDispatchException(
                    "Provide both start and end."
                )
            parsed = []
            for name, value in zip(["start", "end"], endpoints):
                value = ensure_string(value)
                if service.all_day:
                    try:
                        if len(value) != 10:
                            raise ValueError()
                        parsed.append(date.fromisoformat(value))
                    except ValueError:
                        raise InvalidContextContentDispatchException(
                            "All-day events require YYYY-MM-DD dates."
                        ) from None
                    body[name] = {"date": value}
                else:
                    parsed.append(calendar_timestamp(value))
                    body[name] = {"dateTime": value}
                    if zone:
                        body[name]["timeZone"] = zone
                if self.operation == "update_event":
                    # PATCH merges nested objects; remove the previous endpoint kind.
                    body[name]["dateTime" if service.all_day else "date"] = None
                    if service.all_day:
                        body[name]["timeZone"] = None
            if parsed[1] <= parsed[0]:
                raise InvalidContextContentDispatchException("End must be after start.")
        elif zone:
            raise InvalidContextContentDispatchException(
                "Provide start and end when changing the time zone."
            )
        if values.get("attendees") is not None:
            body["attendees"] = [
                {"email": ensure_email(email)}
                for email in ensure_array(values["attendees"])
            ]
        if values.get("recurrence") is not None:
            recurrence = [
                ensure_string(line) for line in ensure_array(values["recurrence"])
            ]
            if any(
                not line.startswith(("RRULE:", "RDATE:", "EXDATE:", "EXRULE:"))
                or "\n" in line
                or "\r" in line
                for line in recurrence
            ):
                raise InvalidContextContentDispatchException(
                    "Use RFC5545 recurrence lines."
                )
            if recurrence and not service.all_day and not zone:
                raise InvalidContextContentDispatchException(
                    "Recurring timed events require an IANA time zone."
                )
            body["recurrence"] = recurrence
        if not body:
            raise InvalidContextContentDispatchException(
                "Provide at least one event field."
            )
        return body

    def dispatch_data(
        self, service: Any, resolved_values: dict, dispatch_context: Any
    ) -> dict:
        """Dispatch a single bounded page or CRUD request to a fixed Google origin."""
        integration = self.get_oauth_integration(service)
        if not feature_flag_is_enabled(
            FF_GOOGLE_INTEGRATION, user=integration.connected_by
        ):
            raise ServiceImproperlyConfiguredDispatchException(
                "Google integrations are disabled."
            )
        values = resolved_values
        params = {}
        kwargs = {}
        operation = self.operation
        method = "GET"
        try:
            if operation == "list_calendars":
                path = "users/me/calendarList"
            else:
                path = quote_path_segments(
                    "calendars",
                    ensure_string(values.get("calendar_id", "primary")),
                    "events",
                )
                if operation in {"get_event", "update_event", "delete_event"}:
                    path += "/" + quote_path_segments(
                        ensure_string(values.get("event_id"))
                    )
        except ValueError:
            raise InvalidContextContentDispatchException(
                "Provide a valid calendar/event ID."
            ) from None
        if operation in {"create_event", "update_event"}:
            method = "POST" if operation == "create_event" else "PATCH"
            try:
                kwargs["json"] = self.event_body(service, values)
            except ValidationError:
                raise InvalidContextContentDispatchException(
                    "Check event fields and attendee email addresses."
                ) from None
        elif operation == "delete_event":
            method = "DELETE"
        if operation in {"create_event", "update_event", "delete_event"}:
            params["sendUpdates"] = service.send_updates
        if operation in {"list_events", "list_calendars"}:
            if not 1 <= service.page_size <= 250:
                raise InvalidContextContentDispatchException(
                    "Page size must be between 1 and 250."
                )
            params["maxResults"] = service.page_size
            if values.get("page_token"):
                params["pageToken"] = ensure_string(values["page_token"])
        if operation == "list_events":
            bounds = {}
            for field, key in [("time_min", "timeMin"), ("time_max", "timeMax")]:
                if values.get(field):
                    bounds[field] = calendar_timestamp(ensure_string(values[field]))
                    params[key] = ensure_string(values[field])
            if len(bounds) == 2 and bounds["time_min"] >= bounds["time_max"]:
                raise InvalidContextContentDispatchException(
                    "Time maximum must be after minimum."
                )
            params["singleEvents"] = "true" if service.single_events else "false"
            if service.single_events:
                params["orderBy"] = "startTime"
        response = self.request_as_account(
            service,
            method,
            f"https://www.googleapis.com/calendar/v3/{path}",
            params=params,
            **kwargs,
        )
        if operation == "delete_event":
            return {"id": ensure_string(values["event_id"]), "deleted": True}
        try:
            data = response.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise RemoteRefusedDispatchException(
                "Google Calendar returned an invalid response."
            )
        if operation in {"list_events", "list_calendars"}:
            items = data.get("items", [])
            token = data.get("nextPageToken", "")
            if (
                not isinstance(items, list)
                or len(items) > service.page_size
                or any(
                    not isinstance(item, dict) or not isinstance(item.get("id"), str)
                    for item in items
                )
                or not isinstance(token, str)
            ):
                raise RemoteRefusedDispatchException(
                    "Google Calendar returned an invalid page."
                )
            return {"items": items, "nextPageToken": token}
        if not isinstance(data.get("id"), str):
            raise RemoteRefusedDispatchException(
                "Google Calendar returned an invalid event."
            )
        return data

    def get_api_error_code(self, response: Any) -> str:
        """Read Google's reason code without exposing private response messages."""
        try:
            data = response.json()
        except ValueError:
            return ""
        error = data.get("error", {}) if isinstance(data, dict) else {}
        errors = error.get("errors", []) if isinstance(error, dict) else []
        for detail in errors if isinstance(errors, list) else []:
            if isinstance(detail, dict) and isinstance(detail.get("reason"), str):
                return detail["reason"]
        return ""

    def api_error_exception(self, exc: Any) -> Exception:
        """Distinguish quota, setup, input and calendar access failures."""
        if exc.status_code == 403 and exc.code in {
            "rateLimitExceeded",
            "userRateLimitExceeded",
            "quotaExceeded",
            "dailyLimitExceeded",
        }:
            return RemoteBusyDispatchException(
                "Google Calendar quota exceeded. Try again later."
            )
        messages = {
            400: "Google Calendar rejected the input. Check dates, time zone, attendees and page token.",
            403: "Check Calendar API enablement, granted permissions and the account's calendar access role.",
            404: "Calendar or event not found. Check the IDs and account access.",
            410: "This event or page token is no longer available. List events again.",
        }
        if exc.status_code in messages:
            return RemoteRefusedDispatchException(messages[exc.status_code])
        return super().api_error_exception(exc)

    def dispatch_transform(self, data: dict) -> DispatchResult:
        return DispatchResult(data=data)

    def get_schema_name(self, service: Any) -> str:
        return (
            f"GoogleCalendar{self.operation.title().replace('_', '')}{service.id}Schema"
        )

    def generate_schema(self, service: Any, allowed_fields: list | None = None) -> dict:
        """Expose lists as arrays for iterators and events as structured formula data."""
        schema = event_schema()
        if self.operation == "delete_event":
            schema = {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "title": "Event ID"},
                    "deleted": {"type": "boolean", "title": "Deleted"},
                },
            }
        if self.operation in {"list_events", "list_calendars"}:
            item = (
                event_schema()
                if self.operation == "list_events"
                else {
                    "type": "object",
                    "properties": {
                        name: {"type": "string", "title": name}
                        for name in [
                            "id",
                            "summary",
                            "description",
                            "timeZone",
                            "accessRole",
                        ]
                    },
                }
            )
            schema = {
                "type": "object",
                "properties": {
                    "items": {"type": "array", "title": "Items", "items": item},
                    "nextPageToken": {"type": "string", "title": "Next page token"},
                },
            }
        schema["title"] = self.get_schema_name(service)
        if allowed_fields is not None:
            schema["properties"] = {
                key: value
                for key, value in schema["properties"].items()
                if key in allowed_fields
            }
        return schema

    def max_dispatch_seconds(self, service: Any) -> int:
        return API_OPERATION_TIMEOUT_SECONDS * 3


class GoogleCalendarCreateEventServiceType(GoogleCalendarServiceType):
    type = "google_calendar_create_event"
    operation = "create_event"
    model_class = models.GoogleCalendarCreateEventService
    simple_formula_fields = ["calendar_id", *EVENT_FIELDS]
    option_fields = ["all_day", "send_updates"]


class GoogleCalendarUpdateEventServiceType(GoogleCalendarCreateEventServiceType):
    type = "google_calendar_update_event"
    operation = "update_event"
    model_class = models.GoogleCalendarUpdateEventService
    simple_formula_fields = ["calendar_id", "event_id", *EVENT_FIELDS]


class GoogleCalendarGetEventServiceType(GoogleCalendarServiceType):
    type = "google_calendar_get_event"
    operation = "get_event"
    model_class = models.GoogleCalendarGetEventService
    simple_formula_fields = ["calendar_id", "event_id"]


class GoogleCalendarDeleteEventServiceType(GoogleCalendarGetEventServiceType):
    type = "google_calendar_delete_event"
    operation = "delete_event"
    model_class = models.GoogleCalendarDeleteEventService
    option_fields = ["send_updates"]


class GoogleCalendarListEventsServiceType(GoogleCalendarServiceType):
    type = "google_calendar_list_events"
    operation = "list_events"
    model_class = models.GoogleCalendarListEventsService
    simple_formula_fields = ["calendar_id", "time_min", "time_max", "page_token"]
    option_fields = ["page_size", "single_events"]


class GoogleCalendarListCalendarsServiceType(GoogleCalendarServiceType):
    type = "google_calendar_list_calendars"
    operation = "list_calendars"
    model_class = models.GoogleCalendarListCalendarsService
    simple_formula_fields = ["page_token"]
    option_fields = ["page_size"]
    required_scopes = [CALENDAR_LIST_SCOPE]
    permission_description = "list Google calendars"
