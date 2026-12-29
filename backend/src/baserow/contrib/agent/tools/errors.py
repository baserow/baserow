"""The refusals of the Agent's services, as errors a client can act on."""

from collections.abc import Iterator
from contextlib import contextmanager

from pydantic import ValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError

from baserow.api.exceptions import RequestBodyValidationException
from baserow.contrib.agent.action_tools.exceptions import (
    AgentActionDoesNotExist,
    AgentActionLimitReached,
    AgentActionTypeNotAvailable,
)
from baserow.contrib.agent.channels.exceptions import (
    AgentChannelDoesNotExist,
    AgentChannelTypeNotAvailable,
)
from baserow.contrib.agent.exceptions import (
    AgentConversationDoesNotExist,
    AgentConversationWaitingForApproval,
    AgentNotReady,
    AgentRunAsSubjectDoesNotExist,
    AgentTestEventNotMatching,
    AgentTestNoAccess,
)
from baserow.contrib.agent.triggers.exceptions import (
    AgentTriggerDoesNotExist,
    AgentTriggerNoAccess,
    AgentTriggerTypeNotAvailable,
)
from baserow.core.chat_runs.exceptions import ChatRunAlreadyActive, ChatRunLimitReached
from baserow.core.exceptions import PermissionException, UserNotInWorkspace
from baserow.core.identities.exceptions import IdentityRoleDoesNotExist
from baserow.core.services.exceptions import (
    SampleEventUnavailable,
    ServiceMisconfigured,
)
from baserow.core.tools.errors import (
    NOT_FOUND_MESSAGE,
    ToolInputError,
    classify_tool_error,
    format_validation_error,
)

_IDS_HINT = "Read the Agent's IDs with get_agent."
_LOCKED_TYPE_HINT = (
    "Tell the user that it needs another license, or isn't set up on this instance."
)

# The message and the hint for each refusal that needs nothing of its exception.
_REFUSALS: dict[type[Exception], tuple[str, str]] = {
    AgentNotReady: (
        "The Agent isn't ready to reply: it needs instructions and an enabled model.",
        "Read get_agent for what is missing and set it with apply_agent_setup; models "
        "come from list_agent_options. If no model is enabled, tell the user to "
        "enable one in the workspace's generative AI settings.",
    ),
    AgentTriggerNoAccess: (
        "The Agent's identity can't read what this trigger watches.",
        "Run the Agent as an identity with access to the table, or watch a table it "
        "can read.",
    ),
    AgentTestNoAccess: (
        "The user can't read what this trigger watches, so they can't test it.",
        "Tell the user that someone with access to the table can run the test.",
    ),
    AgentTestEventNotMatching: (
        "This event wouldn't start the trigger, so no test was started.",
        "Read the trigger's settings with get_agent, then send an event that matches "
        "them.",
    ),
    AgentTriggerDoesNotExist: ("The Agent has no such trigger.", _IDS_HINT),
    AgentChannelDoesNotExist: ("The Agent has no such channel.", _IDS_HINT),
    AgentActionDoesNotExist: ("The Agent has no such action.", _IDS_HINT),
    AgentChannelTypeNotAvailable: (
        "This workspace can't use this type of channel.",
        _LOCKED_TYPE_HINT,
    ),
    AgentConversationDoesNotExist: (
        "The Agent has no such conversation that the user can use this way.",
        "list_agent_conversations lists the ones the user can read. Only a test the "
        "user started can be continued.",
    ),
    AgentConversationWaitingForApproval: (
        "The Agent's last reply waits for a decision on a call, so nothing can be "
        "sent yet.",
        "Tell the user to decide it in Baserow, in this conversation on the Agent's "
        "page.",
    ),
    ChatRunAlreadyActive: (
        "The Agent is still replying in this conversation.",
        "Read it with get_agent_conversation until its status is no longer queued or "
        "running, then send the message again.",
    ),
    ChatRunLimitReached: (
        "The user or the workspace already has as many replies running as allowed.",
        "Tell the user to try the test again once one of them is done.",
    ),
    AgentRunAsSubjectDoesNotExist: (
        "The identity to run as does not exist in this workspace or is trashed.",
        "Use an identity from list_agent_options, or create one with new_identity "
        "when it says the user can.",
    ),
    IdentityRoleDoesNotExist: (
        "The new identity's role doesn't exist in this workspace.",
        "Use an existing identity from list_agent_options instead.",
    ),
}


@contextmanager
def readable_errors(role: str = "Builder") -> Iterator[None]:
    """
    Turn the Agent's own refusals into errors the model can explain or act on,
    instead of exceptions that end its run.

    :param role: The lowest workspace role that may do this.
    :raises ToolInputError: For each refusal of the Agent's services.
    """

    try:
        yield
    except tuple(_REFUSALS) as exc:
        message, hint = next(
            _REFUSALS[parent] for parent in type(exc).__mro__ if parent in _REFUSALS
        )
        raise ToolInputError(message, hint=hint) from exc
    except AgentTriggerTypeNotAvailable as exc:
        raise ToolInputError(
            f"This workspace can't use the trigger type {exc}.",
            hint=_LOCKED_TYPE_HINT,
        ) from exc
    except (AgentActionTypeNotAvailable, AgentActionLimitReached) as exc:
        message = (
            str(exc)
            if isinstance(exc, AgentActionLimitReached)
            else f"The action type {exc} isn't available for this Agent."
        )
        raise ToolInputError(message) from exc
    except UserNotInWorkspace as exc:
        raise ToolInputError(NOT_FOUND_MESSAGE) from exc
    except PermissionException as exc:
        raise ToolInputError(
            "Refused: the user's role in this workspace doesn't allow this. It needs "
            f"at least the {role} role. Nothing was changed.",
            hint="Tell the user what they can't do; an admin can change their role.",
        ) from exc
    except ServiceMisconfigured as exc:
        raise ToolInputError(str(exc)) from exc
    except SampleEventUnavailable as exc:
        raise ToolInputError(
            str(exc),
            hint="Read the trigger's settings with get_agent, and the fields of event "
            "with list_agent_options(describe=[its type]).",
        ) from exc
    except ValidationError as exc:
        raise ToolInputError(format_validation_error(exc)) from exc
    except (DRFValidationError, RequestBodyValidationException) as exc:
        raise ToolInputError(classify_tool_error(exc).message) from exc
