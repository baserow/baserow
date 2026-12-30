"""Checks of the values that point at the fields of an action's table."""

from collections.abc import Callable
from typing import Any

from baserow.contrib.database.fields.models import Field
from baserow.contrib.database.fields.registries import field_type_registry
from baserow.contrib.integrations.local_baserow.service_filters.exceptions import (
    ServiceFilterTargetNotSupported,
)
from baserow.contrib.integrations.local_baserow.service_filters.handler import (
    get_filter_validation,
    get_readable_table,
)
from baserow.contrib.integrations.local_baserow.service_filters.state import (
    FilterValidationContext,
    StateFilter,
    check_filter,
)
from baserow.core.services.registries import ServiceType
from baserow.core.tools import ToolContext
from baserow.core.tools.errors import ToolInputError

# The lists of a service that belong to its table, by the key that names the field.
FIELD_KEY_BY_LIST = {
    "filters": "field",
    "sortings": "field",
    "field_mappings": "field_id",
}
TABLE_LISTS = (*FIELD_KEY_BY_LIST, "filter_groups")
_CHECKED = {*TABLE_LISTS, "field_id", "aggregation_type"}
# A long list of fields would flood a client's context.
_MAX_LISTED_FIELDS = 50


def check_table_values(
    ctx: ToolContext,
    service_type: ServiceType,
    before: dict[str, Any],
    changed: dict[str, Any],
) -> None:
    """
    Refuse what core would save although it can't work, or refuses without saying
    what is valid.

    :param ctx: The user and workspace the tool acts for.
    :param service_type: The type of the action's service.
    :param before: The service's values as they are stored, without the lists of a
        table it no longer uses.
    :param changed: The values to store that differ.
    :raises ToolInputError: When a value doesn't fit the table, saying what does.
    """

    after = {**before, **changed}
    changed = {name: value for name, value in changed.items() if name in _CHECKED}
    if not any(changed.values()):
        return
    if after.get("table_id") is None:
        raise ToolInputError(f"Send a table_id with {', '.join(changed)}.")
    try:
        table = get_readable_table(ctx, after["table_id"])
    except ServiceFilterTargetNotSupported as exc:
        raise ToolInputError(str(exc)) from exc
    # What a formula reads is checked when it's stored.
    validation = get_filter_validation(table, check_formula=lambda formula: None)
    fields = validation.fields
    # A value written to a field in the trash is kept, unlike the other rows.
    new_mappings = [
        row
        for row in changed.get("field_mappings") or []
        if row not in before["field_mappings"]
    ]
    checked_rows = {**changed, "field_mappings": new_mappings}
    for name, key in FIELD_KEY_BY_LIST.items():
        _check_fields_exist(name, key, checked_rows.get(name) or [], fields)
    _check_groups(after, changed)
    new_filters = [
        (position, row)
        for position, row in enumerate(changed.get("filters") or [], start=1)
        if row not in before["filters"]
    ]
    _check_filters(new_filters, validation)
    _check_written_fields(new_mappings, fields)
    if {"field_id", "aggregation_type"} & changed.keys():
        _check_aggregation(service_type, after, fields)


def _to_id(value: Any) -> int | None:
    return int(value) if str(value).isdecimal() else None


def _list_fields(
    fields: dict[int, Field], is_usable: Callable[[Field], bool] = lambda field: True
) -> str:
    """
    :param fields: The fields of the table, by ID.
    :param is_usable: Whether a field can be used for what was refused.
    :return: The ID and name of the fields that can, for a hint.
    """

    usable = [f"{f.id} ({f.name})" for f in fields.values() if is_usable(f)]
    listed = ", ".join(usable[:_MAX_LISTED_FIELDS]) or "none"
    more = len(usable) - _MAX_LISTED_FIELDS
    return f"The fields are: {listed}" + (f" and {more} more." if more > 0 else ".")


def _check_fields_exist(
    name: str, key: str, rows: list[dict[str, Any]], fields: dict[int, Field]
) -> None:
    for row in rows:
        if _to_id(row[key]) not in fields:
            raise ToolInputError(
                f"The field {row[key]} in {name} doesn't exist in the table. Send an "
                "existing field.",
                hint=_list_fields(fields),
            )


def _check_groups(after: dict[str, Any], changed: dict[str, Any]) -> None:
    """
    :raises ToolInputError: When a filter or a group is in a group that isn't there,
        which would put it at the top level.
    """

    known = {str(group["id"]) for group in after.get("filter_groups") or []}
    used = [
        *(row.get("group") for row in changed.get("filters") or []),
        *(row.get("parent_group") for row in changed.get("filter_groups") or []),
    ]
    unknown = [str(g) for g in used if g is not None and str(g) not in known]
    if unknown:
        raise ToolInputError(
            f"There is no group {', '.join(dict.fromkeys(unknown))} in filter_groups.",
            hint="Send filter_groups with every group that is used, in the same "
            f"call. The groups are: {', '.join(sorted(known)) or 'none'}.",
        )


def _check_filters(
    rows: list[tuple[int, dict[str, Any]]], validation: FilterValidationContext
) -> None:
    """
    :param rows: The new filters, each with its position in the list.
    :param validation: The fields of the table and what their filters accept.
    :raises ToolInputError: When a filter doesn't suit its field, naming each.
    """

    errors = [
        error
        for position, row in rows
        for error in check_filter(
            validation,
            StateFilter(
                id=str(position),
                field_id=_to_id(row["field"]),
                type=row.get("type"),
                value=row.get("value") or {"mode": "raw", "formula": ""},
                group=None,
            ),
        )
    ]
    if errors:
        raise ToolInputError("\n".join(errors), hint=_list_fields(validation.fields))


def _check_written_fields(rows: list[dict[str, Any]], fields: dict[int, Field]) -> None:
    def is_writable(field: Field) -> bool:
        return not field_type_registry.get_by_model(field).read_only

    for row in rows:
        field = fields[_to_id(row["field_id"])]
        if row.get("enabled") and not is_writable(field):
            raise ToolInputError(
                f"The field {field.id} ({field.name}) can't be written.",
                hint=_list_fields(fields, is_writable),
            )


def _check_aggregation(
    service_type: ServiceType, after: dict[str, Any], fields: dict[int, Field]
) -> None:
    """
    :raises ToolInputError: When the aggregation doesn't exist, or can't be done on
        the field.
    """

    field = None
    if after.get("field_id") is not None:
        field = fields.get(_to_id(after["field_id"]))
        if field is None:
            raise ToolInputError(
                f"The field {after['field_id']} doesn't exist in the table.",
                hint=_list_fields(fields),
            )
    known = [
        aggregation_type.type
        for aggregation_type in service_type.aggregation_registry.get_all()
        if aggregation_type.type not in service_type.unsupported_aggregation_types
        and (field is None or aggregation_type.field_is_compatible(field))
    ]
    aggregation_type = after.get("aggregation_type")
    if aggregation_type and aggregation_type not in known:
        on_field = f" on the field {field.id} ({field.name})" if field else ""
        raise ToolInputError(
            f"The aggregation_type {aggregation_type!r} can't be used{on_field}. "
            f"Use one of: {', '.join(known) or 'none, so pick another field'}."
        )
