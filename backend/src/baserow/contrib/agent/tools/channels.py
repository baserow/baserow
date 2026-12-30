"""The channels of an Agent: read, added and changed, whatever their type."""

from typing import Any

from baserow.api.utils import validate_data_custom_fields
from baserow.contrib.agent.api.channels.serializers import (
    AgentChannelSerializer,
    CreateAgentChannelSerializer,
    UpdateAgentChannelSerializer,
)
from baserow.contrib.agent.channels.actions import (
    CreateAgentChannelActionType,
    UpdateAgentChannelActionType,
)
from baserow.contrib.agent.channels.registries import agent_channel_type_registry
from baserow.contrib.agent.models import AgentChannel
from baserow.core.action.registries import action_type_registry
from baserow.core.models import Workspace
from baserow.core.tools import ToolContext
from baserow.core.tools.errors import ToolInputError

from .options import get_channel_fields
from .service_values import check_known_fields, get_changed_values, map_formulas
from .types import ONLY_A_PERSON_TURNS_A_CHANNEL_ON, ChannelChange, NewChannel

_SET_BY_A_PERSON = {
    "enabled": ONLY_A_PERSON_TURNS_A_CHANNEL_ON,
    "password": "Only a person sets a password, in the Agent's Configuration in "
    "Baserow.",
}


def summarize_channel(channel: AgentChannel) -> dict[str, Any]:
    """
    :param channel: A channel, of its type or not.
    :return: What tells it apart from the Agent's other channels.
    """

    return {
        "channel_id": channel.id,
        "type": agent_channel_type_registry.get_for_channel(channel).type,
        "enabled": channel.enabled,
    }


def read_channel(channel: AgentChannel, workspace: Workspace) -> dict[str, Any]:
    """
    :param channel: A channel of its type.
    :param workspace: The workspace of its Agent.
    :return: The channel as a client reads it, and can send its values back. Its
        address isn't in it, and only whether it has a password.
    """

    channel_type = agent_channel_type_registry.get_for_channel(channel)
    shown = channel_type.get_serializer(channel, AgentChannelSerializer).data
    fields = get_channel_fields(channel_type.type)
    result = {
        **summarize_channel(channel),
        "available": not channel_type.is_deactivated(workspace),
        "values": map_formulas(fields, shown, lambda path, value: value),
    }
    if "has_password" in shown:
        result["has_password"] = shown["has_password"]
    return result


def _get_sent_values(type_name: str, sent: dict[str, Any]) -> dict[str, Any]:
    """
    :param type_name: The type of the channel.
    :param sent: The values a client sent.
    :raises ToolInputError: When only a person sets one, or the type has no such field.
    :return: The values without a null the field can't hold, which leaves its value
        as it is.
    """

    for name, refusal in _SET_BY_A_PERSON.items():
        if name in sent:
            raise ToolInputError(refusal)
    fields = get_channel_fields(type_name)
    check_known_fields(type_name, fields, sent)
    return {
        name: value
        for name, value in sent.items()
        if value is not None or fields[name].allow_null
    }


def _refuse_locked(type_name: str) -> ToolInputError:
    return ToolInputError(
        f"This workspace can't use {type_name} channels: they need another license.",
        hint="One the Agent has can still be turned off with turn_off_channels or "
        "deleted with remove_channels.",
    )


def get_channel_changes(
    current: dict[str, Any], change: ChannelChange
) -> dict[str, Any]:
    """
    :param current: The channel as `read_channel` returns it now.
    :param change: The change a client sent.
    :raises ToolInputError: When a value can't be set, or the workspace can't use the
        type.
    :raises ValidationError: When a field refuses its value.
    :return: The values that differ, as they would be read. Empty when the change
        changes nothing.
    """

    type_name, before = current["type"], current["values"]
    sent = get_changed_values(
        get_channel_fields(type_name),
        before,
        _get_sent_values(type_name, change.values),
        lambda path, value: value,
    )
    # A type can save another spelling, such as a color in lower case.
    values = agent_channel_type_registry.get(type_name).prepare_values(sent)
    values = {
        name: value for name, value in values.items() if value != before.get(name)
    }
    if not values:
        return {}
    if not current["available"]:
        raise _refuse_locked(type_name)
    return {"values": values}


def add_channel(ctx: ToolContext, agent_id: int, channel: NewChannel) -> None:
    """
    Add a channel, turned off.

    :param ctx: The user and workspace the tool acts for.
    :param agent_id: The Agent to add it to.
    :param channel: The channel.
    :raises ToolInputError: When a value can't be set, or the workspace can't use the
        type.
    :raises RequestBodyValidationException: When a value is invalid.
    """

    values = _get_sent_values(channel.type, channel.values)
    if agent_channel_type_registry.get(channel.type).is_deactivated(ctx.workspace):
        raise _refuse_locked(channel.type)
    data = validate_data_custom_fields(
        channel.type,
        agent_channel_type_registry,
        {**values, "type": channel.type},
        base_serializer_class=CreateAgentChannelSerializer,
        return_validated=True,
    )
    action_type_registry.get_by_type(CreateAgentChannelActionType).do(
        ctx.user, agent_id, data.pop("type"), **{**data, "enabled": False}
    )


def change_channel(
    ctx: ToolContext, agent_id: int, current: dict[str, Any], changes: dict[str, Any]
) -> None:
    """
    Save the changes of a channel and turn it off. Its address and password stay.

    :param ctx: The user and workspace the tool acts for.
    :param agent_id: The Agent of the channel.
    :param current: The channel as `read_channel` returns it now.
    :param changes: What `get_channel_changes` returned, not empty.
    :raises RequestBodyValidationException: When a value is invalid.
    """

    data = validate_data_custom_fields(
        current["type"],
        agent_channel_type_registry,
        changes["values"],
        base_serializer_class=UpdateAgentChannelSerializer,
        partial=True,
        return_validated=True,
    )
    action_type_registry.get_by_type(UpdateAgentChannelActionType).do(
        ctx.user, agent_id, current["channel_id"], **{**data, "enabled": False}
    )
