from collections.abc import Iterator
from functools import partial

from pydantic_ai import RunContext, WebSearchTool
from pydantic_ai.capabilities import WebSearch
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    NativeToolCallPart,
    NativeToolReturnPart,
    UserPromptPart,
)

from baserow.core.generative_ai.constants import WEB_SEARCH_MAX_PER_REPLY


def reply_responses(messages: list[ModelMessage]) -> Iterator[ModelResponse]:
    """Responses since the last user prompt, including resumed tool calls."""

    start = len(messages)
    while start:
        message = messages[start - 1]
        if isinstance(message, ModelRequest) and any(
            isinstance(part, UserPromptPart) for part in message.parts
        ):
            break
        start -= 1
    return (
        message for message in messages[start:] if isinstance(message, ModelResponse)
    )


def _offer_search(tool: WebSearchTool, ctx: RunContext) -> WebSearchTool | None:
    searches = []
    answered = set()
    for message in reply_responses(ctx.messages):
        for part in message.parts:
            if isinstance(part, NativeToolCallPart) and part.tool_name == tool.kind:
                searches.append(part.tool_call_id)
            elif isinstance(part, NativeToolReturnPart):
                answered.add(part.tool_call_id)
    # Anthropic needs the tool again to finish an outstanding search.
    if len(searches) >= WEB_SEARCH_MAX_PER_REPLY and all(
        call in answered for call in searches
    ):
        return None
    return tool


def web_search_capability(tool: WebSearchTool) -> WebSearch:
    return WebSearch(native=partial(_offer_search, tool))
