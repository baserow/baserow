"""Calendar contracts through the real formula and OAuth transport pipelines."""

from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest
from requests.exceptions import Timeout

from baserow.contrib.integrations.google.providers import (
    CALENDAR_EVENTS_SCOPE,
    CALENDAR_LIST_SCOPE,
    GMAIL_SEND_SCOPE,
)
from baserow.contrib.integrations.oauth_account.service import OAuthAccountService
from baserow.core.deferred_callbacks import deferred_callback_context
from baserow.core.registries import ImportExportConfig
from baserow.core.services.exceptions import (
    InvalidContextContentDispatchException,
    RemoteBusyDispatchException,
    RemoteRefusedDispatchException,
    RuntimeDispatchException,
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.services.handler import ServiceHandler
from baserow.core.services.registries import service_type_registry
from baserow.test_utils.pytest_conftest import FakeDispatchContext

from .test_google import API_REQUEST, response

pytestmark = pytest.mark.django_db
OPERATIONS = [
    "create_event",
    "get_event",
    "update_event",
    "delete_event",
    "list_events",
    "list_calendars",
]


def create_calendar_service(integration, operation, **kwargs):
    """Keep OAuth, formula resolution, model persistence and registries real."""
    kind = service_type_registry.get(f"google_calendar_{operation}")
    integration.scopes = [CALENDAR_EVENTS_SCOPE, CALENDAR_LIST_SCOPE]
    integration.save()
    return ServiceHandler().create_service(kind, integration=integration, **kwargs)


@pytest.mark.parametrize(
    "calendar_id",
    ["'team/a@example.com'", {"formula": "team/a@example.com", "mode": "raw"}],
)
def test_calendar_create_event_formulas_and_encoded_path(google, calendar_id):
    """Calendar IDs cannot change the endpoint, and event inputs retain their shape."""
    _, _, integration = google
    service = create_calendar_service(
        integration,
        "create_event",
        calendar_id=calendar_id,
        summary="'Planning'",
        start="'2026-12-10T09:00:00+01:00'",
        end="'2026-12-10T10:00:00+01:00'",
        time_zone="'Europe/Paris'",
        attendees="'guest@example.com'",
        recurrence="'RRULE:FREQ=WEEKLY;COUNT=4'",
    )
    payload = {
        "id": "event1",
        "summary": "Planning",
        "start": {"dateTime": "2026-12-10T09:00:00+01:00"},
    }
    with patch(API_REQUEST, return_value=response(payload)) as request:
        result = service.get_type().dispatch(service, FakeDispatchContext())
    assert result.data == payload
    sent = request.call_args.kwargs
    assert (
        sent["url"]
        == "https://www.googleapis.com/calendar/v3/calendars/team%2Fa%40example.com/events"
    )
    assert sent["headers"]["Authorization"] == "Bearer access"
    assert sent["json"] == {
        "summary": "Planning",
        "start": {"dateTime": "2026-12-10T09:00:00+01:00", "timeZone": "Europe/Paris"},
        "end": {"dateTime": "2026-12-10T10:00:00+01:00", "timeZone": "Europe/Paris"},
        "attendees": [{"email": "guest@example.com"}],
        "recurrence": ["RRULE:FREQ=WEEKLY;COUNT=4"],
    }
    assert sent["params"] == {"sendUpdates": "all"}


def test_calendar_all_day_exclusive_end(google):
    """Calendar all day exclusive end."""
    _, _, integration = google
    service = create_calendar_service(
        integration,
        "create_event",
        all_day=True,
        start="'2026-12-10'",
        end="'2026-12-11'",
        send_updates="none",
    )
    with patch(API_REQUEST, return_value=response({"id": "all-day"})) as request:
        service.get_type().dispatch(service, FakeDispatchContext())
    assert request.call_args.kwargs["json"] == {
        "start": {"date": "2026-12-10"},
        "end": {"date": "2026-12-11"},
    }
    assert request.call_args.kwargs["params"] == {"sendUpdates": "none"}


def test_calendar_update_omits_unset_and_clears_explicit_empty(google):
    """Calendar update omits unset and clears explicit empty."""
    _, _, integration = google
    service = create_calendar_service(
        integration,
        "update_event",
        event_id="'series_occurrence'",
        description="''",
        attendees="''",
    )
    with patch(
        API_REQUEST, return_value=response({"id": "series_occurrence"})
    ) as request:
        service.get_type().dispatch(service, FakeDispatchContext())
    assert request.call_args.kwargs["method"] == "PATCH"
    assert request.call_args.kwargs["url"].endswith("/events/series_occurrence")
    assert request.call_args.kwargs["json"] == {"description": "", "attendees": []}


@pytest.mark.parametrize("event_id", ["series", "series_20261210T080000Z"])
def test_calendar_delete_targets_exact_id_and_returns_structured_result(
    google, event_id
):
    """Calendar delete targets exact id and returns structured result."""
    _, _, integration = google
    service = create_calendar_service(
        integration,
        "delete_event",
        event_id=f"'{event_id}'",
        send_updates="externalOnly",
    )
    with patch(API_REQUEST, return_value=response(None, 204)) as request:
        result = service.get_type().dispatch(service, FakeDispatchContext())
    assert result.data == {"id": event_id, "deleted": True}
    assert request.call_args.kwargs["method"] == "DELETE"
    assert request.call_args.kwargs["url"].endswith(f"/events/{event_id}")
    assert request.call_args.kwargs["params"] == {"sendUpdates": "externalOnly"}


@pytest.mark.parametrize("operation", ["list_events", "list_calendars"])
def test_calendar_one_bounded_page_including_empty_intermediate_page(google, operation):
    """Calendar one bounded page including empty intermediate page."""
    _, _, integration = google
    service = create_calendar_service(
        integration,
        operation,
        page_size=2,
        page_token="'opaque/next'",
        **(
            {"time_min": "'2026-12-01T00:00:00Z'", "time_max": "'2027-01-01T00:00:00Z'"}
            if operation == "list_events"
            else {}
        ),
    )
    with patch(
        API_REQUEST, return_value=response({"items": [], "nextPageToken": "more"})
    ) as request:
        result = service.get_type().dispatch(service, FakeDispatchContext())
    assert result.data == {"items": [], "nextPageToken": "more"}
    request.assert_called_once()
    params = request.call_args.kwargs["params"]
    assert params["pageToken"] == "opaque/next"
    assert params["maxResults"] == 2
    if operation == "list_events":
        assert params["singleEvents"] == "true"
        assert params["orderBy"] == "startTime"
        assert params["timeMin"] == "2026-12-01T00:00:00Z"
        assert params["timeMax"] == "2027-01-01T00:00:00Z"
    else:
        assert request.call_args.kwargs["url"].endswith("/users/me/calendarList")
        assert service.get_type().required_scopes == [CALENDAR_LIST_SCOPE]


@pytest.mark.parametrize(
    "values",
    [
        {"start": "'2026-12-10'", "end": "'2026-12-11'"},
        {"start": "'2026-12-10T09:00:00'", "end": "'2026-12-10T10:00:00'"},
        {"start": "'2026-12-10T10:00:00Z'", "end": "'2026-12-10T09:00:00Z'"},
        {"start": "'2026-12-10T09:00:00Z'"},
        {"time_zone": "'Invalid/Zone'"},
        {"attendees": "'not-an-email'"},
    ],
)
def test_calendar_invalid_input_rejected_before_provider(google, values):
    _, _, integration = google
    service = create_calendar_service(
        integration, "update_event", event_id="'event'", **values
    )
    with patch(API_REQUEST) as request:
        with pytest.raises(InvalidContextContentDispatchException):
            service.get_type().dispatch(service, FakeDispatchContext())
    request.assert_not_called()


@pytest.mark.parametrize(
    "status,reason,error",
    [
        (403, "userRateLimitExceeded", RemoteBusyDispatchException),
        (403, "insufficientPermissions", RemoteRefusedDispatchException),
        (400, "badRequest", RemoteRefusedDispatchException),
        (404, "notFound", RemoteRefusedDispatchException),
        (429, "rateLimitExceeded", RemoteBusyDispatchException),
        (410, "deleted", RemoteRefusedDispatchException),
    ],
)
def test_calendar_safe_actionable_errors(google, status, reason, error):
    """Calendar safe actionable errors."""
    _, _, integration = google
    service = create_calendar_service(integration, "get_event", event_id="'event'")
    with patch(
        API_REQUEST,
        return_value=response(
            {"error": {"message": "private event", "errors": [{"reason": reason}]}},
            status,
        ),
    ):
        with pytest.raises(error) as raised:
            service.get_type().dispatch(service, FakeDispatchContext())
    assert "private event" not in str(raised.value)


def test_calendar_timeout_does_not_repeat_write(google):
    _, _, integration = google
    service = create_calendar_service(integration, "delete_event", event_id="'event'")
    with patch(API_REQUEST, side_effect=Timeout("private")) as request:
        with pytest.raises(RuntimeDispatchException):
            service.get_type().dispatch(service, FakeDispatchContext())
    request.assert_called_once()


def test_calendar_consent_is_incremental_and_separate_from_gmail(google):
    """Calendar consent is incremental and separate from gmail."""
    user, app, integration = google
    oauth = OAuthAccountService(integration.get_type())
    url = oauth.start_sign_in(
        user, ["google_calendar_create_event"], integration_id=integration.id
    )
    query = parse_qs(urlparse(url).query)
    assert query["include_granted_scopes"] == ["true"]
    assert CALENDAR_EVENTS_SCOPE in query["scope"][0]
    assert GMAIL_SEND_SCOPE in integration.scopes
    # A new Calendar connection does not request Gmail or calendar selection scopes.
    integration.scopes = []
    integration.save()
    url = oauth.start_sign_in(
        user, ["google_calendar_get_event"], integration_id=integration.id
    )
    scopes = parse_qs(urlparse(url).query)["scope"][0].split()
    assert CALENDAR_EVENTS_SCOPE in scopes
    assert CALENDAR_LIST_SCOPE not in scopes
    assert GMAIL_SEND_SCOPE not in scopes
    service = ServiceHandler().create_service(
        service_type_registry.get("google_calendar_get_event"),
        integration=integration,
        event_id="'event'",
    )
    with patch(API_REQUEST) as request:
        with pytest.raises(
            ServiceImproperlyConfiguredDispatchException, match="hasn't allowed"
        ):
            service.get_type().dispatch(service, FakeDispatchContext())
    request.assert_not_called()


@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("surface", ["automation", "builder", "database"])
def test_calendar_wrappers_roundtrip_and_schema(data_fixture, operation, surface):
    """All product wrappers preserve formulas and remap integration IDs on import."""
    from baserow.contrib.integrations.google.models import GoogleIntegration

    if surface == "automation":
        from baserow.contrib.automation.nodes.registries import (
            automation_node_type_registry as registry,
        )
    elif surface == "builder":
        from baserow.contrib.builder.workflow_actions.registries import (
            builder_workflow_action_type_registry as registry,
        )
    else:
        from baserow.contrib.database.workflow_actions.registries import (
            database_workflow_action_type_registry as registry,
        )
    user = data_fixture.create_user()
    app = getattr(data_fixture, f"create_{surface}_application")(user=user)
    integration = GoogleIntegration.objects.create(application=app)
    service_type = service_type_registry.get(f"google_calendar_{operation}")
    formulas = {name: "'value'" for name in service_type.simple_formula_fields}
    service = ServiceHandler().create_service(
        service_type, integration=integration, **formulas
    )
    kind = registry.get(service_type.type)
    if surface == "automation":
        parent = data_fixture.create_automation_workflow(user=user, automation=app)
        action = data_fixture.create_automation_node(
            user=user, type=kind, workflow=parent, service=service
        )
    elif surface == "builder":
        parent = data_fixture.create_builder_page(builder=app)
        action = data_fixture.create_workflow_action(
            kind.model_class, page=parent, service=service
        )
    else:
        table = data_fixture.create_database_table(database=app)
        parent = data_fixture.create_button_field(table=table)
        action = data_fixture.create_database_workflow_action(
            kind.model_class, field=parent, service=service
        )
    exported = kind.export_serialized(action)
    replacement = GoogleIntegration.objects.create(application=app)
    mapping = {
        "integrations": {integration.id: replacement.id},
        "builder_page_elements": {None: None},
        "builder_pages": {parent.id: parent.id},
    }
    with deferred_callback_context():
        imported = kind.import_serialized(parent, exported, mapping)
    assert imported.service.specific.integration_id == replacement.id
    for field in formulas:
        assert getattr(imported.service.specific, field) == getattr(service, field)
    schema = service_type.generate_schema(service)["properties"]
    if operation.startswith("list_"):
        assert schema["items"]["type"] == "array"
        assert "nextPageToken" in schema
    elif operation == "delete_event":
        assert schema["deleted"]["type"] == "boolean"
    else:
        assert schema["start"]["type"] == "object"
        assert schema["attendees"]["type"] == "array"


@pytest.mark.parametrize("operation", OPERATIONS)
def test_calendar_public_serialization_and_redacted_export(data_fixture, operation):
    """Published pages and redacted exports must not disclose private event formulas."""
    from baserow.contrib.builder.api.workflow_actions.serializers import (
        BuilderWorkflowActionSerializer,
    )
    from baserow.contrib.builder.workflow_actions.registries import (
        builder_workflow_action_type_registry,
    )
    from baserow.contrib.integrations.google.models import GoogleIntegration

    builder = data_fixture.create_builder_application()
    page = data_fixture.create_builder_page(builder=builder)
    integration = GoogleIntegration.objects.create(application=builder)
    kind = service_type_registry.get(f"google_calendar_{operation}")
    service = ServiceHandler().create_service(
        kind,
        integration=integration,
        **{field: "'private@example.com'" for field in kind.simple_formula_fields},
    )
    action_type = builder_workflow_action_type_registry.get(kind.type)
    action = data_fixture.create_workflow_action(
        action_type.model_class, page=page, service=service
    )
    public = action_type.get_serializer(
        action, BuilderWorkflowActionSerializer, extra_params={"public": True}
    ).data["service"]
    assert not set([*kind.simple_formula_fields, *kind.option_fields]) & public.keys()
    exported = ServiceHandler().export_service(
        service,
        ImportExportConfig(include_permission_data=False, exclude_sensitive_data=True),
    )
    assert all(exported[field] is None for field in kind.simple_formula_fields)


@pytest.mark.parametrize("operation", OPERATIONS)
def test_calendar_api_serializer_validates_settings_and_updates(
    data_fixture, operation
):
    """The editor's serializer accepts formulas and enforces bounded page sizes."""
    from baserow.api.services.serializers import ServiceSerializer

    kind = service_type_registry.get(f"google_calendar_{operation}")
    service = ServiceHandler().create_service(kind)
    serializer = kind.get_serializer(service, ServiceSerializer)
    assert serializer.data["required_scopes"] == kind.required_scopes
    overrides = kind.serializer_field_overrides
    if operation.startswith("list_"):
        from rest_framework.exceptions import ValidationError

        with pytest.raises(ValidationError):
            overrides["page_size"].run_validation(251)
        assert overrides["page_size"].run_validation(250) == 250
    changed = {field: "'updated'" for field in kind.simple_formula_fields}
    updated = ServiceHandler().update_service(kind, service, **changed).service
    for field in changed:
        assert getattr(updated, field)["formula"] == "'updated'"


def test_calendar_get_and_last_page_results(google):
    """Calendar get and last page results."""
    _, _, integration = google
    service = create_calendar_service(
        integration, "get_event", event_id="'event'", calendar_id="'primary'"
    )
    payload = {
        "id": "event",
        "summary": "Meeting",
        "attendees": [{"email": "guest@example.com"}],
    }
    with patch(API_REQUEST, return_value=response(payload)):
        assert (
            service.get_type().dispatch(service, FakeDispatchContext()).data == payload
        )
    listing = create_calendar_service(integration, "list_events", single_events=False)
    with patch(API_REQUEST, return_value=response({"items": [payload]})) as request:
        assert listing.get_type().dispatch(listing, FakeDispatchContext()).data == {
            "items": [payload],
            "nextPageToken": "",
        }
    assert request.call_args.kwargs["params"]["singleEvents"] == "false"
    assert "orderBy" not in request.call_args.kwargs["params"]


@pytest.mark.parametrize(
    "operation,payload",
    [
        ("get_event", []),
        ("get_event", {"summary": "Missing ID"}),
        ("list_events", {"items": "invalid"}),
        ("list_events", {"items": [], "nextPageToken": ["invalid"]}),
        ("list_calendars", {"items": [None]}),
    ],
)
def test_calendar_rejects_malformed_provider_results(google, operation, payload):
    _, _, integration = google
    service = create_calendar_service(
        integration,
        operation,
        **({"event_id": "'event'"} if operation == "get_event" else {}),
    )
    with patch(API_REQUEST, return_value=response(payload)):
        with pytest.raises(RemoteRefusedDispatchException):
            service.get_type().dispatch(service, FakeDispatchContext())


@pytest.mark.parametrize(
    "all_day,start,end,expected",
    [
        (
            True,
            "2026-12-10",
            "2026-12-11",
            {"date": "2026-12-10", "dateTime": None, "timeZone": None},
        ),
        (
            False,
            "2026-12-10T09:00:00Z",
            "2026-12-10T10:00:00Z",
            {"dateTime": "2026-12-10T09:00:00Z", "date": None},
        ),
    ],
)
def test_calendar_update_can_switch_endpoint_kind(
    google, all_day, start, end, expected
):
    """PATCH clears the opposite date representation when converting event kinds."""
    _, _, integration = google
    service = create_calendar_service(
        integration,
        "update_event",
        event_id="'event'",
        all_day=all_day,
        start=f"'{start}'",
        end=f"'{end}'",
    )
    with patch(API_REQUEST, return_value=response({"id": "event"})) as request:
        service.get_type().dispatch(service, FakeDispatchContext())
    assert request.call_args.kwargs["json"]["start"] == expected


def test_calendar_choices(google, api_client, data_fixture):
    """Only readers with a connected account can load names and IDs."""
    user, _, integration = google
    url = f"/api/integrations/google/{integration.id}/calendars/"
    calendars = [
        {"id": "a", "summary": "A", "description": "Private"},
        {"id": "b", "summary": "B", "summaryOverride": "Work"},
    ]
    with patch(API_REQUEST, return_value=response({"items": calendars})) as request:
        api_client.force_authenticate(user)
        assert api_client.get(url).status_code == 400
        integration.scopes = [CALENDAR_LIST_SCOPE]
        integration.save()
        api_client.force_authenticate(data_fixture.create_user())
        assert api_client.get(url).status_code in (400, 403)
        request.assert_not_called()
        api_client.force_authenticate(user)
        assert api_client.get(url).json() == [
            {"id": "a", "name": "A"},
            {"id": "b", "name": "Work"},
        ]
        request.assert_called_once()
        assert request.call_args.kwargs["params"] == {"maxResults": 250}
