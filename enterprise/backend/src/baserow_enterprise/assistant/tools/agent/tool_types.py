from baserow_enterprise.assistant.tools.registries import AssistantToolType


class AgentToolType(AssistantToolType):
    """Kuma's tools for building, editing and testing Agents."""

    type = "agent"

    def get_tool_functions(self):
        from .tools import TOOL_FUNCTIONS

        return TOOL_FUNCTIONS

    def get_toolset(self):
        from .tools import agent_toolset

        return agent_toolset
