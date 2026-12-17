from datetime import timedelta
from unittest.mock import patch

from django.utils import timezone

import pytest

from baserow.contrib.automation.history.models import AutomationWorkflowHistory
from baserow.contrib.automation.workflows.drive_polling import (
    poll_drive_subscription,
    schedule_drive_polls,
)
from baserow.contrib.automation.workflows.handler import AutomationWorkflowHandler
from baserow.contrib.integrations.google.models import (
    GoogleDriveObservation,
    GoogleDriveSubscription,
)
from baserow.core.services.handler import ServiceHandler
from baserow.core.services.registries import service_type_registry
from baserow.test_utils.pytest_conftest import FakeDispatchContext

from .test_google import API_REQUEST, response

pytestmark = pytest.mark.django_db

DOCUMENT = {
    "id": "invoice",
    "name": "Invoice",
    "parents": ["folder"],
    "mimeType": "application/vnd.google-apps.document",
    "version": "9",
}


def publish(data_fixture, google, event):
    """Use a real workflow copy to exercise the shared Drive publication hook."""
    _, app, integration = google
    kind = service_type_registry.get("google_docs_document_" + event)
    integration.scopes += kind.get_required_scopes()
    integration.save()
    service = ServiceHandler().create_service(
        kind,
        integration=integration,
        folder_id="folder",
        file_id="invoice" if event == "updated" else "",
    )
    workflow = data_fixture.create_automation_workflow(
        automation=app, create_trigger=False
    )
    data_fixture.create_automation_node(
        workflow=workflow, type=kind.type, service=service
    )
    live = AutomationWorkflowHandler().publish(workflow)
    state = GoogleDriveSubscription.objects.get()
    assert state.service_id != service.id
    return live, service, state


def poll(state, payload):
    GoogleDriveSubscription.objects.filter(pk=state.pk).update(due=timezone.now())
    with patch(API_REQUEST, return_value=response(payload)) as req:
        poll_drive_subscription(state.pk)
    state.refresh_from_db()
    return req


@pytest.mark.parametrize("event", ["created", "updated"])
def test_docs_observations(data_fixture, google, event):
    """Only matching Docs versions reach history, including after a page replay."""
    live, draft, state = publish(data_fixture, google, event)
    poll(state, {"startPageToken": "first"})
    assert state.cursor == "first", state.last_error
    assert not AutomationWorkflowHistory.objects.filter(workflow=live).exists()
    wrong_type = {**DOCUMENT, "mimeType": "application/pdf"}
    sample = DOCUMENT if event == "updated" else {"files": [wrong_type, DOCUMENT]}
    with patch(API_REQUEST, return_value=response(sample)) as req:
        assert draft.get_type().dispatch(draft, FakeDispatchContext()).data == DOCUMENT
    if event == "created":
        assert DOCUMENT["mimeType"] in req.call_args.kwargs["params"]["q"]
    else:
        assert req.call_args.kwargs["url"].endswith("/files/invoice")
    state.refresh_from_db()
    assert state.cursor == "first"

    before = (state.baseline - timedelta(days=1)).isoformat()
    after = (state.baseline + timedelta(seconds=5)).isoformat()
    file = {
        **DOCUMENT,
        "createdTime": after if event == "created" else before,
        "modifiedTime": after,
    }
    changes = [
        {"file": {**file, "mimeType": "application/pdf", "version": "10"}},
        {"file": {**file, "parents": ["other"], "version": "10"}},
        {"file": {**file, "createdTime": before, "modifiedTime": before}},
    ]
    if event == "updated":
        changes.append({"file": {**file, "id": "another"}})
    changes.append({"file": file})
    page = {"changes": changes, "nextPageToken": "next"}
    with patch.object(draft.get_type(), "on_event", return_value=[]):
        poll(state, page)
    assert state.cursor == "first"
    assert state.failures == 1
    assert not GoogleDriveObservation.objects.exists()
    poll(state, page)
    assert state.cursor == "next", state.last_error
    poll(state, {"changes": changes, "newStartPageToken": "end"})
    assert state.cursor == "end"
    assert AutomationWorkflowHistory.objects.get(workflow=live).event_payload == file
    assert GoogleDriveObservation.objects.get().version == 9
    with patch(API_REQUEST) as req:
        poll_drive_subscription(state.pk)
        req.assert_not_called()
    AutomationWorkflowHandler().disable_workflow(live)
    schedule_drive_polls()
    assert not GoogleDriveSubscription.objects.exists()
    assert not GoogleDriveObservation.objects.exists()


def test_docs_pause_resume_and_disconnect(data_fixture, google):
    """Resuming arms a fresh baseline, while a disconnected account stops polling."""
    live, _, state = publish(data_fixture, google, "updated")
    poll(state, {"startPageToken": "first"})
    handler = AutomationWorkflowHandler()
    draft = live.get_original()
    handler.update_workflow(draft, state="paused")
    assert not GoogleDriveSubscription.objects.exists()
    handler.update_workflow(draft, state="live")
    resumed = GoogleDriveSubscription.objects.get()
    assert resumed.pk != state.pk
    assert not resumed.cursor
    account = resumed.service.integration.specific
    account.refresh_token = ""
    account.access_token = ""
    account.save()
    with patch(API_REQUEST) as req:
        poll_drive_subscription(resumed.pk)
        req.assert_not_called()
    assert not GoogleDriveSubscription.objects.exists()
