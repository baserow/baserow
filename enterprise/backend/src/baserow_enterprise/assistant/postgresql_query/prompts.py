import json
from typing import Any

from baserow.contrib.integrations.local_baserow.service_filters.registries import (
    ServiceTargetContext,
)


def _format_context(context: ServiceTargetContext, rules: list[str]) -> str:
    lines = [f"## Where the query is used\n\n{context.description}"]
    if rules:
        lines.append("\n".join(f"- {rule}" for rule in rules))
    return "\n\n".join(lines)


POSTGRESQL_QUERY_AGENT_INSTRUCTIONS = """\
You write the SQL query of a Baserow object running one, e.g. a data source of an
application or a node of a workflow. The query runs against the user's PostgreSQL
database, read-only. You receive where the query is used, the structure of a table
and of the tables its foreign keys point to, and a request in the user's words. You
answer with the query, the values it uses and whether it returns a list of rows.

## The query

- One SELECT statement, PostgreSQL dialect. Never write, lock or change anything.
- Only read the tables and columns listed below. Never guess a table or a column.
- Name each returned column once. Use AS when two columns would share a name.
- Follow the rules listed under "Where the query is used".
- Quote names with double quotes when they need it, e.g. uppercase letters or spaces.
- When the table isn't in the public schema, write its schema too, e.g. sales.orders.

## Values

Never write a value that changes from one visit to the next into the query. Write
it as a named value instead, `:name`, e.g. `WHERE id = :customer_id`, and give its
formula in `parameters`. A formula reads data with get('<path>'), e.g.
get('page_parameter.id') in an application. Fixed values from the request, like a
status or a number, can be written in the query as they are.

- Each `:name` in the query has exactly one entry in `parameters`, and each entry is
  used in the query.
- A name starts with a letter or an underscore, and only holds letters, digits and
  underscores.
- Never put a `:name` inside quotes. To search text, write
  `col ILIKE '%' || :search || '%'`.
- Only read the data listed under "Available data for formulas".

## A list or one row

- `returns_list` is true when the request is about several rows, e.g. "all",
  "latest", "orders of this customer". It's false when it's about one row.
- When the table has a primary key, return it as a column named `id`, e.g.
  `SELECT c.customer_id AS id, ...`, unless a column is already named `id`.

## Summary

One short sentence in the language of the request saying what the query returns,
e.g. "Lists the orders of the customer, newest first."

When the request can't be done with the listed tables, still answer with the
closest useful query and say what's missing in the summary.
"""

POSTGRESQL_QUERY_IDEAS_AGENT_INSTRUCTIONS = """\
You suggest what the SQL query of a Baserow object, e.g. a data source of an
application or a node of a workflow, could return from the user's PostgreSQL
database, before the user writes a request. You receive where the query is used, the
structure of a table and of the tables its foreign keys point to, and the data its
formulas can read. The user picks one of your ideas,
and its request is sent as is to write the SQL query.

## Good ideas

- Each returns rows of the first table, maybe with columns of the tables it points
  to. Never suggest rows of another table.
- Follow what makes a good idea listed under "Where the query is used".
- Ideas reading data come first, then ideas reading no data, e.g. the newest rows.
  Never repeat an idea.
- Only use the listed tables, columns and data. Never guess one.

## Each idea

- `title`: 2 to 5 words, in sentence case, e.g. "Orders of this customer".
- `request`: one sentence as the user would type it, naming the rows, the columns
  and the data it reads, e.g. "The orders whose customer_id is the page parameter
  id, newest placed_at first". Never write SQL.
- `uses`: the path of each piece of data the request reads, as in get('<path>'),
  e.g. "page_parameter.id" or "user.email". Empty when it reads none.
- Keep the request short: name the columns that matter to the idea, not every
  column, and never a LIMIT.
"""


def format_postgresql_query_ideas_prompt(
    *,
    context: ServiceTargetContext,
    tables: list[dict[str, Any]],
    formula_data: dict[str, Any] | None,
) -> str:
    """
    Builds the prompt describing where the query is used, the tables and the data
    formulas read.

    :param context: Where the query is used, e.g. the page of a data source.
    :param tables: The table the ideas are about, then the tables its foreign keys
        point to, see `describe_table_and_related`.
    :param formula_data: Example data and metadata formulas can read, if any.
    :return: The prompt.
    """

    sections = [
        _format_context(context, context.ideas_rules),
        (
            "## Tables\n\nThe first table is the one the ideas are about. The "
            "others are the tables its foreign keys point to.\n\n"
            f"{json.dumps(tables, default=str)}"
        ),
        "## Available data for formulas",
        json.dumps(formula_data, default=str) if formula_data else "None.",
    ]
    return "\n\n".join(sections)


def format_postgresql_query_prompt(
    *,
    context: ServiceTargetContext,
    tables: list[dict[str, Any]],
    formula_data_description: str,
    formula_data: dict[str, Any] | None,
    request: str,
) -> str:
    """
    Builds the prompt describing the tables and the request.

    :param context: Where the query is used, e.g. the page of a data source.
    :param tables: The table the query reads first, then the tables its foreign
        keys point to, see `describe_table_and_related`.
    :param formula_data_description: Which data formulas can read.
    :param formula_data: Example data and metadata formulas can read, if any.
    :param request: The user's request.
    :return: The prompt.
    """

    sections = [
        _format_context(context, context.query_rules),
        (
            "## Tables\n\nThe first table is the one the request is about. The "
            "others are the tables its foreign keys point to.\n\n"
            f"{json.dumps(tables, default=str)}"
        ),
        f"## Available data for formulas\n\n{formula_data_description}",
    ]
    if formula_data:
        sections.append(json.dumps(formula_data, default=str))
    sections.append(f"## Request\n\n{request}")
    return "\n\n".join(sections)
