"""
The filters, sortings and search a page visitor applies to a collection element
whose data source is a PostgreSQL query, turned into SQL around the query.

The visitor builds them with the same filter, sort and search controls as for a
Baserow table. Those controls work with Baserow fields, so each column of the
query is described as one in its schema property's `metadata`, with an `id`
that the refinements refer to. The filter types behave as they do on a Baserow
table, the date ones work out their dates with the same code.
"""

import zoneinfo
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from dateutil import parser

from baserow.contrib.database.api.views.exceptions import (
    FiltersParamValidationException,
)
from baserow.contrib.database.api.views.serializers import (
    validate_api_grouped_filters,
)
from baserow.contrib.database.fields.field_types import BooleanFieldType
from baserow.contrib.database.views.filters import AdHocFilters
from baserow.contrib.database.views.registries import view_filter_type_registry
from baserow.contrib.database.views.view_filters import (
    DATE_FILTER_OPERATOR_BOUNDS,
    DATE_FILTER_OPERATOR_FROM_VALUE,
    DateFilterOperators,
    NotViewFilterTypeMixin,
)
from baserow.core.postgresql.query import (
    BOOLEAN_OIDS,
    DATE_OIDS,
    DATETIME_OIDS,
    INTEGER_OIDS,
    JSON_OIDS,
    NUMBER_OIDS,
    NUMERIC_OIDS,
    TIMESTAMPTZ_OIDS,
    is_array_oid,
)
from baserow.core.services.dispatch_context import DispatchContext
from baserow.core.services.exceptions import (
    ServiceFilterPropertyDoesNotExist,
    ServiceSortPropertyDoesNotExist,
)
from baserow.core.services.utils import ServiceAdhocRefinements

TEXT = "text"
NUMBER = "number"
BOOLEAN = "boolean"
DATE = "date"

# A condition no row matches, the result of a filter value that can't be used,
# as on a Baserow table.
NO_ROWS = "FALSE"


def column_kind(oid: Optional[int]) -> Optional[str]:
    """
    :param oid: The OID of a column's PostgreSQL type.
    :return: The kind of Baserow field the column is filtered, sorted and
        searched as, or None for a column that can't be, like JSON or an array.
    """

    if oid in JSON_OIDS or is_array_oid(oid):
        return None
    if oid in INTEGER_OIDS or oid in NUMBER_OIDS or oid in NUMERIC_OIDS:
        return NUMBER
    if oid in BOOLEAN_OIDS:
        return BOOLEAN
    if oid in DATE_OIDS or oid in DATETIME_OIDS:
        return DATE
    # Any other type is compared as its text.
    return TEXT


def column_field_id(index: int) -> int:
    """
    :param index: The position of a column in the query's columns.
    :return: The id the visitor's refinements refer to the column by.
    """

    return index + 1


def schema_refinement_properties(column: Dict[str, Any], index: int) -> Dict:
    """
    :param column: A column of the query, as `describe` returns it.
    :param index: Its position in the query's columns.
    :return: What the schema property of the column says about refining it: whether
        it can be filtered, sorted and searched, and the Baserow field it's
        refined as.
    """

    kind = column_kind(column.get("oid"))
    if kind is None:
        return {"filterable": False, "sortable": False, "searchable": False}

    metadata = {
        "id": column_field_id(index),
        "name": column["name"],
        "type": kind,
        "primary": False,
        "read_only": True,
    }
    if kind == NUMBER:
        metadata |= {
            "number_decimal_places": 0 if column.get("oid") in INTEGER_OIDS else 2,
            "number_negative": True,
        }
    elif kind == DATE:
        metadata |= {
            "date_format": "ISO",
            "date_include_time": column.get("oid") in DATETIME_OIDS,
            "date_time_format": "24",
            "date_show_tzinfo": False,
            "date_force_timezone": None,
        }
    return {
        "filterable": True,
        "sortable": True,
        "searchable": kind in (TEXT, NUMBER),
        "metadata": metadata,
    }


class RefinableColumn(NamedTuple):
    name: str
    oid: Optional[int]
    kind: str

    @property
    def sql(self) -> str:
        """
        The column, written against the alias `baserow_query`. A `%` in its name
        is doubled, so the driver reads it as text and not as a placeholder.
        """

        name = self.name.replace('"', '""').replace("%", "%%")
        return f'baserow_query."{name}"'

    @property
    def text_sql(self) -> str:
        """
        The column's value as text, written as the visitor sees it. A moment is
        written in ISO 8601, like `2026-01-15T10:00:00+00:00`.
        """

        if self.oid not in DATETIME_OIDS:
            return f"({self.sql})::text"
        text = (
            f"to_char({self.sql}, 'YYYY-MM-DD\"T\"HH24:MI:SS') || CASE WHEN "
            f"to_char({self.sql}, 'US') = '000000' THEN '' "
            f"ELSE '.' || to_char({self.sql}, 'US') END"
        )
        if self.oid in TIMESTAMPTZ_OIDS:
            text += f" || to_char({self.sql}, 'TZH:TZM')"
        return f"({text})"


class AdhocRefinements(NamedTuple):
    """The SQL of the refinements, to pass to `fetch_rows`."""

    where: str = ""
    order_by: str = ""
    values: Dict[str, Any] = {}


class _Values:
    """Gives each value a placeholder, so no value is ever written in the SQL."""

    def __init__(self):
        self.values: Dict[str, Any] = {}

    def add(self, value: Any) -> str:
        key = f"adhoc_{len(self.values)}"
        self.values[key] = value
        return f"%({key})s"


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _escape_regex(value: str) -> str:
    return "".join(c if c.isalnum() or c == " " else "\\" + c for c in value)


def _parse_number(value: str) -> Optional[Decimal]:
    """
    :raises ValueError: When the value isn't a number.
    :return: The number, or None for an empty value.
    """

    if value == "":
        return None
    try:
        number = Decimal(value)
    except InvalidOperation as e:
        raise ValueError(value) from e
    if not number.is_finite():
        raise ValueError(value)
    return number


class _FakeField:
    """The few field settings the date filter types read."""

    date_force_timezone = None

    def __init__(self, include_time: bool):
        self.date_include_time = include_time


_LOOKUP_OPERATORS = {"exact": "=", "lt": "<", "lte": "<=", "gt": ">", "gte": ">="}


def _date_condition(
    filter_type, column: RefinableColumn, value: str, values: _Values
) -> Optional[str]:
    include_time = column.oid in DATETIME_OIDS
    try:
        timezone, filter_value, operator = filter_type.split_combined_value(
            _FakeField(include_time), value
        )
        if filter_type.is_empty_filter(operator, filter_value):
            return None
        filter_date = filter_type.get_filter_date(operator, filter_value, timezone)
    except (
        OverflowError,
        ValueError,
        parser.ParserError,
        zoneinfo.ZoneInfoNotFoundError,
    ):
        return NO_ROWS

    if not include_time and isinstance(filter_date, datetime):
        filter_date = filter_date.date()

    operator = DATE_FILTER_OPERATOR_FROM_VALUE[operator]
    if (
        operator == DateFilterOperators.EXACT_DATE
        and filter_type.exact_date_lookup
        and not isinstance(filter_date, datetime)
    ):
        lookups = {f"x__{filter_type.exact_date_lookup}": filter_date}
    else:
        try:
            lower_bound, upper_bound = DATE_FILTER_OPERATOR_BOUNDS[operator](
                filter_date
            )
        except OverflowError:
            # A day so far ahead no row's date can be in its range.
            return NO_ROWS
        lookups = filter_type.get_filter_query_dict(
            "x", lower_bound, upper_bound, timezone
        )

    conditions = []
    for lookup, bound in lookups.items():
        sql_operator = _LOOKUP_OPERATORS[lookup.split("__")[-1]]
        if include_time and not isinstance(bound, datetime):
            # A day is compared with the day of the moment in the timezone.
            if column.oid in TIMESTAMPTZ_OIDS:
                column_sql = (
                    f"(({column.sql}) AT TIME ZONE {values.add(str(timezone))})::date"
                )
            else:
                column_sql = f"({column.sql})::date"
        elif column.oid in DATETIME_OIDS and column.oid not in TIMESTAMPTZ_OIDS:
            # A moment without a timezone is compared with the local time.
            bound = bound.astimezone(timezone).replace(tzinfo=None)
            column_sql = column.sql
        else:
            column_sql = column.sql
        conditions.append(f"{column_sql} {sql_operator} {values.add(bound)}")
    return " AND ".join(conditions)


def _day_of_month_condition(
    filter_type, column: RefinableColumn, value: str, values: _Values
) -> Optional[str]:
    include_time = column.oid in DATETIME_OIDS
    try:
        timezone, filter_value = filter_type.split_timezone_and_filter_value(
            _FakeField(include_time), value
        )
        if filter_type.is_empty_filter(filter_value):
            return None
        day_of_month = int(filter_value)
        if day_of_month < 1 or day_of_month > 31:
            raise ValueError(filter_value)
    except (ValueError, zoneinfo.ZoneInfoNotFoundError):
        return NO_ROWS

    column_sql = column.sql
    if column.oid in TIMESTAMPTZ_OIDS:
        column_sql = f"({column.sql}) AT TIME ZONE {values.add(str(timezone))}"
    return f"EXTRACT(DAY FROM {column_sql}) = {values.add(day_of_month)}"


def _number_comparison(sql_operator: str) -> Callable:
    def condition(column: RefinableColumn, value: str, values: _Values):
        number = _parse_number(value)
        if number is None:
            return None
        return f"{column.sql} {sql_operator} {values.add(number)}"

    return condition


def _equal(column: RefinableColumn, value: str, values: _Values) -> Optional[str]:
    if column.kind == NUMBER:
        return _number_comparison("=")(column, value, values)
    if value == "":
        return None
    return f"{column.text_sql} = {values.add(value)}"


def _like(prefix: str, suffix: str) -> Callable:
    def condition(column: RefinableColumn, value: str, values: _Values):
        if value == "":
            return None
        pattern = values.add(prefix + _escape_like(value) + suffix)
        return f"{column.text_sql} ILIKE {pattern}"

    return condition


def _contains_word(column: RefinableColumn, value: str, values: _Values):
    if value == "":
        return None
    pattern = values.add(r"\m" + _escape_regex(value) + r"\M")
    return f"{column.text_sql} ~* {pattern}"


def _length_is_lower_than(column: RefinableColumn, value: str, values: _Values):
    if value in ("", "0"):
        return None
    length = int(value)
    return f"char_length({column.text_sql}) < {values.add(length)}"


def _is_even_and_whole(column: RefinableColumn, value: str, values: _Values):
    # A real or a double precision has no MOD, a numeric has.
    return f"MOD(({column.sql})::numeric, 2) = 0"


def _boolean(column: RefinableColumn, value: str, values: _Values):
    if value != "" and BooleanFieldType().parse_filter_value(None, None, value):
        return f"{column.sql} IS TRUE"
    # As on a Baserow table, where a boolean is never empty, no value is false.
    return f"{column.sql} IS NOT TRUE"


def _empty(column: RefinableColumn, value: str, values: _Values):
    if column.kind == TEXT:
        return f"({column.sql} IS NULL OR {column.text_sql} = '')"
    return f"{column.sql} IS NULL"


# How each filter type the visitor can pick for a column, by kind, is written.
# A negated type, like `not_equal`, uses the condition of the type it negates.
_CONDITIONS: Dict[str, Callable] = {
    "equal": _equal,
    "contains": _like("%", "%"),
    "contains_word": _contains_word,
    "starts_with": _like("", "%"),
    "length_is_lower_than": _length_is_lower_than,
    "higher_than": _number_comparison(">"),
    "higher_than_or_equal": _number_comparison(">="),
    "lower_than": _number_comparison("<"),
    "lower_than_or_equal": _number_comparison("<="),
    "is_even_and_whole": _is_even_and_whole,
    "boolean": _boolean,
    "empty": _empty,
}
_NEGATIONS = {
    "not_equal": "equal",
    "contains_not": "contains",
    "doesnt_contain_word": "contains_word",
    "not_empty": "empty",
    "date_is_not": "date_is",
}
_DATE_TYPES = {
    "date_is",
    "date_is_before",
    "date_is_on_or_before",
    "date_is_after",
    "date_is_on_or_after",
    "date_is_within",
}

# The filter types a column of each kind can be filtered with, the ones the
# visitor can pick for the Baserow field it's described as.
FILTER_TYPES_BY_KIND = {
    TEXT: {
        "equal",
        "not_equal",
        "contains",
        "contains_not",
        "contains_word",
        "doesnt_contain_word",
        "starts_with",
        "length_is_lower_than",
        "empty",
        "not_empty",
    },
    NUMBER: {
        "equal",
        "not_equal",
        "contains",
        "contains_not",
        "starts_with",
        "higher_than",
        "higher_than_or_equal",
        "lower_than",
        "lower_than_or_equal",
        "is_even_and_whole",
        "empty",
        "not_empty",
    },
    BOOLEAN: {"boolean", "empty", "not_empty"},
    DATE: {
        *_DATE_TYPES,
        "date_is_not",
        "date_equals_day_of_month",
        "contains",
        "contains_not",
        "empty",
        "not_empty",
    },
}


def _filter_condition(
    column: RefinableColumn, filter_type_name: str, value: str, values: _Values
) -> Optional[str]:
    """
    :return: The SQL condition of one filter, or None when it doesn't filter, like
        a filter with no value.
    """

    if filter_type_name not in FILTER_TYPES_BY_KIND[column.kind]:
        raise ServiceFilterPropertyDoesNotExist(
            f'The column "{column.name}" can\'t be filtered with {filter_type_name}.'
        )
    filter_type = view_filter_type_registry.get(filter_type_name)
    negated = isinstance(filter_type, NotViewFilterTypeMixin)
    name = _NEGATIONS.get(filter_type_name, filter_type_name)
    value = value.strip()

    try:
        if name in _DATE_TYPES:
            condition = _date_condition(
                view_filter_type_registry.get(name), column, value, values
            )
        elif name == "date_equals_day_of_month":
            condition = _day_of_month_condition(filter_type, column, value, values)
        else:
            condition = _CONDITIONS[name](column, value, values)
    except ValueError:
        condition = NO_ROWS

    if not negated:
        return condition
    # As on a Baserow table, a value a negated filter can't use doesn't filter,
    # and the rows without a value are kept.
    if condition in (None, NO_ROWS):
        return None
    return f"({condition}) IS NOT TRUE"


def _group_condition(
    group: Dict, columns: Dict[int, RefinableColumn], values: _Values
) -> Optional[str]:
    conditions = []
    for item in group.get("filters", []):
        condition = _filter_condition(
            columns[item["field"]], item["type"], item.get("value") or "", values
        )
        if condition is not None:
            conditions.append(f"({condition})")
    for sub_group in group.get("groups", []):
        condition = _group_condition(sub_group, columns, values)
        if condition is not None:
            conditions.append(f"({condition})")
    if not conditions:
        return None
    separator = " OR " if group.get("filter_type", "AND").upper() == "OR" else " AND "
    return separator.join(conditions)


def _field_ids(group: Dict) -> List[Any]:
    ids = [item["field"] for item in group.get("filters", [])]
    for sub_group in group.get("groups", []):
        ids.extend(_field_ids(sub_group))
    return ids


class _Columns:
    def __init__(self, columns: List[Dict[str, Any]]):
        self.by_id: Dict[int, RefinableColumn] = {}
        for index, column in enumerate(columns):
            kind = column_kind(column.get("oid"))
            if kind is not None:
                self.by_id[column_field_id(index)] = RefinableColumn(
                    column["name"], column.get("oid"), kind
                )
        self.by_name = {column.name: column for column in self.by_id.values()}


def _filters(
    columns: _Columns, dispatch_context: DispatchContext, values: _Values
) -> Optional[str]:
    serialized = dispatch_context.filters()
    if not serialized:
        return None
    try:
        data = AdHocFilters.deserialize_dispatch_filters(serialized)
        if not isinstance(data, dict):
            raise FiltersParamValidationException("Filters must be an object.")
        group = validate_api_grouped_filters(data, deserialize_filters=False)
    except FiltersParamValidationException as e:
        raise ServiceFilterPropertyDoesNotExist(str(e)) from e

    field_ids = _field_ids(group)
    unknown = [field_id for field_id in field_ids if field_id not in columns.by_id]
    if unknown:
        raise ServiceFilterPropertyDoesNotExist(
            f"The query has no column to filter with the id {unknown[0]}."
        )
    dispatch_context.validate_filter_search_sort_fields(
        list({columns.by_id[field_id].name for field_id in field_ids}),
        ServiceAdhocRefinements.FILTER,
    )
    return _group_condition(group, columns.by_id, values)


def _parse_sortings(columns: _Columns, order_by: str) -> List[Tuple[str, bool]]:
    """
    :return: The column and whether it's in descending order, of each sorting.
    """

    sortings = []
    for item in order_by.split(","):
        item = item.strip()
        descending = item.startswith("-")
        key = item.lstrip("-")
        field_id = key.removeprefix("field_")
        if not key.startswith("field_") or not field_id.isdigit():
            raise ServiceSortPropertyDoesNotExist(f"{item} isn't a column to sort by.")
        column = columns.by_id.get(int(field_id))
        if column is None:
            raise ServiceSortPropertyDoesNotExist(
                f"The query has no column to sort with the id {field_id}."
            )
        sortings.append((column, descending))
    return sortings


def _order_by(columns: _Columns, dispatch_context: DispatchContext) -> str:
    order_by = dispatch_context.sortings()
    if not order_by:
        return ""
    sortings = _parse_sortings(columns, order_by)
    dispatch_context.validate_filter_search_sort_fields(
        list({column.name for column, _ in sortings}),
        ServiceAdhocRefinements.SORT,
    )
    return ", ".join(
        f"{column.sql} {'DESC NULLS LAST' if descending else 'ASC NULLS FIRST'}"
        for column, descending in sortings
    )


def _search(
    columns: _Columns, dispatch_context: DispatchContext, values: _Values
) -> Optional[str]:
    search_query = (dispatch_context.search_query() or "").replace("\x00", "")
    if not search_query:
        return None
    searchable = [
        columns.by_name[name]
        for name in dispatch_context.searchable_fields()
        if name in columns.by_name and columns.by_name[name].kind in (TEXT, NUMBER)
    ]
    if not searchable:
        # As on a Baserow table, a search in no column finds nothing.
        return NO_ROWS
    pattern = values.add("%" + _escape_like(search_query) + "%")
    return " OR ".join(f"{column.text_sql} ILIKE {pattern}" for column in searchable)


def adhoc_refinements(
    service, columns: List[Dict[str, Any]], dispatch_context: DispatchContext
) -> AdhocRefinements:
    """
    :param service: The service being dispatched.
    :param columns: The columns of its query.
    :param dispatch_context: The context of the dispatch, with the refinements of
        the visitor.
    :raises ServiceFilterPropertyDoesNotExist: When a filter is malformed or is on
        a column that can't be filtered with it.
    :raises ServiceSortPropertyDoesNotExist: When a sorting is on a column that
        can't be sorted.
    :raises DataSourceRefinementForbidden: When the element doesn't allow a
        refinement on a column.
    :return: The SQL of the refinements that apply to the dispatch.
    """

    if not dispatch_context.is_adhoc_refinable(service):
        return AdhocRefinements()

    refinable = _Columns(columns)
    values = _Values()
    conditions = []
    # The element is only read when the request refines the rows: a dispatch
    # without refinements, like a page's data sources, has no element.
    if (
        dispatch_context.filters() is not None
        and dispatch_context.is_publicly_filterable
    ):
        condition = _filters(refinable, dispatch_context, values)
        if condition is not None:
            conditions.append(f"({condition})")
    if (
        dispatch_context.search_query() is not None
        and dispatch_context.is_publicly_searchable
    ):
        condition = _search(refinable, dispatch_context, values)
        if condition is not None:
            conditions.append(f"({condition})")
    order_by = ""
    if dispatch_context.sortings() and dispatch_context.is_publicly_sortable:
        order_by = _order_by(refinable, dispatch_context)

    return AdhocRefinements(
        where=" AND ".join(conditions), order_by=order_by, values=values.values
    )
