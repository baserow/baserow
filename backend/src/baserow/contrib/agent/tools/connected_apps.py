"""The connected apps of an Agent, which are MCP servers, and which tools are on."""

from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from baserow.contrib.agent.models import AgentApplication
from baserow.contrib.integrations.mcp.actions import UpdateMCPServerToolsActionType
from baserow.contrib.integrations.mcp.models import MCPServerIntegration, MCPServerTool
from baserow.core.action.registries import action_type_registry
from baserow.core.tools import ToolContext
from baserow.core.tools.errors import ToolInputError

from .types import ConnectedToolChange

# The app's server words these, so a message only holds the start of one.
TOOL_TITLE_MAX_LENGTH = 100
TOOL_NAME_MAX_LENGTH = 60


def _get_start(text: str, max_length: int) -> str:
    return " ".join(text.replace("\x00", " ").split())[:max_length]


def show_tool_names(names: Iterable[str]) -> str:
    """
    :param names: The names of tools of a connected app.
    :return: The names as a message shows them: short, and on one line.
    """

    return ", ".join(_get_start(name, TOOL_NAME_MAX_LENGTH) for name in names)


def read_connected_apps(agent: AgentApplication) -> list[dict[str, Any]]:
    """
    :param agent: The Agent.
    :return: Its connected apps with their tools, without the address and credentials
        of the app, and without what its server says a tool does or takes.
    """

    servers = list(
        MCPServerIntegration.objects.filter(application_id=agent.id)
        .order_by("order", "id")
        .values("id", "name", "enabled")
    )
    if not servers:
        return []
    tools = defaultdict(list)
    for tool in MCPServerTool.objects.filter(
        integration__in=[server["id"] for server in servers], removed=False
    ).values(
        "integration_id",
        "name",
        "title",
        "enabled",
        "ask_first",
        "changes_data",
        "changed_since_review",
    ):
        tool["title"] = _get_start(tool["title"], TOOL_TITLE_MAX_LENGTH)
        tools[tool.pop("integration_id")].append(tool)
    return [
        {
            "server_id": server["id"],
            "name": server["name"],
            "enabled": server["enabled"],
            "tools": tools[server["id"]],
        }
        for server in servers
    ]


def get_tool_changes(
    current: list[dict[str, Any]], changes: list[ConnectedToolChange]
) -> dict[int, list[dict[str, Any]]]:
    """
    :param current: The connected apps as `read_connected_apps` returns them now.
    :param changes: The changes a client sent.
    :raises ToolInputError: When the Agent has no such app or tool, or a person has
        to review the tool first.
    :return: By server_id, the settings to save of each tool that isn't already so.
        One that is turned on asks first.
    """

    apps = {app["server_id"]: app for app in current}
    unknown = [str(c.server_id) for c in changes if c.server_id not in apps]
    if unknown:
        raise ToolInputError(
            f"Not applied. This Agent has no connected app {', '.join(unknown)}.",
            hint="Read the Agent's connected_apps with get_agent. Only the user "
            "connects an app, in the Agent's Configuration.",
        )
    result = {
        change.server_id: _get_settings(apps[change.server_id], change)
        for change in changes
    }
    return {server_id: settings for server_id, settings in result.items() if settings}


def _get_settings(
    app: dict[str, Any], change: ConnectedToolChange
) -> list[dict[str, Any]]:
    wanted = {
        **dict.fromkeys(change.turn_on, True),
        **dict.fromkeys(change.turn_off, False),
    }
    tools = {tool["name"]: tool for tool in app["tools"]}
    unknown = [name for name in wanted if name not in tools]
    if unknown:
        raise ToolInputError(
            f'Not applied. The app "{app["name"]}" has no tool '
            f"{show_tool_names(unknown)}.",
            hint="Read its tools with get_agent.",
        )
    to_review = [n for n in change.turn_on if tools[n]["changed_since_review"]]
    if to_review:
        raise ToolInputError(
            f'Not applied. The app "{app["name"]}" changed '
            f"{show_tool_names(to_review)} after a person turned it on.",
            hint="Tell the user to review it in the Agent's Configuration, where they "
            "can turn it back on.",
        )
    switched = [n for n, enabled in wanted.items() if tools[n]["enabled"] != enabled]
    hashes = dict(
        MCPServerTool.objects.filter(
            integration_id=change.server_id, name__in=switched
        ).values_list("name", "definition_hash")
    )
    return [
        {
            "name": name,
            "enabled": wanted[name],
            "definition_hash": hashes.get(name, ""),
            **({"ask_first": True} if wanted[name] else {}),
        }
        for name in switched
    ]


def change_connected_tools(
    ctx: ToolContext, server_id: int, settings: list[dict[str, Any]]
) -> None:
    """
    Turn tools of a connected app on or off.

    :param ctx: The user and workspace the tool acts for.
    :param server_id: The app.
    :param settings: What `get_tool_changes` returned for it.
    :raises ToolInputError: When a tool changed since it was read, which leaves it as
        it is.
    """

    server = action_type_registry.get_by_type(UpdateMCPServerToolsActionType).do(
        ctx.user, server_id, settings
    )
    enabled = {tool.name for tool in server.tools.all() if tool.enabled}
    skipped = [s["name"] for s in settings if s["enabled"] != (s["name"] in enabled)]
    if skipped:
        raise ToolInputError(
            f"Not applied. The app {server.name!r} has {show_tool_names(skipped)}, "
            "which changed just now.",
            hint="Read the Agent again with get_agent, then send the change again if "
            "it still fits.",
        )


def get_tools_revert(
    previous: list[dict[str, Any]], after: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """
    :param previous: The connected apps before the change.
    :param after: The connected apps after it.
    :return: The connected_tools that switch the tools back, and in plain words what
        stays.
    """

    tools_before = {
        app["server_id"]: {tool["name"]: tool for tool in app["tools"]}
        for app in previous
    }
    changes, stays = [], []
    for app in after:
        before = tools_before.get(app["server_id"], {})
        switched = [
            before[tool["name"]]
            for tool in app["tools"]
            if tool["name"] in before
            and tool["enabled"] != before[tool["name"]]["enabled"]
        ]
        switches = {
            "turn_on": [tool["name"] for tool in switched if tool["enabled"]],
            "turn_off": [tool["name"] for tool in switched if not tool["enabled"]],
        }
        if switched:
            switches = {name: tools for name, tools in switches.items() if tools}
            changes.append({"server_id": app["server_id"], **switches})
        stays += [
            f'the tool {show_tool_names([tool["name"]])} of "{app["name"]}" asks '
            "first once it is back on: the user turns that off in the Agent's "
            "Configuration"
            for tool in switched
            if tool["enabled"] and not tool["ask_first"]
        ]
    return changes, stays


def leave_out_unused_tools(
    setup: dict[str, Any], switched: dict[int, list[dict[str, Any]]]
) -> dict[str, Any]:
    """
    :param setup: An Agent's setup as it is read. An app can have hundreds of tools.
    :param switched: What `get_tool_changes` returned for the change that was made.
    :return: The setup with only the connected tools that are on or were switched.
    """

    names = {
        server_id: {tool["name"] for tool in tools}
        for server_id, tools in switched.items()
    }
    return {
        **setup,
        "connected_apps": [
            {
                **app,
                "tools": [
                    tool
                    for tool in app["tools"]
                    if tool["enabled"]
                    or tool["name"] in names.get(app["server_id"], ())
                ],
            }
            for app in setup["connected_apps"]
        ],
    }
