import pytest

from baserow.contrib.agent.constants import HIDDEN_VALUE
from baserow.contrib.agent.tools.formulas import to_readable_formula, to_stored_formula
from baserow.core.formula.types import BaserowFormulaObject
from baserow.core.tools.errors import ToolInputError

COMPANY_ID = "3f0c1a52-6a0e-4a57-9d0c-0c5b1f0e7aa1"
EMAIL_ID = "9b2d7c1e-31f4-4a86-8f0a-5a4b8f6d2cc4"
DELETED_ID = "00000000-1111-4222-8333-444444444444"
IDS = {"company": COMPANY_ID, "email": EMAIL_ID}
NAMES = {input_id: name for name, input_id in IDS.items()}

TOO_DEEP = "(" * 2000 + "1" + ")" * 2000


@pytest.mark.parametrize(
    "sent, stored, mode",
    [
        ("", "", "simple"),
        (None, "", "simple"),
        ({"formula": ""}, "", "simple"),
        (5, "'5'", "simple"),
        (True, "'true'", "simple"),
        (
            {"formula": "concat('New, ', get( \"tool_input.company\" ))"},
            f"concat('New, ',get('tool_input.{COMPANY_ID}'))",
            "simple",
        ),
        (
            {"formula": "if(get('tool_input.email') = 'a, b', (1 + 2) * 3, 'no')"},
            f"if(get('tool_input.{EMAIL_ID}') = 'a, b',(1 + 2) * 3,'no')",
            "advanced",
        ),
        (
            {"formula": "concat('a',(concat('b',get('tool_input.company'))))"},
            f"concat('a',(concat('b',get('tool_input.{COMPANY_ID}'))))",
            "advanced",
        ),
        # Another provider is refused later, by the serializer.
        ({"formula": "get('trigger.rows')"}, "get('trigger.rows')", "simple"),
    ],
)
def test_a_value_is_stored_as_text_or_as_a_formula(sent, stored, mode):
    assert to_stored_formula(sent, IDS) == BaserowFormulaObject.create(stored, mode)


@pytest.mark.parametrize(
    "value",
    [
        "It's \"new\" \\ 'quoted'\nand get('x') 日本語 🎉",
        {"formula": "get('tool_input.email')"},
        {
            "formula": "concat(upper(get('tool_input.company')),', it\\'s ',"
            "concat(get('tool_input.email'),' (new)'))"
        },
        {"formula": "5 - (2 - 1)"},
    ],
)
def test_what_is_read_can_be_sent_back(value):
    stored = to_stored_formula(value, IDS)

    assert to_readable_formula(stored, NAMES) == value
    assert to_stored_formula(to_readable_formula(stored, NAMES), IDS) == stored


def test_the_text_of_a_filter_is_stored_unquoted():
    stored = to_stored_formula("it's 42", IDS, raw_text=True)

    assert stored == BaserowFormulaObject.create("it's 42", "raw")
    assert to_readable_formula(stored, NAMES) == "it's 42"


def test_a_formula_without_inputs_is_kept_as_it_was_written():
    formula = {"formula": "concat( 'Row: ',  get('trigger.rows') )"}

    stored = to_stored_formula(formula)

    assert stored["formula"] == formula["formula"]
    assert to_readable_formula(stored) == formula


@pytest.mark.parametrize(
    "stored, readable",
    [
        *[
            (formula, {"formula": formula})
            for formula in (
                f"get('tool_input.{DELETED_ID}')",
                r"get('tool_input.it\'s')",
                "get('')",
                "get()",
                f"get('tool_input.{COMPANY_ID}.name')",
                f"get(concat('tool_input.','{COMPANY_ID}'))",
                "concat(",
                "lookup('a','b')",
                "field('a')",
            )
        ],
        pytest.param(TOO_DEEP, {"formula": TOO_DEEP}, id="too deep"),
        (f"get('tool_input[{COMPANY_ID}]')", {"formula": "get('tool_input.company')"}),
        ("''", ""),
        ("  ", ""),
        (BaserowFormulaObject.create("get('x')", mode="raw"), "get('x')"),
    ],
)
def test_any_stored_formula_can_be_read(stored, readable):
    assert to_readable_formula(stored, NAMES) == readable


@pytest.mark.parametrize(
    "value, message",
    [
        ({"formula": "concat("}, "isn't a valid formula"),
        ({"formula": "lookup('a','b')"}, "isn't a valid formula"),
        ({"text": "x"}, "formula"),
        ({"formula": 5}, "formula"),
        (["a@example.com"], "as a string"),
        (f"Bearer {HIDDEN_VALUE}", "hidden value"),
        ({"formula": f"concat('{HIDDEN_VALUE}','x')"}, "hidden value"),
    ],
)
def test_a_value_that_cant_be_stored_is_refused(value, message):
    with pytest.raises(ToolInputError, match=message):
        to_stored_formula(value, IDS)


def test_an_unknown_input_is_refused_with_the_known_ones():
    with pytest.raises(ToolInputError, match="no input named phone") as error:
        to_stored_formula({"formula": "get( 'tool_input.phone' )"}, IDS)
    assert "company, email" in error.value.hint


@pytest.mark.parametrize(
    "path", ["'tool_input.company.name'", "concat('tool_input.','email')"]
)
def test_a_path_that_isnt_one_input_is_refused_with_how_to_write_it(path):
    with pytest.raises(
        ToolInputError, match=r"Write get\('tool_input\.<input name>'\)"
    ):
        to_stored_formula({"formula": f"upper(get({path}))"}, IDS)
