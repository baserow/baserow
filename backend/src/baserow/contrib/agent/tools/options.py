"""What an Agent of the workspace can be given."""

from typing import Annotated, Any

from django.contrib.auth.models import AbstractUser

from pydantic import Field

from baserow.contrib.agent.application_types import AgentApplicationType
from baserow.contrib.agent.constants import AGENT_TRIGGER_TYPES_ENABLED
from baserow.contrib.agent.service import AgentService
from baserow.contrib.agent.triggers.data_providers import FIRED_AT_PATH, ROWS_PATH
from baserow.contrib.agent.triggers.handler import AgentTriggerHandler
from baserow.contrib.agent.triggers.registries import agent_trigger_type_registry
from baserow.contrib.database.table.models import Table
from baserow.contrib.integrations.local_baserow.models import LocalBaserowTableService
from baserow.core.handler import CoreHandler
from baserow.core.identities.handler import IdentityHandler
from baserow.core.identities.operations import CreateIdentityOperationType
from baserow.core.identities.service import IdentityService
from baserow.core.models import Workspace
from baserow.core.services.registries import ServiceType, service_type_registry
from baserow.core.tools import ToolContext, tool_execution
from baserow.core.tools.errors import ToolInputError

from .errors import readable_errors
from .service_values import Fields, describe_fields, get_editable_fields
from .types import ACTION_TYPES

DescribedTypes = Annotated[
    list[str],
    Field(
        description="The trigger types whose fields to read, by name, for example "
        '["periodic"]. Pass each one you are about to add or change, and no others. '
        "Leave it out to only see which types there are."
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
        raise _unknown_trigger_types([type_name])
    trigger_type = agent_trigger_type_registry.get_for_service_type(type_name)
    return get_editable_fields(
        service_type_registry.get(type_name),
        ("integration_id", *trigger_type.unused_service_fields),
    )


def _unknown_trigger_types(names: list[str]) -> ToolInputError:
    offered = AgentTriggerHandler().available_trigger_types()
    return ToolInputError(
        f"There is no trigger type named {', '.join(names)}.",
        hint=f"The trigger types are: {', '.join(offered)}.",
    )


def _describe_trigger_types(describe: list[str]) -> list[dict[str, Any]]:
    """
    :param describe: The names of trigger types.
    :raises ToolInputError: When a name is none of them.
    :return: Each type with its fields and what its message can read, in the order
        asked.
    """

    offered = AgentTriggerHandler().available_trigger_types()
    if unknown := [name for name in describe if name not in offered]:
        raise _unknown_trigger_types(unknown)
    return [_describe_trigger_type(name) for name in dict.fromkeys(describe)]


def _describe_trigger_type(type_name: str) -> dict[str, Any]:
    """
    :param type_name: A trigger type this instance offers.
    :return: The fields of the type, and which it needs, with what its message can
        read.
    """

    fields = describe_fields(get_trigger_fields(type_name))
    trigger_type = agent_trigger_type_registry.get_for_service_type(type_name)
    for field in fields:
        if field["name"] in trigger_type.needed_service_fields:
            field["required"] = True
    return {
        "type": type_name,
        "fields": fields,
        "event_paths": _get_event_paths(service_type_registry.get(type_name)),
    }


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


@tool_execution
def list_agent_options(
    ctx: ToolContext, describe: DescribedTypes = []
) -> dict[str, Any]:
    """
    List what an Agent in this workspace can be given: the tools, the models it can
    reply with, the trigger and action types, and the identities it can act as.

    Read it before building or changing an Agent, and give the Agent the smallest
    set of tools that does the job. An Agent needs one of the listed models to reply;
    when none is listed, no model is enabled for Agents in the workspace.

    A trigger type whose available is false needs another license, or isn't set up on
    this instance. To read the fields of one, pass its name in describe: described
    then holds its fields and the event_paths its message can read.

    identities.selectable are the ones the user may pick with run_as_identity_id.
    new_identity can only be used when identities.can_create is true; when it is
    false, identities.cannot_create_because says why.
    """

    with readable_errors():
        tools = AgentService().get_available_tools(ctx.user, ctx.workspace.id)
    return {
        "tools": [tool for tool in tools if not tool["deactivated"]],
        "models": enabled_models(ctx.workspace),
        "identities": identity_options(ctx.user, ctx.workspace),
        "trigger_types": [
            {
                "type": name,
                "available": not service_type_registry.get(name).is_deactivated(
                    ctx.workspace
                ),
            }
            for name in AgentTriggerHandler().available_trigger_types()
        ],
        "action_types": list(ACTION_TYPES),
        "described": _describe_trigger_types(describe),
    }
