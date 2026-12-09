"""
Kuma's ideas of what a PostgreSQL data source could return, written from the
structure of a table and the data the page offers, before the user types a request.
"""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from pydantic import Field
from pydantic_ai import Agent
from pydantic_ai.usage import UsageLimits

from baserow.core.generative_ai.lifecycle import run_agent_sync_with_model
from baserow_enterprise.assistant.types import BaseModel

from .prompts import POSTGRESQL_QUERY_IDEAS_AGENT_INSTRUCTIONS

# A data path as an idea may name it, like `page_parameter.id`: dotted names,
# nothing that could close the `get('...')` it's checked in.
DATA_PATH_PATTERN = re.compile(r"[A-Za-z0-9_*-]+(?:\.[A-Za-z0-9_*-]+)*")

if TYPE_CHECKING:
    from baserow_enterprise.assistant.model_profiles import (
        ResolvedAssistantModelProfile,
    )

MAX_POSTGRESQL_QUERY_IDEAS = 4
MAX_POSTGRESQL_QUERY_IDEA_TITLE_LENGTH = 40
# The card falls back to its own ideas when Kuma is slow, so don't wait long.
POSTGRESQL_QUERY_IDEAS_AGENT_TIMEOUT_SECONDS = 8
POSTGRESQL_QUERY_IDEAS_AGENT_REQUEST_LIMIT = 2


class PostgreSQLQueryIdea(BaseModel):
    title: str = Field(
        description="A short name for the idea, 2 to 5 words, e.g. 'Orders of this "
        "customer'."
    )
    request: str = Field(
        description="The request a user would type, one sentence naming the rows, "
        "the columns and the data it reads, e.g. 'The orders whose customer_id is "
        "the page parameter id, newest placed_at first'."
    )
    uses: list[str] = Field(
        default_factory=list,
        description="The path of each piece of data the request reads, as in "
        "get('<path>'), e.g. 'page_parameter.id' or 'user.email'. Empty when it "
        "reads none.",
    )


class PostgreSQLQueryIdeas(BaseModel):
    ideas: list[PostgreSQLQueryIdea] = Field(
        description=f"At most {MAX_POSTGRESQL_QUERY_IDEAS} ideas, the most useful "
        "first."
    )


@dataclass
class PostgreSQLQueryIdeasDeps:
    check_formula: Callable[[str], str | None]
    """Returns why a formula can't be used by the data source, or None."""

    can_read_user: bool
    """Whether the application has users who log in, so `user.*` means something."""


postgresql_query_ideas_agent: Agent[None, PostgreSQLQueryIdeas] = Agent(
    output_type=PostgreSQLQueryIdeas,
    instructions=POSTGRESQL_QUERY_IDEAS_AGENT_INSTRUCTIONS,
    name="postgresql_query_ideas_agent",
    retries=1,
)


def usable_ideas(
    deps: PostgreSQLQueryIdeasDeps, ideas: list[PostgreSQLQueryIdea]
) -> list[PostgreSQLQueryIdea]:
    """
    Keeps the ideas the data source could run: each one only reads data the page
    offers, has a title and a request, and isn't a repeat. The card fills the
    places left with its own ideas, so an idea is dropped rather than fixed.

    :param deps: How to check the data an idea reads.
    :param ideas: Kuma's ideas.
    :return: The usable ideas, at most `MAX_POSTGRESQL_QUERY_IDEAS`.
    """

    usable = []
    titles = set()
    for idea in ideas:
        title = idea.title.strip().rstrip(".")
        request = idea.request.strip()
        if (
            not title
            or not request
            or len(title) > MAX_POSTGRESQL_QUERY_IDEA_TITLE_LENGTH
            or title.lower() in titles
        ):
            continue
        if any(
            not DATA_PATH_PATTERN.fullmatch(path)
            or (path.startswith("user.") and not deps.can_read_user)
            or deps.check_formula(f"get('{path}')")
            for path in idea.uses
        ):
            continue
        titles.add(title.lower())
        usable.append(PostgreSQLQueryIdea(title=title, request=request, uses=idea.uses))
    return usable[:MAX_POSTGRESQL_QUERY_IDEAS]


def run_postgresql_query_ideas_agent(
    prompt: str,
    deps: PostgreSQLQueryIdeasDeps,
    model_profile: "ResolvedAssistantModelProfile",
) -> list[PostgreSQLQueryIdea]:
    """
    Asks the model for ideas of what to return from the table in the prompt.

    :param prompt: The formatted prompt.
    :param deps: How to check the data an idea reads.
    :param model_profile: The Kuma model profile to run on.
    :return: The usable ideas, see `usable_ideas`.
    """

    from baserow_enterprise.assistant.model_profiles import UTILITY

    result = run_agent_sync_with_model(
        postgresql_query_ideas_agent,
        prompt,
        model=model_profile.create_model(),
        model_settings=model_profile.get_settings(UTILITY),
        usage_limits=UsageLimits(
            request_limit=POSTGRESQL_QUERY_IDEAS_AGENT_REQUEST_LIMIT
        ),
        timeout_seconds=POSTGRESQL_QUERY_IDEAS_AGENT_TIMEOUT_SECONDS,
    )
    return usable_ideas(deps, result.output.ideas)
