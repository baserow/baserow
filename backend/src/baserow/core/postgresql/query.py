"""
Read-only SQL queries written by users and run against a PostgreSQL database they
connected, like the query of a PostgreSQL data source.

A query is parsed and only accepted when it is a single read: one SELECT, set
operation or subquery, without anything in it that writes or locks. What is run is
the SQL regenerated from the parsed query, never the text the user wrote, so text
that the parser and PostgreSQL would read differently can't sneak in a second
statement. The regenerated SQL is checked the same way before it's used: it must
parse to one read, and be written exactly as that read is. It's run in a read-only
transaction as well, see `start_read_only`.
"""

import re
import secrets
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple
from uuid import UUID

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError

if TYPE_CHECKING:
    from baserow.core.postgresql.connection import PostgreSQLConnectionConfig

# The name a parameter may have, as `:name` in the query.
PARAMETER_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")

# Expressions which write, lock, or which sqlglot couldn't understand. None of them
# may appear anywhere in a query, also not in a CTE.
FORBIDDEN_EXPRESSIONS = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Into,
    exp.Lock,
    exp.Command,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.TruncateTable,
    exp.Copy,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Set,
)


class InvalidQuery(Exception):
    """
    Raised when a query can't be run. The message is safe to show to the user who
    wrote it.
    """


@dataclass(frozen=True)
class ValidatedQuery:
    sql: str
    """
    The regenerated query, to be run with psycopg and a dict of values: each `%`
    is escaped, and the parameter `name` is the placeholder `%(p_name)s`.
    """

    parameter_names: Tuple[str, ...]
    """The names of the parameters the query uses, in the order they first occur."""


def _parse(query: str) -> exp.Expression:
    if not (query or "").strip():
        raise InvalidQuery("The query is empty.")

    try:
        statements = [
            statement
            for statement in sqlglot.parse(query, read="postgres")
            if statement is not None
        ]
    except ParseError as e:
        error = e.errors[0] if e.errors else {}
        if error.get("line"):
            raise InvalidQuery(
                f"The query is not valid SQL at line {error['line']}, column "
                f"{error['col']}: {error.get('description', 'syntax error')}."
            ) from e
        raise InvalidQuery("The query is not valid SQL.") from e
    except TokenError as e:
        raise InvalidQuery("The query is not valid SQL.") from e

    if not statements:
        raise InvalidQuery("The query is empty.")
    if len(statements) > 1:
        raise InvalidQuery("The query can only contain one statement.")

    return statements[0]


def _check_only_reads(statement: exp.Expression) -> None:
    """
    :raises InvalidQuery: When the statement isn't a read, or uses a parameter
        other than `:name`.
    """

    if not isinstance(statement, exp.Query):
        raise InvalidQuery("Only SELECT queries are allowed.")

    for node in statement.walk():
        if isinstance(node, FORBIDDEN_EXPRESSIONS):
            raise InvalidQuery(
                "Only SELECT queries are allowed: the query can't write, lock rows "
                "or create anything."
            )
        if isinstance(node, exp.Parameter) or (
            isinstance(node, exp.Placeholder) and not isinstance(node.this, str)
        ):
            raise InvalidQuery(
                "Parameters must be written as :name, for example WHERE id = :order_id."
            )


def _generate(statement: exp.Expression) -> str:
    # Comments are left out: they have no effect, and are text the server would
    # read differently if the parser got them wrong.
    return statement.sql(dialect="postgres", comments=False)


def _check_generated(sql: str) -> None:
    """
    Checks the SQL that was generated for a query, as that text is what PostgreSQL
    reads. It must itself parse to one read, and be written exactly as that read
    is, so all of it is what the parser understood.

    :param sql: The generated SQL, before its parameters are made placeholders.
    :raises InvalidQuery: When the generated SQL isn't one read written that way.
    """

    try:
        statement = _parse(sql)
        _check_only_reads(statement)
        is_one_read = _generate(statement) == sql
    except InvalidQuery:
        is_one_read = False

    if not is_one_read:
        raise InvalidQuery(
            "The query can't be run as it's written. Only a single SELECT is allowed."
        )


def validate_select(query: str) -> ValidatedQuery:
    """
    Checks the query only reads, and regenerates it for psycopg.

    :param query: The SQL the user wrote.
    :raises InvalidQuery: When the query isn't a single statement that only
        reads, or uses a parameter other than `:name`.
    :return: The query to run, and the names of the parameters it uses.
    """

    statement = _parse(query)
    _check_only_reads(statement)

    # Every `%` the regenerated SQL holds must be escaped for psycopg, and only
    # the placeholders put in by Baserow may remain. Each parameter is first
    # replaced with a marker nobody can guess, so a `%(name)s` written in a
    # string of the query stays text.
    marker = f"baserow_parameter_{secrets.token_hex(16)}_"
    parameter_names: List[str] = []

    def replace_placeholder(node):
        if isinstance(node, exp.Placeholder) and isinstance(node.this, str):
            name = node.this
            if not PARAMETER_NAME_PATTERN.match(name):
                raise InvalidQuery(f'The parameter name ":{name}" is not valid.')
            if name not in parameter_names:
                parameter_names.append(name)
            return exp.Var(this=f"{marker}{name}")
        return node

    sql = _generate(statement.transform(replace_placeholder))
    _check_generated(sql)
    sql = sql.replace("%", "%%")
    sql = re.sub(
        rf"{marker}([A-Za-z0-9_]+)",
        lambda match: f"%(p_{match.group(1)})s",
        sql,
    )

    return ValidatedQuery(sql=sql, parameter_names=tuple(parameter_names))


# A `:name` placeholder in the text of a query, wherever it is: also inside
# quotes or a comment, where it isn't one.
_PLACEHOLDER_TEXT_PATTERN = re.compile(r"(?<!:):([A-Za-z_][A-Za-z0-9_]*)")


def check_parameters_bound(query: str, validated: ValidatedQuery, names) -> None:
    """
    Checks each of the parameters the query's text holds is a value of the query.
    One inside quotes, a quoted name or a comment would be text, so the value
    wouldn't be used.

    :param query: The SQL the user wrote.
    :param validated: The query, validated by `validate_select`.
    :param names: The names of the query's parameters.
    :raises InvalidQuery: When a parameter is in the text but isn't a value.
    """

    names = set(names)
    bound = set(validated.parameter_names)
    for match in _PLACEHOLDER_TEXT_PATTERN.finditer(query or ""):
        name = match.group(1)
        if name in names and name not in bound:
            raise InvalidQuery(
                "A value can't be inside quotes or a comment. To find text "
                "containing it, write '%' || value || '%' instead."
            )


def parameter_values(
    validated: ValidatedQuery, values: Dict[str, Any]
) -> Dict[str, Any]:
    """
    :param validated: The query the values are for.
    :param values: The value of each parameter, by name.
    :raises InvalidQuery: When the query uses a parameter that has no value.
    :return: The values as psycopg expects them for the validated SQL.
    """

    missing = [name for name in validated.parameter_names if name not in values]
    if missing:
        raise InvalidQuery(f'The parameter ":{missing[0]}" has no value.')
    return {f"p_{name}": values[name] for name in validated.parameter_names}


# The column `wrap` adds with the place of each row among all the query's rows.
POSITION_COLUMN = "__baserow_position"


def wrap(validated: ValidatedQuery, where: str = "", order_by: str = "") -> str:
    """
    Returns SQL selecting a range of the query's rows, with the `limit` and
    `offset` placeholders, and the place of each row among all of them, from 0,
    in the `POSITION_COLUMN` column. `where` filters the rows and `order_by`
    sorts them, both written against the alias `baserow_query`. The rows keep the
    query's order otherwise.

    Without `order_by` the rows aren't sorted again: the position is numbered in
    the order the query returns its rows, and sorting by it would make PostgreSQL
    read every row before returning the first ones.
    """

    # The query was parsed and written again by `validate_select`, so it's
    # one read, and `where` and `order_by` are Baserow's own. Values are all
    # bound.
    condition = f" WHERE {where}" if where else ""
    ordering = f" ORDER BY {order_by}, {POSITION_COLUMN}" if order_by else ""
    return (
        f"SELECT * FROM (SELECT *, row_number() OVER () - 1 AS {POSITION_COLUMN} "  # noqa: S608
        f"FROM ({validated.sql}) AS baserow_source) AS baserow_query{condition}"
        f"{ordering} LIMIT %(limit)s OFFSET %(offset)s"
    )


# The type of the JSON value each PostgreSQL type, by OID, becomes. A type that
# isn't listed becomes its text.
INTEGER_OIDS = {20, 21, 23, 26}
NUMBER_OIDS = {700, 701}
BOOLEAN_OIDS = {16}
JSON_OIDS = {114, 3802}
DATE_OIDS = {1082}
DATETIME_OIDS = {1114, 1184}
TIMESTAMPTZ_OIDS = {1184}
# A numeric becomes its text, to keep its precision, yet is still a number.
NUMERIC_OIDS = {1700}
ARRAY_ITEM_OIDS = {
    1000: 16,
    1005: 21,
    1007: 23,
    1016: 20,
    1021: 700,
    1022: 701,
    1009: 25,
    1015: 1043,
    1014: 1042,
    1231: 1700,
    2951: 2950,
    1182: 1082,
    1115: 1114,
    1185: 1184,
    199: 114,
    3807: 3802,
}


def is_array_oid(oid: Optional[int]) -> bool:
    return oid in ARRAY_ITEM_OIDS


def json_schema_for_oid(oid: Optional[int]) -> Dict[str, Any]:
    """
    :param oid: The OID of a column's PostgreSQL type.
    :return: The JSON schema of the values of the column, after `to_json_value`.
    """

    if oid in INTEGER_OIDS:
        return {"type": "integer"}
    if oid in NUMBER_OIDS:
        return {"type": "number"}
    if oid in BOOLEAN_OIDS:
        return {"type": "boolean"}
    if oid in JSON_OIDS:
        return {}
    if oid in DATE_OIDS:
        return {"type": "string", "format": "date"}
    if oid in DATETIME_OIDS:
        return {"type": "string", "format": "date-time"}
    if oid in ARRAY_ITEM_OIDS:
        return {"type": "array", "items": json_schema_for_oid(ARRAY_ITEM_OIDS[oid])}
    return {"type": "string"}


def to_json_value(value: Any) -> Any:
    """
    Converts a value psycopg read from a column to a JSON value, keeping the
    precision of a numeric as text.
    """

    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (Decimal, UUID, timedelta)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [to_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): to_json_value(item) for key, item in value.items()}
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "\\x" + bytes(value).hex()
    return str(value)


def describe(cursor, validated: ValidatedQuery) -> List[Dict[str, Any]]:
    """
    Returns the columns the query's rows have, without reading any row. Every
    parameter is null meanwhile.

    :raises InvalidQuery: When two columns have the same name, which can't both
        be a property of a row, or a column has the name of the position `wrap`
        adds.
    :return: The name and type OID of each column.
    """

    values = {f"p_{name}": None for name in validated.parameter_names}
    # The query alone, as the position `wrap` adds may clash with a column.
    cursor.execute(
        f"SELECT * FROM ({validated.sql}) AS baserow_query LIMIT 0",  # noqa: S608
        values,
    )
    columns = [
        {"name": column.name, "oid": column.type_code} for column in cursor.description
    ]

    seen = set()
    for column in columns:
        if column["name"] == POSITION_COLUMN:
            raise InvalidQuery(
                f'The column name "{POSITION_COLUMN}" is reserved. Rename the '
                "column, for example with AS."
            )
        if column["name"] in seen:
            raise InvalidQuery(
                f'The column "{column["name"]}" occurs more than once. Give each '
                "column its own name, for example with AS."
            )
        seen.add(column["name"])

    return columns


def fetch_rows(
    cursor,
    validated: ValidatedQuery,
    values: Dict[str, Any],
    limit: int,
    offset: int = 0,
    where: str = "",
    where_values: Optional[Dict[str, Any]] = None,
    order_by: str = "",
) -> List[Dict[str, Any]]:
    """
    Runs the query and returns a range of its rows as JSON objects.

    :param cursor: A cursor in a read-only transaction, see `start_read_only`.
    :param validated: The query.
    :param values: The value of each parameter, by name.
    :param limit: The most rows to return.
    :param offset: How many rows to skip.
    :param where: A condition on the rows, see `wrap`.
    :param where_values: The values of the placeholders in `where`.
    :param order_by: How to sort the rows, see `wrap`.
    :return: The rows, each with its place among all the query's rows in the
        `POSITION_COLUMN` key.
    """

    cursor.execute(
        wrap(validated, where, order_by),
        {
            **parameter_values(validated, values),
            **(where_values or {}),
            "limit": limit,
            "offset": offset,
        },
    )
    names = [column.name for column in cursor.description]
    return [
        {name: to_json_value(value) for name, value in zip(names, row)}
        for row in cursor.fetchall()
    ]


def start_read_only(cursor):
    """
    Makes the transaction of the cursor read-only, so PostgreSQL refuses any
    write in it, also one a function in the query makes. Must run before the
    user's query.
    """

    cursor.execute("SET TRANSACTION READ ONLY")


def has_order_by(query: str) -> bool:
    """
    :return: Whether the query orders its rows, so the same row keeps its place
        from one page to the next.
    :raises InvalidQuery: When it can't be parsed.
    """

    statement = _parse(query)
    # A query written in parentheses orders its rows inside them.
    while isinstance(statement, (exp.Paren, exp.Subquery)) and not statement.args.get(
        "order"
    ):
        statement = statement.this
    return statement.args.get("order") is not None


def check_query(
    config: "PostgreSQLConnectionConfig", query: str, statement_timeout: int
) -> List[Dict[str, Any]]:
    """
    Checks a query against a database: it must be a single read-only query that
    PostgreSQL can run. It runs in a read-only transaction without reading a row,
    every value null.

    :param config: The database to check it against.
    :param query: The query, with `:name` values.
    :param statement_timeout: The statement timeout in seconds.
    :raises InvalidQuery: When it isn't a single read-only query.
    :raises PostgreSQLQueryError: When PostgreSQL refuses it, with its message.
    :raises PostgreSQLConnectionError: When the database can't be reached.
    :return: The columns the query returns, see `describe`.
    """

    from baserow.core.postgresql.connection import postgresql_cursor

    validated = validate_select(query)
    with postgresql_cursor(config, statement_timeout=statement_timeout) as cursor:
        start_read_only(cursor)
        return describe(cursor, validated)
