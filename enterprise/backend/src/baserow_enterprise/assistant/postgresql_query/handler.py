from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext as _

from loguru import logger
from pydantic_ai.exceptions import AgentRunError

from baserow.contrib.integrations.postgresql.targets import (
    get_postgresql_query_target,
)
from baserow.core.registries import application_type_registry
from baserow.core.services.exceptions import (
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.tools import ToolContext
from baserow_enterprise.assistant.exceptions import (
    PostgreSQLQueryGenerationFailed,
    PostgreSQLQueryNotSupported,
)

from .agent import PostgreSQLQueryAgentDeps, run_postgresql_query_agent
from .ideas import PostgreSQLQueryIdeasDeps, run_postgresql_query_ideas_agent
from .prompts import (
    format_postgresql_query_ideas_prompt,
    format_postgresql_query_prompt,
)

if TYPE_CHECKING:
    from baserow_enterprise.assistant.model_profiles import (
        ResolvedAssistantModelProfile,
    )


def _formula_data(
    user, target_type, owner, can_read_user: bool
) -> dict[str, Any] | None:
    """
    Example data for what the object's formulas can read, so the agent sees its
    shape, e.g. the page parameters, the user and the earlier data sources of a
    builder data source. The user is left out when nobody can log in.
    """

    examples = application_type_registry.get(
        target_type.application_type
    ).get_formula_examples(user, owner)
    if examples is None:
        return None
    formula_data = {
        "example_data": examples.get_formula_context(),
        "metadata": examples.get_context_metadata(),
    }
    if not can_read_user:
        for key in ("example_data", "metadata"):
            formula_data[key].pop("user", None)
    return formula_data


def _describe_tables(service, table: str) -> list[dict[str, Any]]:
    """
    Describes the table and the tables its foreign keys point to, for the model.
    The related tables are sent without their own foreign keys, so no table
    further away is named.
    """

    tables = service.get_type().describe_table(service, table, with_related=True)
    return tables[:1] + [{**related, "foreign_keys": []} for related in tables[1:]]


def _get_postgresql_query_target(ctx: ToolContext, kind: str, owner_id: int):
    """
    Finds the object whose query Kuma writes, e.g. a builder data source or an
    automation node, once the user may change it.

    :raises ServiceFilterTargetDoesNotExist: When it can't be found in the
        workspace.
    :raises PermissionException: When the user can't change it.
    :raises PostgreSQLQueryNotSupported: When it doesn't run a PostgreSQL query.
    :return: The object's type, the object and its PostgreSQL service.
    """

    try:
        return get_postgresql_query_target(
            ctx.user, kind, owner_id, workspace=ctx.workspace
        )
    except ServiceImproperlyConfiguredDispatchException as exc:
        raise PostgreSQLQueryNotSupported() from exc


def run_postgresql_query_request(
    ctx: ToolContext,
    kind: str,
    owner_id: int,
    table: str,
    instructions: str,
    model_profile: "ResolvedAssistantModelProfile",
) -> dict[str, Any]:
    """
    Writes the PostgreSQL query of an object, e.g. a builder data source or an
    automation node, from a request in the user's words. Only the structure of the table, and of the tables its foreign keys
    point to, is shared with the model, never a row. The query is checked against
    the database before it's returned, and nothing is saved: the editor applies it.

    :param ctx: Who the request runs for, and the workspace the object must
        belong to.
    :param kind: The type of the object, e.g. `builder_data_source`.
    :param owner_id: The id of the object whose query is written.
    :param table: The table the request is about, `schema.table` or `table`.
    :param instructions: What the query must return, in the user's words.
    :param model_profile: The Kuma model profile to run on.
    :raises ServiceFilterTargetDoesNotExist: When the object can't be found.
    :raises PostgreSQLQueryNotSupported: When it doesn't run a PostgreSQL query.
    :raises PermissionException: When the user can't change it.
    :raises TableNotFound: When the table doesn't exist or can't be read.
    :raises PostgreSQLConnectionError: When the database can't be reached.
    :raises PostgreSQLQueryGenerationFailed: When no query passed the checks.
    :return: The query, the formula of each of its values, whether it returns a
        list, and a summary.
    """

    target_type, owner, service = _get_postgresql_query_target(ctx, kind, owner_id)
    service_type = service.get_type()
    context = target_type.get_context(ctx.user, owner)

    tables = _describe_tables(service, table)
    prompt = format_postgresql_query_prompt(
        context=context,
        tables=tables,
        formula_data_description=(
            "The formulas of the values read the same data as filters. "
            f"{target_type.describe_formula_values()}"
        ),
        formula_data=_formula_data(ctx.user, target_type, owner, context.can_read_user),
        request=instructions,
    )

    name = target_type.get_name(owner)
    ctx.update_status(_("Writing the query of %(name)s...") % {"name": name})

    deps = PostgreSQLQueryAgentDeps(
        connection_config=service_type.get_connection_config(service),
        check_formula=target_type.get_formula_check(ctx.user, owner),
        needs_id=bool(tables[0]["primary_key"]),
    )
    try:
        answer = run_postgresql_query_agent(prompt, deps, model_profile)
    except (AgentRunError, TimeoutError) as exc:
        logger.warning("[assistant] PostgreSQL query generation failed: {}", exc)
        raise PostgreSQLQueryGenerationFailed(str(exc)) from exc

    return {
        "query": answer.query,
        "parameters": [
            {"name": value.name, "formula": value.formula}
            for value in answer.parameters
        ],
        "returns_list": answer.returns_list,
        "summary": answer.summary,
    }


def run_postgresql_query_ideas_request(
    ctx: ToolContext,
    kind: str,
    owner_id: int,
    table: str,
    model_profile: "ResolvedAssistantModelProfile",
) -> dict[str, Any]:
    """
    Suggests what the PostgreSQL query of an object could return from a table,
    using the data its formulas can read when it fits, e.g. a page's parameters. Like a request for a
    query, only the structure of the tables is shared with the model, never a row,
    and nothing is saved.

    :param ctx: Who the request runs for, and the workspace the object must
        belong to.
    :param kind: The type of the object, e.g. `builder_data_source`.
    :param owner_id: The id of the object the ideas are for.
    :param table: The table the ideas are about, `schema.table` or `table`.
    :param model_profile: The Kuma model profile to run on.
    :raises ServiceFilterTargetDoesNotExist: When the object can't be found.
    :raises PostgreSQLQueryNotSupported: When it doesn't run a PostgreSQL query.
    :raises PermissionException: When the user can't change it.
    :raises TableNotFound: When the table doesn't exist or can't be read.
    :raises PostgreSQLConnectionError: When the database can't be reached.
    :raises PostgreSQLQueryGenerationFailed: When Kuma couldn't answer.
    :return: The ideas, each a title, the request it writes and the data it reads.
    """

    target_type, owner, service = _get_postgresql_query_target(ctx, kind, owner_id)
    context = target_type.get_context(ctx.user, owner)
    tables = _describe_tables(service, table)

    prompt = format_postgresql_query_ideas_prompt(
        context=context,
        tables=tables,
        formula_data=_formula_data(ctx.user, target_type, owner, context.can_read_user),
    )
    deps = PostgreSQLQueryIdeasDeps(
        check_formula=target_type.get_formula_check(ctx.user, owner),
        can_read_user=context.can_read_user,
    )
    try:
        ideas = run_postgresql_query_ideas_agent(prompt, deps, model_profile)
    except (AgentRunError, TimeoutError) as exc:
        logger.warning("[assistant] PostgreSQL query ideas failed: {}", exc)
        raise PostgreSQLQueryGenerationFailed(str(exc)) from exc

    return {
        "ideas": [
            {"title": idea.title, "request": idea.request, "uses": idea.uses}
            for idea in ideas
        ]
    }
