from dataclasses import dataclass
from typing import Any

import pytest

from baserow.contrib.agent.models import (
    AgentAction,
    AgentApplication,
    AgentChannel,
    AgentTrigger,
)
from baserow.contrib.agent.tools.agents import apply_agent_setup, get_agent
from baserow.contrib.agent.tools.types import AgentSetup
from baserow.contrib.database.table.models import Table
from baserow.contrib.integrations.core.models import HTTPHeader
from baserow.contrib.integrations.mcp.models import MCPServerIntegration, MCPServerTool
from baserow.core.tools import ToolContext


@dataclass
class SetupTools:
    """The setup tools, called for one Agent."""

    ctx: ToolContext
    agent: AgentApplication
    table: Table
    data_fixture: Any

    def apply(self, **setup: Any) -> dict[str, Any]:
        return apply_agent_setup(self.ctx, AgentSetup(**setup), self.agent.id)

    def read(self) -> dict[str, Any]:
        return get_agent(self.ctx, self.agent.id)

    def add_live_trigger(self, type: str = "periodic", **service: Any) -> AgentTrigger:
        """Add a trigger as a tool does, then turn it on as only a person can."""

        self.apply(add_triggers=[{"type": type, "service": service}])
        trigger = AgentTrigger.objects.filter(agent=self.agent).latest("id")
        AgentTrigger.objects.filter(id=trigger.id).update(enabled=True)
        trigger.refresh_from_db()
        return trigger

    def add_live_channel(self) -> AgentChannel:
        """A channel a person turned on. Core tests need the `channel_type` fixture."""

        return self.data_fixture.create_agent_channel(agent=self.agent)

    def add_action(self, type: str = "smtp_email", **values: Any) -> dict[str, Any]:
        """Add an action as a tool does, and return it as it is read then."""

        action = {"type": type, "name": "do_it", **values}
        return self.apply(add_actions=[action])["setup"]["actions"][-1]

    def change_action(self, action: dict[str, Any], **change: Any) -> dict[str, Any]:
        change["action_id"] = action["action_id"]
        return self.apply(update_actions=[change])

    def add_free_action(self) -> AgentAction:
        """Add an action that doesn't ask first, which only a person can choose."""

        action = AgentAction.objects.get(id=self.add_action()["action_id"])
        action.ask_first = False
        action.save()
        return action

    def add_server(self, **tools: dict[str, Any]) -> MCPServerIntegration:
        """Connect an app as only a person can, with these tools and their values."""

        server = self.data_fixture.create_mcp_server_integration(
            application=self.agent,
            url="https://mcp.example.com/CANARY",
            auth_header_name="X-Key",
            auth_header_value="CANARY",
        )
        for name, values in tools.items():
            MCPServerTool.objects.create(
                integration=server,
                name=name,
                description="CANARY",
                input_schema={"default": "CANARY"},
                definition_hash="CANARY",
                **values,
            )
        return server

    def switch_tools(
        self, server: MCPServerIntegration, **switches: list[str]
    ) -> dict[str, Any]:
        return self.apply(connected_tools=[{"server_id": server.id, **switches}])

    def http_headers(self) -> list[HTTPHeader]:
        return list(HTTPHeader.objects.order_by("id"))


@pytest.fixture
def agent_setup(orders, data_fixture) -> SetupTools:
    """A ready Agent whose identity reads the Orders table."""

    ctx = ToolContext(user=orders.user, workspace=orders.agent.workspace)
    return SetupTools(ctx, orders.agent, orders.table, data_fixture)
