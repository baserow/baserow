"""What an Agent of the workspace can be given."""

from typing import Any

from django.contrib.auth.models import AbstractUser

from baserow.contrib.agent.application_types import AgentApplicationType
from baserow.contrib.agent.service import AgentService
from baserow.core.handler import CoreHandler
from baserow.core.identities.handler import IdentityHandler
from baserow.core.identities.operations import CreateIdentityOperationType
from baserow.core.identities.service import IdentityService
from baserow.core.models import Workspace
from baserow.core.tools import ToolContext, tool_execution

from .errors import readable_errors
from .types import ACTION_TYPES, TRIGGER_TYPES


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


@tool_execution
def list_agent_options(ctx: ToolContext) -> dict[str, Any]:
    """
    List what an Agent in this workspace can be given: the tools, the models it can
    reply with, the trigger and action types, and the identities it can act as.

    Read it before building or changing an Agent, and give the Agent the smallest
    set of tools that does the job. An Agent needs one of the listed models to reply;
    when none is listed, no model is enabled for Agents in the workspace.

    identities.selectable are the ones the user may pick with run_as_identity_id.
    new_identity can only be used when identities.can_create is true; when it is
    false, identities.cannot_create_because says why.
    """

    with readable_errors():
        tools = AgentService().get_available_tools(ctx.user, ctx.workspace.id)
    return {
        "tools": [tool for tool in tools if not tool["deactivated"]],
        "models": enabled_models(ctx.workspace),
        "trigger_types": list(TRIGGER_TYPES),
        "action_types": list(ACTION_TYPES),
        "identities": identity_options(ctx.user, ctx.workspace),
    }
