"""Saved formulas must respect the row rendered by a collection element."""

from types import SimpleNamespace

import pytest

from baserow.contrib.builder.elements.models import Element
from baserow.contrib.builder.tools.formulas import BuilderFormulaContext
from baserow.contrib.builder.tools.types import (
    CollectionElementCreate,
    DataSourceCreate,
    DisplayElementCreate,
    ElementUpdate,
    LayoutElementCreate,
    TableColumnAdd,
    TableFieldConfig,
)
from baserow.core.formula import resolve_formula
from baserow.core.formula.registries import formula_runtime_function_registry
from baserow.core.tools.formula_utils import formula_object
from baserow_enterprise.assistant.tools.builder.tools import (
    create_collection_elements,
    create_data_sources,
    create_display_elements,
    create_layout_elements,
    update_element,
)
from baserow_enterprise.assistant.tools.shared import ToolInputError
from baserow_enterprise.assistant.tools.shared import agents as shared_agents

from .utils import make_test_ctx


@pytest.fixture
def repeated_rows(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    field = data_fixture.create_text_field(table=table, name="Title", primary=True)
    ctx = make_test_ctx(user, workspace)
    result = create_data_sources(
        ctx,
        page_id=page.id,
        data_sources=[
            DataSourceCreate(
                ref="rows", name="Rows", type="list_rows", table_id=table.id
            )
        ],
        thought="List the existing rows.",
    )
    data_source_id = result["created_data_sources"][0]["id"]
    create_collection_elements(
        ctx,
        page_id=page.id,
        elements=[
            CollectionElementCreate(ref="repeat", type="repeat", data_source="rows")
        ],
        thought="Render each row.",
    )
    create_layout_elements(
        ctx,
        page_id=page.id,
        elements=[
            LayoutElementCreate(
                ref="card", type="simple_container", parent_element="repeat"
            )
        ],
        thought="Group each card's contents.",
    )
    return ctx, page, field, data_source_id


@pytest.mark.django_db
@pytest.mark.parametrize("element_type", ["heading", "text"])
def test_repeated_display_formula_retries_fixed_first_row_reference(
    repeated_rows, monkeypatch, element_type
):
    ctx, page, field, ds_id = repeated_rows
    fixed = f"get('data_source.{ds_id}.0.field_{field.id}')"
    row_relative = f"get('current_record.field_{field.id}')"
    prompts = []

    def generate(_agent, prompt, **kwargs):
        prompts.append(prompt)
        return SimpleNamespace(
            output=shared_agents.FormulaGeneratorOutput(
                generated_formulas={
                    "value": fixed if len(prompts) == 1 else row_relative
                }
            )
        )

    monkeypatch.setattr(shared_agents, "run_agent_sync_with_model", generate)
    result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(
                ref="title",
                type=element_type,
                parent_element="card",
                value="$formula: the Title field from the Rows data source",
            )
        ],
        thought="Show each row's title.",
    )
    saved = Element.objects.get(id=result["created_elements"][0]["id"]).specific
    assert saved.value["formula"] == row_relative
    assert len(prompts) == 2
    assert "current_record" in prompts[1]
    assert "Feedback: None" not in prompts[1]
    assert not result.get("errors")

    context = BuilderFormulaContext(page)
    context.load_page_context()
    context.context[f"data_source.{ds_id}"] = [
        {field.db_column: "First"},
        {field.db_column: "Second"},
    ]
    context.context["current_record"] = context.context[f"data_source.{ds_id}"][1]
    assert (
        resolve_formula(saved.value, formula_runtime_function_registry, context)
        == "Second"
    )


@pytest.mark.django_db
def test_explicit_absolute_formula_inside_collection_is_preserved(
    repeated_rows, monkeypatch
):
    ctx, page, field, ds_id = repeated_rows
    absolute = f"get('data_source.{ds_id}.0.field_{field.id}')"

    def no_generation(*args, **kwargs):
        pytest.fail("An explicit valid expression must not be rewritten by a model")

    monkeypatch.setattr(shared_agents, "run_agent_sync_with_model", no_generation)
    result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(
                ref="first",
                type="text",
                parent_element="card",
                value=f"$formula: {absolute}",
            )
        ],
        thought="Display the explicitly requested first row.",
    )
    saved = Element.objects.get(id=result["created_elements"][0]["id"]).specific
    assert saved.value["formula"] == absolute
    assert not result.get("errors")


@pytest.mark.django_db
def test_collection_formula_can_reference_another_data_source(
    repeated_rows, data_fixture, monkeypatch
):
    ctx, page, field, ds_id = repeated_rows
    source = data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=page, table=field.table
    )
    absolute = f"get('data_source.{source.id}.0.id')"

    def generate(_agent, prompt, **kwargs):
        assert f"'data_source.{source.id}':" in prompt
        assert f"'data_source.{ds_id}':" not in prompt
        return SimpleNamespace(
            output=shared_agents.FormulaGeneratorOutput(
                generated_formulas={"value": absolute}
            )
        )

    monkeypatch.setattr(shared_agents, "run_agent_sync_with_model", generate)
    result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(
                ref="other",
                type="text",
                parent_element="card",
                value="$formula: the first ID from the other source",
            )
        ],
        thought="Show the shared reference next to each row.",
    )
    saved = Element.objects.get(id=result["created_elements"][0]["id"]).specific
    assert saved.value["formula"] == absolute
    assert not result.get("errors")


@pytest.mark.django_db
def test_collection_scope_is_removed_for_page_level_formula(repeated_rows, monkeypatch):
    ctx, page, field, ds_id = repeated_rows
    formulas = iter(
        [
            f"get('current_record.field_{field.id}')",
            f"get('data_source.{ds_id}.0.field_{field.id}')",
        ]
    )
    prompts = []

    def generate(_agent, prompt, **kwargs):
        prompts.append(prompt)
        return SimpleNamespace(
            output=shared_agents.FormulaGeneratorOutput(
                generated_formulas={"value": next(formulas)}
            )
        )

    monkeypatch.setattr(shared_agents, "run_agent_sync_with_model", generate)
    result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(
                ref="row",
                type="text",
                parent_element="card",
                value="$formula: the row title",
            ),
            DisplayElementCreate(
                ref="first", type="text", value="$formula: the first title on the page"
            ),
        ],
        thought="Show each row and a page-level summary.",
    )
    assert len(result["created_elements"]) == 2
    assert not result.get("errors")
    assert f"'data_source.{ds_id}':" not in prompts[0]
    assert f"'data_source.{ds_id}':" in prompts[1]
    assert "'current_record':" not in prompts[1]


@pytest.mark.django_db
@pytest.mark.parametrize("with_static_change", [False, True])
def test_failed_collection_formula_update_preserves_value_and_reports_error(
    repeated_rows, monkeypatch, with_static_change
):
    ctx, page, field, ds_id = repeated_rows
    result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(
                ref="title", type="text", parent_element="card", value="Original"
            )
        ],
        thought="Create a caption.",
    )
    element_id = result["created_elements"][0]["id"]
    monkeypatch.setattr(
        shared_agents,
        "run_agent_sync_with_model",
        lambda *a, **kw: SimpleNamespace(
            output=shared_agents.FormulaGeneratorOutput(
                generated_formulas={
                    "value": f"get('data_source.{ds_id}.0.field_{field.id}')"
                }
            )
        ),
    )
    result = update_element(
        ctx,
        page_id=page.id,
        element=ElementUpdate(
            element_id=element_id,
            value="$formula: the Title from this row",
            visibility="logged-in" if with_static_change else None,
        ),
        thought="Update the caption to the current row.",
    )
    saved = Element.objects.get(id=element_id).specific
    assert saved.value["formula"] == "'Original'"
    assert saved.visibility == ("logged-in" if with_static_change else "all")
    assert result["updated_fields"] == (["visibility"] if with_static_change else [])
    assert result["status"] == ("partial" if with_static_change else "error")
    assert result["errors"]
    assert "current_record" in result["errors"][0]


@pytest.mark.django_db
def test_partial_generated_update_reports_only_saved_fields(repeated_rows, monkeypatch):
    ctx, page, field, ds_id = repeated_rows
    created = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(
                ref="link",
                type="link",
                parent_element="card",
                value="Original",
                navigation_type="custom",
                navigate_to_url="/original",
            )
        ],
        thought="Create a navigable link.",
    )
    element_id = created["created_elements"][0]["id"]
    row_relative = f"get('current_record.field_{field.id}')"
    monkeypatch.setattr(
        shared_agents,
        "run_agent_sync_with_model",
        lambda *a, **kw: SimpleNamespace(
            output=shared_agents.FormulaGeneratorOutput(
                generated_formulas={"value": row_relative}
            )
        ),
    )
    result = update_element(
        ctx,
        page_id=page.id,
        element=ElementUpdate(
            element_id=element_id,
            value="$formula: this row's Title",
            navigate_to_url="$formula: this row's URL",
        ),
        thought="Update the text and destination.",
    )
    saved = Element.objects.get(id=element_id).specific
    assert saved.value["formula"] == row_relative
    assert saved.navigate_to_url["formula"] == "'/original'"
    assert result["status"] == "partial"
    assert result["updated_fields"] == ["value"]
    assert "navigate_to_url" in result["errors"][0]


@pytest.mark.django_db
@pytest.mark.parametrize("element_type", ["link", "image"])
@pytest.mark.parametrize("succeeds", [True, False])
@pytest.mark.parametrize("with_independent_change", [True, False])
def test_generated_url_update_applies_source_type_only_with_valid_formula(
    data_fixture, monkeypatch, element_type, succeeds, with_independent_change
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    ctx = make_test_ctx(user, workspace)
    original_formula = "'https://example.com/original'"
    generated_formula = "'https://example.com/generated'"
    if element_type == "link":
        destination = data_fixture.create_builder_page(builder=builder)
        element = data_fixture.create_builder_link_element(
            page=page,
            navigation_type="page",
            navigate_to_page_id=destination.id,
            navigate_to_url=formula_object(original_formula),
            value=formula_object("'Original'"),
        )
        source_field, old_source, new_source = "navigation_type", "page", "custom"
        formula_field, caption_field = "navigate_to_url", "value"
    else:
        uploaded_file = data_fixture.create_user_file(is_image=True)
        element = data_fixture.create_builder_image_element(
            page=page,
            image_source_type="upload",
            image_file=uploaded_file,
            image_url=formula_object(original_formula),
            alt_text=formula_object("'Original'"),
        )
        source_field, old_source, new_source = "image_source_type", "upload", "url"
        formula_field, caption_field = "image_url", "alt_text"

    requested = {
        source_field: new_source,
        formula_field: "$formula: the destination URL",
    }
    generated = {formula_field: generated_formula if succeeds else "get('missing.id')"}
    if with_independent_change:
        requested.update(
            visibility="logged-in",
            **{caption_field: "$formula: the caption"},
        )
        generated[caption_field] = "'Updated caption'"
    monkeypatch.setattr(
        shared_agents,
        "run_agent_sync_with_model",
        lambda *a, **kw: SimpleNamespace(
            output=shared_agents.FormulaGeneratorOutput(generated_formulas=generated)
        ),
    )

    result = update_element(
        ctx,
        page_id=page.id,
        element=ElementUpdate(element_id=element.id, **requested),
        thought="Switch to a generated URL and update the caption.",
    )

    element.refresh_from_db()
    assert getattr(element, source_field) == (new_source if succeeds else old_source)
    assert getattr(element, formula_field)["formula"] == (
        generated_formula if succeeds else original_formula
    )
    if element_type == "link":
        assert element.navigate_to_page_id == destination.id
    else:
        assert element.image_file_id == uploaded_file.id
    assert element.visibility == ("logged-in" if with_independent_change else "all")
    assert getattr(element, caption_field)["formula"] == (
        "'Updated caption'" if with_independent_change else "'Original'"
    )
    expected_fields = {source_field, formula_field} if succeeds else set()
    if with_independent_change:
        expected_fields.update(("visibility", caption_field))
    assert set(result["updated_fields"]) == expected_fields
    assert result["status"] == (
        "ok" if succeeds else "partial" if with_independent_change else "error"
    )
    assert bool(result.get("errors")) is not succeeds


@pytest.mark.django_db
@pytest.mark.parametrize("succeeds", [True, False])
def test_button_formula_label_alias_reports_saved_value(
    repeated_rows, monkeypatch, succeeds
):
    ctx, page, field, ds_id = repeated_rows
    created = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(
                ref="button", type="button", parent_element="card", value="Original"
            )
        ],
        thought="Create a button.",
    )
    element_id = created["created_elements"][0]["id"]
    generated = (
        f"get('current_record.field_{field.id}')"
        if succeeds
        else f"get('data_source.{ds_id}.0.field_{field.id}')"
    )
    monkeypatch.setattr(
        shared_agents,
        "run_agent_sync_with_model",
        lambda *a, **kw: SimpleNamespace(
            output=shared_agents.FormulaGeneratorOutput(
                generated_formulas={"value": generated}
            )
        ),
    )
    result = update_element(
        ctx,
        page_id=page.id,
        element=ElementUpdate(
            element_id=element_id, label="$formula: this row's Title"
        ),
        thought="Update the button's caption.",
    )
    saved = Element.objects.get(id=element_id).specific
    assert saved.value["formula"] == (generated if succeeds else "'Original'")
    assert result["updated_fields"] == (["label"] if succeeds else [])
    assert bool(result.get("errors")) is not succeeds


@pytest.mark.django_db
@pytest.mark.parametrize("succeeds", [True, False])
def test_record_selector_default_formula_reports_saved_value(
    repeated_rows, data_fixture, monkeypatch, succeeds
):
    ctx, page, field, ds_id = repeated_rows
    element = data_fixture.create_builder_record_selector_element(
        page=page, default_value=formula_object("'Original'")
    )
    generated = "get('user.id')" if succeeds else "get('missing.id')"
    monkeypatch.setattr(
        shared_agents,
        "run_agent_sync_with_model",
        lambda *a, **kw: SimpleNamespace(
            output=shared_agents.FormulaGeneratorOutput(
                generated_formulas={"default_value": generated}
            )
        ),
    )
    result = update_element(
        ctx,
        page_id=page.id,
        element=ElementUpdate(
            element_id=element.id, default_value="$formula: the selected record ID"
        ),
        thought="Update the record selector's default.",
    )
    element.refresh_from_db()
    assert element.default_value["formula"] == (generated if succeeds else "'Original'")
    assert result["updated_fields"] == (["default_value"] if succeeds else [])
    assert bool(result.get("errors")) is not succeeds


@pytest.mark.django_db
def test_generated_form_element_default_reads_only_the_form_inputs_before_it(
    data_fixture, monkeypatch
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    earlier = data_fixture.create_builder_input_text_element(
        page=page, default_value=formula_object("'Original'")
    )
    later = data_fixture.create_builder_input_text_element(page=page)
    ctx = make_test_ctx(user, workspace)
    reads_earlier = f"get('form_data.{earlier.id}')"
    reads_later = f"get('form_data.{later.id}')"
    prompts = []

    def generate(_agent, prompt, **kwargs):
        prompts.append(prompt)
        # The model insists on the later input, then settles for the earlier one.
        formula = reads_later if len(prompts) < 5 else reads_earlier
        return SimpleNamespace(
            output=shared_agents.FormulaGeneratorOutput(
                generated_formulas={"default_value": formula}
            )
        )

    monkeypatch.setattr(shared_agents, "run_agent_sync_with_model", generate)

    refused = update_element(
        ctx,
        page_id=page.id,
        element=ElementUpdate(element_id=earlier.id, default_value=reads_later),
        thought="Default the first input to the second one.",
    )

    earlier.refresh_from_db()
    assert earlier.default_value["formula"] == "'Original'"
    assert refused["status"] == "error"
    assert refused["updated_fields"] == []
    assert "reads only the form elements placed before it" in refused["errors"][0]
    # The first input is offered no form input, not even itself.
    assert len(prompts) == 3
    assert not any("'form_data':" in prompt for prompt in prompts)

    stored = update_element(
        ctx,
        page_id=page.id,
        element=ElementUpdate(
            element_id=later.id, default_value="$formula: what the first input holds"
        ),
        thought="Default the second input to the first one.",
    )

    later.refresh_from_db()
    assert later.default_value["formula"] == reads_earlier
    assert stored["updated_fields"] == ["default_value"]
    assert not stored.get("errors")
    # The second input's formula can read only the first input, not itself.
    assert len(prompts) == 5
    assert f"'form_data': {{'{earlier.id}': 'string'}}" in prompts[3]
    assert f"'{later.id}': 'string'" not in prompts[3]
    assert "placed before it" in prompts[4]


@pytest.mark.django_db
@pytest.mark.parametrize("column_type", ["text", "button"])
def test_new_table_column_rejects_implicit_generation_before_changes(
    repeated_rows: tuple, column_type: str
) -> None:
    ctx, page, field, ds_id = repeated_rows
    created = create_collection_elements(
        ctx,
        page_id=page.id,
        elements=[
            CollectionElementCreate(
                ref="table",
                type="table",
                data_source=ds_id,
                fields=[TableFieldConfig(name="Title", type="text")],
            )
        ],
        thought="Show a table.",
    )
    table = Element.objects.get(id=created["created_elements"][0]["id"]).specific
    original_fields = list(table.fields.values("id", "name", "config"))
    original_page_size = table.items_per_page
    key = "label" if column_type == "button" else "value"
    with pytest.raises(ToolInputError) as raised:
        update_element(
            ctx,
            page_id=page.id,
            element=ElementUpdate(
                element_id=table.id,
                items_per_page=2,
                add_table_columns=[
                    TableColumnAdd(
                        name="Computed",
                        type=column_type,
                        **{key: "$formula: combine the values from this row"},
                    )
                ],
            ),
            thought="Change the table.",
        )
    assert str(raised.value) == (
        f"Column 'Computed' has a {key} that is not a valid formula. For fixed "
        "text, put it in single quotes; to show data, set field_id or use a runtime "
        "formula such as get('current_record.field_<id>'). \"$formula:\" "
        "descriptions are generated only when a table is created. No changes were "
        "applied."
    )
    table.refresh_from_db()
    assert table.items_per_page == original_page_size
    assert list(table.fields.values("id", "name", "config")) == original_fields

    formula = f"get('current_record.field_{field.id}')"
    result = update_element(
        ctx,
        page_id=page.id,
        element=ElementUpdate(
            element_id=table.id,
            add_table_columns=[
                TableColumnAdd(
                    name="Computed", type=column_type, **{key: f"$formula: {formula}"}
                )
            ],
        ),
        thought="Apply the explicit row expression.",
    )
    assert result["updated_fields"] == ["add_table_columns"]
    assert table.fields.get(name="Computed").config[key]["formula"] == formula
