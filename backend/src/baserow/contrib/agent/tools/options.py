"""What an Agent of the workspace can be given."""

from typing import Annotated, Any

from django.contrib.auth.models import AbstractUser

from pydantic import Field

from baserow.contrib.agent.action_tools.registries import agent_action_type_registry
from baserow.contrib.agent.application_types import AgentApplicationType
from baserow.contrib.agent.channels.registries import agent_channel_type_registry
from baserow.contrib.agent.constants import (
    AGENT_TRIGGER_TYPES_ENABLED,
    REASONING_EFFORT_CHOICES,
)
from baserow.contrib.agent.models import AgentApplication
from baserow.contrib.agent.service import AgentService
from baserow.contrib.agent.triggers.data_providers import FIRED_AT_PATH, ROWS_PATH
from baserow.contrib.agent.triggers.handler import AgentTriggerHandler
from baserow.contrib.agent.triggers.registries import agent_trigger_type_registry
from baserow.contrib.database.table.models import Table
from baserow.contrib.integrations.local_baserow.models import LocalBaserowTableService
from baserow.contrib.integrations.mcp.models import MCPServerIntegration
from baserow.core.handler import CoreHandler
from baserow.core.identities.handler import IdentityHandler
from baserow.core.identities.operations import CreateIdentityOperationType
from baserow.core.identities.service import IdentityService
from baserow.core.integrations.service import IntegrationService
from baserow.core.models import Workspace
from baserow.core.services.registries import ServiceType, service_type_registry
from baserow.core.tools import ToolContext, tool_execution
from baserow.core.tools.errors import ToolInputError

from .errors import readable_errors
from .formulas import to_readable_formula
from .lookup import get_visible_agent
from .service_values import Fields, describe_fields, get_editable_fields, map_formulas

DescribedTypes = Annotated[
    list[str],
    Field(
        description="The types whose fields to read, by name, for example "
        '["periodic", "http_request"]. Pass each trigger, action and channel type you '
        "are about to add or change, and no others. Leave it out to only see which "
        "types there are."
    ),
]
IntegrationsOfAgent = Annotated[
    int | None,
    Field(
        description="The Agent you are changing. Pass it to list the integrations "
        "its actions can use. Leave it out for an Agent that doesn't exist yet."
    ),
]


def enabled_models(workspace: Workspace) -> list[dict[str, str]]:
    """
    :param workspace: The workspace of the Agent.
    :return: The models an Agent of it can reply with, as the Agent UI lists.
    """

    return [
        {"provider_type": provider_type, "model_identifier": identifier}
        for provider_type, identifiers in AgentApplicationType._enabled_models(
            workspace
        ).items()
        for identifier in identifiers
    ]


def identity_options(user: AbstractUser, workspace: Workspace) -> dict[str, Any]:
    """
    :param user: The user the tool acts for.
    :param workspace: The workspace the tool acts in.
    :return: Whether the user can create an identity and why not, whether they
        may choose the identity an Agent acts as, and the ones to choose from.
    """

    cannot_create = None
    if not CoreHandler().check_permissions(
        user,
        CreateIdentityOperationType.type,
        workspace=workspace,
        context=workspace,
        raise_permission_exceptions=False,
    ):
        cannot_create = "Only a workspace admin can create an identity"
    can_select = IdentityService().check_can_bind(
        user, workspace, raise_permission_exceptions=False
    )
    selectable = (
        [
            {
                "identity_id": identity.id,
                "name": identity.first_name,
                "role": IdentityHandler.get_role_uid(identity),
            }
            for identity in IdentityHandler().get_queryset(
                workspace, for_selection=True
            )
        ]
        if can_select
        else []
    )
    options = {
        "can_create": cannot_create is None,
        "can_select": can_select,
        "selectable": selectable,
    }
    if cannot_create:
        options["cannot_create_because"] = cannot_create
    return options


def get_trigger_fields(type_name: str) -> Fields:
    """
    :param type_name: A trigger type, also one this instance no longer offers.
    :raises ToolInputError: When an Agent has no such trigger type.
    :return: The fields of the type a client may read and change, by name.
    """

    if (
        type_name not in AGENT_TRIGGER_TYPES_ENABLED
        or type_name not in service_type_registry.get_types()
    ):
        raise _unknown_type("trigger", type_name)
    trigger_type = agent_trigger_type_registry.get_for_service_type(type_name)
    return get_editable_fields(
        service_type_registry.get(type_name),
        ("integration_id", *trigger_type.unused_service_fields),
    )


def get_action_fields(type_name: str) -> Fields:
    """
    :param type_name: An action type.
    :raises ToolInputError: When an Agent has no such action type.
    :return: The fields of the type a client may read and change, by name.
    """

    if type_name not in agent_action_type_registry.get_types():
        raise _unknown_type("action", type_name)
    action_type = agent_action_type_registry.get(type_name)
    return get_editable_fields(
        action_type.service_type,
        ("integration_id", *action_type.unused_service_fields),
    )


def get_channel_fields(type_name: str) -> Fields:
    """
    :param type_name: A channel type.
    :raises ToolInputError: When an Agent has no such channel type.
    :return: The fields of the type a client may read and change, by name.
    """

    if type_name not in agent_channel_type_registry.get_types():
        raise _unknown_type("channel", type_name)
    return get_editable_fields(agent_channel_type_registry.get(type_name), ("enabled",))


_FIELDS_BY_KIND = {
    "trigger": get_trigger_fields,
    "action": get_action_fields,
    "channel": get_channel_fields,
}


def _get_type_names() -> dict[str, list[str]]:
    """
    :return: The types an Agent can be given on this instance, by kind.
    """

    return {
        "trigger": AgentTriggerHandler().available_trigger_types(),
        "action": agent_action_type_registry.get_types(),
        "channel": agent_channel_type_registry.get_types(),
    }


def _unknown_type(kind: str, type_name: str) -> ToolInputError:
    return ToolInputError(
        f"There is no {kind} type named {type_name}.",
        hint=f"The {kind} types are: {', '.join(_get_type_names()[kind]) or 'none'}.",
    )


def _is_available(kind: str, type_name: str, workspace: Workspace) -> bool:
    """
    :param kind: `trigger`, `action` or `channel`.
    :param type_name: A type `_get_type_names` lists.
    :param workspace: The workspace of the Agent.
    :return: Whether the workspace's licence lets an Agent use the type.
    """

    if kind == "action":
        return agent_action_type_registry.get(type_name).is_usable(workspace)
    registry = (
        service_type_registry if kind == "trigger" else agent_channel_type_registry
    )
    return not registry.get(type_name).is_deactivated(workspace)


def _describe_types(describe: list[str]) -> list[dict[str, Any]]:
    """
    :param describe: The names of trigger, action and channel types.
    :raises ToolInputError: When a name is none of them.
    :return: Each type with its fields, in the order asked.
    """

    names_by_kind = _get_type_names()
    unknown = [
        name
        for name in describe
        if not any(name in names for names in names_by_kind.values())
    ]
    if unknown:
        raise ToolInputError(
            f"There is no trigger, action or channel type named {', '.join(unknown)}.",
            hint=" ".join(
                f"The {kind} types are: {', '.join(names) or 'none'}."
                for kind, names in names_by_kind.items()
            ),
        )
    return [
        _describe_type(kind, name)
        for name in dict.fromkeys(describe)
        for kind, names in names_by_kind.items()
        if name in names
    ]


def _describe_type(kind: str, type_name: str) -> dict[str, Any]:
    """
    :param kind: `trigger`, `action` or `channel`.
    :param type_name: A type of that kind `_get_type_names` lists.
    :return: The fields of the type, with what a new action starts with, or what a
        trigger needs, what its message can read and what a sample event takes.
    """

    fields = _FIELDS_BY_KIND[kind](type_name)
    description = {
        "kind": kind,
        "type": type_name,
        "fields": describe_fields(fields),
    }
    if kind == "action":
        description["starter"] = _get_starter(type_name, fields)
    elif kind == "trigger":
        trigger_type = agent_trigger_type_registry.get_for_service_type(type_name)
        for field in description["fields"]:
            if field["name"] in trigger_type.needed_service_fields:
                field["required"] = True
        service_type = service_type_registry.get(type_name)
        description["event_paths"] = _get_event_paths(service_type)
        sample = service_type.sample_event_serializer_class()
        description["sample_event"] = describe_fields(sample.fields)
    return description


def _get_event_paths(service_type: ServiceType) -> list[str]:
    """
    :param service_type: The service type of a trigger.
    :return: What a trigger's message can read of an event, as in
        `get('trigger.fired_at')`.
    """

    # The schema of a type only lists all of these for a service that has them.
    service = service_type.model_class(sample_data={"data": {}})
    if isinstance(service, LocalBaserowTableService):
        service.table = Table(id=0)
    if service_type.returns_list(service):
        context = service_type.get_event_context(service, {"results": []})
        names = [ROWS_PATH, *context]
    else:
        names = service_type.generate_schema(service)["properties"]
    return [f"trigger.{name}" for name in (FIRED_AT_PATH, *names)]


def _get_starter(type_name: str, fields: Fields) -> dict[str, Any]:
    """
    :param type_name: An action type.
    :param fields: What `get_action_fields` returned for it.
    :return: What a new action of the type starts with. Its formulas name the inputs
        as a client does, so the IDs, which are new each time, are left out.
    """

    starter = agent_action_type_registry.get(type_name).get_defaults()
    input_names = {item["id"]: item["name"] for item in starter["inputs"]}
    return {
        **starter,
        "inputs": [
            {name: value for name, value in item.items() if name != "id"}
            for item in starter["inputs"]
        ],
        "service": map_formulas(
            fields,
            starter["service"],
            lambda path, value: to_readable_formula(value, input_names),
        ),
    }


def _list_integrations(
    user: AbstractUser, agent: AgentApplication
) -> list[dict[str, Any]]:
    """
    :param user: The user the tool acts for.
    :param agent: The Agent whose actions would use them.
    :raises PermissionException: When the user may not list the Agent's integrations.
    :return: The Agent's own integrations and the workspace's, without the connected
        apps, which no action uses.
    """

    service = IntegrationService()
    _, _, shared = service.get_workspace_integrations(user, agent)
    return [
        {
            "integration_id": integration.id,
            "type": integration.get_type().type,
            "name": integration.name,
        }
        for integration in [*service.get_integrations(user, agent), *shared]
        if not isinstance(integration, MCPServerIntegration)
    ]


@tool_execution
def list_agent_options(
    ctx: ToolContext,
    describe: DescribedTypes = [],
    agent_id: IntegrationsOfAgent = None,
) -> dict[str, Any]:
    """
    List what an Agent in this workspace can be given: the tools, the models it can
    reply with and how much they can reason, the trigger, action and channel types,
    the identities it can act as, and the integrations its actions can use.

    Read it before building or changing an Agent, and give the Agent the smallest
    set of tools that does the job. An Agent needs one of the listed models to reply;
    when none is listed, no model is enabled for Agents in the workspace.

    A type whose available is false needs another license, or isn't set up on this
    instance. To read the fields of a type, pass its name in describe: described then
    holds its fields, for an action the starter a new one begins with, and for a
    trigger the event_paths its message can read and the fields of a sample_event
    that test_agent can test it with. In a
    formula field, plain text is used as it is, and
    {"formula": "get('tool_input.body')"} reads the action's input named body.

    integrations is empty unless you pass agent_id. It never holds credentials.

    identities.selectable are the ones the user may pick with run_as_identity_id.
    new_identity can only be used when identities.can_create is true; when it is
    false, identities.cannot_create_because says why.
    """

    with readable_errors():
        tools = AgentService().get_available_tools(ctx.user, ctx.workspace.id)
        integrations = (
            _list_integrations(ctx.user, get_visible_agent(ctx, agent_id))
            if agent_id is not None
            else []
        )
    return {
        "tools": [tool for tool in tools if not tool["deactivated"]],
        "models": enabled_models(ctx.workspace),
        "reasoning_efforts": REASONING_EFFORT_CHOICES,
        "identities": identity_options(ctx.user, ctx.workspace),
        "integrations": integrations,
        **{
            f"{kind}_types": [
                {"type": name, "available": _is_available(kind, name, ctx.workspace)}
                for name in names
            ]
            for kind, names in _get_type_names().items()
        },
        "described": _describe_types(describe),
    }
