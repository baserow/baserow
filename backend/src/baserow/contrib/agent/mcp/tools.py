from baserow.contrib.agent.tools import agents, options, testing
from baserow.core.mcp.groups import GROUP_AGENT_EDIT, GROUP_AGENT_READ
from baserow.core.mcp.registries import FunctionMCPTool


class ListAgentsMcpTool(FunctionMCPTool):
    type = "list_agents"
    group = GROUP_AGENT_READ
    title = "List Agents"
    read_only = True
    function = agents.list_agents


class GetAgentMcpTool(FunctionMCPTool):
    type = "get_agent"
    group = GROUP_AGENT_READ
    title = "Get an Agent"
    read_only = True
    function = agents.get_agent


class ListAgentOptionsMcpTool(FunctionMCPTool):
    type = "list_agent_options"
    group = GROUP_AGENT_READ
    title = "List what an Agent can use"
    read_only = True
    function = options.list_agent_options


class GetAgentConversationMcpTool(FunctionMCPTool):
    type = "get_agent_conversation"
    group = GROUP_AGENT_READ
    title = "Get an Agent's conversation"
    read_only = True
    function = testing.get_agent_conversation


class ApplyAgentSetupMcpTool(FunctionMCPTool):
    type = "apply_agent_setup"
    group = GROUP_AGENT_EDIT
    title = "Create or change an Agent"
    read_only = False
    destructive = True
    open_world = True
    function = agents.apply_agent_setup

    def get_description(self) -> str:
        return (
            f"{super().get_description().strip()} The undo tool doesn't cover an "
            "Agent's configuration."
        )


class TestAgentMcpTool(FunctionMCPTool):
    # Pytest would collect the class by its name.
    __test__ = False

    type = "test_agent"
    group = GROUP_AGENT_EDIT
    title = "Test an Agent"
    read_only = False
    destructive = False
    open_world = True
    function = testing.test_agent
