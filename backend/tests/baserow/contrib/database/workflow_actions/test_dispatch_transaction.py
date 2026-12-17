import time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection, transaction

import pytest

from baserow.contrib.automation.automation_dispatch_context import (
    AutomationDispatchContext,
)
from baserow.contrib.builder.data_sources.builder_dispatch_context import (
    BuilderDispatchContext,
)
from baserow.contrib.database.workflow_actions.dispatch_context import (
    DatabaseDispatchContext,
)
from baserow.contrib.database.workflow_actions.service import (
    DatabaseWorkflowActionService,
)
from baserow.contrib.integrations.core.service_types import CoreHTTPRequestServiceType
from baserow.core.services.exceptions import UnexpectedDispatchException
from baserow.core.services.registries import service_type_registry
from baserow.test_utils.pytest_conftest import FakeDispatchContext

from .test_sample_data_capture import (
    _http_action,
    _table_with_name,
    mock_advocate_request,
)


def _recording_transaction_state(request, seen):
    """
    Wraps the mocked outbound call so it notes whether a transaction was open
    at the moment the request would have left.
    """

    answer = request.side_effect

    def record(*args, **kwargs):
        seen.append(transaction.get_connection().in_atomic_block)
        return answer(*args, **kwargs)

    request.side_effect = record


# `transaction=True` where noted below: the plain `db` fixture wraps every
# test in a transaction, so `in_atomic_block` would be true whatever the code
# did. Those tests use it to see the connection the way production does.


@pytest.mark.django_db(transaction=True)
def test_a_click_sends_its_request_with_no_transaction_open(data_fixture):
    """
    A click's HTTP action sends with no transaction of ours open, so a slow
    endpoint holds no connection for its network wait.
    """

    user = data_fixture.create_user()
    table, _ = _table_with_name(data_fixture, user)
    button_field = data_fixture.create_button_field(table=table, label="Go")
    row = table.get_model().objects.create()
    _http_action(data_fixture, button_field)

    seen = []
    with mock_advocate_request({"ok": True}) as request:
        _recording_transaction_state(request, seen)
        DatabaseWorkflowActionService().dispatch_workflow_actions(
            user, button_field, row
        )

    assert seen == [False]


@pytest.mark.django_db
def test_a_click_sends_its_request_with_no_savepoint_of_ours_open(data_fixture):
    """
    The plain `db` fixture wraps this test in a transaction of its own, so
    `in_atomic_block` reads True throughout regardless of what the dispatch
    does. The click must still send outside its own savepoint: the dispatch
    context decides this, not whichever transaction the caller happens to be
    running under.
    """

    user = data_fixture.create_user()
    table, _ = _table_with_name(data_fixture, user)
    button_field = data_fixture.create_button_field(table=table, label="Go")
    row = table.get_model().objects.create()
    _http_action(data_fixture, button_field)

    before = len(connection.savepoint_ids)
    savepoints_open = []
    with mock_advocate_request({"ok": True}) as request:
        answer = request.side_effect

        def record(*args, **kwargs):
            savepoints_open.append(len(connection.savepoint_ids))
            return answer(*args, **kwargs)

        request.side_effect = record
        DatabaseWorkflowActionService().dispatch_workflow_actions(
            user, button_field, row
        )

    assert savepoints_open == [before]


@pytest.mark.django_db(transaction=True)
def test_a_service_that_stays_inside_still_runs_in_the_savepoint(data_fixture):
    service = data_fixture.create_core_http_request_service(
        url="'http://example.notexist/'", timeout=15
    )

    seen = []
    with mock_advocate_request({"ok": True}) as request:
        _recording_transaction_state(request, seen)
        with patch.object(CoreHTTPRequestServiceType, "is_external", False):
            service.get_type().dispatch(service, FakeDispatchContext())

    assert seen == [True]


@pytest.mark.django_db(transaction=True)
def test_inside_a_callers_transaction_the_request_keeps_its_savepoint(
    data_fixture,
):
    """
    Builder and automation dispatch inside their own transaction. Leaving the
    savepoint there gains nothing and would lose what it protects.
    """

    service = data_fixture.create_core_http_request_service(
        url="'http://example.notexist/'", timeout=15
    )

    seen = []
    savepoints_open = []
    with transaction.atomic():
        with mock_advocate_request({"ok": True}) as request:
            answer = request.side_effect

            def record(*args, **kwargs):
                seen.append(transaction.get_connection().in_atomic_block)
                savepoints_open.append(len(connection.savepoint_ids))
                return answer(*args, **kwargs)

            request.side_effect = record
            service.get_type().dispatch(service, FakeDispatchContext())

    assert seen == [True]
    assert savepoints_open == [1]


@pytest.mark.django_db(transaction=True)
def test_an_error_inside_the_savepoint_leaves_the_callers_transaction_usable(
    data_fixture,
):
    """
    The guarantee the savepoint was added for (#5621), for an external service
    whose context keeps it inside the savepoint, as builder and automation do.
    A context that sends outside, such as a click, has no transaction of the
    caller's to keep usable.
    """

    service = data_fixture.create_core_http_request_service(
        url="'http://example.notexist/'", timeout=15
    )

    def broken(*args, **kwargs):
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM table_that_does_not_exist_xyz")

    with transaction.atomic():
        with patch(
            "baserow.contrib.integrations.core.service_types.send_http_request",
            side_effect=broken,
        ):
            with pytest.raises(UnexpectedDispatchException):
                service.get_type().dispatch(service, FakeDispatchContext())

        # Raises `TransactionManagementError` if the failed query was not
        # rolled back to a savepoint.
        get_user_model().objects.count()


def test_only_services_that_reach_outside_are_external():
    external = {
        service_type.type
        for service_type in service_type_registry.get_all()
        if service_type.is_external
    }

    assert external == {
        "google_gmail_send_email",
        "google_drive_list_files",
        "google_drive_get_file",
        "google_drive_download_file",
        "google_drive_export_file",
        "google_drive_upload_file",
        "google_drive_copy_file",
        "google_drive_create_folder",
        "google_drive_new_file",
        "google_drive_updated_file",
        "google_docs_create_document",
        "google_docs_document_updated",
        "google_docs_document_created",
        "google_docs_read_document",
        "google_docs_append_text",
        "google_docs_replace_text",
        "google_docs_create_from_template",
        "http_request",
        "http_get",
        "smtp_email",
        "slack_write_message",
        "ai_agent",
        # Enterprise, posting to Microsoft Graph.
        "microsoft_teams_write_message",
    }


@pytest.mark.parametrize(
    "context_class,timeouts",
    [
        (DatabaseDispatchContext, 1),
        (BuilderDispatchContext, 2),
        (AutomationDispatchContext, 2),
    ],
)
def test_only_builder_and_automation_give_a_request_two_timeouts(
    context_class, timeouts
):
    """
    A click holds its row's lock while the request runs, so it gets exactly
    the timeout it is configured with.
    """

    assert context_class.external_request_timeouts == timeouts


@pytest.mark.django_db
def test_a_click_gives_its_request_exactly_its_timeout(data_fixture):
    user = data_fixture.create_user()
    table, _ = _table_with_name(data_fixture, user)
    button_field = data_fixture.create_button_field(table=table, label="Go")
    row = table.get_model().objects.create()
    service = _http_action(data_fixture, button_field).service.specific
    service.timeout = 15
    service.save()

    before = time.monotonic()
    with mock_advocate_request({"ok": True}) as request:
        DatabaseWorkflowActionService().dispatch_workflow_actions(
            user, button_field, row
        )
    after = time.monotonic()

    deadline = request.call_args.kwargs["deadline"]
    assert before + 15 <= deadline <= after + 15
