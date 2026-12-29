"""One formula, as it is stored and as a tool shows and accepts it."""

from typing import Any

from baserow.contrib.agent.action_tools.data_providers import (
    agent_action_data_provider_type_registry,
)
from baserow.contrib.agent.constants import HIDDEN_VALUE
from baserow.core.formula.literals import quote_string, read_string_literal
from baserow.core.formula.parser.exceptions import (
    BaserowFormulaException,
    BaserowFormulaSyntaxError,
)
from baserow.core.formula.parser.generated.BaserowFormula import BaserowFormula
from baserow.core.formula.parser.parser import get_parse_tree_for_formula
from baserow.core.formula.registries import DataProviderTypeRegistry
from baserow.core.formula.types import (
    BASEROW_FORMULA_MODE_ADVANCED,
    BASEROW_FORMULA_MODE_RAW,
    BASEROW_FORMULA_MODE_SIMPLE,
    BaserowFormulaObject,
)
from baserow.core.services.formula_importer import BaserowFormulaImporter
from baserow.core.tools.errors import ToolInputError
from baserow.core.utils import to_path

# The editor's simple mode turns any other function or operator into plain text.
_SIMPLE_MODE_FUNCTIONS = ("get", "concat")


class _InputRenamer(BaserowFormulaImporter):
    """Rewrites which input each `get('tool_input.<input>')` reads."""

    def __init__(self, new_names: dict[str, str]) -> None:
        """
        :param new_names: What to call each input, by what the formula calls it.
        """

        super().__init__(new_names)
        self.unknown: list[str] = []
        self.unreadable: list[str] = []
        self.mode = BASEROW_FORMULA_MODE_SIMPLE
        self._depth = 0

    def get_data_provider_type_registry(self) -> DataProviderTypeRegistry:
        return agent_action_data_provider_type_registry

    def _do_func_import(
        self,
        function_argument_expressions: list[BaserowFormula.ExprContext],
        function_name: str,
    ) -> str:
        # Simple mode can't open a `concat` inside another function either.
        nested_concat = function_name == "concat" and self._depth > 0
        if function_name not in _SIMPLE_MODE_FUNCTIONS or nested_concat:
            self.mode = BASEROW_FORMULA_MODE_ADVANCED
        self._depth += 1
        args = [expr.accept(self) for expr in function_argument_expressions]
        self._depth -= 1
        if function_name == "get" and len(args) == 1:
            args = [self._rename(args[0])]
        return f"{function_name}({','.join(args)})"

    def _rename(self, argument: str) -> str:
        text = read_string_literal(argument)
        path = to_path(text or "")
        if text is None or (path[:1] == ["tool_input"] and len(path) != 2):
            self.unreadable.append(f"get({argument})")
            return argument
        if path[:1] != ["tool_input"]:
            return argument
        if path[1] not in self.id_mapping:
            self.unknown.append(path[1])
            return argument
        return quote_string(f"tool_input.{self.id_mapping[path[1]]}")

    def visitBinaryOp(self, ctx: BaserowFormula.BinaryOpContext) -> str:
        self.mode = BASEROW_FORMULA_MODE_ADVANCED
        return super().visitBinaryOp(ctx)

    def visitLookupFieldReference(
        self, ctx: BaserowFormula.LookupFieldReferenceContext
    ) -> str:
        raise BaserowFormulaSyntaxError("'lookup' is not a supported function")


def refuse_hidden_value(value: Any) -> None:
    """
    :param value: A value to store, of any shape.
    :raises ToolInputError: When it holds the placeholder of a hidden value.
    """

    if HIDDEN_VALUE in str(value):
        raise ToolInputError(
            "A hidden value can only be sent back where it was, unchanged.",
            hint="Leave the field out to keep it, or send the whole new value.",
        )


def to_stored_formula(
    value: Any, input_ids: dict[str, str] | None = None, raw_text: bool = False
) -> BaserowFormulaObject:
    """
    :param value: Literal text, or `{"formula": "..."}` naming inputs by name.
    :param input_ids: The ID of each input, by name. None for a formula that reads
        something else than an action's inputs.
    :param raw_text: Whether literal text is stored unquoted, as filters keep it.
    :raises ToolInputError: When it can't be stored.
    :return: The formula to store.
    """

    refuse_hidden_value(value)
    if value is None or isinstance(value, (str, int, float)):
        text = _to_text(value)
        if raw_text:
            return BaserowFormulaObject.create(text, BASEROW_FORMULA_MODE_RAW)
        return BaserowFormulaObject.create(quote_string(text) if text else "")
    if (
        not isinstance(value, dict)
        or set(value) != {"formula"}
        or not isinstance(value["formula"], str)
    ):
        raise ToolInputError(
            'Send literal text as a string, or a formula as {"formula": "..."}.'
        )
    formula = value["formula"]
    if not formula.strip():
        return BaserowFormulaObject.create()
    renamer = _InputRenamer(input_ids or {})
    try:
        renamed = renamer.visit(get_parse_tree_for_formula(formula))
    except (BaserowFormulaException, RecursionError) as exc:
        raise ToolInputError(f"{formula!r} isn't a valid formula: {exc}") from exc
    if input_ids is None:
        return BaserowFormulaObject.create(formula, renamer.mode)
    hint = f"The action's inputs are: {', '.join(input_ids) or 'none'}."
    if renamer.unreadable:
        raise ToolInputError(
            f"{', '.join(dict.fromkeys(renamer.unreadable))} doesn't name one input. "
            "Write get('tool_input.<input name>').",
            hint=hint,
        )
    if renamer.unknown:
        raise ToolInputError(
            f"There is no input named {', '.join(dict.fromkeys(renamer.unknown))}.",
            hint=hint,
        )
    return BaserowFormulaObject.create(renamed, renamer.mode)


def _to_text(value: str | int | float | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def to_readable_formula(
    stored: BaserowFormulaObject | str, input_names: dict[str, str] | None = None
) -> str | dict[str, str]:
    """
    The opposite of `to_stored_formula`. It reads any stored formula: one that
    doesn't parse, or an input that no longer exists, is shown as it is stored.

    :param stored: The stored formula.
    :param input_names: The name of each input, by ID. None for a formula that reads
        something else than an action's inputs.
    :return: The text the formula always resolves to, or `{"formula": "..."}`.
    """

    stored = BaserowFormulaObject.to_formula(stored)
    formula = stored["formula"] or ""
    if stored.get("mode") == BASEROW_FORMULA_MODE_RAW:
        return formula
    if not formula.strip():
        return ""
    text = read_string_literal(formula)
    if text is not None:
        return text
    if input_names is None:
        return {"formula": formula}
    try:
        tree = get_parse_tree_for_formula(formula)
        return {"formula": _InputRenamer(input_names).visit(tree)}
    # A stored formula can make the parser raise anything.
    except Exception:
        return {"formula": formula}
