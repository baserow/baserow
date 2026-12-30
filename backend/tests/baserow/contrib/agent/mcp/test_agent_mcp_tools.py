"""The Agent tools over MCP."""

import json

import pytest

from baserow.contrib.agent.models import AgentApplication
from tests.baserow.core.mcp.client import call_tool, mcp_session, tool_json

READ_TOOLS = [
    "list_agents",
    "get_agent",
    "list_agent_options",
    "get_agent_conversation",
    "list_agent_conversations",
    "preview_agent_action",
]
EDIT_TOOLS = ["apply_agent_setup", "test_agent"]
ALL_TOOLS = [*READ_TOOLS, *EDIT_TOOLS]
# What Kuma adds, and its names for tools MCP clients know under another one.
KUMA_ONLY = ("Kuma", "thought", "ask_user", "navigate", "next_steps", "list_rows")


def _call(endpoint, name, **arguments):
    return tool_json(call_tool(endpoint, name, arguments))


@pytest.mark.django_db
def test_an_mcp_client_builds_reads_and_reverts_an_agent(data_fixture):
    endpoint = data_fixture.create_mcp_endpoint(allowed_tools=ALL_TOOLS)

    created = _call(
        endpoint,
        "apply_agent_setup",
        setup={"name": "Digest", "instructions": "Summarize tickets."},
    )
    agent_id = created["setup"]["agent_id"]
    changed = _call(
        endpoint,
        "apply_agent_setup",
        agent_id=agent_id,
        setup={"instructions": "Count tickets."},
    )
    assert changed["setup"]["instructions"] == "Count tickets."
    _call(
        endpoint,
        "apply_agent_setup",
        agent_id=agent_id,
        setup=changed["revert"]["setup"],
    )

    read = _call(endpoint, "get_agent", agent_id=agent_id)
    assert (read["name"], read["instructions"]) == ("Digest", "Summarize tickets.")


@pytest.mark.django_db
def test_undo_skips_a_configuration_change_and_takes_the_agent_away(data_fixture):
    endpoint = data_fixture.create_mcp_endpoint(allowed_tools=[*ALL_TOOLS, "undo"])
    agent_id = _call(endpoint, "apply_agent_setup", setup={"name": "Digest"})["setup"][
        "agent_id"
    ]
    _call(
        endpoint,
        "apply_agent_setup",
        agent_id=agent_id,
        setup={"instructions": "Count tickets."},
    )

    _call(endpoint, "undo")

    agent = AgentApplication.objects_and_trash.get(id=agent_id)
    assert (agent.trashed, agent.instructions) == (True, "Count tickets.")
    tools = mcp_session(endpoint, lambda client: client.list_tools()).tools
    [description] = [t.description for t in tools if t.name == "apply_agent_setup"]
    # Some clients cut what comes after this.
    assert "Never use undo for this" in description[:300]
    assert len(description) <= 2048


@pytest.mark.django_db
def test_an_unknown_key_is_refused_with_the_ones_there_are(data_fixture):
    endpoint = data_fixture.create_mcp_endpoint(allowed_tools=ALL_TOOLS)
    setup = {"update_triggers": [{"trigger_id": 1, "hour": 9}]}

    result = call_tool(endpoint, "apply_agent_setup", {"setup": setup})

    assert result.isError is True
    refused, _, keys = result.content[0].text.partition("The keys here are:")
    assert "setup.update_triggers.0.hour" in refused
    assert "service" in keys


@pytest.mark.django_db
def test_an_mcp_client_finds_previews_and_tests_an_agent(data_fixture, mocker):
    mocker.patch(
        "baserow.core.generative_ai.registries.GenerativeAIModelTypeRegistry"
        ".get_enabled_models_per_type",
        return_value={"openai": ["gpt-5"]},
    )
    mocker.patch("baserow.core.chat_runs.handler.ChatRunHandler.start_run")
    endpoint = data_fixture.create_mcp_endpoint(allowed_tools=ALL_TOOLS)
    model = {"provider_type": "openai", "model_identifier": "gpt-5"}
    agent = data_fixture.create_agent_application(
        workspace=endpoint.workspace, instructions="Say hi.", **model
    )

    assert _call(endpoint, "list_agent_options")["models"] == [model]
    (listed,) = _call(endpoint, "list_agents")["agents"]
    assert listed["agent_id"] == agent.id
    action = data_fixture.create_agent_action(agent=agent, action_type="http_request")
    call = {"agent_id": agent.id, "action_id": action.id, "inputs": {"body": "{}"}}
    preview = _call(endpoint, "preview_agent_action", **call)
    assert preview["missing"] == {"url": "required"}
    test = _call(endpoint, "test_agent", agent_id=agent.id, prompt="Hi")
    conversation = _call(
        endpoint,
        "get_agent_conversation",
        agent_id=agent.id,
        conversation_uuid=test["conversation_uuid"],
    )
    assert conversation["title"] == test["conversation_title"] == "Test: Hi"
    [listed] = _call(endpoint, "list_agent_conversations", agent_id=agent.id)[
        "conversations"
    ]
    assert listed["conversation_uuid"] == test["conversation_uuid"]


@pytest.mark.django_db
def test_an_agent_of_another_workspace_isnt_found(data_fixture):
    endpoint = data_fixture.create_mcp_endpoint(allowed_tools=ALL_TOOLS)
    elsewhere = data_fixture.create_agent_application(user=endpoint.user)

    result = call_tool(endpoint, "get_agent", {"agent_id": elsewhere.id})

    assert result.isError is True
    assert "does not exist in this workspace" in result.content[0].text


@pytest.mark.django_db
def test_the_agent_tools_make_sense_without_kuma(data_fixture):
    endpoint = data_fixture.create_mcp_endpoint(allowed_tools=ALL_TOOLS)

    listed = mcp_session(endpoint, lambda client: client.list_tools()).tools

    assert {tool.name for tool in listed} == set(ALL_TOOLS)
    for tool in listed:
        offered = f"{tool.description} {json.dumps(tool.inputSchema)}"
        assert [word for word in KUMA_ONLY if word in offered] == [], tool.name
