"""
Row tools shared by the clients that act for a user. Rows are read and written with
user field names and validated like the REST API's batch endpoints, and every tool
checks the table permission its REST endpoint checks.
"""

import hashlib
from base64 import urlsafe_b64decode, urlsafe_b64encode
from typing import Annotated, Any

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DataError, transaction
from django.db.models import QuerySet

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_core import to_jsonable_python

from baserow.api.exceptions import RequestBodyValidationException
from baserow.api.utils import validate_data
from baserow.contrib.database.api.rows.serializers import (
    get_batch_row_serializer_class,
    get_row_serializer_class,
    serialize_rows_for_response,
)
from baserow.contrib.database.fields.exceptions import (
    OrderByFieldNotFound,
    OrderByFieldNotPossible,
)
from baserow.contrib.database.rows.actions import (
    CreateRowsActionType,
    DeleteRowsActionType,
    UpdateRowsActionType,
)
from baserow.contrib.database.rows.exceptions import RowDoesNotExist
from baserow.contrib.database.rows.operations import (
    DeleteDatabaseRowOperationType,
    UpdateDatabaseRowOperationType,
)
from baserow.contrib.database.table.models import (
    GeneratedTableModel,
    TableModelQuerySet,
)
from baserow.contrib.database.table.operations import (
    CreateRowDatabaseTableOperationType,
    ListRowsDatabaseTableOperationType,
)
from baserow.contrib.database.tools.errors import user_error_message
from baserow.contrib.database.tools.tables import get_table
from baserow.core.tools import ToolContext, tool_execution
from baserow.core.tools.errors import ToolInputError
from baserow.core.tools.results import fit_result, json_length
from baserow.core.utils import split_comma_separated_string

MAX_ORDER_BY_FIELDS = 3
MAX_CURSOR_LENGTH = 800
CURSOR_ROOM = json_length({"cursor": "." * MAX_CURSOR_LENGTH})


class RowUpdate(BaseModel):
    """A row to update: its id, and its new values by field name."""

    model_config = ConfigDict(extra="allow")

    id: int = Field(..., description="The row ID.")


def _check_field_names(model: type[GeneratedTableModel], rows: list[dict]) -> None:
    """
    Checks that every key of every row is ``id`` or a field name.

    :raises DjangoValidationError: When a key is neither.
    """

    names = [info["field"].name for info in model._field_objects.values()]
    for row in rows:
        for key in row:
            if key != "id" and key not in names:
                raise DjangoValidationError(
                    f"Unknown field name '{key}'. Available fields: {names}"
                )


def _validate_rows(
    model: type[GeneratedTableModel], rows: list[dict], update: bool = False
) -> list[dict]:
    """
    Validates rows keyed by field names with the REST API's row serializer, so a
    value the API would refuse gets the same message.

    :return: The validated rows, keyed by internal column names.
    :raises DjangoValidationError: When a key isn't a field name.
    :raises RequestBodyValidationException: When a value is invalid, with the
        errors of each row under ``rows``.
    """

    _check_field_names(model, rows)
    extra = {"include_id": True, "required_fields": ["id"]} if update else {}
    row_serializer = get_row_serializer_class(model, user_field_names=True, **extra)
    try:
        data = validate_data(
            get_batch_row_serializer_class(row_serializer),
            {"items": rows},
            partial=True,
            return_validated=True,
        )
    except RequestBodyValidationException as exc:
        detail = exc.detail["detail"]
        detail = detail.get("items", detail) if isinstance(detail, dict) else detail
        raise RequestBodyValidationException({"rows": detail}) from exc
    return data["items"]


def _order_rows(
    queryset: TableModelQuerySet, order_by: str | None
) -> TableModelQuerySet:
    """
    Orders rows by ID, or like the REST API's ``order_by`` does: by fields if any,
    then in the table's own order.

    :raises ToolInputError: When a field is missing or can't be sorted by, or
        when there are too many fields.
    """

    if order_by in ("id", "-id"):
        return queryset.order_by(order_by)
    try:
        ordered = queryset.order_by_fields_string(order_by, user_field_names=True)
    except (OrderByFieldNotFound, OrderByFieldNotPossible) as exc:
        raise ToolInputError(user_error_message(exc)) from exc
    if order_by and len(split_comma_separated_string(order_by)) > MAX_ORDER_BY_FIELDS:
        raise ToolInputError(
            f"Rows can be sorted by at most {MAX_ORDER_BY_FIELDS} fields."
        )
    return ordered


class _Cursor(BaseModel):
    """Where a list of rows continues: after the last row of a call."""

    model_config = ConfigDict(extra="forbid")

    scope: str
    """Names the table and the order the cursor is for."""
    id: int
    sort_values: list[str | None] | None = None
    """What the row sorted by when it was listed. None when that is too long to
    repeat, and the list then continues after the row as it is now."""

    @field_validator("sort_values")
    @classmethod
    def _texts_the_database_takes(
        cls, sort_values: list[str | None] | None
    ) -> list[str | None] | None:
        if any("\x00" in text for text in sort_values or [] if text is not None):
            raise ValueError("A text of the database holds no NUL character.")
        return sort_values


def _cursor_scope(table_id: int, order_by: str | None) -> str:
    return hashlib.sha256(f"{table_id}:{order_by or ''}".encode()).hexdigest()[:8]


def _unusable_cursor() -> ToolInputError:
    return ToolInputError(
        "The cursor can't be used to continue this list.",
        "List again without cursor.",
    )


def _encode_cursor(scope: str, row: GeneratedTableModel) -> str:
    def encode(cursor: _Cursor) -> str:
        encoded = urlsafe_b64encode(cursor.model_dump_json().encode())
        return encoded.decode().rstrip("=")

    cursor = encode(_Cursor(scope=scope, id=row.id, sort_values=row.sort_values))
    if len(cursor) > MAX_CURSOR_LENGTH:
        cursor = encode(_Cursor(scope=scope, id=row.id))
    return cursor


def _after_cursor(
    ordered: TableModelQuerySet, cursor: str, scope: str
) -> TableModelQuerySet:
    """
    :raises ToolInputError: When the cursor isn't one of this table and order, or
        the row it continues after is gone.
    :return: The rows that follow the row the cursor was made for.
    """

    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        after = _Cursor.model_validate_json(urlsafe_b64decode(padded))
    except ValueError as exc:
        raise _unusable_cursor() from exc
    if after.scope != scope:
        raise _unusable_cursor()
    try:
        if after.sort_values is None:
            return ordered.after_row(after.id)
        return ordered.after_sort_values(after.sort_values, after.id)
    except (ValueError, RowDoesNotExist) as exc:
        raise _unusable_cursor() from exc


def _listed_rows(queryset: TableModelQuerySet, search: str | None) -> QuerySet:
    """Keeps the rows that aren't trashed and match the search."""

    queryset = queryset.filter(trashed=False)
    if not search:
        return queryset
    # In a subquery, as the search's joins would repeat the values rows sort by.
    found = queryset.model.objects.all().search_all_fields(search)
    return queryset.filter(id__in=found.values("id"))


@tool_execution
def list_table_rows(
    ctx: ToolContext,
    table_id: Annotated[
        int, Field(description="The ID of the table to list rows from.")
    ],
    search: Annotated[
        str | None, Field(description="Optional search term to filter rows.")
    ] = None,
    order_by: Annotated[
        str | None,
        Field(
            description=f"Up to {MAX_ORDER_BY_FIELDS} field names to sort by, "
            "separated by commas, each with a leading - to sort descending. Or id "
            "for the oldest rows first, and -id for the newest first. Leave empty "
            "for the order people arranged the rows in."
        ),
    ] = None,
    cursor: Annotated[
        str | None,
        Field(description="To read the next rows, the cursor of the last call."),
    ] = None,
    size: Annotated[int, Field(description="Maximum number of rows to return.")] = 100,
) -> dict[str, Any]:
    """
    List rows from a table, with optional search and sort. To read only the first
    or last rows by a field or by age, sort and keep size small. Returns rows with
    user-facing field names as keys, on the first call the count of all matching
    rows, and a cursor while more rows follow. To read those, call again with the
    same arguments and that cursor.
    """

    table = get_table(ctx, table_id, ListRowsDatabaseTableOperationType.type)
    size = max(1, min(size, settings.ROW_PAGE_SIZE_LIMIT))
    model = table.get_model()
    # Trashed rows are left out later, as one can still be the last row received.
    ordered = _order_rows(model.objects_and_trash.all(), order_by)
    scope = _cursor_scope(table_id, order_by)
    result = {}
    if cursor is None:
        result["count"] = _listed_rows(model.objects_and_trash.all(), search).count()
    else:
        ordered = _after_cursor(ordered, cursor, scope)
    page = _listed_rows(ordered, search).with_sort_values().enhance_by_fields()
    try:
        with transaction.atomic():
            rows = list(page[: size + 1])
    except DataError as exc:
        if cursor is None:
            raise
        # The values of a cursor that was changed may not be the fields'.
        raise _unusable_cursor() from exc
    result["results"] = list(
        serialize_rows_for_response(rows[:size], model, user_field_names=True)
    )
    if ctx.max_result_characters is not None:
        result = fit_result(
            to_jsonable_python(result), ctx.max_result_characters - CURSOR_ROOM
        )
    listed = len(result["results"])
    if 0 < listed < len(rows):
        result["cursor"] = _encode_cursor(scope, rows[listed - 1])
    return result


@tool_execution
def create_rows(
    ctx: ToolContext,
    table_id: Annotated[
        int, Field(description="The ID of the table to create rows in.")
    ],
    rows: Annotated[
        list[dict],
        Field(
            min_length=1,
            description="List of rows to create. Each row is an object mapping "
            "field name to value.",
        ),
    ],
) -> list[dict[str, Any]]:
    """
    Create one or more rows in a table. Call get_table_schema first to learn the
    field names and types. Use user-facing field names as keys, not internal field
    IDs.
    """

    table = get_table(ctx, table_id, CreateRowDatabaseTableOperationType.type)
    model = table.get_model()
    rows_values = _validate_rows(model, rows)
    with transaction.atomic():
        created = CreateRowsActionType.do(ctx.user, table, rows_values, model=model)
    return list(serialize_rows_for_response(created, model, user_field_names=True))


@tool_execution
def update_rows(
    ctx: ToolContext,
    table_id: Annotated[
        int, Field(description="The ID of the table containing the rows.")
    ],
    rows: Annotated[
        list[RowUpdate],
        Field(
            min_length=1,
            description="List of rows to update. Each row must have 'id' plus the "
            "field names and their new values.",
        ),
    ],
) -> list[dict[str, Any]]:
    """
    Update one or more existing rows in a table. Each row must include 'id' plus the
    fields to update. Call get_table_schema first to learn the field names. Use
    user-facing field names as keys, not internal field IDs.
    """

    table = get_table(ctx, table_id, UpdateDatabaseRowOperationType.type)
    model = table.get_model()
    rows_values = _validate_rows(model, [row.model_dump() for row in rows], update=True)
    with transaction.atomic():
        result = UpdateRowsActionType.do(ctx.user, table, rows_values, model=model)
    return list(
        serialize_rows_for_response(result.updated_rows, model, user_field_names=True)
    )


@tool_execution
def delete_rows(
    ctx: ToolContext,
    table_id: Annotated[
        int, Field(description="The ID of the table to delete rows from.")
    ],
    row_ids: Annotated[
        list[int],
        Field(
            min_length=1,
            max_length=settings.BATCH_ROWS_SIZE_LIMIT,
            description="List of row IDs to delete.",
        ),
    ],
) -> str:
    """
    Delete one or more rows from a table by ID. Use list_table_rows to find row IDs
    first.
    """

    table = get_table(ctx, table_id, DeleteDatabaseRowOperationType.type)
    DeleteRowsActionType.do(ctx.user, table, row_ids)
    return "Rows successfully deleted."
