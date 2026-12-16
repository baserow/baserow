"""Explicit dispatch for targeted Kuma requests, without an action registry."""

import json

from django.utils.translation import gettext as _

from pydantic_ai import Agent, ModelRetry, TextOutput
from pydantic_ai.exceptions import AgentRunError

from baserow.contrib.database.views.handler import ViewHandler
from baserow.contrib.integrations.local_baserow.service_filters.handler import (
    get_target_type,
)
from baserow.core.handler import CoreHandler
from baserow_enterprise.assistant.service_filters import run_service_filter_request

from .exceptions import EditorGenerationFailed
from .runtime_formula_draft import generate_runtime_formula
from .view_conditions import run_view_action
from .view_utils import editor_result, generate


def _instructions(text: str) -> str:
    if not text.strip() or len(text) > 100000:
        raise ModelRetry("Return between 1 and 100000 characters of instructions.")
    return text.strip()


instructions_agent = Agent(
    name="draft_agent_instructions",
    output_type=TextOutput(_instructions),
    instructions="Write the agent's instructions in the user's language. Revise the "
    "current draft as requested, preserving its other requirements. Return only "
    "the instructions. Do not execute them or promise access to tools or data.",
)


def get_action_workspace(action, parameters):
    """Resolve the action's scope before checking assistant permissions."""
    if action in ("draft_service_filters", "update_service_filters"):
        target_type = get_target_type(parameters["kind"])
        return target_type.get_workspace(target_type.get_owner(parameters["id"]))
    if action in ("generate_runtime_formula", "generate_agent_instructions"):
        return CoreHandler().get_workspace(parameters["workspace_id"])
    if "view_id" in parameters:
        return ViewHandler().get_view(parameters["view_id"]).table.database.workspace
    raise ValueError(f"Unsupported assistant action: {action}")


def run_assistant_action(action, ctx, prompt, parameters, model_profile):
    """Execute a validated targeted action and return its common outcome."""
    if action in ("draft_service_filters", "update_service_filters"):
        draft = parameters["draft"] if action == "draft_service_filters" else None
        if draft is not None and (turns := parameters.get("previous_turns")):
            prompt = json.dumps(
                {"previous_turns": turns, "request": prompt}, ensure_ascii=False
            )
        result = run_service_filter_request(
            ctx,
            parameters["kind"],
            parameters["id"],
            prompt,
            model_profile=model_profile,
            table_id=parameters.get("table_id"),
            draft=draft,
        )
        output = {}
        if result.clarification_field_ids:
            output["clarification_field_ids"] = list(result.clarification_field_ids)
        if draft is not None:
            output["draft"] = result.as_editor_draft(draft)
        return {"changed": result.changed, "summary": result.summary, "result": output}
    if action in ("generate_runtime_formula", "generate_agent_instructions"):
        try:
            if action == "generate_agent_instructions":
                text = generate(instructions_agent, model_profile, prompt, **parameters)
                return editor_result(
                    _("Updated the instructions."), draft={"instructions": text}
                )
            return generate_runtime_formula(prompt, parameters, model_profile)
        except (AgentRunError, ModelRetry, TimeoutError) as exc:
            raise EditorGenerationFailed() from exc
    return run_view_action(action, ctx, prompt, parameters, model_profile)
