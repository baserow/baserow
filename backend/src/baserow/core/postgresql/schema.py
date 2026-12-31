"""
Reads the structure of a PostgreSQL database: its tables, and the columns, primary
key and foreign keys of a table. Only what the connected role may read is listed,
and no row is ever read.
"""

from typing import Any, Dict, List, Tuple

# The tables, views, materialized views, partitioned and foreign tables.
_RELATION_KINDS = ("r", "v", "m", "p", "f")

# The most tables listed, so a huge database doesn't make a huge answer.
MAX_LISTED_TABLES = 1000
DEFAULT_SCHEMA = "public"


class TableNotFound(Exception):
    """The table doesn't exist, or the connected role can't read it."""

    def __init__(self, name: str):
        super().__init__(f"The table \"{name}\" doesn't exist, or can't be read.")
        self.name = name


def _quote_name_part(part: str) -> str:
    """
    Quotes a schema or table name the way PostgreSQL does, but only when it holds
    a `.` or a `"`, so the name can be split again. Other names are left as they
    are.
    """

    if "." in part or '"' in part:
        return '"' + part.replace('"', '""') + '"'
    return part


def _split_name_parts(name: str) -> List[str]:
    """
    Splits a name on the dots outside double quotes, unquoting each part.
    """

    parts, current, quoted, index = [], [], False, 0
    while index < len(name):
        char = name[index]
        if char == '"':
            if quoted and name[index + 1 : index + 2] == '"':
                current.append('"')
                index += 1
            else:
                quoted = not quoted
        elif char == "." and not quoted:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
        index += 1
    parts.append("".join(current))
    return parts


def split_table_name(name: str) -> Tuple[str, str]:
    """
    Splits `schema.table` into its schema and table. A name without a schema is
    in `public`. A part holding a `.` is quoted, like `"my.table"`, see
    `table_name`.

    :param name: The table's name, with or without its schema.
    :return: The schema and the table.
    """

    parts = _split_name_parts(name.strip())
    if len(parts) == 1:
        return DEFAULT_SCHEMA, parts[0]
    return ".".join(parts[:-1]), parts[-1]


def table_name(schema: str, table: str) -> str:
    """
    :return: The table's name as shown to the user: without its schema when it's
        in `public`, and with a part holding a `.` quoted.
    """

    table = _quote_name_part(table)
    return table if schema == DEFAULT_SCHEMA else f"{_quote_name_part(schema)}.{table}"


def list_tables(cursor) -> List[str]:
    """
    Lists the tables the connected role can read, those of `public` first.

    :param cursor: A cursor, preferably in a read-only transaction.
    :return: Their names, see `table_name`.
    """

    cursor.execute(
        """
        SELECT n.nspname, c.relname
        FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind = ANY(%(kinds)s)
          AND NOT c.relispartition
          AND n.nspname NOT IN ('pg_catalog', 'information_schema')
          AND n.nspname NOT LIKE 'pg\\_toast%%'
          AND n.nspname NOT LIKE 'pg\\_temp\\_%%'
          AND has_table_privilege(c.oid, 'SELECT')
        ORDER BY n.nspname <> %(default_schema)s, n.nspname, c.relname
        LIMIT %(limit)s
        """,
        {
            "kinds": list(_RELATION_KINDS),
            "default_schema": DEFAULT_SCHEMA,
            "limit": MAX_LISTED_TABLES,
        },
    )
    return [table_name(schema, table) for schema, table in cursor.fetchall()]


def _column_names(cursor, relation_oid: int, attnums: List[int]) -> List[str]:
    cursor.execute(
        """
        SELECT a.attname
        FROM unnest(%(attnums)s::smallint[]) WITH ORDINALITY AS k(attnum, position)
        JOIN pg_catalog.pg_attribute a
          ON a.attrelid = %(oid)s AND a.attnum = k.attnum
        ORDER BY k.position
        """,
        {"oid": relation_oid, "attnums": attnums},
    )
    return [row[0] for row in cursor.fetchall()]


def describe_table(cursor, name: str) -> Dict[str, Any]:
    """
    Describes a table: its columns with their type and whether they can be null,
    its primary key and the tables its foreign keys point to.

    :param cursor: A cursor, preferably in a read-only transaction.
    :param name: The table, see `split_table_name`.
    :raises TableNotFound: When it doesn't exist or can't be read.
    :return: `name`, `columns` (`name`, `type`, `nullable`), `primary_key` (the
        column names) and `foreign_keys` (`columns`, `table`, `table_columns`).
    """

    schema, table = split_table_name(name)
    cursor.execute(
        """
        SELECT c.oid
        FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = %(schema)s AND c.relname = %(table)s
          AND c.relkind = ANY(%(kinds)s)
          AND n.nspname NOT IN ('pg_catalog', 'information_schema')
          AND n.nspname NOT LIKE 'pg\\_toast%%'
          AND n.nspname NOT LIKE 'pg\\_temp\\_%%'
          AND has_table_privilege(c.oid, 'SELECT')
        """,
        {"schema": schema, "table": table, "kinds": list(_RELATION_KINDS)},
    )
    found = cursor.fetchone()
    if found is None:
        raise TableNotFound(name)
    relation_oid = found[0]

    cursor.execute(
        """
        SELECT a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull
        FROM pg_catalog.pg_attribute a
        WHERE a.attrelid = %(oid)s AND a.attnum > 0 AND NOT a.attisdropped
        ORDER BY a.attnum
        """,
        {"oid": relation_oid},
    )
    columns = [
        {"name": column, "type": column_type, "nullable": nullable}
        for column, column_type, nullable in cursor.fetchall()
    ]

    cursor.execute(
        """
        SELECT i.indkey::smallint[]
        FROM pg_catalog.pg_index i
        WHERE i.indrelid = %(oid)s AND i.indisprimary
        """,
        {"oid": relation_oid},
    )
    primary = cursor.fetchone()
    primary_key = (
        _column_names(cursor, relation_oid, list(primary[0])) if primary else []
    )

    cursor.execute(
        """
        SELECT c.conkey, c.confrelid, c.confkey, fn.nspname, fc.relname
        FROM pg_catalog.pg_constraint c
        JOIN pg_catalog.pg_class fc ON fc.oid = c.confrelid
        JOIN pg_catalog.pg_namespace fn ON fn.oid = fc.relnamespace
        WHERE c.conrelid = %(oid)s AND c.contype = 'f'
        ORDER BY c.conname
        """,
        {"oid": relation_oid},
    )
    foreign_keys = [
        {
            "columns": _column_names(cursor, relation_oid, list(conkey)),
            "table": table_name(foreign_schema, foreign_table),
            "table_columns": _column_names(cursor, foreign_oid, list(confkey)),
        }
        for conkey, foreign_oid, confkey, foreign_schema, foreign_table in (
            cursor.fetchall()
        )
    ]

    return {
        "name": table_name(schema, table),
        "columns": columns,
        "primary_key": primary_key,
        "foreign_keys": foreign_keys,
    }


def describe_table_and_related(
    cursor, name: str, max_tables: int
) -> List[Dict[str, Any]]:
    """
    Describes a table, then the tables its foreign keys point to, one level deep.
    A related table that can't be read is left out.

    :param cursor: A cursor, preferably in a read-only transaction.
    :param name: The table, see `split_table_name`.
    :param max_tables: The most tables described, the table itself included.
    :raises TableNotFound: When the table itself doesn't exist or can't be read.
    :return: The descriptions, see `describe_table`, the table's first.
    """

    described = [describe_table(cursor, name)]
    seen = {described[0]["name"]}
    for foreign_key in described[0]["foreign_keys"]:
        related = foreign_key["table"]
        if related in seen or len(described) >= max_tables:
            continue
        seen.add(related)
        try:
            described.append(describe_table(cursor, related))
        except TableNotFound:
            continue
    return described
