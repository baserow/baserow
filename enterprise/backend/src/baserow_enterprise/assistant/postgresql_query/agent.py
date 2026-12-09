from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from pydantic import Field
from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.usage import UsageLimits

from baserow.contrib.integrations.postgresql.constants import (
    POSTGRESQL_QUERY_STATEMENT_TIMEOUT,
)
from baserow.core.generative_ai.lifecycle import run_agent_sync_with_model
from baserow.core.postgresql.connection import (
    PostgreSQLConnectionConfig,
    PostgreSQLQueryError,
)
from baserow.core.postgresql.query import (
    InvalidQuery,
    check_parameters_bound,
    check_query,
    has_order_by,
    validate_select,
)
from baserow_enterprise.assistant.types import BaseModel

from .prompts import POSTGRESQL_QUERY_AGENT_INSTRUCTIONS

if TYPE_CHECKING:
    from baserow_enterprise.assistant.model_profiles import (
        ResolvedAssistantModelProfile,
    )

# Each rejected answer costs a retry, so allow a few rounds of feedback.
POSTGRESQL_QUERY_AGENT_RETRIES = 3
POSTGRESQL_QUERY_AGENT_REQUEST_LIMIT = 8
POSTGRESQL_QUERY_AGENT_TIMEOUT_SECONDS = 90


class PostgreSQLQueryValue(BaseModel):
    name: str = Field(description="The name of the value, as `:name` in the query.")
    formula: str = Field(
        description="The formula computing the value, e.g. get('page_parameter.id')."
    )


class PostgreSQLQueryAnswer(BaseModel):
    """The agent's answer to a request for a query."""

    query: str = Field(description="The SELECT query, with `:name` values.")
    parameters: list[PostgreSQLQueryValue] = Field(
        default_factory=list,
        description="The formula of each `:name` value of the query.",
    )
    returns_list: bool = Field(
        description="Whether the query returns a list of rows instead of one row."
    )
    summary: str = Field(
        description=(
            "One short sentence for the user saying what the query returns, written "
            "in the language of the request."
        )
    )


@dataclass
class PostgreSQLQueryAgentDeps:
    connection_config: PostgreSQLConnectionConfig
    """The database the query is checked against."""

    check_formula: Callable[[str], str | None]
    """Returns why a formula can't be used by the data source, or None."""

    needs_id: bool
    """Whether a list must return an `id` column: the table has a primary key."""


postgresql_query_agent: Agent[PostgreSQLQueryAgentDeps, PostgreSQLQueryAnswer] = Agent(
    deps_type=PostgreSQLQueryAgentDeps,
    output_type=PostgreSQLQueryAnswer,
    instructions=POSTGRESQL_QUERY_AGENT_INSTRUCTIONS,
    name="postgresql_query_agent",
    retries=POSTGRESQL_QUERY_AGENT_RETRIES,
)


def find_problems(
    deps: PostgreSQLQueryAgentDeps, answer: PostgreSQLQueryAnswer
) -> list[str]:
    """
    Checks an answer the way the data source would use it: the query must be a
    single read-only query, each of its values must have one valid formula, a list
    must be ordered and have an `id`, and PostgreSQL must accept the query. The
    query runs without reading a row, in a read-only transaction.

    :param deps: The database and how to check a formula.
    :param answer: The candidate answer.
    :raises PostgreSQLConnectionError: When the database can't be reached, which
        a new answer wouldn't fix.
    :return: Every problem found, empty when the answer can be used.
    """

    try:
        validated = validate_select(answer.query)
    except InvalidQuery as exc:
        return [str(exc)]

    problems = []
    names = [value.name for value in answer.parameters]
    for name in sorted({name for name in names if names.count(name) > 1}):
        problems.append(f"The value '{name}' is in `parameters` more than once.")
    for name in validated.parameter_names:
        if name not in names:
            problems.append(f"The query uses :{name}, which has no formula.")
    for name in sorted(set(names) - set(validated.parameter_names)):
        problems.append(f"The value '{name}' isn't used by the query. Remove it.")
    for value in answer.parameters:
        if not value.formula.strip():
            problems.append(f"The formula of '{value.name}' is empty.")
        elif error := deps.check_formula(value.formula):
            problems.append(f"The formula of '{value.name}' can't be used: {error}")
    try:
        check_parameters_bound(answer.query, validated, names)
    except InvalidQuery as exc:
        problems.append(str(exc))

    if answer.returns_list and not has_order_by(answer.query):
        problems.append("A list needs an ORDER BY.")

    try:
        columns = check_query(
            deps.connection_config,
            answer.query,
            statement_timeout=POSTGRESQL_QUERY_STATEMENT_TIMEOUT,
        )
    except InvalidQuery as exc:
        problems.append(str(exc))
    except PostgreSQLQueryError as exc:
        problems.append(f"PostgreSQL refuses the query: {exc.detail or exc}")
    else:
        column_names = {column["name"] for column in columns}
        if answer.returns_list and deps.needs_id and "id" not in column_names:
            problems.append(
                "A list must return the primary key as a column named `id`."
            )
    return problems


@postgresql_query_agent.output_validator
def _answer_must_run(
    ctx: RunContext[PostgreSQLQueryAgentDeps], output: PostgreSQLQueryAnswer
) -> PostgreSQLQueryAnswer:
    """
    Sends the answer back with every problem found, so the agent can fix them in
    one go, see `find_problems`.

    :raises ModelRetry: When the answer can't be used.
    """

    problems = find_problems(ctx.deps, output)
    if problems:
        listed = "\n".join(f"- {problem}" for problem in problems)
        raise ModelRetry(
            f"This query can't be used. Fix it and answer again:\n{listed}"
        )
    return output


def run_postgresql_query_agent(
    prompt: str,
    deps: PostgreSQLQueryAgentDeps,
    model_profile: "ResolvedAssistantModelProfile",
) -> PostgreSQLQueryAnswer:
    """
    Asks the model for the query matching the request in the prompt.

    :param prompt: The formatted prompt.
    :param deps: The database and how to check a formula.
    :param model_profile: The Kuma model profile to run on.
    :return: The checked answer.
    """

    from baserow_enterprise.assistant.model_profiles import UTILITY

    result = run_agent_sync_with_model(
        postgresql_query_agent,
        prompt,
        model=model_profile.create_model(),
        model_settings=model_profile.get_settings(UTILITY),
        deps=deps,
        usage_limits=UsageLimits(request_limit=POSTGRESQL_QUERY_AGENT_REQUEST_LIMIT),
        timeout_seconds=POSTGRESQL_QUERY_AGENT_TIMEOUT_SECONDS,
    )
    return result.output
