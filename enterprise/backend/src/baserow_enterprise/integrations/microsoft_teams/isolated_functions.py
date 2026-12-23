"""Offline Microsoft Graph request builders. Only fixed placeholders reach Kiota."""

import json
from urllib.parse import parse_qsl

from baserow_isolated_runner.functions import IsolatedFunction

# A template origin only. Baserow chooses the configured Graph host at delivery.
GRAPH_TEMPLATE_ROOT = "https://graph.microsoft.com/v1.0"
CHATS_LIMIT = 50


class OfflineGraphAdapter:
    """Supply Kiota's JSON serializer without an HTTP client or credentials."""

    def get_serialization_writer_factory(self):
        from kiota_serialization_json.json_serialization_writer_factory import (
            JsonSerializationWriterFactory,
        )

        return JsonSerializationWriterFactory()


class TeamsPrepareSend(IsolatedFunction):
    group = "microsoft"
    type = "teams.prepare_send"
    inputs = {"destination": str}
    outputs = {"method": str, "url": str, "json": dict}

    def execute(self, destination):
        """Serialize an HTML chatMessage using the selected Graph endpoint."""
        from msgraph.generated.models.body_type import BodyType
        from msgraph.generated.models.chat_message import ChatMessage
        from msgraph.generated.models.item_body import ItemBody

        path = {"baseurl": GRAPH_TEMPLATE_ROOT}
        if destination == "channel":
            from msgraph.generated.teams.item.channels.item.messages.messages_request_builder import (
                MessagesRequestBuilder,
            )

            path.update({"team%2Did": "team_id", "channel%2Did": "channel_id"})
        elif destination == "chat":
            from msgraph.generated.chats.item.messages.messages_request_builder import (
                MessagesRequestBuilder,
            )

            path["chat%2Did"] = "chat_id"
        else:
            raise ValueError

        builder = MessagesRequestBuilder(OfflineGraphAdapter(), path)
        request = builder.to_post_request_information(
            ChatMessage(
                body=ItemBody(content_type=BodyType.Html, content="PLACEHOLDER")
            )
        )
        return {
            "method": request.http_method.value,
            "url": request.url,
            "json": json.loads(request.content),
        }


class TeamsPreparePicker(IsolatedFunction):
    group = "microsoft"
    type = "teams.prepare_picker"
    inputs = {"resource": str}
    outputs = {"method": str, "url": str, "params": dict}

    def execute(self, resource):
        """Build the first page of a picker. Baserow handles Graph next links."""
        from kiota_abstractions.base_request_configuration import RequestConfiguration

        adapter = OfflineGraphAdapter()
        path = {"baseurl": GRAPH_TEMPLATE_ROOT}
        query = None
        if resource == "channels":
            from msgraph.generated.teams.item.channels.channels_request_builder import (
                ChannelsRequestBuilder,
            )

            path["team%2Did"] = "team_id"
            builder = ChannelsRequestBuilder(adapter, path)
            query = builder.ChannelsRequestBuilderGetQueryParameters(
                select=["id", "displayName", "membershipType"]
            )
        elif resource == "chats":
            from msgraph.generated.users.item.chats.chats_request_builder import (
                ChatsRequestBuilder,
            )

            path["user%2Did"] = "ME"
            builder = ChatsRequestBuilder(adapter, path)
            query = builder.ChatsRequestBuilderGetQueryParameters(
                top=CHATS_LIMIT,
                orderby=["lastMessagePreview/createdDateTime desc"],
                expand=["members"],
            )
        elif resource == "joinedTeams":
            from msgraph.generated.users.item.joined_teams.joined_teams_request_builder import (
                JoinedTeamsRequestBuilder,
            )

            path["user%2Did"] = "ME"
            builder = JoinedTeamsRequestBuilder(adapter, path)
        else:
            raise ValueError

        request = builder.to_get_request_information(
            RequestConfiguration(query_parameters=query)
        )
        url, _, query_string = request.url.partition("?")
        return {
            "method": request.http_method.value,
            "url": url,
            "params": dict(parse_qsl(query_string, strict_parsing=True)),
        }
