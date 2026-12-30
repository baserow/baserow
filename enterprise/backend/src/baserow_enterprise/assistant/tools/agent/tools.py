"""Kuma's Agent tools: the shared ones, with a status, navigation and next steps."""

import time
from typing import Annotated, Any
from uuid import UUID

from django.utils.translation import gettext as _

from pydantic import Field
from pydantic_ai import RunContext

from baserow.contrib.agent.constants import AgentReadinessState
from baserow.contrib.agent.models import AgentReplyStatus
from baserow.contrib.agent.tools import agents as shared_agents
from baserow.contrib.agent.tools import options as shared_options
from baserow.contrib.agent.tools import testing as shared_testing
from baserow.contrib.agent.tools.types import AgentSetup
from baserow.core.models import Workspace
from baserow_enterprise.assistant.action_memory import was_cut
from baserow_enterprise.assistant.deps import AssistantDeps
from baserow_enterprise.assistant.tools.shared import ToolInputError
from baserow_enterprise.assistant.tools.toolset import AssistantFunctionToolset
from baserow_enterprise.assistant.types import AgentNavigationType

UNSETTLED_STATUSES = (AgentReplyStatus.QUEUED, AgentReplyStatus.RUNNING)
# Replies run on Kuma's own queue: a longer wait could hold the worker they need.
TEST_RESULT_WAIT_SECONDS = 10
TEST_RESULT_POLL_SECONDS = 1
# Whoever knows the address of such a trigger can start the Agent, so no tool reads it.
ADDRESS_BY_TRIGGER_TYPE = {
    "http_trigger": "the webhook's URL",
    "email_trigger": "the email address to write to",
}


def _what_runs(after: dict[str, Any]) -> str:
    """
    :param after: The Agent's setup after the change.
    :return: What Kuma tells the user about what starts the Agent and what is
        still turned off, for the triggers and actions as they are now.
    """

    running = [t["name"] or t["type"] for t in after["triggers"] if t["enabled"]]
    off = [
        *(t for t in after["triggers"] if not t["enabled"]),
        *(a for a in after["actions"] if not a["enabled"]),
    ]
    steps = []
    if running:
        steps.append(
            f"A trigger is on ({', '.join(running)}), so the Agent runs by itself."
        )
    elif after["triggers"]:
        steps.append(
            "The Agent doesn't run by itself until the user turns a trigger on in "
            "the Agent's Configuration."
        )
    else:
        steps.append("The Agent has no trigger: it only replies in a conversation.")
    if off:
        steps.append(
            "Name every trigger and action that is turned off: the user turns "
            "them on in the Agent's Configuration, where credentials for actions "
            "are entered too."
        )
    run_as = after["run_as"]
    if run_as and not run_as["available"]:
        steps.append(
            "Tell the user the identity the Agent acts as is trashed or gone, so "
            "its tools are refused until it acts as another one."
        )
    return " ".join(steps)


def _what_changed_about_triggers(result: dict[str, Any]) -> list[str]:
    """
    :param result: What the shared apply_agent_setup returned.
    :return: What Kuma tells the user about the triggers this change turned off,
        and where to copy the address of the ones it added.
    """

    steps = []
    if turned_off := result["triggers_turned_off"]:
        names = ", ".join(t["name"] or t["type"] for t in turned_off)
        steps.append(
            f"This change turned a trigger off ({names}): say so, and that the user "
            "turns it back on in the Agent's Configuration."
        )
    before = {
        t["trigger_id"] for t in (result["previous_setup"] or {}).get("triggers", [])
    }
    added = {
        t["type"] for t in result["setup"]["triggers"] if t["trigger_id"] not in before
    }
    addresses = [
        address for name, address in ADDRESS_BY_TRIGGER_TYPE.items() if name in added
    ]
    if addresses:
        steps.append(
            f"Tell the user to copy {' and '.join(addresses)} from the trigger in the "
            "Agent's Configuration: you can't see it."
        )
    return steps


def _next_steps(workspace: Workspace, result: dict[str, Any]) -> str:
    """
    :param workspace: The chat's workspace.
    :param result: What the shared apply_agent_setup returned.
    :return: What Kuma tells the user after the change, and what it can do next.
    """

    after = result["setup"]
    steps = [
        "Tell the user what the Agent does now.",
        *_what_changed_about_triggers(result),
        _what_runs(after),
    ]
    if result["tools_turned_on"]:
        steps.append(
            "The Agent now acts as an identity, which turned on the tools it was set "
            "up with: name each one in tools_turned_on and whether it asks first."
        )
    steps += [f"Tell the user: {warning}" for warning in result["warnings"]]
    if after["readiness"] == AgentReadinessState.READY:
        steps.append(
            "You can offer a test, which runs the Agent in a test conversation where "
            "every change asks first. Only start one when the user asks."
        )
        return " ".join(steps)
    missing = ", ".join(after["readiness_errors"]) or "its configuration"
    steps.append(
        f"The Agent is saved but not ready, so it can't reply or run: {missing} is "
        "missing or unavailable. Say so plainly."
    )
    steps.append(
        "Set the missing values with apply_agent_setup; models come from "
        "list_agent_options."
        if shared_options.enabled_models(workspace)
        else "No model is enabled for Agents in this workspace: tell the user to "
        "enable one in the workspace's generative AI settings."
    )
    return " ".join(steps)


def list_agents(
    ctx: RunContext[AssistantDeps],
    thought: Annotated[
        str, Field(description="Brief reasoning for calling this tool.")
    ],
) -> dict[str, Any]:
    """\
    List the Agents in the workspace: a summary of each, without instructions.

    WHEN to use: Before creating an Agent (to reuse one with the same purpose) and to find the Agent the user names, to edit or test it. Read the full setup of one with get_agent.
    RETURNS: Each Agent's ID, name, readiness, identity, tools, triggers and action names.
    """

    ctx.deps.tool_helpers.update_status(_("Listing agents..."))
    return shared_agents.list_agents(ctx.deps.tool_context())


def get_agent(
    ctx: RunContext[AssistantDeps],
    agent_id: Annotated[int, Field(description="The Agent's ID from list_agents.")],
    thought: Annotated[
        str, Field(description="Brief reasoning for calling this tool.")
    ],
) -> dict[str, Any]:
    """\
    Read one Agent's full setup: instructions, model, identity, tools, triggers and actions.

    WHEN to use: Before editing an Agent. The result shows what is saved; apply_agent_setup takes changes to it: grant_tools and revoke_tools for allowed_tools, run_as_identity_id for run_as, add_triggers, update_triggers, turn_off_triggers and remove_triggers for triggers, add_actions and remove_actions for actions.
    """

    tool_context = ctx.deps.tool_context()
    agent = shared_agents.get_visible_agent(tool_context, agent_id)
    ctx.deps.tool_helpers.update_status(
        _("Reading agent %(name)s...") % {"name": agent.name}
    )
    return shared_agents.get_agent(tool_context, agent_id)


def list_agent_options(
    ctx: RunContext[AssistantDeps],
    thought: Annotated[
        str, Field(description="Brief reasoning for calling this tool.")
    ],
    describe: shared_options.DescribedTypes = [],
) -> dict[str, Any]:
    """\
    List what an Agent in this workspace can be given: the tools, the models it can reply with, the trigger and action types, and the identities it can act as.

    WHEN to use: Before building or changing an Agent. Give an Agent the smallest set of tools that does the job. An Agent needs one of the listed models to reply; when none is listed, no model is enabled for Agents in the workspace.
    TYPES: A type whose available is false needs another license, or isn't set up on this instance. Pass the trigger types you are about to add or change in describe: described then holds the fields of each.
    IDENTITIES: identities.selectable are the ones the user may pick with run_as_identity_id. Only when identities.can_create is true can new_identity be used; its role is set for you, the lowest that covers the Agent's tools. When it is false, identities.cannot_create_because says why: tell the user that, in those words.
    """

    ctx.deps.tool_helpers.update_status(_("Listing what an agent can use..."))
    return shared_options.list_agent_options(ctx.deps.tool_context(), describe)


def apply_agent_setup(
    ctx: RunContext[AssistantDeps],
    setup: Annotated[AgentSetup, Field(description="The setup, or what to change.")],
    thought: Annotated[
        str, Field(description="Brief reasoning for calling this tool.")
    ],
    agent_id: Annotated[
        int | None,
        Field(description="The Agent to edit, or null to create a new Agent."),
    ] = None,
) -> dict[str, Any]:
    """\
    Create an Agent, or edit one, in a single call that carries the whole change.

    WHEN to use: The user asks to build, change or revert an Agent. Put every part of the request in one call.
    ASK: Only when you can't tell which table a new Agent works on, ask the user that one question with ask_user. Otherwise build straight away: how the Agent reads its event or decides goes in its instructions, not in a question. For an Agent that exists, never ask what its setup already says: read it with get_agent.
    HOW: Read list_agent_options first, with the trigger types you add in describe; for an edit find the Agent with list_agents and read it with get_agent. Grant the read tools the Agent needs to find its data, such as list_tables and list_table_rows, next to any tool that changes it, and every tool a granted tool lists in requires. Default to read-only tools. An Agent with tools needs an identity: run_as_identity_id, or new_identity when the user can create one. Never ask for API keys, passwords, SMTP credentials, recipients or URLs: actions are added turned off for the user to configure.
    LIMITS: You can't make an Agent run by itself. A trigger is added turned off and you can't turn one on: tell the user to turn it on in the Agent's Configuration once they've checked the Agent. A tool you grant that changes data asks first, every time it is called, and only the user turns that off or turns web fetch on, both in the Configuration. While a trigger is on, a change to the Agent's identity or, when it opens web pages or changes data without asking, its instructions is refused: ask the user whether to turn the triggers off in the same call with turn_off_triggers, or to make the change in the Configuration. When the user asks you to turn a trigger on, stop a tool asking first or turn on web fetch, don't ask a question about it: say you can't and that they do it in the Agent's Configuration.
    REVERT: To undo a change, call this tool with the revert.setup of that change's result, and tell the user what its revert.cannot_undo lists: a created Agent or identity stays, and what was deleted or turned off is the user's to bring back. A revert deletes the triggers and actions the change added: say so.
    TRIGGERS: To change a trigger, such as when a periodic one runs, send only what changes in update_triggers with its trigger_id: the rest stays. A trigger that really changes is turned off.
    RETURNS: The Agent's setup before and after the change, and how to revert it.
    """

    if setup.instructions and was_cut(setup.instructions):
        raise ToolInputError(
            "Not applied. These instructions are a copy that was cut short, so "
            "saving them would lose the rest.",
            hint="The full earlier text is gone from this chat. Tell the user you "
            "can't put the earlier instructions back and ask them to paste them.",
        )
    tool_context = ctx.deps.tool_context()
    if agent_id is None:
        status = _("Building agent %(name)s...") % {"name": setup.name or ""}
    else:
        agent = shared_agents.get_visible_agent(tool_context, agent_id)
        status = _("Changing agent %(name)s...") % {"name": agent.name}
    ctx.deps.tool_helpers.update_status(status)
    result = shared_agents.apply_agent_setup(tool_context, setup, agent_id)
    after = result["setup"]
    ctx.deps.tool_helpers.navigate_to(
        AgentNavigationType(
            type="agent", agent_id=after["agent_id"], agent_name=after["name"]
        )
    )
    next_steps = _next_steps(ctx.deps.workspace, result)
    # The next steps already repeat the warnings.
    del result["warnings"]
    return {**result, "next_steps": next_steps}


def test_agent(
    ctx: RunContext[AssistantDeps],
    agent_id: Annotated[int, Field(description="The Agent to test.")],
    prompt: Annotated[
        str,
        Field(
            description="The message the test opens with. To test a row trigger, "
            "give a row from list_rows with its id, or say the row is a sample that "
            "isn't saved so the Agent says what it would do instead of looking it "
            "up."
        ),
    ],
    thought: Annotated[
        str, Field(description="Brief reasoning for calling this tool.")
    ],
) -> dict[str, Any]:
    """\
    Start a test conversation with an Agent. Every tool that changes data, every tool of a connected app and every action asks first in it, so the test changes nothing without the user's say-so.

    WHEN to use: Only when the user asks to test or try an Agent. Find the Agent the user names with list_agents and test it as it is: never build or change an Agent in order to test it. Only a test shows what the Agent itself does: adding rows or doing its work with other tools shows your own work instead.
    RETURNS: The test conversation's ID and title. The Agent replies in the background: read the reply with get_agent_conversation.
    """

    tool_context = ctx.deps.tool_context()
    agent = shared_agents.get_visible_agent(tool_context, agent_id)
    ctx.deps.tool_helpers.update_status(
        _("Testing agent %(name)s...") % {"name": agent.name}
    )
    result = shared_testing.test_agent(tool_context, agent_id, prompt)
    ctx.deps.tool_helpers.navigate_to(
        AgentNavigationType(type="agent", agent_id=agent.id, agent_name=agent.name)
    )
    return {
        **result,
        "next_steps": "Call get_agent_conversation with this conversation_uuid to "
        "read the Agent's reply.",
    }


def _after_test(status: str, waiting: list[str], title: str) -> str:
    """
    :param status: The status of the Agent's reply.
    :param waiting: The tools whose calls wait for the user's decision.
    :param title: The test conversation's title, which the user finds it by.
    :return: What Kuma tells the user for this end of a test.
    """

    where = f'the conversation "{title}" on the Agent\'s page'
    if status in UNSETTLED_STATUSES:
        return (
            "The Agent is still replying. Call this tool once more; if it still "
            f"isn't done, tell the user to follow the reply in {where}."
        )
    if waiting:
        return (
            f"The Agent wants to call {', '.join(waiting)} and waits for the "
            f"user's decision. That is decided in {where}, not in this chat: tell "
            "the user to approve or reject it there. Don't ask them to approve it "
            "here."
        )
    if status == AgentReplyStatus.COMPLETED:
        return (
            "Report the Agent's reply as it is. If the reply asks a question, pass "
            f"the question on: the user answers it in {where}. Don't answer it "
            "yourself."
        )
    return (
        "The Agent's reply didn't complete. Tell the user the error, and that the "
        f"details are in {where}."
    )


def get_agent_conversation(
    ctx: RunContext[AssistantDeps],
    agent_id: Annotated[int, Field(description="The tested Agent.")],
    conversation_uuid: Annotated[
        UUID, Field(description="The conversation_uuid test_agent returned.")
    ],
    thought: Annotated[
        str, Field(description="Brief reasoning for calling this tool.")
    ],
) -> dict[str, Any]:
    """\
    Read the reply of a test conversation: its status, text, the tools it called and the calls waiting for the user's decision.

    WHEN to use: After test_agent. It waits up to 10 seconds for the reply. Do what next_steps says for the state the test is in.
    """

    ctx.deps.tool_helpers.update_status(_("Waiting for the agent's reply..."))
    tool_context = ctx.deps.tool_context()
    deadline = time.monotonic() + TEST_RESULT_WAIT_SECONDS
    while True:
        # The user can stop Kuma while it waits for the reply.
        ctx.deps.tool_helpers.raise_if_cancelled()
        result = shared_testing.get_agent_conversation(
            tool_context, agent_id, conversation_uuid
        )
        if result["status"] not in UNSETTLED_STATUSES or time.monotonic() >= deadline:
            break
        time.sleep(TEST_RESULT_POLL_SECONDS)
    waiting = [
        call["tool"]
        for message in result["messages"]
        for call in message.get("held_calls", [])
    ]
    return {
        **result,
        "next_steps": _after_test(result["status"], waiting, result["title"]),
    }


TOOL_FUNCTIONS = [
    list_agents,
    get_agent,
    list_agent_options,
    apply_agent_setup,
    test_agent,
    get_agent_conversation,
]
agent_toolset = AssistantFunctionToolset(TOOL_FUNCTIONS, max_retries=3)
