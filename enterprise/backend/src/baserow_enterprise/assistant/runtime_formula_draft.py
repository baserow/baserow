"""Validate a generated draft against the open input’s explorer without resolving data."""

import json
import re

from django.utils.translation import gettext as _

from pydantic_ai import Agent, ModelRetry, TextOutput

from baserow.core.formula import BaserowFormula, BaserowFormulaException
from baserow.core.formula.parser.formula_validation_visitor import (
    BaserowFormulaValidationVisitor,
    DeferredValue,
)
from baserow.core.formula.parser.parser import get_parse_tree_for_formula
from baserow.core.formula.registries import formula_runtime_function_registry
from baserow.core.generative_ai.lifecycle import run_agent_sync_with_model
from baserow_enterprise.assistant.model_profiles import UTILITY
from baserow_enterprise.assistant.tools.shared.formula_prompt import FORMULA_LANGUAGE


def _expression(expr):
    while isinstance(
        expr,
        (
            BaserowFormula.LeftWhitespaceOrCommentsContext,
            BaserowFormula.RightWhitespaceOrCommentsContext,
            BaserowFormula.BracketsContext,
        ),
    ):
        expr = expr.expr()
    return expr


class RuntimeFormulaDraftValidator(BaserowFormulaValidationVisitor):
    def __init__(self, references):
        super().__init__(formula_runtime_function_registry)
        self.paths = [
            re.compile(
                r"\.".join(
                    r"(?:\*|[0-9]+)" if part == "*" else re.escape(part)
                    for part in ref["path"].split(".")
                )
            )
            for ref in references
        ]

    def visitLookupFieldReference(self, ctx):
        raise ModelRetry("Use get() to reference data in a runtime formula.")

    def visitFunctionCall(self, ctx, function_name=None):
        if (function_name or ctx.func_name().getText().lower()) != "get":
            return super().visitFunctionCall(ctx, function_name)
        args = [_expression(arg) for arg in ctx.expr()]
        if len(args) != 1 or not isinstance(
            args[0], BaserowFormula.StringLiteralContext
        ):
            raise ModelRetry("Use get() with one literal reference path.")
        path = self.process_string(args[0])
        if not any(pattern.fullmatch(path) for pattern in self.paths):
            raise ModelRetry(f"Reference {path!r} is unavailable in this input.")
        return DeferredValue()

    def draft(self, formula, current_mode, allow_advanced):
        formula = formula.strip()
        if not formula or len(formula) > 100000:
            raise ModelRetry(
                "Return a nonempty expression of at most 100000 characters."
            )
        try:
            tree = get_parse_tree_for_formula(formula)
            self.visit(tree)
        except (BaserowFormulaException, ValueError, RecursionError) as exc:
            raise ModelRetry(str(exc)) from exc

        def template_part(expr):
            expr = _expression(expr)
            return isinstance(expr, BaserowFormula.StringLiteralContext) or (
                isinstance(expr, BaserowFormula.FunctionCallContext)
                and expr.func_name().getText().lower() == "get"
            )

        root = _expression(tree.expr())
        simple = template_part(root) or (
            isinstance(root, BaserowFormula.FunctionCallContext)
            and root.func_name().getText().lower() == "concat"
            and all(template_part(arg) for arg in root.expr())
        )
        if not allow_advanced and not simple:
            raise ModelRetry(
                "This input accepts only literal text, get(), or concat() of these."
            )
        mode = (
            "simple"
            if simple and (current_mode == "simple" or not allow_advanced)
            else "advanced"
        )
        return {"formula": formula, "mode": mode}


def generate_runtime_formula(prompt, parameters, profile):
    validator = RuntimeFormulaDraftValidator(parameters["references"])

    def validated_formula(formula: str) -> dict:
        return validator.draft(
            formula, parameters["draft"]["mode"], parameters["allow_advanced"]
        )

    agent = Agent(
        name="draft_runtime_formula",
        output_type=TextOutput(validated_formula),
        retries=3,
        instructions=FORMULA_LANGUAGE + "\nReturn only the replacement expression. "
        "Use only the supplied reference paths in get(). An array wildcard may also "
        "be replaced by a numeric index. In basic-only inputs, use literal text, "
        "a reference or concat() of these. Preserve the current expression when revising it.",
    )
    draft = run_agent_sync_with_model(
        agent,
        json.dumps({"request": prompt, **parameters}, ensure_ascii=False),
        model=profile.create_model(),
        model_settings=profile.get_settings(UTILITY),
        timeout_seconds=90,
    ).output
    return {
        "changed": False,
        "summary": _("Updated the formula."),
        "result": {"draft": draft},
    }
