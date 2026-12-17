from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

from django.utils import timezone

import pytest
from requests.exceptions import Timeout

from baserow.contrib.automation.history.models import AutomationWorkflowHistory
from baserow.contrib.automation.workflows.drive_polling import (
    poll_drive_subscription,
    schedule_drive_polls,
)
from baserow.contrib.automation.workflows.handler import AutomationWorkflowHandler
from baserow.contrib.integrations.google import drive_api as api
from baserow.contrib.integrations.google.models import (
    GoogleDriveObservation,
    GoogleDriveSubscription,
)
from baserow.core.formula.service_file import ServiceFile
from baserow.core.services.exceptions import (
    InvalidContextContentDispatchException,
    RuntimeDispatchException,
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.services.handler import ServiceHandler
from baserow.core.services.registries import service_type_registry
from baserow.test_utils.pytest_conftest import FakeDispatchContext

from .test_google import API_REQUEST, response

pytestmark = pytest.mark.django_db

FILE = {
    "id": "abc",
    "name": "report",
    "mimeType": "text/plain",
    "version": "2",
    "parents": ["folder"],
}


@pytest.fixture
def drive(google):
    _, _, integration = google
    integration.scopes += [
        api.DRIVE_METADATA_SCOPE,
        api.DRIVE_READONLY_SCOPE,
        api.DRIVE_FILE_SCOPE,
    ]
    integration.save()
    return integration


def service_for(drive, operation, **values):
    kind = service_type_registry.get("google_drive_" + operation)
    return ServiceHandler().create_service(kind, integration=drive, **values)


def test_list_files(drive):
    """Formula values are single literals, including quotes in a shared drive search."""
    service = service_for(
        drive,
        "list_files",
        search='"Sam\'s"',
        drive_id="'shared'",
        folder_id="'folder'",
    )
    with patch(
        API_REQUEST,
        side_effect=[
            response({"files": [], "nextPageToken": "next"}),
            response({"files": [FILE]}),
        ],
    ) as request:
        result = service.get_type().dispatch(service, FakeDispatchContext())
    assert result.data == {"results": [FILE], "has_next_page": False}
    params = request.call_args.kwargs["params"]
    assert params["driveId"] == "shared"
    assert params["pageToken"] == "next"
    assert "'folder' in parents" in params["q"]
    assert "Sam\\'s" in params["q"]


@pytest.mark.parametrize("operation", ["download_file", "export_file"])
def test_content(drive, operation):
    service = service_for(drive, operation, file_id="'abc'")
    media = response({})
    media.content = b"pdf"
    with patch(API_REQUEST, side_effect=[response(FILE), media]) as request:
        result = service.get_type().dispatch(service, FakeDispatchContext())
    assert result.data["content"] == "cGRm"
    assert request.call_args.kwargs["response_limit"] == api.MAX_BYTES
    assert request.call_args.kwargs["url"].endswith("/export") == (
        operation == "export_file"
    )


def test_file_permission_and_path(google):
    service = service_for(google[2], "get_file", file_id="'abc'")
    with patch(API_REQUEST) as request:
        with pytest.raises(
            ServiceImproperlyConfiguredDispatchException, match="metadata"
        ):
            service.get_type().dispatch(service, FakeDispatchContext())
        with pytest.raises(InvalidContextContentDispatchException):
            api.get_file(service.get_type(), service, "../files")
        request.assert_not_called()


@pytest.mark.parametrize("operation", ["copy_file", "create_folder"])
def test_write_timeout(drive, operation):
    values = {"name": "'copy'", "folder_id": "'folder'"}
    if operation == "copy_file":
        values["file_id"] = "'abc'"
    service = service_for(drive, operation, **values)
    with patch(API_REQUEST, side_effect=Timeout("secret")) as request:
        with pytest.raises(RuntimeDispatchException) as exc:
            service.get_type().dispatch(service, FakeDispatchContext())
    assert "secret" not in str(exc.value)
    assert request.call_count == 1
    assert request.call_args.kwargs["json"]["parents"] == ["folder"]


def test_upload(drive):
    """Use bounded binary streams and never dereference formula-provided URLs."""
    service = service_for(drive, "upload_file")
    file = ServiceFile("report", file=BytesIO(b"\x00report"))
    with patch(API_REQUEST, return_value=response(FILE)) as request:
        assert api.upload_file(service.get_type(), service, file) == FILE
        assert b"\x00report" in request.call_args.kwargs["data"]
        file.file = BytesIO(b"x" * (api.MAX_BYTES + 1))
        with pytest.raises(InvalidContextContentDispatchException):
            api.read_upload(file)
        with pytest.raises(InvalidContextContentDispatchException):
            api.read_upload(ServiceFile.from_remote_url("https://example.com/file"))
    assert request.call_count == 1


def publish(data_fixture, drive, operation="new_file"):
    workflow = data_fixture.create_automation_workflow(
        automation=drive.application.specific, create_trigger=False
    )
    service = service_for(drive, operation, folder_id="folder", mime_type="text/plain")
    data_fixture.create_automation_node(
        workflow=workflow, type="google_drive_" + operation, service=service
    )
    live = AutomationWorkflowHandler().publish(workflow)
    return workflow, live, service, GoogleDriveSubscription.objects.get()


def poll(state, payload, status=200):
    GoogleDriveSubscription.objects.filter(pk=state.pk).update(due=timezone.now())
    with patch(API_REQUEST, return_value=response(payload, status)) as request:
        poll_drive_subscription(state.pk)
    state.refresh_from_db()
    return request


@pytest.mark.parametrize("operation", ["new_file", "updated_file"])
def test_published_changes(data_fixture, drive, operation):
    """No historical flood, no draft cursor, no duplicate histories after retries."""
    workflow, live, draft, state = publish(data_fixture, drive, operation)
    assert state.service_id != draft.id
    poll(state, {"startPageToken": "baseline"})
    assert state.cursor == "baseline", state.last_error
    with patch(API_REQUEST, return_value=response({"files": [FILE]})):
        assert draft.get_type().dispatch(draft, FakeDispatchContext()).data == FILE
    state.refresh_from_db()
    assert state.cursor == "baseline"
    before = (state.baseline - timedelta(days=1)).isoformat()
    after = (state.baseline + timedelta(seconds=1)).isoformat()
    file = {
        **FILE,
        "createdTime": after if operation == "new_file" else before,
        "modifiedTime": after,
    }
    changes = [
        {"removed": True},
        {"file": {**file, "id": "old", "createdTime": before, "modifiedTime": before}},
        {"file": {**file, "id": "trash", "trashed": True}},
        {"file": {**file, "id": "other", "parents": []}},
        {"file": file},
    ]
    poll(state, {"changes": changes, "nextPageToken": "next"})
    assert state.cursor == "next", state.last_error
    poll(state, {"changes": changes, "newStartPageToken": "last"})
    assert state.cursor == "last"
    assert AutomationWorkflowHistory.objects.get(workflow=live).event_payload == file
    assert GoogleDriveObservation.objects.count() == 1
    with patch(API_REQUEST) as request:
        poll_drive_subscription(state.pk)
        request.assert_not_called()
    live.state = "disabled"
    live.save()
    schedule_drive_polls()
    assert not GoogleDriveSubscription.objects.exists()
    assert not GoogleDriveObservation.objects.exists()


def test_quota_and_disconnect(data_fixture, drive):
    _, live, _, state = publish(data_fixture, drive)
    poll(state, {"startPageToken": "old"})
    error = response({}, 429)
    error.headers = {"Retry-After": "600"}
    GoogleDriveSubscription.objects.filter(pk=state.pk).update(due=timezone.now())
    with patch(API_REQUEST, return_value=error):
        poll_drive_subscription(state.pk)
    state.refresh_from_db()
    assert state.cursor == "old"
    assert state.due > timezone.now() + timedelta(seconds=590)
    integration = state.service.integration.specific
    integration.generation += 1
    integration.save()
    GoogleDriveSubscription.objects.filter(pk=state.pk).update(due=timezone.now())
    with patch(API_REQUEST) as request:
        poll_drive_subscription(state.pk)
        request.assert_not_called()
    assert not GoogleDriveSubscription.objects.exists()


def test_pause_resume_and_disconnect_original(data_fixture, drive):
    """Resuming re-baselines, and disconnecting the source stops the published copy."""
    workflow, live, _, state = publish(data_fixture, drive)
    poll(state, {"startPageToken": "old"})
    handler = AutomationWorkflowHandler()
    handler.update_workflow(workflow, state="paused")
    assert not GoogleDriveSubscription.objects.exists()
    handler.update_workflow(workflow, state="live")
    resumed = GoogleDriveSubscription.objects.get()
    assert resumed.pk != state.pk and not resumed.cursor
    drive.clear_tokens()
    drive.save()
    with patch(API_REQUEST) as request:
        poll_drive_subscription(resumed.pk)
        request.assert_not_called()
    assert not GoogleDriveSubscription.objects.exists()


def test_retry_partial_page(data_fixture, drive):
    """An interrupted dispatch replays only the unaccepted portion of the page."""
    _, live, _, state = publish(data_fixture, drive)
    poll(state, {"startPageToken": "old"})
    timestamp = (state.baseline + timedelta(seconds=1)).isoformat()
    file = {**FILE, "createdTime": timestamp, "modifiedTime": timestamp}
    page = {
        "changes": [{"file": file}, {"file": {**file, "id": "second"}}],
        "newStartPageToken": "next",
    }
    kind = state.service.get_type()
    on_event = kind.on_event

    def interrupt(services, payload):
        if payload["id"] == "second":
            raise RuntimeError("private")
        return on_event(services, payload)

    with patch.object(kind, "on_event", side_effect=interrupt):
        poll(state, page)
    assert state.cursor == "old" and "private" not in state.last_error
    assert AutomationWorkflowHistory.objects.filter(workflow=live).count() == 1
    poll(state, page)
    assert state.cursor == "next"
    assert AutomationWorkflowHistory.objects.filter(workflow=live).count() == 2


@pytest.mark.parametrize("product", ["builder", "dashboard"])
def test_drive_data_source(data_fixture, drive, product):
    """Only an integration belonging to the data source application can be used."""
    from django.http import HttpRequest

    from baserow.api.exceptions import RequestBodyValidationException
    from baserow.contrib.builder.data_sources.builder_dispatch_context import (
        BuilderDispatchContext,
    )
    from baserow.contrib.builder.data_sources.service import DataSourceService
    from baserow.contrib.dashboard.data_sources.dispatch_context import (
        DashboardDispatchContext,
    )
    from baserow.contrib.dashboard.data_sources.service import (
        DashboardDataSourceService,
    )

    user = drive.connected_by
    if product == "builder":
        app = data_fixture.create_builder_application(user=user)
        owner = data_fixture.create_builder_page(user=user, builder=app)
        sources = DataSourceService()
        context = BuilderDispatchContext(
            HttpRequest(), owner, only_expose_public_allowed_properties=False
        )
    else:
        app = data_fixture.create_dashboard_application(user=user)
        owner = app.id
        sources = DashboardDataSourceService()
        context = DashboardDispatchContext(HttpRequest(), app.workspace)
    kind = service_type_registry.get("google_drive_get_file")
    with pytest.raises(RequestBodyValidationException):
        sources.create_data_source(user, owner, kind, integration_id=drive.id)
    drive.application = app
    drive.save()
    source = sources.create_data_source(
        user, owner, kind, integration_id=drive.id, file_id="'abc'"
    )
    with patch(API_REQUEST, return_value=response(FILE)):
        result = sources.dispatch_data_source(
            user, source if product == "builder" else source.id, context
        )
    assert result == FILE


def test_overlapping_poll_does_not_make_second_request(data_fixture, drive):
    _, _, _, state = publish(data_fixture, drive)

    def overlap(**kwargs):
        poll_drive_subscription(state.pk)
        return response({"startPageToken": "cursor"})

    with patch(API_REQUEST, side_effect=overlap) as request:
        poll_drive_subscription(state.pk)
    assert request.call_count == 1
    state.refresh_from_db()
    assert state.cursor == "cursor"


def test_test_run_never_arms_a_second_subscription(data_fixture, drive):
    workflow, live, _, state = publish(data_fixture, drive)
    poll(state, {"startPageToken": "only-live"})
    AutomationWorkflowHandler().toggle_test_run(
        workflow, simulate_until_node=None, triggered_by=drive.connected_by
    )
    history = AutomationWorkflowHistory.objects.get(original_workflow=workflow)
    assert history.is_test_run and history.workflow_id != live.id
    assert GoogleDriveSubscription.objects.get().cursor == "only-live"


def test_republish_retires_old_subscription(data_fixture, drive):
    workflow, _, _, state = publish(data_fixture, drive)
    poll(state, {"startPageToken": "old"})
    current = AutomationWorkflowHandler().publish(workflow)
    with patch.object(poll_drive_subscription, "delay") as queue:
        schedule_drive_polls()
    new = GoogleDriveSubscription.objects.get()
    assert new.service_id == current.get_trigger().service_id
    assert not new.cursor and new.pk != state.pk
    queue.assert_called_once_with(new.pk)


def test_trigger_fixed_mime_and_shared_drive(drive):
    """Document wrappers cannot broaden their fixed MIME type through form values."""
    from baserow.contrib.integrations.google.drive_triggers import (
        GoogleDriveNewFileServiceType,
    )

    class DocumentTrigger(GoogleDriveNewFileServiceType):
        fixed_mime_type = "application/vnd.google-apps.document"

    service = service_for(drive, "new_file", drive_id="shared", mime_type="text/plain")
    kind = DocumentTrigger()
    file = {**FILE, "driveId": "shared"}
    assert not kind.matches_file(service, file)
    assert kind.matches_file(service, {**file, "mimeType": kind.fixed_mime_type})
    assert not kind.matches_file(service, {**FILE, "mimeType": kind.fixed_mime_type})
    with patch(
        API_REQUEST, return_value=response({"changes": [], "newStartPageToken": "next"})
    ) as call:
        kind.fetch_page(service, "old")
    assert call.call_args.kwargs["params"]["driveId"] == "shared"
    assert call.call_args.kwargs["params"]["includeItemsFromAllDrives"] == "true"


def test_trigger_serialization_excludes_state(data_fixture, drive):
    from baserow.api.services.serializers import ServiceSerializer

    _, _, _, state = publish(data_fixture, drive)
    poll(state, {"startPageToken": "private_cursor"})
    service = state.service.specific
    kind = service.get_type()
    serialized = kind.get_serializer(service, ServiceSerializer).data
    assert serialized["required_scopes"] == [api.DRIVE_METADATA_SCOPE]
    assert serialized["folder_id"] == "folder"
    assert serialized["schema"]["properties"]["id"]["type"] == "string"
    assert "private_cursor" not in str(serialized)


def test_trigger_rejects_another_application_before_polling(data_fixture, drive):
    _, _, _, state = publish(data_fixture, drive)
    service = state.service
    service.integration = drive
    service.save(update_fields=["integration"])
    with patch(API_REQUEST) as request:
        poll_drive_subscription(state.pk)
        request.assert_not_called()
    state.refresh_from_db()
    assert state.failures == 1 and not state.cursor


def test_feature_flag_stops_requests(drive):
    service = service_for(drive, "get_file", file_id="'abc'")
    with (
        patch(
            "baserow.contrib.integrations.google.drive_service_types.feature_flag_is_enabled",
            return_value=False,
        ),
        patch(API_REQUEST) as request,
    ):
        with pytest.raises(
            ServiceImproperlyConfiguredDispatchException, match="disabled"
        ):
            service.get_type().dispatch(service, FakeDispatchContext())
        request.assert_not_called()


def test_selector_only_returns_records_in_the_configured_search(drive):
    service = service_for(drive, "list_files", folder_id="'folder'")
    context = FakeDispatchContext(only_record_id="abc")
    with patch(
        API_REQUEST,
        side_effect=[
            response({"files": [{**FILE, "id": "other"}], "nextPageToken": "next"}),
            response({"files": [FILE]}),
        ],
    ) as call:
        result = service.get_type().dispatch(service, context)
    assert result.data == {"results": [FILE], "has_next_page": False}
    assert call.call_count == 2
    assert all(
        "'folder' in parents" in request.kwargs["params"]["q"]
        for request in call.call_args_list
    )
