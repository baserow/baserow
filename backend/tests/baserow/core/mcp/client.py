"""Calls tools through the MCP server, the way a connected client does."""

import json
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from django.db import transaction

from asgiref.sync import async_to_sync
from mcp import ClientSession
from mcp.shared.memory import (
    create_connected_server_and_client_session as client_session,
)
from mcp.types import CallToolResult

from baserow.core.mcp import BaserowMCPServer, current_key
from baserow.core.mcp.models import MCPEndpoint

T = TypeVar("T")


def mcp_session(
    endpoint: MCPEndpoint, callback: Callable[[ClientSession], Awaitable[T]]
) -> T:
    """
    :param endpoint: The endpoint the client connects to.
    :param callback: What the client does while it is connected.
    :return: What the callback returned.
    """

    async def inner() -> T:
        token = current_key.set(endpoint.key)
        try:
            async with client_session(BaserowMCPServer()._mcp_server) as client:
                return await callback(client)
        finally:
            current_key.reset(token)

    with transaction.atomic():
        return async_to_sync(inner)()


def call_tool(
    endpoint: MCPEndpoint, name: str, arguments: dict[str, Any]
) -> CallToolResult:
    """
    :param endpoint: The endpoint the client connects to.
    :param name: The tool to call.
    :param arguments: The tool's input.
    :return: The result, which is an error result when the call was refused.
    """

    return mcp_session(endpoint, lambda client: client.call_tool(name, arguments))


def tool_json(result: CallToolResult) -> Any:
    """
    :param result: The result of a call that must have succeeded.
    :return: The JSON the tool returned.
    """

    assert result.isError is False, result.content[0].text
    return json.loads(result.content[0].text)
