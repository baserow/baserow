"""
Shared formula generation agent factory.

Contains:
- ``FormulaGeneratorOutput``: Output model for the formula generator agent.
- ``get_formula_generator()``: Factory to create a formula generator with a custom prompt.
"""

from collections import Counter
from typing import TYPE_CHECKING, Any, Callable

from pydantic import BaseModel as PydanticBaseModel
from pydantic import Field
from pydantic_ai import Agent

from baserow.core.formula import resolve_formula
from baserow.core.formula.registries import formula_runtime_function_registry
from baserow.core.formula.types import (
    BASEROW_FORMULA_MODE_ADVANCED,
    BaserowFormulaObject,
)
from baserow.core.generative_ai.lifecycle import run_agent_sync_with_model
from baserow.core.tools.formula_utils import BaseFormulaContext
from baserow_enterprise.assistant.model_profiles import UTILITY

if TYPE_CHECKING:
    from baserow_enterprise.assistant.model_profiles import (
        ResolvedAssistantModelProfile,
    )


def _answer_keys(fields_to_resolve: dict) -> dict[str, Any]:
    """
    Map every key the formula model may answer with to its requested key.

    JSON object keys are always text, and a model given ``{892: {"name":
    "Entry"}}`` may answer with the described field name instead of the id.

    :param fields_to_resolve: The requested keys and their descriptions.
    :return: The accepted answer keys mapped to the requested keys.
    """

    answer_keys = {str(key): key for key in fields_to_resolve}
    names = {
        key: description.get("name")
        for key, description in fields_to_resolve.items()
        if isinstance(description, dict) and description.get("name")
    }
    name_counts = Counter(names.values())
    for key, name in names.items():
        if name_counts[name] == 1:
            answer_keys.setdefault(str(name), key)
    return answer_keys


class FormulaGeneratorOutput(PydanticBaseModel):
    """Output model for the formula generator agent."""

    generated_formulas: dict[str, str] = Field(
        description=(
            "A mapping of field identifiers to their generated formulas. "
            "Each key is a field id/name from `fields_to_resolve` and the value "
            "is the generated formula string."
        )
    )


def get_formula_generator(
    prompt: str,
    model_profile: "ResolvedAssistantModelProfile",
) -> Callable[[dict, BaseFormulaContext, int], dict[str, str]]:
    """
    Factory to create a formula generator with a custom prompt.

    :param prompt: The system prompt for the LLM describing available functions.
    :param model_profile: The model profile resolved for the assistant request.
    :return: A function that generates formulas from field descriptions.
    """

    formula_agent = Agent(
        output_type=FormulaGeneratorOutput,
        instructions=prompt,
        name="formula_agent",
    )

    def check_formula(generated_formula: str, context: BaseFormulaContext) -> str:
        """Validate a generated formula against the context.

        :param generated_formula: The formula to validate.
        :param context: The formula context used to resolve references.
        :return: A confirmation string when the formula is valid.
        :raises ValueError: If the formula cannot be resolved in the context.
        """

        try:
            resolve_formula(
                BaserowFormulaObject.create(
                    formula=generated_formula, mode=BASEROW_FORMULA_MODE_ADVANCED
                ),
                formula_runtime_function_registry,
                context,
            )
        except Exception as exc:
            raise ValueError(f"Generated formula is invalid: {str(exc)}")
        return "ok, the formula is valid"

    def generate_formulas(
        fields_to_resolve: dict,
        context: BaseFormulaContext,
        max_retries: int = 3,
    ) -> dict[str, str]:
        """
        Generate formulas for the given field descriptions.

        :param fields_to_resolve: Dict mapping field names to descriptions.
        :param context: Formula context with available data.
        :param max_retries: Number of retry attempts on validation failure.
        :return: Dict mapping field names to generated formulas.
        :raises ValueError: If no valid formulas could be generated.
        """
        feedback = ""
        valid_formulas = {}
        remaining = dict(fields_to_resolve)
        for __ in range(max_retries):
            if not remaining:
                break

            user_prompt = (
                f"Fields to resolve: {remaining}\n"
                f"(If prefixed with [optional], the field is not mandatory.)\n\n"
                f"Context: {context.get_formula_context()}\n\n"
                f"Context metadata: {context.get_context_metadata()}\n"
                f"(Metadata about the context fields, with refs and names "
                f"to assist in formula generation.)\n\n"
                f"Feedback: {feedback or 'None (first attempt)'}"
            )
            model = model_profile.create_model()
            try:
                result = run_agent_sync_with_model(
                    formula_agent,
                    user_prompt,
                    model=model,
                    model_settings=model_profile.get_settings(UTILITY),
                )
            except Exception as exc:
                feedback += f"Formula agent error: {str(exc)}\n"
                continue

            generated_formulas = result.output.generated_formulas
            keys_by_text = _answer_keys(remaining)
            answered = set()
            for raw_id, formula in generated_formulas.items():
                field_id = keys_by_text.get(str(raw_id))
                if field_id is None:
                    feedback += (
                        f"Unknown field id {raw_id}, expected one of "
                        f"{sorted(keys_by_text)}\n"
                    )
                    continue
                answered.add(field_id)
                try:
                    check_formula(formula, context)
                    valid_formulas[field_id] = formula
                    remaining.pop(field_id, None)
                except ValueError as exc:
                    feedback += (
                        f"Error for {field_id}, formula {formula} not valid: "
                        f"{str(exc)}\n"
                    )

            # Otherwise the next attempt reads the same feedback, or none at all.
            for field_id in [key for key in remaining if key not in answered]:
                feedback += f"No formula was returned for {field_id}\n"

            if not remaining:
                return valid_formulas

        # Return any valid formulas we have, or raise if none
        if valid_formulas:
            return valid_formulas
        else:
            raise ValueError(
                f"Failed to generate any valid formulas after "
                f"{max_retries} attempts. Feedback:\n{feedback}"
            )

    return generate_formulas
