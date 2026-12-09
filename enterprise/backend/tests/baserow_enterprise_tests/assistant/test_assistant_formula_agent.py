"""
Unit tests for the formula validation tool used by the formula sub-agent.

The contract that matters is the exception *class*: pydantic-ai turns only
``ModelRetry`` into a retry prompt, so any other exception escaping this tool
aborts the user's entire turn instead of letting the agent fix its formula.
"""

from types import SimpleNamespace

import pytest
from pydantic_ai import ModelRetry
from pydantic_ai.messages import (
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import FunctionModel

from baserow_enterprise.assistant import model_profiles
from baserow_enterprise.assistant.tools.database import agents
from baserow_enterprise.assistant.tools.database import agents as database_agents
from baserow_enterprise.assistant.tools.database.agents import (
    GET_FORMULA_TYPE_TOOL_NAME,
    FormulaGenerationResult,
    _type_mismatch_hint,
    _verdict_must_be_backed_by_validation,
    get_formula_type_tool,
)
from baserow_enterprise.role.handler import RoleAssignmentHandler
from baserow_enterprise.role.models import Role

from .utils import create_fake_tool_helpers


@pytest.fixture
def formula_env(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database, name="Orders")
    data_fixture.create_text_field(table=table, name="Customer")
    data_fixture.create_number_field(table=table, name="Amount")
    return get_formula_type_tool(user, workspace), table


@pytest.mark.django_db
def test_valid_formula_returns_its_type(formula_env):
    validate, table = formula_env

    assert validate(table.id, "Label", "concat(field('Customer'), '!')") == "text"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula,expected_in_message",
    [
        ("or(true, true, true)", "or"),
        ("{Amount} + 1", "{"),
        ("weekday(field('Amount'))", "weekday"),
        ("field('Nonexistent')", "Nonexistent"),
    ],
    ids=["or-arity", "curly-braces", "unknown-function", "unknown-field"],
)
def test_invalid_formula_asks_the_model_to_retry(
    formula_env, formula, expected_in_message
):
    validate, table = formula_env

    with pytest.raises(ModelRetry) as exc_info:
        validate(table.id, "Broken", formula)

    assert expected_in_message in str(exc_info.value)


@pytest.mark.django_db
def test_rejection_lists_the_available_fields(formula_env):
    validate, table = formula_env

    with pytest.raises(ModelRetry) as exc_info:
        validate(table.id, "Broken", "field('Nonexistent')")

    message = str(exc_info.value)
    assert "Customer" in message
    assert "Amount" in message


@pytest.mark.django_db
def test_unknown_table_asks_the_model_to_retry_with_valid_ids(formula_env):
    validate, table = formula_env

    with pytest.raises(ModelRetry) as exc_info:
        validate(table.id + 999, "Broken", "field('Customer')")

    assert str(table.id) in str(exc_info.value)


@pytest.mark.django_db
def test_formula_referencing_its_own_field_asks_the_model_to_retry(formula_env):
    validate, table = formula_env

    with pytest.raises(ModelRetry) as exc_info:
        validate(table.id, "Label", "field('Label')")

    assert "its own field" in str(exc_info.value)


@pytest.mark.django_db
def test_table_outside_the_workspace_is_not_leaked(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    other_table = data_fixture.create_database_table(name="Secret")

    validate = get_formula_type_tool(user, workspace)

    with pytest.raises(ModelRetry):
        validate(other_table.id, "Broken", "field('Customer')")


@pytest.fixture
def hidden_table_env(enable_enterprise, enterprise_data_fixture):
    """
    A member who may use `table` but not `hidden`, which `table` links to through
    `Link`, and `readable`, which links to `hidden` through `Hidden link`.
    """

    admin = enterprise_data_fixture.create_user()
    member = enterprise_data_fixture.create_user()
    workspace = enterprise_data_fixture.create_workspace(user=admin, members=[member])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    readable = enterprise_data_fixture.create_database_table(database=database)
    hidden = enterprise_data_fixture.create_database_table(database=database)
    enterprise_data_fixture.create_text_field(table=table, name="Title", primary=True)
    enterprise_data_fixture.create_text_field(table=readable, name="Code", primary=True)
    enterprise_data_fixture.create_text_field(
        table=hidden, name="Secret name", primary=True
    )
    enterprise_data_fixture.create_number_field(table=hidden, name="Salary")
    enterprise_data_fixture.create_link_row_field(
        table=table, name="Link", link_row_table=hidden
    )
    enterprise_data_fixture.create_link_row_field(
        table=table, name="Readable link", link_row_table=readable
    )
    enterprise_data_fixture.create_link_row_field(
        table=readable, name="Hidden link", link_row_table=hidden
    )
    roles = RoleAssignmentHandler()
    roles.assign_role(
        member, workspace, role=Role.objects.get(uid="BUILDER"), scope=workspace
    )
    roles.assign_role(
        member, workspace, role=Role.objects.get(uid="NO_ACCESS"), scope=hidden
    )

    def message(user, formula):
        with pytest.raises(ModelRetry) as exc_info:
            get_formula_type_tool(user, workspace)(table.id, "Check", formula)
        return str(exc_info.value)

    def formula_type(user, formula):
        return get_formula_type_tool(user, workspace)(table.id, "Check", formula)

    return admin, member, message, formula_type


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula",
    [
        "lookup('Link', 'Salary')",
        # A type error would tell the field's type before the permission check.
        "upper(lookup('Link', 'Salary'))",
        # Errors elsewhere in the formula are reported as for a missing field.
        "concat(lookup('Link', 'Salary'), field('Missing'))",
    ],
)
def test_lookup_into_a_table_the_user_cannot_read_looks_unknown(
    hidden_table_env, formula
):
    admin, member, message, formula_type = hidden_table_env

    # The hidden field answers as a field that doesn't exist, but for its name.
    unknown = formula.replace("Salary", "Nonexistent")
    assert "unknown field" in message(member, formula)
    assert message(member, formula).replace("Salary", "Nonexistent") == message(
        member, unknown
    )
    assert formula_type(admin, "lookup('Link', 'Salary')") == "array"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula,link",
    [
        # The link's own values are the hidden table's primary field.
        ("field('Link')", "Link"),
        # Looking up a link reads the primary field of the table it links to.
        ("lookup('Readable link', 'Hidden link')", "Hidden link"),
    ],
)
def test_link_into_a_table_the_user_cannot_read_names_only_the_link(
    hidden_table_env, formula, link
):
    admin, member, message, formula_type = hidden_table_env

    error = message(member, formula)
    assert f"the field {link} links to a table you cannot read" in error
    assert "Secret name" not in error
    assert formula_type(admin, formula) == "array"
    assert formula_type(member, "lookup('Readable link', 'Code')") == "array"


@pytest.mark.django_db
def test_linked_table_permissions_are_checked_once_per_table(hidden_table_env, mocker):
    admin, member, message, formula_type = hidden_table_env
    spy = mocker.spy(agents, "permitted_tables")

    formula = "concat(" + ", ".join(["join(lookup('Readable link', 'Code'), ',')"] * 3)
    formula_type(member, formula + ", totext(count(field('Readable link'))))")

    assert spy.call_count == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula,conversion",
    [
        ("day(field('Customer'))", "todate"),
        ("upper(field('Amount'))", "totext"),
    ],
    ids=["text-into-date-slot", "number-into-text-slot"],
)
def test_type_mismatch_rejection_carries_a_conversion_hint(
    formula_env, formula, conversion
):
    """Pins the _USABLE_TYPES regex to the compiler wording in ast/tree.py."""

    validate, table = formula_env

    with pytest.raises(ModelRetry) as exc_info:
        validate(table.id, "Broken", formula)

    message = str(exc_info.value)
    assert "argument type mismatch" in message
    assert conversion in message


def test_no_usable_type_hint_says_restructure():
    hint = _type_mismatch_hint(
        "argument number 1 given to function x was of type text "
        "but there are no possible types usable here"
    )
    assert "restructure" in hint


def _tool_call(call_id: str, formula: str) -> ToolCallPart:
    return ToolCallPart(
        tool_name=GET_FORMULA_TYPE_TOOL_NAME,
        args={"table_id": 1, "field_name": "F", "formula": formula},
        tool_call_id=call_id,
    )


def _rejection(call_id: str) -> ToolReturnPart:
    return ToolReturnPart(
        outcome="retried",
        content="Invalid formula",
        tool_name=GET_FORMULA_TYPE_TOOL_NAME,
        tool_call_id=call_id,
    )


def _acceptance(call_id: str) -> ToolReturnPart:
    return ToolReturnPart(
        tool_name=GET_FORMULA_TYPE_TOOL_NAME, content="number", tool_call_id=call_id
    )


def _run_ctx(*parts) -> SimpleNamespace:
    return SimpleNamespace(messages=[SimpleNamespace(parts=list(parts))])


def _verdict(formula: str = "field('Amount') * 2", valid: bool = True):
    return FormulaGenerationResult(
        table_id=1,
        field_name="F",
        formula=formula,
        formula_type="number",
        is_formula_valid=valid,
        error_message="" if valid else "cannot be expressed",
    )


def test_valid_verdict_without_any_tool_call_is_sent_back():
    with pytest.raises(ModelRetry, match="never accepted"):
        _verdict_must_be_backed_by_validation(_run_ctx(), _verdict())


def test_valid_verdict_naming_a_rejected_formula_is_sent_back():
    ctx = _run_ctx(_tool_call("c1", "field('Amount') * 2"), _rejection("c1"))

    with pytest.raises(ModelRetry, match="never accepted"):
        _verdict_must_be_backed_by_validation(ctx, _verdict())


def test_valid_verdict_matches_the_accepted_formula_and_field():
    ctx = _run_ctx(_tool_call("c1", "field('Amount') * 2"), _acceptance("c1"))
    output = _verdict()

    assert _verdict_must_be_backed_by_validation(ctx, output) is output


@pytest.mark.parametrize("changed_field", ["table_id", "field_name"])
def test_valid_verdict_must_match_the_validated_field(changed_field):
    ctx = _run_ctx(_tool_call("c1", "field('Amount') * 2"), _acceptance("c1"))
    output = _verdict()
    if changed_field == "table_id":
        output.table_id = 2
    else:
        output.field_name = "Amount"

    with pytest.raises(ModelRetry, match="never accepted"):
        _verdict_must_be_backed_by_validation(ctx, output)


@pytest.mark.parametrize(
    "validated_formula,returned_formula",
    [
        ("field('Amount')  *\n2", "field('Amount') * 2"),
        ("field('Two  Spaces')", "field('Two Spaces')"),
        ("'two  spaces'", "'two spaces'"),
        ('"two  spaces"', '"two spaces"'),
    ],
    ids=["formatting", "field-reference", "single-quoted", "double-quoted"],
)
def test_valid_verdict_requires_the_exact_validated_formula(
    validated_formula, returned_formula
):
    ctx = _run_ctx(_tool_call("c1", validated_formula), _acceptance("c1"))

    with pytest.raises(ModelRetry, match="never accepted"):
        _verdict_must_be_backed_by_validation(ctx, _verdict(returned_formula))


def test_impossible_verdict_after_one_rejection_is_sent_back():
    ctx = _run_ctx(_tool_call("c1", "day(field('Customer'))"), _rejection("c1"))

    with pytest.raises(ModelRetry, match="materially different"):
        _verdict_must_be_backed_by_validation(ctx, _verdict(valid=False))


def test_impossible_verdict_after_retrying_the_same_formula_is_sent_back():
    ctx = _run_ctx(
        _tool_call("c1", "day( field('Customer') )"),
        _rejection("c1"),
        _tool_call("c2", "day(\nfield('Customer')\n)"),
        _rejection("c2"),
    )

    with pytest.raises(ModelRetry, match="materially different"):
        _verdict_must_be_backed_by_validation(ctx, _verdict(valid=False))


def test_impossible_verdict_backed_by_two_different_rejections_passes():
    ctx = _run_ctx(
        _tool_call("c1", "day(field('Customer'))"),
        _rejection("c1"),
        _tool_call("c2", "todate(field('Customer'), 'YYYY')"),
        _rejection("c2"),
    )
    output = _verdict(valid=False)

    assert _verdict_must_be_backed_by_validation(ctx, output) is output


@pytest.mark.parametrize("raw_table_id", [1, "1.0"])
def test_formula_generation_reuses_the_request_profile_and_owns_its_model(
    monkeypatch, raw_table_id
):
    lifecycle = []
    requested_models = []
    observed_settings = []

    def get_formula_type(table_id: int, field_name: str, formula: str) -> str:
        assert (table_id, field_name, formula) == (1, "F", "field('Amount') * 2")
        return "number"

    def respond(messages, info):
        observed_settings.append(info.model_settings)
        if any(
            isinstance(part, ToolReturnPart)
            for message in messages
            for part in message.parts
        ):
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name="final_result",
                        args=_verdict().model_dump(),
                        tool_call_id="result",
                    )
                ]
            )
        return ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name=GET_FORMULA_TYPE_TOOL_NAME,
                    args={
                        "table_id": raw_table_id,
                        "field_name": "F",
                        "formula": "field('Amount') * 2",
                    },
                    tool_call_id="validation",
                )
            ]
        )

    class LifecycleModel(FunctionModel):
        async def __aenter__(self):
            lifecycle.append("entered")
            return await super().__aenter__()

        async def __aexit__(self, *args):
            lifecycle.append("exited")
            return await super().__aexit__(*args)

    model = LifecycleModel(respond)

    def create_model(model_string):
        requested_models.append(model_string)
        return model

    monkeypatch.setattr(model_profiles, "RetryingModel", create_model)
    monkeypatch.setattr(
        database_agents,
        "get_formula_type_tool",
        lambda user, workspace: get_formula_type,
    )
    profile = model_profiles.ResolvedAssistantModelProfile(
        model_string="openai:gpt-4.1-mini",
        source="explicit",
        workspace=None,
        database_model=None,
    )

    result = database_agents.run_formula_generation(None, None, "Generate", profile)

    assert result.output == _verdict()
    assert requested_models == [profile.model_string]
    assert observed_settings == [profile.get_settings(model_profiles.UTILITY)] * 2
    assert lifecycle == ["entered", "exited"]
    validation_call = next(
        part
        for message in result.all_messages()
        for part in message.parts
        if isinstance(part, ToolCallPart)
        and part.tool_name == GET_FORMULA_TYPE_TOOL_NAME
    )
    assert validation_call.args_as_dict()["table_id"] == raw_table_id


@pytest.mark.django_db
def test_formula_fixer_contains_generator_failures(data_fixture, monkeypatch):
    """The fixer runs inside another except handler, so it must never raise."""

    from pydantic_ai.exceptions import UnexpectedModelBehavior

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database, name="Orders")
    data_fixture.create_text_field(table=table, name="Customer", primary=True)

    def raise_retries_exhausted(*args, **kwargs):
        raise UnexpectedModelBehavior("Exceeded maximum output retries (3)")

    monkeypatch.setattr(
        database_agents, "run_agent_sync_with_model", raise_retries_exhausted
    )

    tool_helpers = create_fake_tool_helpers()
    fix_formula = database_agents.make_formula_fixer(user, workspace, tool_helpers)

    assert fix_formula(table, "Total", "field('Missing') *") is None


class _StubContext:
    """Minimal BaseFormulaContext stand-in for the generation loop."""

    def get_formula_context(self) -> dict:
        return {}

    def get_context_metadata(self) -> dict:
        return {}


def _generation_env(monkeypatch, generated: dict, checked: list):
    from baserow_enterprise.assistant.tools.shared import agents as shared_agents

    monkeypatch.setattr(
        shared_agents,
        "run_agent_sync_with_model",
        lambda *a, **kw: SimpleNamespace(
            output=SimpleNamespace(generated_formulas=generated)
        ),
    )
    monkeypatch.setattr(
        shared_agents,
        "resolve_formula",
        lambda formula_object, registry, context: checked.append(
            formula_object["formula"]
        ),
    )
    return shared_agents.get_formula_generator(
        "prompt", create_fake_tool_helpers().model_profile
    )


def test_generated_formulas_apply_when_the_model_keys_them_as_strings(monkeypatch):
    """JSON object keys are strings; the request keys field ids as ints."""

    checked: list = []
    generate = _generation_env(
        monkeypatch, {"892": "get('previous_node.206.0.field_890')"}, checked
    )

    result = generate({892: {"name": "Entry"}}, _StubContext())

    assert result == {892: "get('previous_node.206.0.field_890')"}
    assert checked == ["get('previous_node.206.0.field_890')"]


def test_an_unrecognised_field_id_is_reported_instead_of_silently_dropped(monkeypatch):
    """Silent drops made three identical retries look like an empty failure."""

    generate = _generation_env(monkeypatch, {"999": "field('X')"}, [])

    with pytest.raises(ValueError) as exc_info:
        generate({892: {"name": "Entry"}}, _StubContext())

    assert "999" in str(exc_info.value)


def test_a_field_the_model_returned_no_formula_for_is_reported_on_retry(monkeypatch):
    """Without it, every retry read "None (first attempt)" and failed alike."""

    generate = _generation_env(monkeypatch, {}, [])
    from baserow_enterprise.assistant.tools.shared import agents as shared_agents

    run = shared_agents.run_agent_sync_with_model
    prompts = []
    monkeypatch.setattr(
        shared_agents,
        "run_agent_sync_with_model",
        lambda agent, prompt, **kw: prompts.append(prompt) or run(agent, prompt),
    )

    with pytest.raises(ValueError) as exc_info:
        generate({892: {"name": "Entry"}}, _StubContext())

    assert "No formula was returned for 892" in prompts[1]
    assert "No formula was returned for 892" in str(exc_info.value)


def test_generated_formulas_apply_when_the_model_keys_them_by_field_name(monkeypatch):
    """The request describes each field id with its name; either key is the field."""

    checked: list = []
    generate = _generation_env(
        monkeypatch, {"Entry": "get('previous_node.206.0.field_890')"}, checked
    )

    result = generate({892: {"name": "Entry"}, 893: {"name": "Source"}}, _StubContext())

    assert result == {892: "get('previous_node.206.0.field_890')"}
    assert checked == ["get('previous_node.206.0.field_890')"]
