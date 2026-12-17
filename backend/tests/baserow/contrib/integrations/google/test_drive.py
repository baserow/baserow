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
