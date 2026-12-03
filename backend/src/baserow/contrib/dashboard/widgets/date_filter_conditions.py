from copy import deepcopy

from baserow.core.formula import (
    BaserowFormula,
    BaserowFormulaException,
    BaserowFormulaObject,
    get_parse_tree_for_formula,
)
from baserow.core.formula.literals import get_direct_reference_path, unwrap_expression
from baserow.core.formula.types import BASEROW_FORMULA_MODE_RAW

from .models import DateFilterWidget


def reset_incompatible_conditions(links, widget_id, mode):
    """Leave the original links intact for undo and clear only invalid operands."""
    links = deepcopy(links)
    widget_path = ["widget_data", str(widget_id)]
    for link in links:
        for branch in ("group", "alternative_group"):
            for condition in (link.get(branch) or {}).get("filters", []):
                value = BaserowFormulaObject.to_formula(condition.get("value", ""))
                if _incompatible(value, widget_path, mode):
                    condition["value"] = {**value, "formula": ""}
    return links


def _incompatible(
    value: BaserowFormulaObject, widget_path: list[str], mode: str
) -> bool:
    """Only clear a formula when its use of the widget conflicts with the new mode."""
    if not value["formula"] or value["mode"] == BASEROW_FORMULA_MODE_RAW:
        return False

    def conflicts(expr, expected=None):
        expr = unwrap_expression(expr)
        if isinstance(expr, BaserowFormula.BinaryOpContext):
            return any(conflicts(arg) for arg in expr.expr())
        if not isinstance(expr, BaserowFormula.FunctionCallContext):
            return False

        name = expr.func_name().getText().lower()
        args = expr.expr()
        if name == "get":
            path = get_direct_reference_path(expr)
            if path == widget_path:
                return expected is not None and mode != expected
            return mode == DateFilterWidget.Mode.DATE and path in (
                widget_path + ["start"],
                widget_path + ["end"],
            )
        if name == "if" and len(args) == 3:
            predicate, when_true, when_false = args
            predicate = unwrap_expression(predicate)
            if isinstance(predicate, BaserowFormula.BooleanLiteralContext):
                return conflicts(
                    when_true if predicate.TRUE() else when_false, expected
                )
            return (
                conflicts(predicate)
                or conflicts(when_true, expected)
                or conflicts(when_false, expected)
            )

        # get_property consumes a range, whereas e.g. is_empty accepts either shape.
        if name == "get_property" and args:
            if conflicts(args[0], DateFilterWidget.Mode.RANGE):
                return True
            args = args[1:]
        return any(conflicts(arg) for arg in args)

    try:
        expr = get_parse_tree_for_formula(value["formula"]).expr()
        return conflicts(expr, DateFilterWidget.Mode.DATE)
    except (BaserowFormulaException, RecursionError, ValueError):
        # An unfinished formula is still editable.
        return False
