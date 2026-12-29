"""The public chat and the website widget, set up through the Agent tools."""

import json
from typing import Any

import pytest

from baserow.contrib.agent.models import AgentChannel
from baserow.contrib.agent.tools.options import list_agent_options
from baserow.core.tools.errors import ToolInputError
from baserow_enterprise.agent.models import PublicChatAgentChannel
from tests.baserow.contrib.agent.conftest import (  # noqa: F401
    configured_agent,
    orders,
)
from tests.baserow.contrib.agent.tools.conftest import (  # noqa: F401
    SetupTools,
    agent_setup,
)

PASSWORD = "CANARY-1"  # nosec B105
CONTENT = {"title": "Help", "welcome_text": "Hi there", "accent_color": "#ff6600"}
VALUES = {
    "public_chat": {
        **CONTENT,
        "background": "plain",
        "background_color": "#f0f0f0",
    },
    "website_widget": {
        **CONTENT,
        "button_text": "Ask us",
        "button_position": "bottom_left",
    },
}


def add_live_chat(tools: SetupTools) -> PublicChatAgentChannel:
    """A public chat a person turned on and set a password for."""

    return PublicChatAgentChannel.objects.create(
        agent=tools.agent,
        password=PublicChatAgentChannel.hash_password(PASSWORD),
        **VALUES["public_chat"],
    )


@pytest.mark.django_db
@pytest.mark.parametrize("type_name", VALUES)
def test_a_channel_takes_what_is_described_and_is_added_off(
    agent_setup,  # noqa: F811
    enable_enterprise,
    type_name,
):
    [described] = list_agent_options(agent_setup.ctx, [type_name])["described"]
    values = VALUES[type_name]
    assert {field["name"] for field in described["fields"]} == values.keys()

    result = agent_setup.apply(add_channels=[{"type": type_name, "values": values}])

    [channel] = result["setup"]["channels"]
    assert (channel["enabled"], channel["available"]) == (False, True)
    assert channel["values"] == values
    agent_setup.apply(**result["revert"]["setup"])
    assert agent_setup.read()["channels"] == []


@pytest.mark.django_db
def test_a_channel_sent_back_as_it_was_read_stays_on(
    agent_setup,  # noqa: F811
    enable_enterprise,
):
    chat = add_live_chat(agent_setup)
    [read] = agent_setup.read()["channels"]
    assert read["has_password"] is True
    values = {**read["values"], "accent_color": "#FF6600", "background": None}

    result = agent_setup.apply(
        update_channels=[{"channel_id": chat.id, "values": values}]
    )

    assert (result["changed"], result["channels_turned_off"]) == (False, [])
    chat.refresh_from_db()
    assert chat.enabled is True


@pytest.mark.django_db
def test_a_changed_channel_is_off_and_keeps_its_address_and_password(
    agent_setup,  # noqa: F811
    enable_enterprise,
):
    chat = add_live_chat(agent_setup)
    [before] = agent_setup.read()["channels"]

    # A chat that this turns off doesn't limit the rest of the change.
    result = agent_setup.apply(
        grant_tools=["list_tables"],
        update_channels=[{"channel_id": chat.id, "values": {"title": "New"}}],
    )

    [off] = result["channels_turned_off"]
    assert off == {"channel_id": chat.id, "type": "public_chat", "name": "New"}
    slug, password = chat.slug, chat.password
    for secret in (slug, password, PASSWORD):
        assert secret not in json.dumps(result)
    [stays] = result["revert"]["cannot_undo"]
    assert '"New" stays turned off' in stays
    agent_setup.apply(**result["revert"]["setup"])
    assert agent_setup.read()["channels"] == [{**before, "enabled": False}]
    chat.refresh_from_db()
    assert (chat.slug, chat.password) == (slug, password)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "values, message",
    [
        ({"password": PASSWORD}, "Only a person sets a password"),
        ({"enabled": True}, "Only a person turns a channel on"),
        ({"slug": PASSWORD}, "no field named slug"),
        ({"accent_color": "red"}, "accent_color"),
    ],
)
def test_a_channel_value_that_cant_be_set_is_refused(
    agent_setup,  # noqa: F811
    enable_enterprise,
    values,
    message,
):
    chat = add_live_chat(agent_setup)

    for change in (
        {"add_channels": [{"type": "public_chat", "values": values}]},
        {"update_channels": [{"channel_id": chat.id, "values": values}]},
    ):
        with pytest.raises(ToolInputError, match=message) as refused:
            agent_setup.apply(**change)
        assert PASSWORD not in f"{refused.value} {refused.value.hint}"

    [read] = agent_setup.read()["channels"]
    assert (read["enabled"], read["values"]) == (True, VALUES["public_chat"])


@pytest.mark.django_db
def test_without_the_licence_a_channel_can_only_be_read_and_taken_away(
    agent_setup,  # noqa: F811
):
    chat = add_live_chat(agent_setup)
    [read] = agent_setup.read()["channels"]
    assert (read["available"], read["values"]) == (False, VALUES["public_chat"])

    def change(**setup: Any) -> dict[str, Any]:
        return agent_setup.apply(**setup)

    for refused in (
        {"add_channels": [{"type": "public_chat"}]},
        {"update_channels": [{"channel_id": chat.id, "values": {"title": "New"}}]},
    ):
        with pytest.raises(ToolInputError, match="public_chat.*licen"):
            change(**refused)

    same = [{"channel_id": chat.id, "values": read["values"]}]
    assert change(update_channels=same)["changed"] is False
    off = change(turn_off_channels=[chat.id])
    assert [c["channel_id"] for c in off["channels_turned_off"]] == [chat.id]
    removed = change(remove_channels=[chat.id])
    assert "stays deleted" in removed["revert"]["cannot_undo"][0]
    assert not AgentChannel.objects.exists()


@pytest.mark.django_db
def test_a_chat_without_its_license_still_limits_changes(
    agent_setup,  # noqa: F811
):
    # Visitors reach it again as soon as the license is back.
    chat = add_live_chat(agent_setup)
    change = {"grant_tools": ["list_tables"]}

    with pytest.raises(ToolInputError, match="Visitors outside the workspace"):
        agent_setup.apply(**change)

    assert agent_setup.apply(**change, turn_off_channels=[chat.id])["changed"] is True
    chat.refresh_from_db()
    assert chat.enabled is False
