"""Sheets behavior through the real service registry and mocked provider boundary."""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import unquote

from django.urls import reverse
from django.utils import timezone

import pytest
from requests.exceptions import ReadTimeout

from baserow.contrib.automation.history.constants import HistoryStatusChoices
from baserow.contrib.automation.nodes.handler import AutomationNodeHandler
from baserow.contrib.integrations.google import sheets_service_types as sheets
from baserow.contrib.integrations.google.providers import (
    GMAIL_SEND_SCOPE,
    GoogleOAuthProvider,
)
from baserow.core.graph.types import GraphPointPosition
from baserow.core.integrations.registries import integration_type_registry
from baserow.core.integrations.service import IntegrationService
from baserow.core.services.exceptions import (
    InvalidContextContentDispatchException,
    RemoteBusyDispatchException,
    RemoteRefusedDispatchException,
    RuntimeDispatchException,
    ServiceImproperlyConfiguredDispatchException,
    UnexpectedDispatchException,
)
from baserow.core.services.handler import ServiceHandler
from baserow.core.services.registries import service_type_registry
from baserow.test_utils.pytest_conftest import FakeDispatchContext

API_REQUEST = (
    "baserow.contrib.integrations.oauth_account.service_types.send_http_request"
)


def response(payload, status=200):
    return Mock(status_code=status, json=Mock(return_value=payload), headers={})


@pytest.fixture
def google(data_fixture):
    user = data_fixture.create_user()
    app = data_fixture.create_automation_application(user=user)
    integration = IntegrationService().create_integration(
        user,
        integration_type_registry.get("google"),
        application=app,
        client_mode="custom",
        client_id="client",
        client_secret="secret",
    )
    integration.account_id = "account"
    integration.account_email = "sender@example.com"
    integration.scopes = [
        GMAIL_SEND_SCOPE,
        "openid",
        "https://www.googleapis.com/auth/userinfo.email",
    ]
    integration.access_token = "access"
    integration.refresh_token = "refresh"
    integration.expires_at = timezone.now() + timedelta(hours=1)
    integration.connected_at = timezone.now()
    integration.connected_by = user
    integration.connected_client = (
        GoogleOAuthProvider().get_client(integration).fingerprint
    )
    integration.save()
    return user, app, integration


def test_spreadsheet_and_ranges_reject_ambiguous_or_unbounded_input():
    assert (
        sheets.spreadsheet_id(
            "https://docs.google.com/spreadsheets/d/abc-123/edit#gid=0"
        )
        == "abc-123"
    )
    assert sheets.worksheet_range("O'Brien!", "A1:B2") == "'O''Brien!'!A1:B2"
    for value in ("https://evil.test/spreadsheets/d/abc/edit", "../abc", "a/b"):
        with pytest.raises(InvalidContextContentDispatchException):
            sheets.spreadsheet_id(value)
    for value in ("A:A", "1:10", "A1:ZZ1000", "A2:A1", "Tab!A1", "A0"):
        with pytest.raises(InvalidContextContentDispatchException):
            sheets.bounded_range(value)


def test_headers_empty_cells_and_types():
    kind = sheets.GoogleSheetsListRowsServiceType()
    result = kind.row_result(
        {
            "range": "'Tab'!A1:D3",
            "values": [["Name", "Name", "", "Name_2"], ["Alice", 0, False], []],
        },
        "abc",
        "Tab",
        1,
        4,
        True,
    )
    assert result["columns"] == ["Name", "Name_2", "column_3", "Name_2_2"]
    assert result["rows"] == [
        {
            "rowNumber": 2,
            "values": ["Alice", 0, False, ""],
            "cells": {"Name": "Alice", "Name_2": 0, "column_3": False, "Name_2_2": ""},
        },
        {
            "rowNumber": 3,
            "values": ["", "", "", ""],
            "cells": {"Name": "", "Name_2": "", "column_3": "", "Name_2_2": ""},
        },
    ]


@pytest.mark.django_db
def test_formula_dispatch_uses_existing_google_account(google):
    _, _, integration = google
    integration.scopes += [sheets.SHEETS_READ_SCOPE]
    integration.save()
    kind = service_type_registry.get("google_sheets_read_range")
    service = ServiceHandler().create_service(
        kind,
        integration=integration,
        spreadsheet="'abc'",
        worksheet="'Tab'",
        cell_range="'B2:C3'",
        value_render_option="UNFORMATTED_VALUE",
    )
    with patch(
        API_REQUEST,
        return_value=response(
            {"range": "'Tab'!B2:C3", "values": [[2, True], ["=1+1"]]}
        ),
    ) as request:
        result = kind.dispatch(service, FakeDispatchContext()).data
    assert result["rows"][0]["rowNumber"] == 2
    assert result["rows"][1]["values"] == ["=1+1", ""]
    assert request.call_args.kwargs["headers"]["Authorization"] == "Bearer access"
    assert (
        request.call_args.kwargs["params"]["valueRenderOption"] == "UNFORMATTED_VALUE"
    )
    assert unquote(request.call_args.kwargs["url"]).endswith("/abc/values/'Tab'!B2:C3")


@pytest.mark.django_db
def test_scope_upgrade_keeps_gmail_and_write_grant_satisfies_reads(google):
    _, _, integration = google
    service = sheets.GoogleSheetsReadRangeServiceType.model_class(
        integration=integration
    )
    kind = service.get_type()
    with pytest.raises(ServiceImproperlyConfiguredDispatchException):
        kind.get_access_token(service)
    integration.scopes += [sheets.SHEETS_WRITE_SCOPE]
    integration.save()
    assert kind.get_access_token(service) == "access"
    assert GMAIL_SEND_SCOPE in integration.scopes
    assert GoogleOAuthProvider().missing_scopes(
        [sheets.SHEETS_READ_SCOPE], [GMAIL_SEND_SCOPE]
    ) == [GMAIL_SEND_SCOPE]


def test_continuation_keeps_original_headers_and_exact_match():
    kind = sheets.GoogleSheetsFindRowsServiceType()
    service = SimpleNamespace(
        headers=True,
        value_render_option="UNFORMATTED_VALUE",
        date_time_render_option="SERIAL_NUMBER",
    )
    payload = {
        "valueRanges": [
            {"values": [["Name", "Value"]]},
            {"range": "'Tab'!A5:B6", "values": [["Alice", 1], ["Bob", True]]},
        ]
    }
    with patch.object(
        kind,
        "request_as_account",
        side_effect=[
            response(
                {
                    "sheets": [
                        {
                            "properties": {
                                "sheetId": 0,
                                "title": "Tab",
                                "gridProperties": {"rowCount": 10},
                            }
                        }
                    ]
                }
            ),
            response(payload),
        ],
    ) as request:
        result = kind.dispatch_data(
            service,
            {
                "spreadsheet": "abc",
                "worksheet": "Tab",
                "start_row": 5,
                "limit": 2,
                "last_column": "B",
                "match_column": 2,
                "match_value": 1,
            },
            FakeDispatchContext(),
        )
    assert result["nextRow"] == 7
    assert result["columns"] == ["Name", "Value"]
    assert [row["rowNumber"] for row in result["rows"]] == [5]
    assert request.call_args.kwargs["params"]["ranges"] == [
        "'Tab'!A1:B1",
        "'Tab'!A5:B6",
    ]


@pytest.mark.parametrize(
    "operation,method,suffix,body",
    [
        ("create_spreadsheet", "POST", "", {"properties": {"title": "New"}}),
        (
            "create_worksheet",
            "POST",
            "/abc:batchUpdate",
            {"requests": [{"addSheet": {"properties": {"title": "New"}}}]},
        ),
        (
            "rename_worksheet",
            "POST",
            "/abc:batchUpdate",
            {
                "requests": [
                    {
                        "updateSheetProperties": {
                            "properties": {"sheetId": 0, "title": "New"},
                            "fields": "title",
                        }
                    }
                ]
            },
        ),
        (
            "delete_worksheet",
            "POST",
            "/abc:batchUpdate",
            {"requests": [{"deleteSheet": {"sheetId": 0}}]},
        ),
        (
            "insert_rows",
            "POST",
            "/abc:batchUpdate",
            {
                "requests": [
                    {
                        "insertDimension": {
                            "range": {
                                "sheetId": 0,
                                "dimension": "ROWS",
                                "startIndex": 1,
                                "endIndex": 4,
                            },
                            "inheritFromBefore": False,
                        }
                    }
                ]
            },
        ),
        (
            "delete_rows",
            "POST",
            "/abc:batchUpdate",
            {
                "requests": [
                    {
                        "deleteDimension": {
                            "range": {
                                "sheetId": 0,
                                "dimension": "ROWS",
                                "startIndex": 1,
                                "endIndex": 4,
                            }
                        }
                    }
                ]
            },
        ),
        ("clear_range", "POST", "/abc/values/'Tab'!A1:B2:clear", {}),
        (
            "append_rows",
            "POST",
            "/abc/values/'Tab'!A1:B2:append",
            {"values": [[1, "=SUM(A1)"], [False, ""]], "majorDimension": "ROWS"},
        ),
        (
            "update_range",
            "PUT",
            "/abc/values/'Tab'!A1:B2",
            {"values": [[1, "=SUM(A1)"], [False, ""]], "majorDimension": "ROWS"},
        ),
        (
            "batch_update_values",
            "POST",
            "/abc/values:batchUpdate",
            {
                "valueInputOption": "RAW",
                "data": [
                    {"range": "'Tab'!A1:B2", "values": [[1, "=SUM(A1)"], [False, ""]]}
                ],
            },
        ),
    ],
)
def test_write_semantics(operation, method, suffix, body):
    kind = service_type_registry.get("google_sheets_" + operation)
    values = [[1, "=SUM(A1)"], [False, ""]]
    v = {
        "spreadsheet": "abc",
        "worksheet": "Tab",
        "worksheet_id": 0,
        "title": "New",
        "start_row": 2,
        "count": 3,
        "cell_range": "A1:B2",
        "values": values,
        "data": [{"worksheet": "Tab", "range": "A1:B2", "values": values}],
    }
    with patch.object(
        kind,
        "request_as_account",
        return_value=response(
            {"updates": {"updatedRange": "'Tab'!A5:B6", "updatedRows": 2}}
        ),
    ) as request:
        result = kind.dispatch_data(
            SimpleNamespace(value_input_option="RAW"), v, FakeDispatchContext()
        )
    assert request.call_args.args[1] == method
    assert unquote(request.call_args.args[2]) == sheets.API_ROOT + suffix
    assert request.call_args.kwargs["json"] == body
    if operation in ("append_rows", "update_range", "batch_update_values"):
        assert (result["firstRow"], result["lastRow"]) == (5, 6)


@pytest.mark.parametrize("operation", ["get_spreadsheet", "list_worksheets"])
def test_metadata_excludes_grid_data(operation):
    kind = service_type_registry.get("google_sheets_" + operation)
    with patch.object(
        kind,
        "request_as_account",
        return_value=response(
            {
                "spreadsheetId": "abc",
                "sheets": [{"properties": {"sheetId": 0, "title": "Tab"}}],
            }
        ),
    ) as request:
        result = kind.dispatch_data(None, {"spreadsheet": "abc"}, FakeDispatchContext())
    assert result["worksheets"] == [{"sheetId": 0, "title": "Tab"}]
    assert "sheets.properties" in request.call_args.kwargs["params"]["fields"]


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_transient_reads_retry_but_appends_never_replay(status):
    """Retry a failed read, but treat the same server error as final for writes."""
    kind = sheets.GoogleSheetsReadRangeServiceType()
    with (
        patch.object(kind, "get_access_token", return_value="token"),
        patch(
            API_REQUEST, side_effect=[response({}, status), response({"values": []})]
        ) as request,
        patch("baserow.contrib.integrations.google.sheets_service_types.time.sleep"),
    ):
        assert kind.request_json(None, "GET", "/abc") == {"values": []}
        assert request.call_count == 2

    kind = sheets.GoogleSheetsAppendRowsServiceType()
    with (
        patch.object(kind, "get_access_token", return_value="token"),
        patch(API_REQUEST, return_value=response({}, status)) as request,
    ):
        with pytest.raises(
            RemoteRefusedDispatchException, match="Check the spreadsheet"
        ) as error:
            kind.request_json(None, "POST", "/abc/values/A1:append", json={})
        assert not isinstance(error.value, RuntimeDispatchException)
        assert request.call_count == 1


@pytest.mark.parametrize(
    "values", [[["a"] * 101], [[{}]], [[float("nan")]], [["x" * 2_000_001]]]
)
def test_invalid_writes_fail_before_sending(values):
    kind = sheets.GoogleSheetsUpdateRangeServiceType()
    with patch.object(kind, "request_as_account") as request:
        with pytest.raises(InvalidContextContentDispatchException):
            kind.dispatch_data(
                SimpleNamespace(value_input_option="RAW"),
                {
                    "spreadsheet": "abc",
                    "worksheet": "Tab",
                    "cell_range": "A1:CV100",
                    "values": values,
                },
                FakeDispatchContext(),
            )
        request.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "name",
    [
        name
        for name in vars(sheets)
        if name.startswith("GoogleSheets")
        and name.endswith("ServiceType")
        and name != "GoogleSheetsServiceType"
    ],
)
def test_services_serialize_export_import_and_wrappers(data_fixture, name):
    """All registrations preserve formulas/options through service export/import."""
    from baserow.api.services.serializers import ServiceSerializer
    from baserow.contrib.automation.nodes.registries import (
        automation_node_type_registry,
    )
    from baserow.contrib.builder.workflow_actions.registries import (
        builder_workflow_action_type_registry,
    )
    from baserow.contrib.database.workflow_actions.registries import (
        database_workflow_action_type_registry,
    )

    kind = getattr(sheets, name)()
    service = ServiceHandler().create_service(
        kind, **{field: "'value'" for field in kind.simple_formula_fields}
    )
    serialized = kind.get_serializer(service, ServiceSerializer).data
    assert set(kind.simple_formula_fields) <= serialized.keys()
    ServiceHandler().update_service(
        kind, service, **{kind.simple_formula_fields[0]: "'updated'"}
    )
    exported = ServiceHandler().export_service(service)
    imported = ServiceHandler().import_service(None, exported, {})
    assert imported.get_type().type == kind.type
    for field in kind.simple_formula_fields:
        assert getattr(imported, field) == getattr(service, field)
    assert automation_node_type_registry.get(kind.type).service_type == kind.type
    if kind.dispatch_types == [sheets.DispatchTypes.ACTION]:
        assert (
            builder_workflow_action_type_registry.get(kind.type).service_type
            == kind.type
        )
        assert (
            database_workflow_action_type_registry.get(kind.type).service_type
            == kind.type
        )


def test_numeric_worksheet_id_is_resolved_and_escaped():
    kind = sheets.GoogleSheetsReadRangeServiceType()
    service = SimpleNamespace(
        value_render_option="FORMULA", date_time_render_option="SERIAL_NUMBER"
    )
    with patch.object(
        kind,
        "request_as_account",
        side_effect=[
            response({"sheets": [{"properties": {"sheetId": 0, "title": "O'Brien"}}]}),
            response({"values": [["=1+1"]]}),
        ],
    ) as request:
        result = kind.dispatch_data(
            service,
            {"spreadsheet": "abc", "worksheet": 0, "cell_range": "A1"},
            FakeDispatchContext(),
        )
    assert result["worksheet"] == "O'Brien"
    assert unquote(request.call_args.args[2]).endswith("/values/'O''Brien'!A1")


@pytest.mark.parametrize(
    "status,expected",
    [
        (400, "range"),
        (403, "protected cells"),
        (404, "not found"),
        (429, "quota exceeded"),
        (503, "again later"),
    ],
)
def test_provider_errors_are_actionable_and_do_not_echo_contents(status, expected):
    from baserow.contrib.integrations.oauth_account.exceptions import ProviderAPIError

    kind = sheets.GoogleSheetsReadRangeServiceType()
    error = kind.api_error_exception(ProviderAPIError(status, "PRIVATE CONTENT", None))
    assert expected in str(error)
    assert "PRIVATE CONTENT" not in str(error)


def test_read_retries_are_bounded():
    kind = sheets.GoogleSheetsReadRangeServiceType()
    with (
        patch.object(
            kind, "request_as_account", side_effect=RemoteBusyDispatchException("busy")
        ) as request,
        patch(
            "baserow.contrib.integrations.google.sheets_service_types.time.sleep"
        ) as sleep,
    ):
        with pytest.raises(RemoteBusyDispatchException):
            kind.request_json(None, "GET", "/abc")
    assert request.call_count == 3
    assert [call.args[0] for call in sleep.call_args_list] == [1, 2]


def test_batch_limit_is_total_not_per_range():
    kind = sheets.GoogleSheetsBatchUpdateValuesServiceType()
    entry = {
        "worksheet": "Tab",
        "range": "A1:CV100",
        "values": [[1] * 100 for _ in range(100)],
    }
    with patch.object(kind, "request_as_account") as request:
        with pytest.raises(InvalidContextContentDispatchException, match="in total"):
            kind.dispatch_data(
                SimpleNamespace(value_input_option="RAW"),
                {"spreadsheet": "abc", "data": [entry, entry]},
                FakeDispatchContext(),
            )
        request.assert_not_called()


@pytest.mark.django_db
def test_database_button_dispatches_sheets_formula(google, data_fixture):
    """A real button resolves row data and dispatches through the shared account."""
    from baserow.contrib.database.table.handler import TableHandler
    from baserow.contrib.database.workflow_actions.registries import (
        database_workflow_action_type_registry,
    )
    from baserow.contrib.database.workflow_actions.service import (
        DatabaseWorkflowActionService,
    )

    user, _, integration = google
    database = data_fixture.create_database_application(user=user)
    table = TableHandler().create_table_and_fields(
        user=user, database=database, name="People", fields=[("Name", "text", {})]
    )
    button = data_fixture.create_button_field(table=table)
    name_field = table.field_set.get(name="Name")
    integration.application = database
    integration.scopes += [sheets.DRIVE_FILE_SCOPE]
    integration.save()
    kind = database_workflow_action_type_registry.get(
        "google_sheets_create_spreadsheet"
    )
    DatabaseWorkflowActionService().create_workflow_action(
        user,
        kind,
        button,
        service={
            "integration_id": integration.id,
            "title": f"concat('Report ', get('row.field_{name_field.id}'))",
        },
    )
    row = table.get_model().objects.create(**{f"field_{name_field.id}": "Alice"})
    with patch(
        API_REQUEST,
        return_value=response(
            {"spreadsheetId": "created", "properties": {"title": "Report Alice"}}
        ),
    ) as request:
        result = DatabaseWorkflowActionService().dispatch_workflow_actions(
            user, button, row
        )
    assert request.call_args.kwargs["json"] == {"properties": {"title": "Report Alice"}}
    assert result.dispatched[0].result.data["spreadsheetId"] == "created"


@pytest.mark.django_db
@pytest.mark.parametrize("surface", ["builder", "automation"])
def test_action_wrappers_dispatch_sheets(google, data_fixture, surface):
    """Product wrappers delegate formulas and account authorization to the service."""
    from baserow.contrib.automation.nodes.registries import (
        automation_node_type_registry,
    )
    from baserow.contrib.builder.workflow_actions.registries import (
        builder_workflow_action_type_registry,
    )

    user, app, integration = google
    integration.scopes += [sheets.DRIVE_FILE_SCOPE]
    if surface == "builder":
        app = data_fixture.create_builder_application(user=user)
        integration.application = app
        page = data_fixture.create_builder_page(builder=app)
        kind = builder_workflow_action_type_registry.get(
            "google_sheets_create_spreadsheet"
        )
        context = FakeDispatchContext(page=page)
    else:
        workflow = data_fixture.create_automation_workflow(automation=app)
        kind = automation_node_type_registry.get("google_sheets_create_spreadsheet")
        context = FakeDispatchContext()
    integration.save()
    service = ServiceHandler().create_service(
        sheets.GoogleSheetsCreateSpreadsheetServiceType(),
        integration=integration,
        title="'Report'",
    )
    if surface == "builder":
        wrapper = data_fixture.create_workflow_action(
            kind.model_class, page=page, service=service
        )
    else:
        wrapper = data_fixture.create_automation_node(
            workflow=workflow, type=kind.type, service=service
        )
    with patch(
        API_REQUEST, return_value=response({"spreadsheetId": "created"})
    ) as request:
        result = kind.dispatch(wrapper, context)
    assert result.data["spreadsheetId"] == "created"
    assert request.call_args.kwargs["json"] == {"properties": {"title": "Report"}}


def test_timed_out_read_can_retry_but_timed_out_append_cannot():
    kind = sheets.GoogleSheetsReadRangeServiceType()
    with (
        patch.object(
            kind,
            "request_as_account",
            side_effect=[RuntimeDispatchException("timeout"), response({})],
        ) as request,
        patch("baserow.contrib.integrations.google.sheets_service_types.time.sleep"),
    ):
        assert kind.request_json(None, "GET", "/abc") == {}
        assert request.call_count == 2
    with patch.object(
        kind, "request_as_account", side_effect=RuntimeDispatchException("timeout")
    ) as request:
        with pytest.raises(UnexpectedDispatchException, match="Check the spreadsheet"):
            kind.request_json(None, "POST", "/abc/values/A1:append", json={})
        assert request.call_count == 1


@pytest.mark.parametrize(
    "error",
    [
        sheets.GoogleSheetsRateLimited("Google Sheets quota exceeded."),
        sheets.GoogleSheetsSignInUnavailable("Google could not be reached."),
    ],
)
def test_unapplied_write_failures_stay_retryable(error):
    """Quota refusals and failed refreshes sent no write; the caller may retry."""
    kind = sheets.GoogleSheetsAppendRowsServiceType()
    with patch.object(kind, "request_as_account", side_effect=error) as request:
        with pytest.raises(RuntimeDispatchException) as raised:
            kind.request_json(None, "POST", "/abc/values/A1:append", json={})
    assert raised.value is error
    request.assert_called_once()


def test_retryable_refresh_failure_is_marked_as_not_sent():
    from baserow.contrib.integrations.oauth_account.exceptions import OAuthFailed

    kind = sheets.GoogleSheetsAppendRowsServiceType()
    retryable = OAuthFailed("down", retryable=True)
    refused = OAuthFailed("refused")
    assert isinstance(
        kind.dispatch_exception_for(retryable), sheets.GoogleSheetsSignInUnavailable
    )
    assert not isinstance(
        kind.dispatch_exception_for(refused), RuntimeDispatchException
    )


def test_numeric_formula_positions_and_matching_use_json_number_semantics():
    assert sheets.integer(2.0, "Start row", 1, 1000) == 2
    for value in (True, 1.5, float("nan"), float("inf")):
        with pytest.raises(InvalidContextContentDispatchException):
            sheets.integer(value, "Start row", 1, 1000)
    assert sheets.cell_matches(1, 1.0)
    assert not sheets.cell_matches(1, True)
    assert not sheets.cell_matches(1, "1")
    assert not sheets.cell_matches("Alice", "alice")


@pytest.mark.parametrize("headers", [False, True])
@pytest.mark.parametrize("operation", ["list_rows", "find_rows"])
def test_sparse_windows_continue_to_grid_end(headers, operation):
    """Trimmed and entirely blank windows must not hide later populated rows."""
    kind = service_type_registry.get("google_sheets_" + operation)
    service = SimpleNamespace(
        headers=headers,
        value_render_option="UNFORMATTED_VALUE",
        date_time_render_option="SERIAL_NUMBER",
    )
    first = 2 if headers else 1
    last = first + 4
    dataset = {first: ["match"], last: ["match"]}

    def provider(service, method, url, **kwargs):
        if url == sheets.API_ROOT + "/abc":
            return response(
                {
                    "sheets": [
                        {
                            "properties": {
                                "sheetId": 0,
                                "title": "Tab",
                                "gridProperties": {"rowCount": last},
                            }
                        }
                    ]
                }
            )
        full_range = (
            kwargs["params"]["ranges"][-1]
            if headers
            else unquote(url).split("/values/")[1]
        )
        start, end = [int(part[1:]) for part in full_range.split("!")[1].split(":")]
        values = [dataset.get(row, []) for row in range(start, end + 1)]
        while values and not values[-1]:
            values.pop()
        page = {"range": full_range, "values": values}
        return response(
            {"valueRanges": [{"values": [["Name"]]}, page]} if headers else page
        )

    v = {
        "spreadsheet": "abc",
        "worksheet": 0,
        "start_row": 1,
        "limit": 2,
        "last_column": "A",
        "match_column": 1,
        "match_value": "match",
    }
    pages = []
    with patch.object(kind, "request_as_account", side_effect=provider) as request:
        for _ in range(3):
            page = kind.dispatch_data(service, v, FakeDispatchContext())
            pages.append(page)
            v["start_row"] = page["nextRow"]
    assert [page["nextRow"] for page in pages] == [first + 2, last, None]
    assert [row["rowNumber"] for page in pages for row in page["rows"]] == [first, last]
    assert pages[1]["rows"] == []
    assert pages[-1]["range"] == f"'Tab'!A{last}:A{last}"
    assert all(
        page["columns"] == (["Name"] if headers else ["column_1"]) for page in pages
    )
    # One metadata and one values call per page, including numeric worksheet IDs.
    assert request.call_count == 6


def test_read_rows_past_grid_end_does_not_request_invalid_range():
    kind = sheets.GoogleSheetsListRowsServiceType()
    service = SimpleNamespace(headers=False)
    with patch.object(
        kind,
        "request_as_account",
        return_value=response(
            {
                "sheets": [
                    {
                        "properties": {
                            "sheetId": 0,
                            "title": "Tab",
                            "gridProperties": {"rowCount": 2},
                        }
                    }
                ]
            }
        ),
    ) as request:
        result = kind.dispatch_data(
            service,
            {
                "spreadsheet": "abc",
                "worksheet": "Tab",
                "start_row": 3,
                "limit": 2,
                "last_column": "A",
            },
            FakeDispatchContext(),
        )
    assert result["rows"] == []
    assert result["nextRow"] is None
    assert request.call_count == 1


def test_expanded_headers_are_bounded_before_results_are_returned():
    """A small provider response must not expand beyond the serialized result cap."""
    kind = sheets.GoogleSheetsListRowsServiceType()
    headers = ["h" * 5000 + str(column) for column in range(100)]
    values = [headers] + [[1] * 100 for _ in range(100)]
    assert len(json.dumps({"values": values})) < 600_000
    expanded = kind.row_result({"values": values}, "abc", "Tab", 1, 100, headers=True)
    with pytest.raises(
        sheets.RemoteRefusedDispatchException, match="result exceeds 2 MB"
    ):
        kind.dispatch_transform(expanded)
    smaller = kind.row_result(
        {"values": values[:2]}, "abc", "Tab", 1, 100, headers=True
    )
    assert kind.dispatch_transform(smaller).data["rows"][0]["rowNumber"] == 2


def test_header_only_grid_keeps_column_names_without_reading_past_grid():
    kind = sheets.GoogleSheetsListRowsServiceType()
    service = SimpleNamespace(
        headers=True,
        value_render_option="FORMATTED_VALUE",
        date_time_render_option="SERIAL_NUMBER",
    )
    with patch.object(
        kind,
        "request_as_account",
        side_effect=[
            response(
                {
                    "sheets": [
                        {
                            "properties": {
                                "sheetId": 0,
                                "title": "Tab",
                                "gridProperties": {"rowCount": 1},
                            }
                        }
                    ]
                }
            ),
            response({"values": [["Name"]]}),
        ],
    ) as request:
        result = kind.dispatch_data(
            service,
            {
                "spreadsheet": "abc",
                "worksheet": "Tab",
                "start_row": 1,
                "limit": 2,
                "last_column": "A",
            },
            FakeDispatchContext(),
        )
    assert result["columns"] == ["Name"]
    assert result["rows"] == []
    assert result["nextRow"] is None
    assert unquote(request.call_args.args[2]).endswith("/values/'Tab'!A1:A1")


@pytest.mark.django_db
@pytest.mark.parametrize("header", ["Name", "*"])
@pytest.mark.parametrize("repeat", [False, True])
def test_public_sheets_dispatch_only_returns_referenced_cells(
    api_client, data_fixture, google, repeat, header
):
    """A heading or repeat must never publish sibling cells or the raw values."""
    user, _, integration = google
    builder = data_fixture.create_builder_application(user=user)
    published = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(builder=builder, published_to=published)
    page = data_fixture.create_builder_page(builder=published)
    integration.application = published
    integration.scopes += [sheets.SHEETS_READ_SCOPE]
    integration.save()
    service = ServiceHandler().create_service(
        sheets.GoogleSheetsListRowsServiceType(),
        integration=integration,
        spreadsheet="'abc'",
        worksheet="'Tab'",
        start_row="1",
        limit="2",
        last_column="'B'",
        headers=True,
    )
    source = data_fixture.create_builder_data_source(page=page, service=service)
    if repeat:
        element = data_fixture.create_builder_repeat_element(
            page=page, data_source=source, schema_property="rows"
        )
        data_fixture.create_builder_heading_element(
            page=page,
            value=f"get('current_record.cells.{header}')",
            reference_element=element,
            position=GraphPointPosition.CHILD,
        )
        expected = [{"cells": {header: "Alice"}}, {"cells": {header: "Bob"}}]
    else:
        data_fixture.create_builder_heading_element(
            page=page, value=f"get('data_source.{source.id}.rows.0.cells.{header}')"
        )
        expected = [{"cells": {header: "Alice"}}, None]

    metadata = {
        "sheets": [{"properties": {"title": "Tab", "gridProperties": {"rowCount": 3}}}]
    }
    rows = {
        "valueRanges": [
            {"values": [[header, "Private"]]},
            {"values": [["Alice", "hidden"], ["Bob", "secret"]]},
        ]
    }
    url = reverse(
        "api:builder:domains:public_dispatch_all", kwargs={"page_id": page.id}
    )
    with patch(API_REQUEST, side_effect=[response(metadata), response(rows)]):
        result = api_client.post(url, {}, format="json")
    assert result.status_code == 200, result.json()
    assert result.json() == {str(source.id): {"rows": expected}}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "operation,inputs",
    [
        (
            "append_rows",
            {
                "worksheet": "'Tab'",
                "cell_range": "'A1'",
                "values": "from_json('[[1]]')",
            },
        ),
        ("delete_rows", {"worksheet_id": "0", "start_row": "2", "count": "1"}),
    ],
)
def test_automation_does_not_schedule_a_retry_after_sheets_write_timeout(
    google, data_fixture, operation, inputs
):
    """A lost response must end the run even when the node requests retries."""
    _, app, integration = google
    integration.scopes += [sheets.SHEETS_WRITE_SCOPE]
    integration.save()
    workflow = data_fixture.create_automation_workflow(
        automation=app, trigger_type="manual"
    )
    kind = service_type_registry.get(f"google_sheets_{operation}")
    service = ServiceHandler().create_service(
        kind, integration=integration, spreadsheet="'abc'", **inputs
    )
    node = data_fixture.create_automation_node(
        workflow=workflow,
        type=kind.type,
        service=service,
        on_failure="retry",
        max_retries=2,
    )
    history = data_fixture.create_automation_workflow_history(workflow=workflow)
    with patch(API_REQUEST, side_effect=ReadTimeout()) as request:
        result = AutomationNodeHandler().dispatch_node(node.id, history_id=history.id)

    request.assert_called_once()
    assert request.call_args.kwargs["method"] == "POST"
    assert result is None
    history.refresh_from_db()
    assert history.status == HistoryStatusChoices.ERROR
    assert "Check the spreadsheet" in history.message


@pytest.mark.django_db
@pytest.mark.parametrize(
    "status,code",
    [(429, "RESOURCE_EXHAUSTED"), (403, "rateLimitExceeded")],
)
def test_automation_retries_a_rate_limited_sheets_write(
    google, data_fixture, status, code
):
    """Google applied nothing, so the node's retry policy still applies."""
    _, app, integration = google
    integration.scopes += [sheets.SHEETS_WRITE_SCOPE]
    integration.save()
    workflow = data_fixture.create_automation_workflow(
        automation=app, trigger_type="manual"
    )
    kind = service_type_registry.get("google_sheets_append_rows")
    service = ServiceHandler().create_service(
        kind,
        integration=integration,
        spreadsheet="'abc'",
        worksheet="'Tab'",
        cell_range="'A1'",
        values="from_json('[[1]]')",
    )
    node = data_fixture.create_automation_node(
        workflow=workflow,
        type=kind.type,
        service=service,
        on_failure="retry",
        max_retries=2,
    )
    history = data_fixture.create_automation_workflow_history(workflow=workflow)
    refusal = response({"error": {"errors": [{"reason": code}]}}, status)
    with patch(API_REQUEST, return_value=refusal) as request:
        result = AutomationNodeHandler().dispatch_node(node.id, history_id=history.id)

    request.assert_called_once()
    assert result is not None and result.attempt == 1
    history.refresh_from_db()
    assert history.status != HistoryStatusChoices.ERROR


def test_sheets_public_schema_and_indexed_values_follow_the_same_paths():
    """Preserve positional references without returning adjacent cells."""
    kind = sheets.GoogleSheetsReadRangeServiceType()
    service = SimpleNamespace(id=1)
    paths = kind.extract_properties(service, ["rows", "0", "values", "1"])
    data = {"rows": [{"values": ["hidden", "visible"]}], "spreadsheetId": "private"}
    assert kind.sanitize_result(service, data, paths) == {
        "rows": [{"values": [None, "visible"]}]
    }
    assert set(kind.generate_schema(service, allowed_fields=paths)["properties"]) == {
        "rows"
    }
    assert kind.sanitize_result(service, data, []) == {}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "mode,formula,expected_title",
    [
        ("raw", "#gid=0", "Renamed"),
        ("simple", "0", "Renamed"),
        ("raw", "0", "0"),
        ("simple", "'0'", "0"),
        ("simple", "'#gid=0'", "#gid=0"),
    ],
)
def test_worksheet_picker_preserves_ids_and_literal_titles(
    google, mode, formula, expected_title
):
    """Only a selected raw gid or a numeric formula should resolve by sheet ID."""
    _, _, integration = google
    integration.scopes += [sheets.SHEETS_READ_SCOPE]
    integration.save()
    kind = service_type_registry.get("google_sheets_read_range")
    service = ServiceHandler().create_service(
        kind,
        integration=integration,
        spreadsheet={"formula": "abc", "mode": "raw"},
        worksheet={"formula": formula, "mode": mode},
        cell_range="'A1'",
    )
    service.refresh_from_db()
    metadata = {"sheets": [{"properties": {"sheetId": 0, "title": "Renamed"}}]}
    replies = [response({"values": [["ok"]]})]
    if expected_title == "Renamed":
        replies.insert(0, response(metadata))
    with patch(API_REQUEST, side_effect=replies) as request:
        result = kind.dispatch(service, FakeDispatchContext()).data
    assert result["worksheet"] == expected_title
    assert unquote(request.call_args.kwargs["url"]).endswith(
        f"/values/'{expected_title}'!A1"
    )
