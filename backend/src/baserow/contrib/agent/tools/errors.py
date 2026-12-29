"""The refusals of the Agent's services, as errors a client can act on."""

from collections.abc import Iterator
from contextlib import contextmanager

from pydantic import ValidationError

from baserow.contrib.agent.action_tools.exceptions import (
    AgentActionLimitReached,
    AgentActionTypeNotAvailable,
)
from baserow.contrib.agent.exceptions import (
    AgentNotReady,
    AgentRunAsSubjectDoesNotExist,
)
from baserow.contrib.agent.triggers.exceptions import (
    AgentTriggerNoAccess,
    AgentTriggerTypeNotAvailable,
)
from baserow.core.chat_runs.exceptions import ChatRunLimitReached
from baserow.core.exceptions import PermissionException
from baserow.core.identities.exceptions import IdentityRoleDoesNotExist
from baserow.core.services.exceptions import ServiceMisconfigured
from baserow.core.tools.errors import ToolInputError, format_validation_error


@contextmanager
def readable_errors() -> Iterator[None]:
    """
    Turn the Agent's own refusals into errors the model can explain or act on,
    instead of exceptions that end its run.

    :raises ToolInputError: For each refusal of the Agent's services.
    """

    try:
        yield
    except AgentNotReady as exc:
        raise ToolInputError(
            "The Agent isn't ready to reply: it needs instructions and an "
            "enabled model.",
            hint="Read get_agent for what is missing and set it with "
            "apply_agent_setup; models come from list_agent_options. If no model is "
            "enabled, tell the user to enable one in the workspace's generative AI "
            "settings.",
        ) from exc
    except AgentTriggerNoAccess as exc:
        raise ToolInputError(
            "The Agent's identity can't read what this trigger watches.",
            hint="Run the Agent as an identity with access to the table, or "
            "watch a table it can read.",
        ) from exc
    except AgentTriggerTypeNotAvailable as exc:
        raise ToolInputError(
            f"The trigger type {exc} isn't available for this Agent.",
            hint="Use a trigger type from list_agent_options.",
        ) from exc
    except (AgentActionTypeNotAvailable, AgentActionLimitReached) as exc:
        message = (
            str(exc)
            if isinstance(exc, AgentActionLimitReached)
            else f"The action type {exc} isn't available for this Agent."
        )
        raise ToolInputError(message) from exc
    except AgentRunAsSubjectDoesNotExist as exc:
        raise ToolInputError(
            "The identity to run as does not exist in this workspace or is trashed.",
            hint="Use an identity from list_agent_options, or create one with "
            "new_identity when it says the user can.",
        ) from exc
    except ChatRunLimitReached as exc:
        raise ToolInputError(
            "The Agent is already running as many replies as it can.",
            hint="Tell the user to try the test again once one of them is done.",
        ) from exc
    except IdentityRoleDoesNotExist as exc:
        raise ToolInputError(
            "The new identity's role doesn't exist in this workspace.",
            hint="Use an existing identity from list_agent_options instead.",
        ) from exc
    except PermissionException as exc:
        raise ToolInputError(
            "Refused: the user's role in this workspace doesn't allow this. "
            "Building or changing an Agent needs the Builder role. Nothing was "
            "changed.",
            hint="Tell the user what they can't do; an admin can change their role.",
        ) from exc
    except ServiceMisconfigured as exc:
        raise ToolInputError(str(exc)) from exc
    except ValidationError as exc:
        raise ToolInputError(format_validation_error(exc)) from exc
