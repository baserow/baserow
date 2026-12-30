"""The fields of a trigger, action or channel type: described, read and written."""

from collections.abc import Callable, Collection
from copy import deepcopy
from typing import Any

from rest_framework import serializers

from baserow.contrib.agent.constants import HIDDEN_VALUE
from baserow.core.formula.serializers import FormulaSerializerField
from baserow.core.tools.errors import ToolInputError

from .formulas import refuse_hidden_value, to_readable_formula

Fields = dict[str, serializers.Field]

_FIELD_TYPES = (
    (FormulaSerializerField, "formula"),
    (serializers.BooleanField, "boolean"),
    (serializers.ChoiceField, "choice"),
    ((serializers.IntegerField, serializers.PrimaryKeyRelatedField), "integer"),
    ((serializers.FloatField, serializers.DecimalField), "number"),
    (serializers.CharField, "text"),
    (serializers.ListField, "list"),
    (serializers.DictField, "object"),
)


def get_editable_fields(instance_type: Any, left_out: Collection[str] = ()) -> Fields:
    """
    The fields a type both shows and accepts. A webhook's uid is only shown and a
    chat's password only accepted, so neither passes through a tool.

    :param instance_type: A service type or a channel type.
    :param left_out: The names of fields to leave out as well.
    :return: The fields a client may read and change, by name.
    """

    shown = _get_all_fields(instance_type.get_serializer_class())
    accepted = _get_all_fields(
        instance_type.get_serializer_class(request_serializer=True)
    )
    return {
        name: field
        for name, field in accepted.items()
        if name in shown
        and name not in left_out
        and not field.read_only
        and not field.write_only
        and not shown[name].write_only
    }


def _get_all_fields(serializer_class: type[serializers.Serializer]) -> Fields:
    """
    :param serializer_class: The serializer of a type.
    :return: Its fields, and the lists of rows its mixins read and write outside of
        them, which they name in `rows_outside_fields`.
    """

    fields = dict(serializer_class().fields)
    for base in reversed(serializer_class.__mro__):
        fields.update(deepcopy(vars(base).get("rows_outside_fields", {})))
    return fields


def _get_row_fields(field: serializers.Field) -> Fields | None:
    """
    :param field: A field of a type.
    :return: The fields of each of its rows, or None when it isn't a list of rows.
    """

    child = getattr(field, "child", None)
    if not isinstance(child, serializers.Serializer):
        return None
    return {name: f for name, f in child.fields.items() if not f.read_only}


def describe_fields(fields: Fields) -> list[dict[str, Any]]:
    """
    :param fields: The fields of a type.
    :return: What a client needs to fill each of them in.
    """

    return [_describe_field(name, field) for name, field in fields.items()]


def _describe_field(name: str, field: serializers.Field) -> dict[str, Any]:
    rows = _get_row_fields(field)
    field_type = next(
        (label for classes, label in _FIELD_TYPES if isinstance(field, classes)),
        "value" if rows is None else "rows",
    )
    description = {"name": name, "type": field_type}
    if field.help_text:
        description["description"] = str(field.help_text)
    if field_type == "choice":
        description["choices"] = list(field.choices)
    if field.required:
        description["required"] = True
    if rows is not None:
        description["fields"] = describe_fields(rows)
    return description


def check_known_fields(owner: str, fields: Fields, values: dict[str, Any]) -> None:
    """
    :param owner: What the fields are of, for the error.
    :param fields: The fields a client may send.
    :param values: The values it sent.
    :raises ToolInputError: When a value has no field, isn't one of its field's
        choices or the list of rows it takes, or a row lacks a value it needs.
    """

    unknown = [name for name in values if name not in fields]
    if unknown:
        raise ToolInputError(
            f"{owner} has no field named {', '.join(unknown)}.",
            hint=f"Its fields are: {', '.join(fields) or 'none'}.",
        )
    for name, value in values.items():
        _check_choice(owner, name, fields[name], value)
        rows = _get_row_fields(fields[name])
        if rows is None or value is None:
            continue
        if not isinstance(value, list) or not all(isinstance(r, dict) for r in value):
            raise ToolInputError(f"{name} of {owner} takes a list of objects.")
        needed = [key for key, field in rows.items() if field.required]
        for position, row in enumerate(value, start=1):
            check_known_fields(f"{name} of {owner}", rows, row)
            if missing := [key for key in needed if row.get(key) is None]:
                raise ToolInputError(
                    f"Row {position} of {name} of {owner} needs {', '.join(missing)}."
                )


def _check_choice(owner: str, name: str, field: serializers.Field, value: Any) -> None:
    """
    :param owner: The type or list the field belongs to.
    :param name: The name of the field.
    :param field: The field, which can be of any kind.
    :param value: The value a client sent for it.
    :raises ToolInputError: When it is none of the field's choices, naming them.
    """

    if not isinstance(field, serializers.ChoiceField) or value is None:
        return
    choices = [str(choice) for choice in field.choices]
    if str(value) not in choices:
        raise ToolInputError(
            f'"{value}" is not a valid {name} of {owner}. Use one of: '
            f"{', '.join(choices)}."
        )


def map_formulas(
    fields: Fields,
    values: dict[str, Any],
    convert: Callable[[str, Any], Any],
    path: str = "",
) -> dict[str, Any]:
    """
    :param fields: The fields to keep; values of other names are left out.
    :param values: The values, by field name.
    :param convert: Converts one formula, given its path (`url`, `headers.0.value`)
        and value.
    :param path: What each path starts with.
    :return: The values, with each formula converted.
    """

    result = {}
    for name, value in values.items():
        if name not in fields:
            continue
        key = f"{path}{name}"
        rows = _get_row_fields(fields[name])
        if isinstance(fields[name], FormulaSerializerField):
            value = convert(key, value)
        elif rows is not None and value is not None:
            value = [
                map_formulas(rows, row, convert, f"{key}.{position}.")
                for position, row in enumerate(value)
            ]
        result[name] = value
    return result


def get_changed_values(
    fields: Fields,
    current: dict[str, Any],
    sent: dict[str, Any],
    normalize: Callable[[str, Any], Any],
) -> dict[str, Any]:
    """
    :param fields: The fields of the type.
    :param current: The values as they are read now.
    :param sent: The values a client sent, checked by `check_known_fields`.
    :param normalize: Spells one formula as it would be read, given its path and
        value. A value or row sent back as it was read is neither normalized nor
        validated, as it may be one that can no longer be stored, like a formula
        that reads a deleted input.
    :raises ValidationError: When a field refuses its value, naming the field.
    :return: The values that differ, spelled as they would be read, with every
        optional key of their rows.
    """

    changed = {}
    for name, value in sent.items():
        before = current.get(name)
        if name not in fields or value == before:
            continue
        rows = _get_row_fields(fields[name])
        if rows is None or value is None:
            value = _respell(fields, {name: value}, normalize)[name]
        else:
            known = before or []
            defaults = _get_row_defaults(fields[name])
            respelled = []
            for position, row in enumerate(value):
                filled = _fill_row(row, defaults, known)
                if filled not in known:
                    row = _respell(rows, row, normalize, f"{name}.{position}.")
                    filled = _fill_row(row, defaults, known)
                respelled.append(filled)
            value = respelled
        if value != before:
            changed[name] = value
    return changed


def _respell(
    fields: Fields,
    values: dict[str, Any],
    normalize: Callable[[str, Any], Any],
    path: str = "",
) -> dict[str, Any]:
    """
    :param fields: The fields of the values.
    :param values: The values a client sent, without any rows.
    :param normalize: Spells one formula as it would be read.
    :param path: What the path of each value starts with.
    :raises ValidationError: When a field refuses its value, naming the field.
    :return: The values as they would be read: "9" is 9 for a number.
    """

    respelled = map_formulas(fields, values, normalize, path)
    for name, value in respelled.items():
        if (
            value is None
            or isinstance(fields[name], FormulaSerializerField)
            or HIDDEN_VALUE in str(value)
        ):
            continue
        try:
            valid = fields[name].run_validation(value)
        except serializers.ValidationError as exc:
            raise serializers.ValidationError({f"{path}{name}": exc.detail}) from exc
        respelled[name] = (
            None if valid is None else fields[name].to_representation(valid)
        )
    return respelled


def _get_row_defaults(field: serializers.Field) -> dict[str, Any]:
    """
    :param field: A field that is a list of rows.
    :return: What each optional key of a row is when it's left out, as it's read.
    """

    model = getattr(getattr(field.child, "Meta", None), "model", None)
    defaults = {}
    for name, row_field in _get_row_fields(field).items():
        if row_field.required:
            continue
        try:
            default = row_field.get_default()
        except serializers.SkipField:
            if model is None:
                continue
            default = model._meta.get_field(row_field.source).get_default()
        if isinstance(row_field, FormulaSerializerField):
            default = to_readable_formula(default)
        defaults[name] = default
    return defaults


def _fill_row(
    row: dict[str, Any], defaults: dict[str, Any], known: list[dict[str, Any]]
) -> dict[str, Any]:
    """
    :param row: A row a client sent.
    :param defaults: What `_get_row_defaults` returned.
    :param known: The rows as they are read now.
    :return: The row with its optional keys. A hidden value that was left out stays
        hidden, so that it's kept rather than erased.
    """

    filled = {**defaults, **row}
    if filled in known:
        return filled
    for known_row in known:
        hidden = {
            name: value
            for name, value in known_row.items()
            if name not in row and HIDDEN_VALUE in str(value)
        }
        if hidden and {**filled, **hidden} == known_row:
            return known_row
    return filled


def to_stored_values(
    fields: Fields,
    changed: dict[str, Any],
    current: dict[str, Any],
    stored: dict[str, Any],
    convert: Callable[[str, Any], Any],
) -> dict[str, Any]:
    """
    A row sent back as it was read keeps its stored value, hidden or not.

    :param fields: The fields of the type.
    :param changed: What `get_changed_values` returned.
    :param current: The values as they are read now.
    :param stored: The same values as they are stored, with their rows in the same
        order.
    :param convert: Gives the formula to store, given its path and readable value.
    :raises ToolInputError: When a hidden value is anywhere else than where it was.
    :return: The values to store.
    """

    result = {}
    for name, value in changed.items():
        rows = _get_row_fields(fields[name])
        if rows is None:
            refuse_hidden_value(value)
            result[name] = map_formulas(fields, {name: value}, convert)[name]
        else:
            result[name] = _to_stored_rows(
                name,
                rows,
                value or [],
                current.get(name) or [],
                map_formulas(fields, {name: stored.get(name)}, lambda _, v: v)[name],
                convert,
            )
    return result


def _to_stored_rows(
    name: str,
    row_fields: Fields,
    sent: list[dict[str, Any]],
    current: list[dict[str, Any]],
    stored: list[dict[str, Any]] | None,
    convert: Callable[[str, Any], Any],
) -> list[dict[str, Any]]:
    """
    :param name: The field that holds the rows, such as `headers`.
    :param row_fields: The fields of a row.
    :param sent: The rows a client sent.
    :param current: The rows as a client reads them now.
    :param stored: The same rows as they are stored, in the same order, or None.
    :param convert: Converts one formula, given its path and value.
    :raises ToolInputError: When a hidden value was sent in a row that isn't there.
    :return: The rows to save: a row sent as it reads now stays as it is stored, and
        any other is converted.
    """

    result = []
    for position, row in enumerate(sent):
        matches = [stored[i] for i, known in enumerate(current) if known == row]
        already_used = sent[:position].count(row)
        if already_used < len(matches):
            _check_same_row(name, row, sent.count(row), matches)
            result.append(matches[already_used])
        else:
            refuse_hidden_value(row)
            result.append(map_formulas(row_fields, row, convert, f"{name}.{position}."))
    return result


def _check_same_row(
    name: str, row: dict[str, Any], sent_count: int, matches: list[dict[str, Any]]
) -> None:
    """
    :param matches: The stored rows that read as this one.
    :raises ToolInputError: When fewer are sent back than there are and they hide a
        value. Also when all are equal, as accepting that would tell that they are.
    """

    if HIDDEN_VALUE in str(row) and sent_count < len(matches):
        raise ToolInputError(
            f"Several rows of {name} look the same because their values are hidden, "
            "so which of them to keep isn't known.",
            hint="Send all of them back, or send the whole new value of each.",
        )
