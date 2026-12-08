"""
Whether a formula can be stored is decided from the formula and what the page has,
without evaluating it.
"""

import pytest

from baserow.contrib.builder.tools import data_sources
from baserow.contrib.builder.tools.formulas import (
    current_record_of,
    earlier_form_inputs_of,
    formula_problem,
    page_formula_context,
)
from baserow.contrib.builder.tools.types import DataSourceChanges
from baserow.core.graph.types import GraphPointPosition


@pytest.fixture
def site(data_fixture, builder_ctx):
    page = data_fixture.create_builder_page(
        builder=builder_ctx["builder"],
        path="/item/:id",
        path_params=[{"name": "id", "type": "numeric"}],
        query_params=[{"name": "q", "type": "text"}],
    )
    table = data_fixture.create_database_table(
        database=data_fixture.create_database_application(
            workspace=builder_ctx["workspace"]
        )
    )
    fields = {
        "text": data_fixture.create_text_field(table=table, primary=True, name="Name"),
        "number": data_fixture.create_number_field(table=table),
        "date": data_fixture.create_date_field(table=table),
        "duration": data_fixture.create_duration_field(table=table),
        "select": data_fixture.create_multiple_select_field(table=table),
    }
    rows = data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=page, table=table, name="Rows"
    )
    row = data_fixture.create_builder_local_baserow_get_row_data_source(
        page=page, table=table, row_id="'1'", name="Row"
    )
    form_field = data_fixture.create_builder_input_text_element(page=page)
    return {
        **builder_ctx,
        "page": page,
        "fields": fields,
        "rows": rows,
        "row": row,
        "form_field": form_field,
    }


def problem(site, formula, **kwargs):
    return formula_problem(
        "value", formula, page_formula_context(site["page"]), **kwargs
    )


def row_path(site, field):
    return f"data_source.{site['rows'].id}.0.field_{site['fields'][field].id}"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "template",
    [
        "day(get('{date}'))",
        "datetime_format(get('{date}'), 'YYYY')",
        "greater_than(get('{number}'), 1)",
        "greater_than(get('{duration}'), 1)",
        "add(get('{text}'), 1)",
    ],
)
def test_functions_get_any_type_of_field(site, template):
    formula = template.format(
        date=row_path(site, "date"),
        number=row_path(site, "number"),
        duration=row_path(site, "duration"),
        text=row_path(site, "text"),
    )

    assert problem(site, formula) is None


@pytest.mark.django_db
def test_paths_the_page_has_are_accepted(site):
    rows, row = site["rows"].id, site["row"].id
    select = site["fields"]["select"].id
    for formula in [
        "add(get('page_parameter.id'), 1)",
        "get('page_parameter.q')",
        "get('user.email')",
        f"get('form_data.{site['form_field'].id}')",
        f"get('data_source.{rows}')",
        f"get('data_source.{rows}.0')",
        f"get('data_source.{rows}.5.id')",
        f"get('data_source.{rows}.*.field_{site['fields']['text'].id}')",
        f"get('data_source.{rows}.0.field_{select}.0.value')",
        f"get('data_source.{rows}.0.field_{select}.*.value')",
        f"get('data_source.{row}.field_{site['fields']['text'].id}')",
        f"get('data_source_context.{rows}.total_count')",
        "concat('a', get('user.id'), 'b')",
        "now()",
        "'just text'",
    ]:
        assert problem(site, formula) is None, formula


@pytest.mark.django_db
def test_a_data_source_of_the_shared_page_is_accepted(data_fixture, site):
    shared = data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=site["builder"].shared_page, name="Shared"
    )

    assert problem(site, f"get('data_source.{shared.id}.0.id')") is None


@pytest.mark.django_db
def test_a_data_source_without_a_table_reads_anything(data_fixture, site):
    empty = data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=site["page"], table=None, name="Empty"
    )

    assert problem(site, f"get('data_source.{empty.id}.0.field_1')") is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula,expected",
    [
        ("get('page_parameter.id'", "needs a formula"),
        ("the id of the page", "needs a formula"),
        ("   ", "needs a formula"),
        ("no_such_function(1)", "no_such_function"),
        ("upper('a', 'b')", "upper"),
        ("get('')", "not a valid formula"),
        ("add('abc', 1)", "not a valid formula"),
        ("get('nowhere.id')", "nowhere"),
        ("get('page_parameter.missing')", "missing"),
        ("get('page_parameter')", "page_parameter"),
        ("get('form_data.999999')", "999999"),
        ("get('data_source.999999.0.id')", "999999"),
        ("get('data_source.rows')", "rows"),
        ("get('current_record.id')", "current_record"),
        ("get('previous_action.5.id')", "previous_action"),
        ("to_duration(99999999999999999999)", "not a valid formula"),
        ("duration_format(99999999999999999999,'a')", "not a valid formula"),
        ("get('[')", "doesn't name anything"),
        ("get('user.first_name')", "has no 'first_name'"),
    ],
)
def test_refused_with_a_useful_message(site, formula, expected):
    assert expected in problem(site, formula)


@pytest.mark.django_db
def test_a_field_the_data_source_does_not_have_names_its_fields(site):
    rows = site["rows"].id

    message = problem(site, f"get('data_source.{rows}.0.field_999999')")

    assert "field_999999" in message
    assert f"field_{site['fields']['text'].id} (Name)" in message


@pytest.mark.django_db
def test_a_row_of_a_list_data_source_needs_an_index(site):
    field = site["fields"]["text"].id

    assert problem(site, f"get('data_source.{site['rows'].id}.field_{field}')")


@pytest.mark.django_db
def test_a_path_below_a_plain_value_is_refused(site):
    assert problem(site, f"get('{row_path(site, 'text')}.deeper')")


@pytest.mark.django_db
def test_a_data_source_on_another_page_is_refused(data_fixture, site):
    other = data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=data_fixture.create_builder_page(builder=site["builder"]), name="Other"
    )

    message = problem(site, f"get('data_source.{other.id}.0.id')")

    assert str(other.id) in message
    assert f"{site['rows'].id} (Rows)" in message


@pytest.mark.django_db
def test_previous_action_can_be_allowed(site):
    assert problem(site, "get('previous_action.5.id')", allow_previous_action=True) is (
        None
    )


@pytest.mark.django_db
def test_every_path_of_a_formula_is_checked(site):
    assert "missing" in problem(
        site, "concat(get('user.id'), upper(get('page_parameter.missing')))"
    )


@pytest.mark.django_db
def test_current_record_is_accepted_inside_a_collection(data_fixture, site):
    repeat = data_fixture.create_builder_repeat_element(
        page=site["page"], data_source=site["rows"]
    )
    heading = data_fixture.create_builder_heading_element(
        page=site["page"],
        value="''",
        reference_element=repeat,
        position=GraphPointPosition.CHILD,
    )
    context = page_formula_context(site["page"])

    with current_record_of(context, "element", heading):
        accepted = formula_problem("value", "get('current_record.__idx__')", context)

    assert accepted is None


@pytest.fixture
def row_heading(data_fixture, site):
    repeat = data_fixture.create_builder_repeat_element(
        page=site["page"], data_source=site["rows"]
    )
    return data_fixture.create_builder_heading_element(
        page=site["page"],
        value="''",
        reference_element=repeat,
        position=GraphPointPosition.CHILD,
    )


def problem_in_row(site, heading, formula):
    context = page_formula_context(site["page"])
    with current_record_of(context, "element", heading):
        return formula_problem("value", formula, context)


@pytest.mark.django_db
def test_a_row_field_read_by_its_name_is_refused(site, row_heading):
    # A published page only loads the fields its formulas name as field_<id>.
    found = problem_in_row(site, row_heading, "get('current_record.Name')")

    assert "'current_record.Name'" in found
    assert f"field_{site['fields']['text'].id} (Name)" in found


@pytest.mark.django_db
def test_a_field_of_a_list_read_by_its_name_is_refused(site):
    found = problem(site, f"get('data_source.{site['rows'].id}.0.Name')")

    assert f"field_{site['fields']['text'].id} (Name)" in found


@pytest.mark.django_db
def test_a_row_field_read_by_its_id_is_accepted(site, row_heading):
    field_id = site["fields"]["select"].id

    for path in [
        "id",
        f"field_{field_id}",
        f"field_{field_id}.0.value",
        f"field_{field_id}.*.value",
    ]:
        formula = f"get('current_record.{path}')"
        assert problem_in_row(site, row_heading, formula) is None


@pytest.mark.django_db
def test_a_collection_following_a_property_of_a_row_is_not_checked(data_fixture, site):
    # Its rows are the items of the property, which only the page knows.
    repeat = data_fixture.create_builder_repeat_element(
        page=site["page"], data_source=site["row"], schema_property="field_1"
    )
    heading = data_fixture.create_builder_heading_element(
        page=site["page"],
        value="''",
        reference_element=repeat,
        position=GraphPointPosition.CHILD,
    )

    assert problem_in_row(site, heading, "get('current_record.value')") is None


@pytest.mark.django_db
@pytest.mark.parametrize("row_id", ["", "   "])
def test_update_with_a_blank_row_id_reads_the_first_row(site, row_id):
    result = data_sources.update_data_source(
        site["ctx"], site["row"].id, DataSourceChanges(row_id=row_id)
    )

    assert "formula_errors" not in result
    service = site["row"].service.specific
    service.refresh_from_db()
    assert service.row_id["formula"] == ""


@pytest.mark.django_db
def test_update_leaves_row_id_alone_when_it_is_not_given(site):
    result = data_sources.update_data_source(
        site["ctx"], site["row"].id, DataSourceChanges(name="Renamed")
    )

    assert result["updated_data_source"]["name"] == "Renamed"
    service = site["row"].service.specific
    service.refresh_from_db()
    assert service.row_id["formula"] == "'1'"


@pytest.mark.django_db
def test_deeply_nested_gets_are_checked_in_linear_time(site, monkeypatch):
    from baserow.contrib.builder.tools import formulas

    calls = 0
    original = formulas._GetPathsVisitor.visitFunctionCall

    def counting(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        return original(self, *args, **kwargs)

    monkeypatch.setattr(formulas._GetPathsVisitor, "visitFunctionCall", counting)
    depth = 200
    formula = "get(" * depth + "'page_parameter.id'" + ")" * depth

    assert problem(site, formula) is None
    assert calls == depth


@pytest.mark.django_db
def test_a_data_source_context_must_be_on_the_page(data_fixture, site):
    other = data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=data_fixture.create_builder_page(), name="Other"
    )
    rows = site["rows"].id

    assert problem(site, f"get('data_source_context.{rows}.total_count')") is None
    refused = problem(site, f"get('data_source_context.{other.id}.total_count')")
    assert refused and "isn't on this page" in refused
    assert "isn't on this page" in problem(site, "get('data_source_context.x')")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "path",
    [
        "0.thumbnails",
        "0.thumbnails.tiny.url",
        "*.thumbnails.small.width",
        "0.url",
    ],
)
def test_a_file_field_thumbnail_can_be_read(data_fixture, site, row_heading, path):
    table = site["rows"].service.specific.table
    files = data_fixture.create_file_field(table=table, name="Files")

    found = problem_in_row(
        site, row_heading, f"get('current_record.field_{files.id}.{path}')"
    )

    assert found is None


@pytest.mark.django_db
def test_a_file_field_key_it_does_not_have_is_refused(data_fixture, site, row_heading):
    table = site["rows"].service.specific.table
    files = data_fixture.create_file_field(table=table, name="Files")

    assert "nosuch" in problem_in_row(
        site, row_heading, f"get('current_record.field_{files.id}.0.nosuch')"
    )


def problem_of_element(site, element, formula):
    context = page_formula_context(site["page"])
    with earlier_form_inputs_of(context, "element", element):
        return formula_problem("value", formula, context)


@pytest.mark.django_db
def test_a_form_element_reads_only_the_form_inputs_before_it(data_fixture, site):
    earlier = site["form_field"]
    later = data_fixture.create_builder_input_text_element(page=site["page"])

    accepted = problem_of_element(site, later, f"get('form_data.{earlier.id}')")
    refused = problem_of_element(site, earlier, f"get('form_data.{later.id}')")

    assert accepted is None
    assert refused.endswith(
        f"'form_data.{later.id}' can't be read: a form element reads only the form "
        "elements placed before it. Those before it: none."
    )


@pytest.mark.django_db
def test_a_form_element_can_not_read_itself(site):
    field = site["form_field"]

    found = problem_of_element(site, field, f"get('form_data.{field.id}')")

    assert "placed before it" in found


@pytest.mark.django_db
def test_a_form_element_after_a_form_reads_the_inputs_inside_it(data_fixture, site):
    form = data_fixture.create_builder_form_container_element(page=site["page"])
    # Created first, so the order of the IDs isn't the order of the page.
    after = data_fixture.create_builder_input_text_element(
        page=site["page"], reference_element=form, position=GraphPointPosition.SOUTH
    )
    inside = data_fixture.create_builder_input_text_element(
        page=site["page"], reference_element=form, position=GraphPointPosition.CHILD
    )

    accepted = problem_of_element(site, after, f"get('form_data.{inside.id}')")
    refused = problem_of_element(site, inside, f"get('form_data.{after.id}')")

    assert accepted is None
    assert "placed before it" in refused
    assert f"Those before it: {site['form_field'].id}." in refused


@pytest.mark.django_db
def test_other_elements_read_every_form_input(data_fixture, site):
    heading = data_fixture.create_builder_heading_element(page=site["page"])
    later = data_fixture.create_builder_input_text_element(page=site["page"])

    for field in (site["form_field"], later):
        assert problem_of_element(site, heading, f"get('form_data.{field.id}')") is None


@pytest.mark.django_db
def test_a_form_element_is_offered_only_the_form_inputs_before_it(data_fixture, site):
    earlier = site["form_field"]
    later = data_fixture.create_builder_input_text_element(page=site["page"])
    context = page_formula_context(site["page"])
    both = [str(earlier.id), str(later.id)]

    with earlier_form_inputs_of(context, "element", later):
        assert list(context.get_formula_context()["form_data"]) == [str(earlier.id)]
        assert list(context.get_context_metadata()["form_data"]) == [str(earlier.id)]
        assert context[f"form_data.{earlier.id}"] == "string"
        assert str(later.id) not in context["form_data"]
        with pytest.raises(KeyError, match="placed before it"):
            context[f"form_data.{later.id}"]

    with earlier_form_inputs_of(context, "element", earlier):
        assert "form_data" not in context.get_formula_context()
        assert "form_data" not in context.get_context_metadata()
        with pytest.raises(KeyError, match="Those before it: none"):
            context[f"form_data.{earlier.id}"]

    assert list(context.get_formula_context()["form_data"]) == both
    assert list(context.get_context_metadata()["form_data"]) == both
    assert context[f"form_data.{later.id}"] == "string"
