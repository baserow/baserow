import pytest

from baserow.core.formula import BaserowFormulaObject, resolve_formula
from baserow.core.formula.literals import quote_string, read_string_literal
from baserow.core.formula.registries import formula_runtime_function_registry


@pytest.mark.parametrize(
    "text",
    [
        "",
        'It\'s "new"',
        "'quoted'",
        "ends with \\",
        r"C:\new\'s",
        "two\nlines",
        "get('x')",
        "/* no comment */ // either",
        "naïve 日本語 🎉",
    ],
)
def test_a_quoted_text_resolves_and_reads_as_that_text(text):
    literal = quote_string(text)
    formula = BaserowFormulaObject.create(literal)

    assert resolve_formula(formula, formula_runtime_function_registry, {}) == text
    assert read_string_literal(literal) == text


@pytest.mark.parametrize(
    "formula, text",
    [
        (r'"say \"it\'s\""', r'say "it\'s"'),
        (" ('spaced') ", "spaced"),
        ("5", None),
        ("concat('a','b')", None),
        ("'Managers' Week'", None),
        ("", None),
    ],
)
def test_only_one_string_literal_is_read(formula, text):
    assert read_string_literal(formula) == text
