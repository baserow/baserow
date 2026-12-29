"""
Telling formula values from literals. A value is a formula when it holds a
``$formula:`` description or looks like formula syntax (``get(``, ``concat(``,
``{{ }}``, ...). Anything else is a literal, stored as a quoted string. Shared by
the tools that write formulas for the builder and automations.
"""

import re

from baserow.core.formula.parser.exceptions import BaserowFormulaException
from baserow.core.formula.parser.generated.BaserowFormula import BaserowFormula
from baserow.core.formula.parser.parser import get_parse_tree_for_formula
from baserow.core.utils import to_path

FORMULA_PREFIX = "$formula:"

# An empty string literal, stored for a value that is missing or could not be set.
EMPTY_FORMULA = "''"

# The most names or paths a formula error lists.
MAX_LISTED_NAMES = 30

# Formula syntax written as a value: get('...'), concat(...), comparison
# functions, if(...), today(), now(). ``{{ ... }}`` is checked separately in
# ``needs_formula``, because a regex for it backtracks quadratically on a long
# value with many ``{{`` and no ``}}``.
# A function name must touch its parenthesis, so text such as "Order now (today
# only)" stays a literal. A whole value that is one call, such as
# "concat ('a', 'b')", is a formula even with a space before the parenthesis.
_FUNCTION_NAMES = (
    r"get|concat|equal|not_equal|greater_than|less_than"
    r"|greater_than_(?:or_)?equal|less_than_(?:or_)?equal"
)
RAW_FORMULA_RE = re.compile(
    r"\bget\(|\bconcat\("
    r"|\b(?:equal|not_equal|greater_than|less_than"
    r"|greater_than_(?:or_)?equal|less_than_(?:or_)?equal)\("
    r"|\bif\(|\btoday\(|\bnow\("
    rf"|^(?:{_FUNCTION_NAMES})\s+\(.*\)$",
    re.DOTALL,
)

# A string literal of a formula, quoted with ' or ", with backslash escapes.
STRING_LITERAL_RE = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"")


def needs_formula(value: str | None) -> bool:
    """
    Whether a value is a formula: it holds a ``$formula:`` description or looks
    like formula syntax.
    """

    if not value:
        return False
    stripped = value.strip()
    if FORMULA_PREFIX in stripped.lower() or _has_template_braces(stripped):
        return True
    return bool(RAW_FORMULA_RE.search(stripped))


def _has_template_braces(value: str) -> bool:
    """Whether the value holds a ``{{`` followed later by ``}}``."""

    start = value.find("{{")
    return start != -1 and value.find("}}", start + 2) != -1


def is_valid_formula(value: str) -> bool:
    """Whether the formula can be parsed."""

    try:
        get_parse_tree_for_formula(value)
    except (BaserowFormulaException, RecursionError):
        return False
    return True


def is_string_literal(value: str) -> bool:
    """
    Whether the formula is a single, complete string literal. Checking the first
    and last character isn't enough: ``'Managers' Week'`` looks quoted, but is
    invalid syntax.
    """

    try:
        tree = get_parse_tree_for_formula(value)
    except (BaserowFormulaException, RecursionError):
        return False
    return isinstance(tree.expr(), BaserowFormula.StringLiteralContext)


def is_direct_variable_reference(value: str) -> bool:
    """Recognize a single get call with a literal path without executing it."""

    try:
        expression = get_parse_tree_for_formula(value).expr()
    except (BaserowFormulaException, RecursionError):
        return False
    return (
        isinstance(expression, BaserowFormula.FunctionCallContext)
        and expression.func_name().getText().lower() == "get"
        and len(expression.expr()) == 1
        and isinstance(expression.expr(0), BaserowFormula.StringLiteralContext)
    )


def get_direct_reference_path(value: str) -> list[str] | None:
    """
    The path a formula reads when it is nothing but one get call with a literal
    path, however it is spelled: ``get('a.b')``, ``GET("a.b")``, in brackets or
    with spaces around it.

    :param value: The formula.
    :return: The path, or None when the formula is anything else.
    """

    try:
        call = _unwrap(get_parse_tree_for_formula(value).expr())
        if (
            not isinstance(call, BaserowFormula.FunctionCallContext)
            or call.func_name().getText().lower() != "get"
            or len(call.expr()) != 1
        ):
            return None
        argument = _unwrap(call.expr(0))
        if not isinstance(argument, BaserowFormula.StringLiteralContext):
            return None
        return to_path(_literal_text(argument))
    # A stored formula can make the parser raise anything.
    except Exception:
        return None


def read_string_literal(value: str) -> str | None:
    """
    The text of a formula that is nothing but one string literal, also in brackets
    or with spaces around it. The opposite of `quote_string`.

    :param value: The formula.
    :return: The text, or None when the formula is anything else.
    """

    try:
        literal = _unwrap(get_parse_tree_for_formula(value).expr())
    # A stored formula can make the parser raise anything.
    except Exception:
        return None
    if not isinstance(literal, BaserowFormula.StringLiteralContext):
        return None
    return _literal_text(literal)


def _literal_text(literal: BaserowFormula.StringLiteralContext) -> str:
    quoted = literal.getText()[1:-1]
    quote = "'" if literal.SINGLEQ_STRING_LITERAL() is not None else '"'
    return re.sub(rf"\\([{quote}\\])", r"\1", quoted)


def _unwrap(expr: BaserowFormula.ExprContext) -> BaserowFormula.ExprContext:
    while isinstance(
        expr,
        (
            BaserowFormula.BracketsContext,
            BaserowFormula.LeftWhitespaceOrCommentsContext,
            BaserowFormula.RightWhitespaceOrCommentsContext,
        ),
    ):
        expr = expr.expr()
    return expr


def wrap_static_string(value: str) -> str:
    """
    A literal as a formula string literal. A value that already is one (``'Submit'``)
    is kept, so it isn't quoted twice. Anything else is quoted by `quote_string`.
    """

    return value if is_string_literal(value) else quote_string(value)


def quote_string(value: str) -> str:
    """
    A text as a formula string literal, escaped the way the frontend does it, so
    apostrophes and backslashes still give a valid formula. A text that looks
    quoted is quoted again, so the formula always resolves to exactly the text.

    :param value: The text.
    :return: The string literal.
    """

    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"
