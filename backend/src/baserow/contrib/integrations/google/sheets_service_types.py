"""Bounded Sheets API v4 services using the shared Google account transport."""

import json
import re
import time
from urllib.parse import quote, urlparse

from rest_framework import serializers

from baserow.contrib.integrations.mixins import NestedResultServiceTypeMixin
from baserow.contrib.integrations.oauth_account.exceptions import OAuthFailed
from baserow.contrib.integrations.oauth_account.service_types import (
    API_OPERATION_TIMEOUT_SECONDS,
    OAuthAccountServiceTypeMixin,
)
from baserow.core.feature_flags import FF_GOOGLE_INTEGRATION, feature_flag_is_enabled
from baserow.core.formula.serializers import FormulaSerializerField
from baserow.core.formula.types import BASEROW_FORMULA_MODE_RAW
from baserow.core.services.exceptions import (
    InvalidContextContentDispatchException,
    RemoteBusyDispatchException,
    RemoteRefusedDispatchException,
    RuntimeDispatchException,
    ServiceImproperlyConfiguredDispatchException,
    UnexpectedDispatchException,
)
from baserow.core.services.registries import DispatchTypes, ServiceType
from baserow.core.services.types import DispatchResult, FormulaToResolve, ServiceDict

from . import models

SHEETS_READ_SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
SHEETS_WRITE_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file"
API_ROOT = "https://sheets.googleapis.com/v4/spreadsheets"
MAX_ROWS = 1000
MAX_COLUMNS = 100
MAX_CELLS = 10000
MAX_PAYLOAD_BYTES = 2_000_000
MAX_RESULT_BYTES = 2_000_000


class GoogleSheetsAPIDisabled(RemoteRefusedDispatchException):
    """The OAuth client's Google Cloud project has not enabled the Sheets API."""


class GoogleSheetsWriteNotApplied:
    """Marks transient failures after which Google certainly applied no write."""


class GoogleSheetsRateLimited(GoogleSheetsWriteNotApplied, RemoteBusyDispatchException):
    """Google refused the request for quota; it was not processed."""


class GoogleSheetsSignInUnavailable(
    GoogleSheetsWriteNotApplied, RuntimeDispatchException
):
    """The token could not be refreshed, so the request was not (re)sent."""


def invalid(message: str) -> None:
    raise InvalidContextContentDispatchException(message)


def integer(value, name: str, minimum: int, maximum: int) -> int:
    """Reject booleans and non-integral positions before any external write."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, bool) or not re.fullmatch(r"\d+", str(value)):
        invalid(f"{name} must be an integer between {minimum} and {maximum}.")
    result = int(value)
    if not minimum <= result <= maximum:
        invalid(f"{name} must be between {minimum} and {maximum}.")
    return result


def spreadsheet_id(value: str) -> str:
    """Accept only a bare ID or an official spreadsheet URL, never another host."""
    if not isinstance(value, str):
        invalid("Enter a spreadsheet ID or Google Sheets URL.")
    if value.startswith("https://"):
        parsed = urlparse(value)
        match = re.match(r"^/spreadsheets/d/([\w-]+)(?:/|$)", parsed.path)
        if parsed.hostname != "docs.google.com" or not match:
            invalid("Enter a docs.google.com spreadsheet URL.")
        value = match[1]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        invalid("Enter a valid spreadsheet ID.")
    return value


def column_number(value: str) -> int:
    result = 0
    for char in value:
        result = result * 26 + ord(char) - ord("A") + 1
    return result


def bounded_range(value: str) -> tuple[str, int, int, int]:
    """Require explicit cells so reads cannot accidentally fetch an entire grid."""
    if not isinstance(value, str):
        invalid("Enter an explicit A1 range such as A1:D100.")
    match = re.fullmatch(r"([A-Z]+)([1-9]\d*)(?::([A-Z]+)([1-9]\d*))?", value.upper())
    if not match:
        invalid("Use an A1 cell or bounded range without a worksheet prefix.")
    left, top, right, bottom = match.groups()
    right, bottom = right or left, int(bottom or top)
    top = int(top)
    width = column_number(right) - column_number(left) + 1
    height = bottom - top + 1
    if (
        width < 1
        or height < 1
        or width > MAX_COLUMNS
        or height > MAX_ROWS
        or width * height > MAX_CELLS
    ):
        invalid("A range supports at most 1,000 rows, 100 columns and 10,000 cells.")
    return value.upper(), top, width, height


def raw_worksheet(value: str) -> str | int:
    """Only picker references use the Google gid fragment. Bare titles stay text."""
    if isinstance(value, str) and (match := re.fullmatch(r"#gid=([0-9]{1,10})", value)):
        return integer(match[1], "Worksheet ID", 0, 2**31 - 1)
    return value


def worksheet_range(title: str, cell_range: str) -> str:
    if not isinstance(title, str) or not title:
        invalid("Enter a worksheet title; numeric worksheet IDs are separate inputs.")
    return "'" + title.replace("'", "''") + "'!" + cell_range


def cell_matches(value, expected) -> bool:
    """Use JSON number equality, keeping booleans and strings distinct."""
    both_numbers = type(value) in (int, float) and type(expected) in (int, float)
    return (both_numbers or type(value) is type(expected)) and value == expected


def validate_values(values) -> list:
    """Validate rectangular or ragged row arrays without coercing cell types."""
    if not isinstance(values, list) or not values or len(values) > MAX_ROWS:
        invalid("Values must contain between 1 and 1,000 rows.")
    cells = 0
    for row in values:
        if not isinstance(row, list) or len(row) > MAX_COLUMNS:
            invalid("Each row must be an array of at most 100 cells.")
        cells += len(row)
        for cell in row:
            if cell is not None and type(cell) not in (str, int, float, bool):
                invalid("Cells must be text, numbers, booleans or null (skip cell).")
    if cells > MAX_CELLS:
        invalid("A write supports at most 10,000 cells.")
    return values


class GoogleSheetsServiceType(
    NestedResultServiceTypeMixin, OAuthAccountServiceTypeMixin, ServiceType
):
    """Common formula validation, bounded requests and structured Sheets results."""

    integration_type = "google"
    permission_description = "access Google Sheets for this service"
    option_fields = []
    public_serializer_field_names = ["integration_id"]

    @property
    def allowed_fields(self):
        return ["integration_id", *self.simple_formula_fields, *self.option_fields]

    @property
    def serializer_field_names(self):
        return self.allowed_fields

    @property
    def sensitive_fields(self):
        return self.simple_formula_fields

    @property
    def serializer_field_overrides(self):
        """Validate fixed provider options and preserve formula inputs."""
        fields = {
            "integration_id": serializers.IntegerField(required=False, allow_null=True),
            **{name: FormulaSerializerField() for name in self.simple_formula_fields},
        }
        choices = {
            "value_render_option": ["FORMATTED_VALUE", "UNFORMATTED_VALUE", "FORMULA"],
            "date_time_render_option": ["SERIAL_NUMBER", "FORMATTED_STRING"],
            "value_input_option": ["RAW", "USER_ENTERED"],
        }
        for name in self.option_fields:
            fields[name] = (
                serializers.BooleanField(required=False)
                if name == "headers"
                else serializers.ChoiceField(choices=choices[name], required=False)
            )
        return fields

    @property
    def public_serializer_field_overrides(self):
        return {"integration_id": self.serializer_field_overrides["integration_id"]}

    def formulas_to_resolve(self, service):
        """Decode picker references only for the mixed title/ID field in raw mode."""
        return [
            FormulaToResolve(
                name,
                getattr(service, name),
                raw_worksheet
                if name == "worksheet"
                and service.worksheet.get("mode") == BASEROW_FORMULA_MODE_RAW
                else lambda value: value,
                f'property "{name}"',
            )
            for name in self.simple_formula_fields
        ]

    def request_json(self, service, method: str, suffix: str, **kwargs) -> dict:
        """
        Retry reads twice with bounded backoff; writes are never replayed here.

        A write failure that may have been applied becomes final, so the
        Automation runner can't repeat it. Quota refusals and failed sign-in
        refreshes stay retryable: Google processed no write.
        """
        deadline = time.monotonic() + API_OPERATION_TIMEOUT_SECONDS * 2
        for attempt in range(3):
            try:
                response = self.request_as_account(
                    service, method, API_ROOT + suffix, deadline=deadline, **kwargs
                )
                break
            except RuntimeDispatchException as exc:
                if method != "GET":
                    if isinstance(exc, GoogleSheetsWriteNotApplied):
                        # Nothing was written, so the caller's retry policy applies.
                        raise
                    # The Automation runner also retries runtime failures. Google
                    # may have applied the write before the response was lost.
                    message = f"{exc} Check the spreadsheet before retrying the write."
                    if isinstance(exc, RemoteBusyDispatchException):
                        # Keep safe quota messages visible to button users.
                        raise RemoteRefusedDispatchException(message) from exc
                    raise UnexpectedDispatchException(message) from exc
                if attempt == 2:
                    raise
                time.sleep(2**attempt)
        try:
            result = response.json()
        except ValueError:
            raise RemoteRefusedDispatchException(
                "Google Sheets returned invalid JSON."
            ) from None
        if not isinstance(result, dict):
            raise RemoteRefusedDispatchException(
                "Google Sheets returned an invalid response."
            )
        return result

    def get_api_error_code(self, response) -> str:
        """Extract stable Google reason codes without reflecting provider messages."""
        try:
            data = response.json()
        except ValueError:
            return ""
        error = data.get("error", {}) if isinstance(data, dict) else {}
        details = error.get("details", []) if isinstance(error, dict) else []
        for item in details if isinstance(details, list) else []:
            if isinstance(item, dict) and item.get("reason") == "SERVICE_DISABLED":
                return "SERVICE_DISABLED"
        errors = error.get("errors", []) if isinstance(error, dict) else []
        for item in errors if isinstance(errors, list) else []:
            if isinstance(item, dict) and isinstance(item.get("reason"), str):
                return item["reason"]
        return ""

    def dispatch_exception_for(self, exc):
        """Mark refresh failures as safe to retry: no write was sent with them."""
        result = super().dispatch_exception_for(exc)
        if isinstance(exc, OAuthFailed) and type(result) is RuntimeDispatchException:
            return GoogleSheetsSignInUnavailable(str(result))
        return result

    def api_error_exception(self, exc):
        """Give actionable errors without echoing spreadsheet contents or tokens."""
        if exc.status_code in (500, 502):
            return RemoteBusyDispatchException(
                "Google Sheets encountered a server error. Try again later."
            )
        if exc.status_code == 429 or (
            exc.status_code == 403
            and exc.code
            in {
                "rateLimitExceeded",
                "userRateLimitExceeded",
                "quotaExceeded",
            }
        ):
            return GoogleSheetsRateLimited(
                "Google Sheets quota exceeded. Retry later or reduce request frequency."
            )
        if exc.status_code == 403 and exc.code in {
            "SERVICE_DISABLED",
            "accessNotConfigured",
        }:
            return GoogleSheetsAPIDisabled(
                "Google Sheets API is disabled in your OAuth client's Google Cloud "
                "project. Enable Google Sheets API in APIs & Services > Library, "
                "wait a few minutes, then try again."
            )
        messages = {
            400: "Google Sheets rejected the range, values or worksheet operation. Check grid bounds and input types.",
            403: "Google Sheets denied access. Check consent, file sharing, protected cells and Sheets API enablement.",
            404: "Spreadsheet or worksheet not found. Check its ID and sharing with the connected account.",
        }
        if exc.status_code in messages:
            return RemoteRefusedDispatchException(messages[exc.status_code])
        return super().api_error_exception(exc)

    def dispatch(self, service, dispatch_context):
        """Block disabled accounts before resolving or making external requests."""
        integration = self.get_oauth_integration(service)
        if not feature_flag_is_enabled(
            FF_GOOGLE_INTEGRATION, user=integration.connected_by
        ):
            raise ServiceImproperlyConfiguredDispatchException(
                "Google integrations are disabled."
            )
        return super().dispatch(service, dispatch_context)

    def dispatch_data(self, service, resolved_values, dispatch_context):
        """Build a validated request before dispatching any external side effect."""
        v = resolved_values
        op = self.operation
        if op == "create_spreadsheet":
            result = self.request_json(
                service, "POST", "", json={"properties": {"title": self.title(v)}}
            )
            result["worksheets"] = [
                sheet["properties"] for sheet in result.get("sheets", [])
            ]
            return result
        v = dict(v)
        sid = spreadsheet_id(v["spreadsheet"])
        base = "/" + quote(sid, safe="")
        if op in ("get_spreadsheet", "list_worksheets"):
            result = self.request_json(
                service,
                "GET",
                base,
                params={
                    "fields": "spreadsheetId,spreadsheetUrl,properties,sheets.properties"
                },
            )
            result["worksheets"] = [
                sheet["properties"] for sheet in result.get("sheets", [])
            ]
            return result
        if op in (
            "create_worksheet",
            "rename_worksheet",
            "delete_worksheet",
            "insert_rows",
            "delete_rows",
        ):
            return self.dispatch_grid(service, v, sid, base)
        if op in ("list_rows", "find_rows"):
            return self.read_rows(service, v, sid, base)
        if "worksheet" in v and type(v["worksheet"]) is int:
            v["worksheet"] = self.get_worksheet(service, base, v["worksheet"])["title"]
        if op == "batch_update_values":
            data = v["data"]
            if not isinstance(data, list) or not 1 <= len(data) <= 100:
                invalid("Batch data must contain 1 to 100 range/value objects.")
            updates = []
            for item in data:
                if not isinstance(item, dict):
                    invalid("Each batch entry needs worksheet, range and values.")
                cell_range, _, width, height = bounded_range(item.get("range"))
                values = validate_values(item.get("values"))
                self.check_fit(values, width, height)
                updates.append(
                    {
                        "range": worksheet_range(item.get("worksheet"), cell_range),
                        "values": values,
                    }
                )
            if (
                sum(len(row) for update in updates for row in update["values"])
                > MAX_CELLS
            ):
                invalid("A batch supports at most 10,000 cells in total.")
            return self.write_values(
                service,
                "POST",
                base + "/values:batchUpdate",
                {"valueInputOption": service.value_input_option, "data": updates},
            )
        cell_range, top, width, height = bounded_range(v["cell_range"])
        full_range = worksheet_range(v["worksheet"], cell_range)
        path = base + "/values/" + quote(full_range, safe="")
        if op == "read_range":
            data = self.request_json(
                service, "GET", path, params=self.render_options(service)
            )
            return self.row_result(data, sid, v["worksheet"], top, width)
        if op == "clear_range":
            return {
                "spreadsheetId": sid,
                **self.request_json(service, "POST", path + ":clear", json={}),
            }
        values = validate_values(v["values"])
        if op == "update_range":
            self.check_fit(values, width, height)
        return self.write_values(
            service,
            "POST" if op == "append_rows" else "PUT",
            path + (":append" if op == "append_rows" else ""),
            {"values": values, "majorDimension": "ROWS"},
            params={
                "valueInputOption": service.value_input_option,
                **({"insertDataOption": "INSERT_ROWS"} if op == "append_rows" else {}),
            },
        )

    def title(self, values: dict) -> str:
        value = values["title"]
        if not isinstance(value, str) or not value.strip() or len(value) > 100:
            invalid("Title must contain between 1 and 100 characters.")
        return value

    def check_fit(self, values: list, width: int, height: int) -> None:
        if len(values) > height or any(len(row) > width for row in values):
            invalid("Values must fit within the specified range.")

    def write_values(
        self, service, method: str, path: str, body: dict, **kwargs
    ) -> dict:
        """Limit total encoded batch size and expose the actual written row positions."""
        try:
            payload = json.dumps(body, allow_nan=False).encode()
        except (ValueError, TypeError):
            invalid("Values must contain finite JSON values.")
        if len(payload) > MAX_PAYLOAD_BYTES:
            invalid("The write payload exceeds 2 MB; split it into smaller writes.")
        data = self.request_json(service, method, path, json=body, **kwargs)
        written = data.get("updates", data)
        actual = written.get("updatedRange", "")
        match = re.search(r"![A-Z]+(\d+)(?::[A-Z]+(\d+))?$", actual)
        if match:
            data["firstRow"] = int(match[1])
            data["lastRow"] = int(match[2] or match[1])
        return data

    def dispatch_grid(self, service, v: dict, sid: str, base: str) -> dict:
        """Translate public one-based row positions to Google's half-open indices."""
        op = self.operation
        if op == "create_worksheet":
            request = {"addSheet": {"properties": {"title": self.title(v)}}}
        else:
            sheet_id = integer(v["worksheet_id"], "Worksheet ID", 0, 2**31 - 1)
            if op == "rename_worksheet":
                request = {
                    "updateSheetProperties": {
                        "properties": {"sheetId": sheet_id, "title": self.title(v)},
                        "fields": "title",
                    }
                }
            elif op == "delete_worksheet":
                request = {"deleteSheet": {"sheetId": sheet_id}}
            else:
                start = integer(v["start_row"], "Start row", 1, 10_000_000)
                count = integer(v["count"], "Row count", 1, MAX_ROWS)
                bounds = {
                    "sheetId": sheet_id,
                    "dimension": "ROWS",
                    "startIndex": start - 1,
                    "endIndex": start - 1 + count,
                }
                request = (
                    {"insertDimension": {"range": bounds, "inheritFromBefore": False}}
                    if op == "insert_rows"
                    else {"deleteDimension": {"range": bounds}}
                )
        result = {
            "spreadsheetId": sid,
            **self.request_json(
                service, "POST", base + ":batchUpdate", json={"requests": [request]}
            ),
        }
        if op == "create_worksheet":
            replies = result.get("replies", [])
            if replies:
                result["worksheetProperties"] = (
                    replies[0].get("addSheet", {}).get("properties", {})
                )
        else:
            result["worksheetId"] = sheet_id
        if op in ("insert_rows", "delete_rows"):
            result.update(firstRow=start, lastRow=start + count - 1, affectedRows=count)
        return result

    def render_options(self, service) -> dict:
        return {
            "valueRenderOption": service.value_render_option,
            "dateTimeRenderOption": service.date_time_render_option,
            "majorDimension": "ROWS",
        }

    def get_worksheet(self, service, base: str, worksheet: str | int) -> dict:
        """Resolve one worksheet and its grid bounds in a single metadata request."""
        if type(worksheet) not in (str, int) or worksheet == "":
            invalid("Enter a worksheet title or numeric worksheet ID.")
        metadata = self.request_json(
            service,
            "GET",
            base,
            params={
                "fields": "sheets.properties(sheetId,title,gridProperties(rowCount))"
            },
        )
        field = "sheetId" if type(worksheet) is int else "title"
        for sheet in metadata.get("sheets", []):
            properties = sheet.get("properties", {})
            if properties.get(field) == worksheet:
                return properties
        raise RemoteRefusedDispatchException(
            "Worksheet was not found in this spreadsheet. Check its title or ID."
        )

    def read_rows(self, service, v: dict, sid: str, base: str) -> dict:
        """Return a positional continuation; scan only one bounded window per call."""
        start = integer(v["start_row"], "Start row", 1, 10_000_000)
        limit = integer(v["limit"], "Limit", 1, MAX_ROWS)
        last = v["last_column"]
        if not isinstance(last, str) or not re.fullmatch(r"[A-Z]+", last):
            invalid("Last column must be an uppercase column name such as D.")
        if service.headers:
            start = max(start, 2)
        end = start + limit - 1
        _, _, width, _ = bounded_range(f"A{start}:{last}{end}")
        match_column = (
            integer(v["match_column"], "Match column", 1, width) - 1
            if self.operation == "find_rows"
            else None
        )
        worksheet = self.get_worksheet(service, base, v["worksheet"])
        row_count = worksheet.get("gridProperties", {}).get("rowCount")
        if type(row_count) is not int or row_count < 1:
            raise RemoteRefusedDispatchException(
                "The selected worksheet has no readable grid."
            )
        title = worksheet["title"]
        if start > row_count:
            if service.headers:
                header = self.request_json(
                    service,
                    "GET",
                    base
                    + "/values/"
                    + quote(worksheet_range(title, f"A1:{last}1"), safe=""),
                    params=self.render_options(service),
                )
                return self.row_result(header, sid, title, start - 1, width, True)
            return self.row_result({}, sid, title, start, width)
        end = min(end, row_count)
        cell_range = f"A{start}:{last}{end}"
        full_range = worksheet_range(title, cell_range)
        params = self.render_options(service)
        if service.headers:
            params["ranges"] = [
                worksheet_range(title, f"A1:{last}1"),
                full_range,
            ]
            response = self.request_json(
                service, "GET", base + "/values:batchGet", params=params
            )
            ranges = response.get("valueRanges", [{}, {}])
            if not isinstance(ranges, list) or len(ranges) != 2:
                raise RemoteRefusedDispatchException(
                    "Google Sheets returned invalid ranges."
                )
            data = ranges[1]
            values = data.get("values", [])
            header = ranges[0].get("values", [[]])
            data = {**data, "values": [header[0] if header else [], *values]}
            result = self.row_result(data, sid, title, start - 1, width, True)
        else:
            data = self.request_json(
                service,
                "GET",
                base + "/values/" + quote(full_range, safe=""),
                params=params,
            )
            result = self.row_result(data, sid, title, start, width)
        result["nextRow"] = end + 1 if end < row_count else None
        if self.operation == "find_rows":
            # Exact, case-sensitive, type-sensitive matching; no locale coercion.
            result["rows"] = [
                row
                for row in result["rows"]
                if cell_matches(row["values"][match_column], v["match_value"])
            ]
        return result

    def row_result(
        self,
        data: dict,
        sid: str,
        worksheet: str,
        start: int,
        width: int,
        headers: bool = False,
    ) -> dict:
        """Pad omitted cells, preserve value types and assign unique header keys."""
        values = data.get("values", [])
        names = values[0] if headers and values else []
        used = set()
        columns = []
        for index in range(width):
            label = (
                str(names[index])
                if index < len(names) and names[index] != ""
                else f"column_{index + 1}"
            )
            key = label
            suffix = 2
            while key in used:
                key = f"{label}_{suffix}"
                suffix += 1
            used.add(key)
            columns.append(key)
        rows = []
        for offset, row in enumerate(values[int(headers) :]):
            padded = (row + [""] * width)[:width]
            rows.append(
                {
                    "rowNumber": start + int(headers) + offset,
                    "values": padded,
                    "cells": dict(zip(columns, padded)),
                }
            )
        return {
            "spreadsheetId": sid,
            "worksheet": worksheet,
            "range": data.get("range", ""),
            "columns": columns,
            "rows": rows,
            "nextRow": None,
        }

    def dispatch_transform(self, data):
        """Bound the encoded result before response or sample persistence can expand it.

        Streaming the size check avoids materializing oversized JSON when repeated
        header keys multiply a small provider response across many row objects.
        """
        size = 0
        for chunk in json.JSONEncoder(allow_nan=False).iterencode(data):
            size += len(chunk.encode("utf-8"))
            if size > MAX_RESULT_BYTES:
                raise RemoteRefusedDispatchException(
                    "The Google Sheets result exceeds 2 MB. Reduce the row limit or "
                    "range size, or shorten worksheet headers."
                )
        return DispatchResult(data=data)

    def get_schema_name(self, service):
        return f"GoogleSheets{self.operation}{service.id}Schema"

    def generate_schema(self, service, allowed_fields=None):
        """Describe provider results and stable row envelopes for downstream formulas."""
        scalar = {
            "anyOf": [{"type": "string"}, {"type": "number"}, {"type": "boolean"}]
        }
        properties = {
            "spreadsheetId": {"type": "string"},
            "spreadsheetUrl": {"type": "string"},
            "worksheet": {"type": "string"},
            "range": {"type": "string"},
            "columns": {"type": "array", "items": {"type": "string"}},
            "rows": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "rowNumber": {"type": "number"},
                        "values": {"type": "array", "items": scalar},
                        "cells": {"type": "object", "additionalProperties": scalar},
                    },
                },
            },
            "nextRow": {"anyOf": [{"type": "number"}, {"type": "null"}]},
            "worksheets": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "sheetId": {"type": "number"},
                        "title": {"type": "string"},
                        "index": {"type": "number"},
                    },
                },
            },
            **{
                name: {"type": "number"}
                for name in (
                    "firstRow",
                    "lastRow",
                    "updatedRows",
                    "updatedColumns",
                    "updatedCells",
                    "totalUpdatedRows",
                    "totalUpdatedCells",
                )
            },
            "updatedRange": {"type": "string"},
            "clearedRange": {"type": "string"},
            "updates": {
                "type": "object",
                "properties": {
                    "updatedRange": {"type": "string"},
                    "updatedRows": {"type": "number"},
                    "updatedCells": {"type": "number"},
                },
            },
        }
        properties.update(
            {
                "worksheetId": {"type": "number"},
                "affectedRows": {"type": "number"},
                "worksheetProperties": {
                    "type": "object",
                    "properties": {
                        "sheetId": {"type": "number"},
                        "title": {"type": "string"},
                    },
                },
                "properties": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "locale": {"type": "string"},
                        "timeZone": {"type": "string"},
                    },
                },
                "responses": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "updatedRange": {"type": "string"},
                            "updatedRows": {"type": "number"},
                            "updatedCells": {"type": "number"},
                        },
                    },
                },
            }
        )
        output_fields = {
            "create_spreadsheet": [
                "spreadsheetId",
                "spreadsheetUrl",
                "properties",
                "worksheets",
            ],
            "get_spreadsheet": [
                "spreadsheetId",
                "spreadsheetUrl",
                "properties",
                "worksheets",
            ],
            "list_worksheets": ["spreadsheetId", "worksheets"],
            "create_worksheet": ["spreadsheetId", "worksheetProperties"],
            "rename_worksheet": ["spreadsheetId", "worksheetId"],
            "delete_worksheet": ["spreadsheetId", "worksheetId"],
            "read_range": [
                "spreadsheetId",
                "worksheet",
                "range",
                "columns",
                "rows",
                "nextRow",
            ],
            "list_rows": [
                "spreadsheetId",
                "worksheet",
                "range",
                "columns",
                "rows",
                "nextRow",
            ],
            "find_rows": [
                "spreadsheetId",
                "worksheet",
                "range",
                "columns",
                "rows",
                "nextRow",
            ],
            "append_rows": ["spreadsheetId", "updates", "firstRow", "lastRow"],
            "update_range": [
                "spreadsheetId",
                "updatedRange",
                "updatedRows",
                "updatedColumns",
                "updatedCells",
                "firstRow",
                "lastRow",
            ],
            "batch_update_values": [
                "spreadsheetId",
                "totalUpdatedRows",
                "totalUpdatedCells",
                "responses",
            ],
            "clear_range": ["spreadsheetId", "clearedRange"],
            "insert_rows": [
                "spreadsheetId",
                "worksheetId",
                "firstRow",
                "lastRow",
                "affectedRows",
            ],
            "delete_rows": [
                "spreadsheetId",
                "worksheetId",
                "firstRow",
                "lastRow",
                "affectedRows",
            ],
        }[self.operation]
        schema = {
            "title": self.get_schema_name(service),
            "type": "object",
            "properties": {k: v for k, v in properties.items() if k in output_fields},
        }
        return self._filter_properties(schema, allowed_fields)

    def max_dispatch_seconds(self, service) -> int:
        return API_OPERATION_TIMEOUT_SECONDS * 5


class GoogleSheetsCreateSpreadsheetServiceType(GoogleSheetsServiceType):
    class SerializedDict(ServiceDict):
        title: dict

    type = "google_sheets_create_spreadsheet"
    operation = "create_spreadsheet"
    model_class = models.GoogleSheetsCreateSpreadsheetService
    dispatch_types = [DispatchTypes.ACTION]
    required_scopes = [DRIVE_FILE_SCOPE]
    simple_formula_fields = ["title"]
    option_fields = []


class GoogleSheetsGetSpreadsheetServiceType(GoogleSheetsServiceType):
    class SerializedDict(ServiceDict):
        spreadsheet: dict

    type = "google_sheets_get_spreadsheet"
    operation = "get_spreadsheet"
    model_class = models.GoogleSheetsGetSpreadsheetService
    dispatch_types = [DispatchTypes.DATA]
    required_scopes = [SHEETS_READ_SCOPE]
    simple_formula_fields = ["spreadsheet"]
    option_fields = []


class GoogleSheetsListWorksheetsServiceType(GoogleSheetsServiceType):
    class SerializedDict(ServiceDict):
        spreadsheet: dict

    type = "google_sheets_list_worksheets"
    operation = "list_worksheets"
    model_class = models.GoogleSheetsListWorksheetsService
    dispatch_types = [DispatchTypes.DATA]
    required_scopes = [SHEETS_READ_SCOPE]
    simple_formula_fields = ["spreadsheet"]
    option_fields = []


class GoogleSheetsCreateWorksheetServiceType(GoogleSheetsServiceType):
    class SerializedDict(ServiceDict):
        spreadsheet: dict
        title: dict

    type = "google_sheets_create_worksheet"
    operation = "create_worksheet"
    model_class = models.GoogleSheetsCreateWorksheetService
    dispatch_types = [DispatchTypes.ACTION]
    required_scopes = [SHEETS_WRITE_SCOPE]
    simple_formula_fields = ["spreadsheet", "title"]
    option_fields = []


class GoogleSheetsRenameWorksheetServiceType(GoogleSheetsServiceType):
    class SerializedDict(ServiceDict):
        spreadsheet: dict
        worksheet_id: dict
        title: dict

    type = "google_sheets_rename_worksheet"
    operation = "rename_worksheet"
    model_class = models.GoogleSheetsRenameWorksheetService
    dispatch_types = [DispatchTypes.ACTION]
    required_scopes = [SHEETS_WRITE_SCOPE]
    simple_formula_fields = ["spreadsheet", "worksheet_id", "title"]
    option_fields = []


class GoogleSheetsDeleteWorksheetServiceType(GoogleSheetsServiceType):
    class SerializedDict(ServiceDict):
        spreadsheet: dict
        worksheet_id: dict

    type = "google_sheets_delete_worksheet"
    operation = "delete_worksheet"
    model_class = models.GoogleSheetsDeleteWorksheetService
    dispatch_types = [DispatchTypes.ACTION]
    required_scopes = [SHEETS_WRITE_SCOPE]
    simple_formula_fields = ["spreadsheet", "worksheet_id"]
    option_fields = []


class GoogleSheetsReadRangeServiceType(GoogleSheetsServiceType):
    class SerializedDict(ServiceDict):
        spreadsheet: dict
        worksheet: dict
        cell_range: dict
        value_render_option: str
        date_time_render_option: str

    type = "google_sheets_read_range"
    operation = "read_range"
    model_class = models.GoogleSheetsReadRangeService
    dispatch_types = [DispatchTypes.DATA]
    required_scopes = [SHEETS_READ_SCOPE]
    simple_formula_fields = ["spreadsheet", "worksheet", "cell_range"]
    option_fields = ["value_render_option", "date_time_render_option"]


class GoogleSheetsListRowsServiceType(GoogleSheetsServiceType):
    class SerializedDict(ServiceDict):
        spreadsheet: dict
        worksheet: dict
        start_row: dict
        limit: dict
        last_column: dict
        value_render_option: str
        date_time_render_option: str
        headers: bool

    type = "google_sheets_list_rows"
    operation = "list_rows"
    model_class = models.GoogleSheetsListRowsService
    dispatch_types = [DispatchTypes.DATA]
    required_scopes = [SHEETS_READ_SCOPE]
    simple_formula_fields = [
        "spreadsheet",
        "worksheet",
        "start_row",
        "limit",
        "last_column",
    ]
    option_fields = ["value_render_option", "date_time_render_option", "headers"]


class GoogleSheetsFindRowsServiceType(GoogleSheetsServiceType):
    class SerializedDict(ServiceDict):
        spreadsheet: dict
        worksheet: dict
        start_row: dict
        limit: dict
        last_column: dict
        match_column: dict
        match_value: dict
        value_render_option: str
        date_time_render_option: str
        headers: bool

    type = "google_sheets_find_rows"
    operation = "find_rows"
    model_class = models.GoogleSheetsFindRowsService
    dispatch_types = [DispatchTypes.DATA]
    required_scopes = [SHEETS_READ_SCOPE]
    simple_formula_fields = [
        "spreadsheet",
        "worksheet",
        "start_row",
        "limit",
        "last_column",
        "match_column",
        "match_value",
    ]
    option_fields = ["value_render_option", "date_time_render_option", "headers"]


class GoogleSheetsAppendRowsServiceType(GoogleSheetsServiceType):
    class SerializedDict(ServiceDict):
        spreadsheet: dict
        worksheet: dict
        cell_range: dict
        values: dict
        value_input_option: str

    type = "google_sheets_append_rows"
    operation = "append_rows"
    model_class = models.GoogleSheetsAppendRowsService
    dispatch_types = [DispatchTypes.ACTION]
    required_scopes = [SHEETS_WRITE_SCOPE]
    simple_formula_fields = ["spreadsheet", "worksheet", "cell_range", "values"]
    option_fields = ["value_input_option"]


class GoogleSheetsUpdateRangeServiceType(GoogleSheetsServiceType):
    class SerializedDict(ServiceDict):
        spreadsheet: dict
        worksheet: dict
        cell_range: dict
        values: dict
        value_input_option: str

    type = "google_sheets_update_range"
    operation = "update_range"
    model_class = models.GoogleSheetsUpdateRangeService
    dispatch_types = [DispatchTypes.ACTION]
    required_scopes = [SHEETS_WRITE_SCOPE]
    simple_formula_fields = ["spreadsheet", "worksheet", "cell_range", "values"]
    option_fields = ["value_input_option"]


class GoogleSheetsBatchUpdateValuesServiceType(GoogleSheetsServiceType):
    class SerializedDict(ServiceDict):
        spreadsheet: dict
        data: dict
        value_input_option: str

    type = "google_sheets_batch_update_values"
    operation = "batch_update_values"
    model_class = models.GoogleSheetsBatchUpdateValuesService
    dispatch_types = [DispatchTypes.ACTION]
    required_scopes = [SHEETS_WRITE_SCOPE]
    simple_formula_fields = ["spreadsheet", "data"]
    option_fields = ["value_input_option"]


class GoogleSheetsClearRangeServiceType(GoogleSheetsServiceType):
    class SerializedDict(ServiceDict):
        spreadsheet: dict
        worksheet: dict
        cell_range: dict

    type = "google_sheets_clear_range"
    operation = "clear_range"
    model_class = models.GoogleSheetsClearRangeService
    dispatch_types = [DispatchTypes.ACTION]
    required_scopes = [SHEETS_WRITE_SCOPE]
    simple_formula_fields = ["spreadsheet", "worksheet", "cell_range"]
    option_fields = []


class GoogleSheetsInsertRowsServiceType(GoogleSheetsServiceType):
    class SerializedDict(ServiceDict):
        spreadsheet: dict
        worksheet_id: dict
        start_row: dict
        count: dict

    type = "google_sheets_insert_rows"
    operation = "insert_rows"
    model_class = models.GoogleSheetsInsertRowsService
    dispatch_types = [DispatchTypes.ACTION]
    required_scopes = [SHEETS_WRITE_SCOPE]
    simple_formula_fields = ["spreadsheet", "worksheet_id", "start_row", "count"]
    option_fields = []


class GoogleSheetsDeleteRowsServiceType(GoogleSheetsServiceType):
    class SerializedDict(ServiceDict):
        spreadsheet: dict
        worksheet_id: dict
        start_row: dict
        count: dict

    type = "google_sheets_delete_rows"
    operation = "delete_rows"
    model_class = models.GoogleSheetsDeleteRowsService
    dispatch_types = [DispatchTypes.ACTION]
    required_scopes = [SHEETS_WRITE_SCOPE]
    simple_formula_fields = ["spreadsheet", "worksheet_id", "start_row", "count"]
    option_fields = []
