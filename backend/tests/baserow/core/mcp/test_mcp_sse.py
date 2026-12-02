import asyncio
import re
from unittest.mock import patch

import mcp.types as types
import pytest
from channels.layers import get_channel_layer

from baserow.core.mcp.sse import DjangoChannelsSseServerTransport

pytestmark = pytest.mark.asyncio


async def test_sse_sessions_receive_on_process_local_channels():
    transport = DjangoChannelsSseServerTransport("/messages/")
    channel_layer = get_channel_layer()
    sent = []
    endpoint_sent = asyncio.Event()
    disconnected = asyncio.Event()

    async def receive():
        await disconnected.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        if b"session_id=" in message.get("body", b""):
            endpoint_sent.set()

    async def post(session_id: str, body: bytes):
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/messages/",
            "query_string": f"session_id={session_id}".encode(),
            "headers": [],
        }

        async def post_receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def post_send(message):
            pass

        await transport.handle_post_message(scope, post_receive, post_send)

    scope = {"type": "http", "path": "/sse", "root_path": "", "headers": []}
    message = types.JSONRPCMessage(
        types.JSONRPCRequest(jsonrpc="2.0", id=1, method="ping")
    )
    with patch.object(
        channel_layer, "receive", wraps=channel_layer.receive
    ) as receive_on:
        async with transport.connect_sse(scope, receive, send) as (read_stream, _):
            await asyncio.wait_for(endpoint_sent.wait(), 5)
            body = b"".join(m.get("body", b"") for m in sent).decode()
            session_id = re.search(r"session_id=([0-9a-f]+)", body).group(1)

            await post(session_id, message.model_dump_json().encode())
            received = await asyncio.wait_for(read_stream.receive(), 5)
            disconnected.set()

    assert received.message == message
    channels = [call.args[0] for call in receive_on.call_args_list]
    assert channels and all("!" in channel for channel in channels)
