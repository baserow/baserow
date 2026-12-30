from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext

import pytest

from baserow.contrib.builder.elements.element_types import (
    ColumnElementType,
    HeadingElementType,
)
from baserow.contrib.builder.elements.exceptions import (
    ElementDoesNotExist,
    ElementTypeDeactivated,
)
from baserow.contrib.builder.elements.handler import ElementHandler
from baserow.contrib.builder.elements.models import (
    CollectionElementPropertyOptions,
    Element,
    HeadingElement,
    InputTextElement,
    TextElement,
)
from baserow.contrib.builder.elements.registries import element_type_registry
from baserow.contrib.builder.workflow_actions.models import EventTypes
from baserow.core.cache import local_cache
from baserow.core.graph.types import GraphPointPosition


def pytest_generate_tests(metafunc):
    if "element_type" in metafunc.fixturenames:
        metafunc.parametrize(
            "element_type",
            [pytest.param(e, id=e.type) for e in element_type_registry.get_all()],
        )


@pytest.mark.django_db
def test_create_element(data_fixture, element_type):
    page = data_fixture.create_builder_page()
    shared_page = page.builder.shared_page

    pytest_params = element_type.get_pytest_params(data_fixture)

    if element_type.is_multi_page_element:
        page = shared_page

    prev_is_deactivated = element_type.is_deactivated
    element_type.is_deactivated = lambda x: False

    element = ElementHandler().create_element(element_type, page=page, **pytest_params)

    element_type.is_deactivated = prev_is_deactivated

    assert element.page.id == page.id

    for key, value in pytest_params.items():
        assert getattr(element, key) == value

    assert Element.objects.count() == 1


@pytest.mark.django_db
def test_create_element_deactivated_type(data_fixture, mutable_element_type_registry):
    page = data_fixture.create_builder_page()

    regular_element_type = next(
        filter(
            lambda t: not t.is_multi_page_element,
            mutable_element_type_registry.get_all(),
        )
    )

    prev_is_deactivated = regular_element_type.is_deactivated
    regular_element_type.is_deactivated = lambda x: True

    with pytest.raises(ElementTypeDeactivated):
        ElementHandler().create_element(
            regular_element_type,
            page=page,
            **regular_element_type.get_pytest_params(data_fixture),
        )

    regular_element_type.is_deactivated = prev_is_deactivated


@pytest.mark.django_db
def test_get_element(data_fixture):
    element = data_fixture.create_builder_heading_element()
    assert ElementHandler().get_element(element.id).id == element.id


@pytest.mark.django_db
def test_get_element_does_not_exist(data_fixture):
    with pytest.raises(ElementDoesNotExist):
        assert ElementHandler().get_element(0)


@pytest.mark.django_db
def test_get_elements(data_fixture, django_assert_num_queries):
    page = data_fixture.create_builder_page()
    element1 = data_fixture.create_builder_heading_element(page=page)
    element2 = data_fixture.create_builder_heading_element(page=page)
    element3 = data_fixture.create_builder_text_element(page=page)

    with django_assert_num_queries(3):
        elements = ElementHandler().get_elements(page)

    assert [e.id for e in elements] == [
        element1.id,
        element2.id,
        element3.id,
    ]

    assert isinstance(elements[0], HeadingElement)
    assert isinstance(elements[1], HeadingElement)
    assert isinstance(elements[2], TextElement)

    # Cache of specific elements is re-used.
    with django_assert_num_queries(0):
        elements = ElementHandler().get_elements(page)
        assert len(elements) == 3

    # We request non-specific records, the cache changes.
    with django_assert_num_queries(1):
        elements = list(ElementHandler().get_elements(page, specific=False))
        assert len(elements) == 3

    # We request non-specific records, the cache is reused.
    with django_assert_num_queries(0):
        elements = list(ElementHandler().get_elements(page, specific=False))
        assert len(elements) == 3

    # We pass in a base queryset, no caching strategy is available.
    base_queryset = Element.objects.filter(page=page, visibility="all")
    with django_assert_num_queries(3):
        elements = ElementHandler().get_elements(page, base_queryset)
        assert len(elements) == 3


@pytest.mark.django_db
@pytest.mark.parametrize(
    "specific,expected_query_count",
    [
        [
            True,
            3,
        ],
        [
            False,
            1,
        ],
    ],
)
def test_get_builder_elements(
    data_fixture, django_assert_num_queries, specific, expected_query_count
):
    page = data_fixture.create_builder_page()
    page2 = data_fixture.create_builder_page(builder=page.builder)

    element1 = data_fixture.create_builder_heading_element(page=page)
    element2 = data_fixture.create_builder_text_element(page=page2)

    with django_assert_num_queries(expected_query_count):
        elements = list(
            ElementHandler().get_builder_elements(page.builder, specific=specific)
        )

    assert sorted([e.id for e in elements]) == sorted(
        [
            element1.id,
            element2.id,
        ]
    )


@pytest.mark.django_db
def test_update_element(data_fixture):
    user = data_fixture.create_user()
    element = data_fixture.create_builder_heading_element(user=user)

    element_updated = ElementHandler().update_element(element, value="'newValue'")

    assert element_updated.value["formula"] == "'newValue'"


@pytest.mark.django_db
def test_update_element_invalid_values(data_fixture):
    element = data_fixture.create_builder_heading_element()

    element_updated = ElementHandler().update_element(element, nonsense="hello")

    assert not hasattr(element_updated, "nonsense")


@pytest.mark.django_db
def test_creating_element_in_container_starts_its_own_order_sequence(data_fixture):
    page = data_fixture.create_builder_page()
    container = data_fixture.create_builder_column_element(page=page)
    data_fixture.create_builder_heading_element(page=page, value="'Root'")
    data_fixture.create_builder_heading_element(
        page=page,
        value="'Inside one'",
        place_in_container="1",
        reference_element=container,
        position=GraphPointPosition.CHILD,
    )
    data_fixture.create_builder_heading_element(
        page=page,
        value="'Inside two'",
        place_in_container="1",
        reference_element=container,
        position=GraphPointPosition.CHILD,
    )

    page.refresh_from_db()
    page.assert_reference(
        {
            "0": "column-0",
            "column-0": {
                "next": {"": ["Root-1"]},
                "children": {"1": ["Inside one-2"]},
            },
            "Root-1": {},
            "Inside one-2": {"next": {"": ["Inside two-3"]}},
            "Inside two-3": {},
        }
    )


@pytest.mark.django_db
def test_before_places_in_container_removed(data_fixture):
    page = data_fixture.create_builder_page()
    column_element = data_fixture.create_builder_column_element(
        page=page, column_amount=3
    )

    element_one = data_fixture.create_builder_heading_element(
        page=page,
        value="'One'",
        reference_element=column_element,
        position=GraphPointPosition.CHILD,
        place_in_container="2",
    )
    element_two = data_fixture.create_builder_heading_element(
        page=page,
        value="'Two'",
        reference_element=column_element,
        position=GraphPointPosition.CHILD,
        place_in_container="1",
    )

    result = ElementHandler().before_places_in_container_removed(
        column_element, ["1", "2"]
    )
    result_specific = [element.specific for element in result]

    element_one.refresh_from_db()
    element_two.refresh_from_db()

    assert element_one.place_in_container == "0"
    assert element_two.place_in_container == "0"
    page.refresh_from_db()
    page.assert_reference(
        {
            "0": "column-0",
            "column-0": {"children": {"0": ["Two-2"]}},
            "Two-2": {"next": {"": ["One-1"]}},
            "One-1": {},
        }
    )
    assert result_specific == [element_two, element_one]


@pytest.mark.django_db
def test_before_places_in_container_removed_no_change(data_fixture):
    page = data_fixture.create_builder_page()
    column_element = data_fixture.create_builder_column_element(
        page=page, column_amount=3
    )

    element_one = data_fixture.create_builder_heading_element(
        page=page,
        reference_element=column_element,
        position=GraphPointPosition.CHILD,
        place_in_container="0",
    )
    element_two = data_fixture.create_builder_heading_element(
        page=page,
        reference_element=column_element,
        position=GraphPointPosition.CHILD,
        place_in_container="0",
    )

    result = ElementHandler().before_places_in_container_removed(
        column_element, ["1", "2"]
    )

    element_one.refresh_from_db()
    element_two.refresh_from_db()

    assert element_one.place_in_container == "0"
    assert element_two.place_in_container == "0"
    assert result == []


@pytest.mark.django_db
def test_duplicate_element_single_element(data_fixture):
    element = data_fixture.create_builder_text_element(value="'test'")

    [element_duplicated] = ElementHandler().duplicate_element(element)["elements"]

    assert element.id != element_duplicated.id
    assert element.value == element_duplicated.value
    assert element.page_id == element_duplicated.page_id
    element.page.refresh_from_db()
    element.page.assert_reference(
        {
            "0": "text-0",
            "text-0": {"next": {"": ["text-1"]}},
            "text-1": {},
        }
    )


@pytest.mark.django_db
def test_duplicate_element_multiple_elements(data_fixture):
    container_element = data_fixture.create_builder_column_element(column_amount=12)
    child = data_fixture.create_builder_text_element(
        value="'test'",
        place_in_container="0",
        page=container_element.page,
        reference_element=container_element,
        position=GraphPointPosition.CHILD,
    )
    child_two = data_fixture.create_builder_text_element(
        value="'test2'",
        place_in_container="0",
        page=container_element.page,
        reference_element=container_element,
        position=GraphPointPosition.CHILD,
    )

    [
        container_element_duplicated,
        child_duplicated,
        child_two_duplicated,
    ] = ElementHandler().duplicate_element(container_element)["elements"]

    assert container_element.id != container_element_duplicated.id
    assert container_element.column_amount == container_element_duplicated.column_amount
    assert container_element.page_id == container_element_duplicated.page_id

    assert child.id != child_duplicated.id
    assert child.value == child_duplicated.value
    assert child.page_id == child_duplicated.page_id

    assert child_two.id != child_two_duplicated.id
    assert child_two.value == child_two_duplicated.value
    assert child_two.page_id == child_two_duplicated.page_id

    assert child_duplicated.parent_element_id == container_element_duplicated.id
    assert child_two_duplicated.parent_element_id == container_element_duplicated.id


@pytest.mark.django_db
def test_duplicate_element_deeply_nested(data_fixture):
    container_element = data_fixture.create_builder_column_element(column_amount=12)
    child_first_level = data_fixture.create_builder_column_element(
        reference_element=container_element,
        place_in_container="0",
        position=GraphPointPosition.CHILD,
        page=container_element.page,
    )
    child_second_level = data_fixture.create_builder_column_element(
        reference_element=child_first_level,
        place_in_container="0",
        position=GraphPointPosition.CHILD,
        page=container_element.page,
    )

    [
        container_element_duplicated,
        child_first_level_duplicated,
        child_second_level_duplicated,
    ] = ElementHandler().duplicate_element(container_element)["elements"]

    assert container_element.id != container_element_duplicated.id
    assert container_element.column_amount == container_element_duplicated.column_amount
    assert container_element.page_id == container_element_duplicated.page_id

    assert child_first_level.id != child_first_level_duplicated.id
    assert child_first_level.page_id == child_first_level_duplicated.page_id

    assert child_second_level.id != child_second_level_duplicated.id
    assert child_second_level.page_id == child_second_level_duplicated.page_id

    assert (
        child_first_level_duplicated.parent_element_id
        == container_element_duplicated.id
    )
    assert (
        child_second_level_duplicated.parent_element_id
        == child_first_level_duplicated.id
    )


@pytest.mark.django_db
def test_duplicate_element_with_workflow_action(data_fixture):
    page = data_fixture.create_builder_page()
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_notification_workflow_action(
        page=page, element=element
    )

    result = ElementHandler().duplicate_element(element)
    [element_duplicated] = result["elements"]
    [duplicated_workflow_action] = result["workflow_actions"]

    assert duplicated_workflow_action.id != workflow_action.id
    assert duplicated_workflow_action.page_id == workflow_action.page_id
    assert duplicated_workflow_action.element_id == element_duplicated.id


@pytest.mark.django_db
def test_get_element_workflow_actions(data_fixture):
    page = data_fixture.create_builder_page()
    element = data_fixture.create_builder_button_element(page=page)
    # Order is intentionally switched to check that the result is ordered correctly
    workflow_action_two = data_fixture.create_notification_workflow_action(
        page=page, element=element, order=2
    )
    workflow_action_one = data_fixture.create_notification_workflow_action(
        page=page, element=element, order=1
    )

    [
        workflow_action_one_returned,
        workflow_action_two_returned,
    ] = ElementHandler().get_element_workflow_actions(element)

    assert workflow_action_one.id == workflow_action_one_returned.id
    assert workflow_action_two.id == workflow_action_two_returned.id


@pytest.mark.django_db
def test_duplicate_element_with_workflow_action_in_container(data_fixture):
    page = data_fixture.create_builder_page()

    container_element = data_fixture.create_builder_column_element(
        column_amount=2, page=page
    )
    first_child = data_fixture.create_builder_button_element(
        page=page,
        place_in_container="0",
        position=GraphPointPosition.CHILD,
        reference_element=container_element,
    )
    second_child = data_fixture.create_builder_button_element(
        page=page,
        place_in_container="1",
        position=GraphPointPosition.CHILD,
        reference_element=container_element,
    )

    workflow_action1 = data_fixture.create_notification_workflow_action(
        page=page, element=first_child
    )
    workflow_action2 = data_fixture.create_notification_workflow_action(
        page=page, element=second_child
    )

    result = ElementHandler().duplicate_element(container_element)

    [duplicated_workflow_action1, duplicated_workflow_action2] = result[
        "workflow_actions"
    ]
    assert duplicated_workflow_action1.page_id == workflow_action1.page_id
    assert duplicated_workflow_action2.page_id == workflow_action2.page_id


@pytest.mark.django_db
def test_duplicate_form_element_workflow_actions_use_duplicated_inputs(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    name_field = data_fixture.create_text_field(table=table, name="Name")
    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )

    form = data_fixture.create_builder_form_container_element(page=page)
    name_input = data_fixture.create_builder_input_text_element(
        page=page,
        position=GraphPointPosition.CHILD,
        reference_element=form,
    )

    service = data_fixture.create_local_baserow_upsert_row_service(
        table=table, integration=integration
    )
    service.field_mappings.create(
        field=name_field, value=f"get('form_data.{name_input.id}')"
    )
    data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, service=service, element=form, event=EventTypes.SUBMIT
    )
    data_fixture.create_notification_workflow_action(
        page=page,
        element=form,
        event=EventTypes.SUBMIT,
        title=f"get('form_data.{name_input.id}')",
    )

    result = ElementHandler().duplicate_element(form)

    form_duplicated = result["elements"][0]
    [input_duplicated] = [
        e for e in result["elements"] if isinstance(e, InputTextElement)
    ]
    assert input_duplicated.id != name_input.id

    actions = {wa.get_type().type: wa for wa in result["workflow_actions"]}
    create_row_duplicated = actions["create_row"]
    notification_duplicated = actions["notification"]

    assert create_row_duplicated.element_id == form_duplicated.id
    assert notification_duplicated.element_id == form_duplicated.id

    [mapping] = create_row_duplicated.service.specific.field_mappings.all()
    expected_formula = f"get('form_data.{input_duplicated.id}')"
    assert notification_duplicated.title["formula"] == expected_formula
    assert mapping.value["formula"] == expected_formula


@pytest.mark.django_db
def test_duplicate_element_workflow_action_uses_input_duplicated_later(
    data_fixture,
):
    page = data_fixture.create_builder_page()
    column = data_fixture.create_builder_column_element(column_amount=1, page=page)
    button = data_fixture.create_builder_button_element(
        page=page,
        place_in_container="0",
        position=GraphPointPosition.CHILD,
        reference_element=column,
    )
    name_input = data_fixture.create_builder_input_text_element(
        page=page,
        place_in_container="0",
        position=GraphPointPosition.SOUTH,
        reference_element=button,
    )
    data_fixture.create_notification_workflow_action(
        page=page,
        element=button,
        event=EventTypes.CLICK,
        title=f"get('form_data.{name_input.id}')",
    )

    result = ElementHandler().duplicate_element(column)

    [input_duplicated] = [
        e for e in result["elements"] if isinstance(e, InputTextElement)
    ]
    assert input_duplicated.id != name_input.id
    [notification_duplicated] = result["workflow_actions"]
    assert notification_duplicated.title["formula"] == (
        f"get('form_data.{input_duplicated.id}')"
    )


@pytest.mark.django_db
def test_duplicate_element_workflow_action_keeps_reference_to_outside_input(
    data_fixture,
):
    page = data_fixture.create_builder_page()
    name_input = data_fixture.create_builder_input_text_element(page=page)
    button = data_fixture.create_builder_button_element(page=page)
    data_fixture.create_notification_workflow_action(
        page=page,
        element=button,
        event=EventTypes.CLICK,
        title=f"get('form_data.{name_input.id}')",
    )

    result = ElementHandler().duplicate_element(button)

    [notification_duplicated] = result["workflow_actions"]
    assert notification_duplicated.title["formula"] == (
        f"get('form_data.{name_input.id}')"
    )


@pytest.mark.django_db
def test_duplicate_element_formula_uses_input_duplicated_later(data_fixture):
    page = data_fixture.create_builder_page()
    form = data_fixture.create_builder_form_container_element(page=page)
    heading = data_fixture.create_builder_heading_element(
        page=page,
        position=GraphPointPosition.CHILD,
        reference_element=form,
    )
    name_input = data_fixture.create_builder_input_text_element(
        page=page,
        position=GraphPointPosition.SOUTH,
        reference_element=heading,
    )
    heading.value = f"get('form_data.{name_input.id}')"
    heading.save()

    result = ElementHandler().duplicate_element(form)

    [heading_duplicated] = [
        e for e in result["elements"] if isinstance(e, HeadingElement)
    ]
    [input_duplicated] = [
        e for e in result["elements"] if isinstance(e, InputTextElement)
    ]
    assert input_duplicated.id != name_input.id
    heading_duplicated.refresh_from_db()
    assert heading_duplicated.value["formula"] == (
        f"get('form_data.{input_duplicated.id}')"
    )


@pytest.mark.django_db
def test_duplicate_element_formula_keeps_reference_to_outside_input(data_fixture):
    page = data_fixture.create_builder_page()
    name_input = data_fixture.create_builder_input_text_element(page=page)
    heading = data_fixture.create_builder_heading_element(
        page=page, value=f"get('form_data.{name_input.id}')"
    )

    result = ElementHandler().duplicate_element(heading)

    [heading_duplicated] = result["elements"]
    assert heading_duplicated.id != heading.id
    heading_duplicated.refresh_from_db()
    assert heading_duplicated.value["formula"] == (f"get('form_data.{name_input.id}')")


@pytest.mark.django_db
def test_duplicate_element_query_count_does_not_depend_on_nesting_depth(
    data_fixture,
):
    def create_form_nested_in_columns(depth):
        page = data_fixture.create_builder_page()
        parent = data_fixture.create_builder_column_element(column_amount=1, page=page)
        for _ in range(depth - 1):
            parent = data_fixture.create_builder_column_element(
                column_amount=1,
                page=page,
                reference_element=parent,
                position=GraphPointPosition.CHILD,
                place_in_container="0",
            )
        form = data_fixture.create_builder_form_container_element(
            page=page,
            reference_element=parent,
            position=GraphPointPosition.CHILD,
            place_in_container="0",
        )
        first_input = data_fixture.create_builder_input_text_element(
            page=page, reference_element=form, position=GraphPointPosition.CHILD
        )
        data_fixture.create_builder_input_text_element(
            page=page,
            reference_element=first_input,
            position=GraphPointPosition.SOUTH,
        )
        return form

    def count_duplication_queries(form):
        with local_cache.context():
            form = ElementHandler().get_element(form.id)
            with CaptureQueriesContext(connection) as queries:
                result = ElementHandler().duplicate_element(form)
        assert len(result["elements"]) == 3
        return len(queries.captured_queries)

    form_in_one_column = create_form_nested_in_columns(1)
    form_in_three_columns = create_form_nested_in_columns(3)

    # The ancestors outside the duplicated subtree are part of the import context
    # of every duplicate, but they must not be fetched again for each of them.
    assert count_duplication_queries(form_in_three_columns) == (
        count_duplication_queries(form_in_one_column)
    )


@pytest.mark.django_db
def test_duplicate_element_in_collection_with_data_source_without_service(
    data_fixture,
):
    page = data_fixture.create_builder_page()
    data_source = data_fixture.create_builder_data_source(page=page)
    repeat = data_fixture.create_builder_repeat_element(
        page=page, data_source=data_source
    )
    heading = data_fixture.create_builder_heading_element(
        page=page,
        reference_element=repeat,
        position=GraphPointPosition.CHILD,
        value="get('current_record.field_1')",
    )

    # The duplicated heading inherits the data source of its repeat ancestor,
    # which has no service to remap the `current_record` path against.
    for element in [repeat, heading]:
        result = ElementHandler().duplicate_element(element)

        [heading_duplicated] = [
            e for e in result["elements"] if isinstance(e, HeadingElement)
        ]
        heading_duplicated.refresh_from_db()
        assert heading_duplicated.value["formula"] == "get('current_record.field_1')"


@pytest.mark.django_db
def test_duplicate_nested_collection_element_with_data_source_without_service(
    data_fixture,
):
    page = data_fixture.create_builder_page()
    data_source = data_fixture.create_builder_data_source(page=page)
    repeat = data_fixture.create_builder_repeat_element(
        page=page, data_source=data_source
    )
    data_fixture.create_builder_repeat_element(
        page=page,
        reference_element=repeat,
        position=GraphPointPosition.CHILD,
        data_source=None,
        schema_property="field_1",
    )

    result = ElementHandler().duplicate_element(repeat)

    # The nested repeat has no data source of its own and inherits the one of its
    # parent, which has no service to map the schema property against.
    [_, nested_repeat_duplicated] = result["elements"]
    nested_repeat_duplicated.refresh_from_db()
    assert nested_repeat_duplicated.data_source_id is None
    assert nested_repeat_duplicated.schema_property == "field_1"


@pytest.mark.django_db
@pytest.mark.parametrize("provider", ["data_source", "data_source_context"])
@pytest.mark.parametrize("heading_first", [True, False])
def test_duplicate_element_with_formula_reading_data_source_without_service(
    data_fixture, provider, heading_first
):
    page = data_fixture.create_builder_page()
    data_source = data_fixture.create_builder_data_source(page=page)
    column = data_fixture.create_builder_column_element(column_amount=1, page=page)
    formula = f"get('{provider}.{data_source.id}.field_1')"

    # Duplicating the repeat registers the data sources in the id mapping, so
    # the formula is remapped against its data source, which has no service.
    def create_heading(**kwargs):
        return data_fixture.create_builder_heading_element(
            page=page, value=formula, **kwargs
        )

    def create_repeat(**kwargs):
        return data_fixture.create_builder_repeat_element(page=page, **kwargs)

    first_create, second_create = (
        (create_heading, create_repeat)
        if heading_first
        else (create_repeat, create_heading)
    )
    first = first_create(
        reference_element=column,
        position=GraphPointPosition.CHILD,
        place_in_container="0",
    )
    second_create(reference_element=first, position=GraphPointPosition.SOUTH)

    result = ElementHandler().duplicate_element(column)

    assert len(result["elements"]) == 3
    [heading_duplicated] = [
        e for e in result["elements"] if isinstance(e, HeadingElement)
    ]
    heading_duplicated.refresh_from_db()
    assert heading_duplicated.value["formula"] == formula


@pytest.mark.django_db
def test_duplicate_element_keeps_property_options_of_nested_collection_element(
    data_fixture,
):
    page = data_fixture.create_builder_page()
    repeat = data_fixture.create_builder_repeat_element(page=page)
    nested_repeat = data_fixture.create_builder_repeat_element(
        page=page,
        reference_element=repeat,
        position=GraphPointPosition.CHILD,
        data_source=None,
        schema_property="field_1",
    )
    CollectionElementPropertyOptions.objects.create(
        element=nested_repeat,
        schema_property="field_2",
        filterable=True,
        sortable=True,
        searchable=True,
    )

    result = ElementHandler().duplicate_element(repeat)

    # The nested repeat has no data source of its own. Its property options are
    # imported against the data source of its parent, which must be known by then.
    [_, nested_repeat_duplicated] = result["elements"]
    assert [
        (po.schema_property, po.filterable, po.sortable, po.searchable)
        for po in nested_repeat_duplicated.property_options.all()
    ] == [("field_2", True, True, True)]


@pytest.mark.django_db
def test_get_ancestors(data_fixture, django_assert_num_queries):
    page = data_fixture.create_builder_page()
    great_grandparent = data_fixture.create_builder_column_element(
        column_amount=1, page=page
    )
    grandparent = data_fixture.create_builder_column_element(
        page=page,
        column_amount=3,
        reference_element=great_grandparent,
        position=GraphPointPosition.CHILD,
    )
    parent = data_fixture.create_builder_form_container_element(
        page=page,
        reference_element=grandparent,
        position=GraphPointPosition.CHILD,
    )
    child = data_fixture.create_builder_heading_element(
        page=page,
        reference_element=parent,
        position=GraphPointPosition.CHILD,
    )

    # Query and cache the page's elements for the same context.
    # Query 1: fetch the elements on the page.
    # 2: fetch the specific column types.
    # 3: fetch the specific heading type.
    with django_assert_num_queries(4):
        ancestors = ElementHandler().get_ancestors(child, page)

    assert len(ancestors) == 3
    assert ancestors == [parent, grandparent, great_grandparent]

    # Second call is cached, no queries are made.
    # Add a predicate to only return ancestors with a column_amount of 1.
    with django_assert_num_queries(0):
        ancestors = ElementHandler().get_ancestors(
            child, page, predicate=lambda el: getattr(el, "column_amount", 0) == 1
        )

    assert len(ancestors) == 1
    assert ancestors == [great_grandparent]


@pytest.mark.django_db
def test_get_ancestors_of_non_last_element(data_fixture):
    page = data_fixture.create_builder_page()
    parent = data_fixture.create_builder_column_element(column_amount=1, page=page)
    child = data_fixture.create_builder_heading_element(
        page=page, reference_element=parent, position=GraphPointPosition.CHILD
    )
    # An unrelated root-level element created afterwards (highest id on page).
    data_fixture.create_builder_heading_element(page=page)

    ancestors = ElementHandler().get_ancestors(child, page)
    assert [a.id for a in ancestors] == [parent.id]


@pytest.mark.django_db
def test_get_first_ancestor_of_type(data_fixture, django_assert_num_queries):
    page = data_fixture.create_builder_page()
    grandparent = data_fixture.create_builder_column_element(column_amount=1, page=page)
    parent = data_fixture.create_builder_form_container_element(
        page=page,
        reference_element=grandparent,
        position=GraphPointPosition.CHILD,
    )
    child = data_fixture.create_builder_choice_element(
        page=page,
        reference_element=parent,
        position=GraphPointPosition.CHILD,
    )

    with django_assert_num_queries(4):
        nearest_column_ancestor = ElementHandler().get_first_ancestor_of_type(
            child, ColumnElementType
        )

    assert nearest_column_ancestor.specific == grandparent

    nearest_column_ancestor = ElementHandler().get_first_ancestor_of_type(
        grandparent, ColumnElementType
    )

    assert nearest_column_ancestor.specific == grandparent


@pytest.fixture
def property_options_fixture(data_fixture):
    user = data_fixture.create_user()
    table, fields, rows = data_fixture.build_table(
        user=user,
        columns=[
            ("Fruit", "text"),
            ("Color", "text"),
        ],
        rows=[
            ["Apple", "Green"],
            ["Blueberry", "Blue"],
            ["Cherry", "Red"],
        ],
    )
    view = data_fixture.create_grid_view(user, table=table)
    builder = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_local_baserow_integration(
        user=user, application=builder
    )
    page = data_fixture.create_builder_page(user=user, builder=builder)
    data_source = data_fixture.create_builder_local_baserow_list_rows_data_source(
        user=user,
        page=page,
        integration=integration,
        view=view,
        table=table,
    )
    table_element = data_fixture.create_builder_table_element(
        page=page, data_source=data_source
    )

    return {
        "table": table,
        "table_element": table_element,
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "filterable,searchable,sortable",
    [
        (True, False, False),
        (False, True, False),
        (False, False, True),
        (True, True, True),
        (False, False, False),
    ],
)
def test_get_element_property_options_returns_expected_options(
    property_options_fixture, filterable, searchable, sortable
):
    table = property_options_fixture["table"]
    filterable_field = table.field_set.get(name="Fruit")

    table_element = property_options_fixture["table_element"]
    table_element.property_options.create(
        schema_property=filterable_field.db_column,
        filterable=filterable,
        searchable=searchable,
        sortable=sortable,
    )

    result = ElementHandler().get_element_property_options(table_element)

    assert result == {
        filterable_field.db_column: {
            "filterable": filterable,
            "searchable": searchable,
            "sortable": sortable,
        },
    }


@pytest.mark.django_db
def test_get_previous_positions_builds_the_page_point_map_once(data_fixture):
    page = data_fixture.create_builder_page()
    elements = [
        data_fixture.create_builder_heading_element(page=page) for _ in range(30)
    ]

    with local_cache.context():
        graph = page.get_graph()
        with patch.object(graph, "get_all_points", wraps=graph.get_all_points) as load:
            positions = graph.get_previous_positions(elements[-1])

    # Walking back a 30 element chain looks up every previous element, but the
    # point map of the page must only be built once for all those lookups.
    assert [p[0] for p in positions] == elements[:-1]
    load.assert_called_once_with()


@pytest.mark.django_db
def test_page_point_map_includes_an_element_created_after_it_was_built(
    data_fixture,
):
    page = data_fixture.create_builder_page()
    first = data_fixture.create_builder_heading_element(page=page)

    with local_cache.context():
        graph = page.get_graph()
        assert graph.get_point(first.id) == first

        created = ElementHandler().create_element(HeadingElementType(), page=page)
        graph.insert(created, first, GraphPointPosition.SOUTH, "")

        assert graph.get_point(created.id) == created
        assert graph.get_point(first.id) == first


@pytest.mark.django_db
def test_page_point_map_is_shared_between_handlers(data_fixture):
    page = data_fixture.create_builder_page()
    element = data_fixture.create_builder_heading_element(page=page)

    with local_cache.context():
        graph = page.get_graph()
        assert graph.get_point(element.id) == element
        other_graph = type(graph)(page)
        with patch.object(ElementHandler, "get_elements") as get_elements:
            assert other_graph.get_point(element.id) == element
        get_elements.assert_not_called()

        ElementHandler().update_element(element, value="'Updated heading'")
        assert graph.get_point(element.id).value["formula"] == "'Updated heading'"
        assert other_graph.get_point(element.id).value["formula"] == "'Updated heading'"


@pytest.mark.django_db
def test_reload_graph_drops_an_element_a_savepoint_rolled_back(data_fixture):
    from django.db import transaction

    from baserow.contrib.builder.elements.service import ElementService
    from baserow.contrib.builder.pages.models import Page

    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    heading_type = element_type_registry.get("heading")

    def create():
        return ElementService().create_element(user, heading_type, page)

    with local_cache.context(), transaction.atomic():
        kept = create()
        same_row = Page.objects.get(id=page.id)
        same_row.get_graph()  # Shares the cached graph with `page`.
        try:
            with transaction.atomic():
                create()
                raise ValueError("rolled back")
        except ValueError:
            pass

        page.reload_graph()

        stored = Page.objects.get(id=page.id).graph
        assert page.graph == stored
        assert same_row.graph == stored
        # The next change saves no trace of the rolled back element.
        last = create()

    graph = Page.objects.get(id=page.id).graph
    assert sorted(key for key in graph if key != "0") == sorted(
        [str(kept.id), str(last.id)]
    )


@pytest.mark.django_db
@pytest.mark.parametrize("element", ["link", "menu"])
def test_element_refuses_a_link_to_another_builders_page(data_fixture, element):
    from rest_framework.exceptions import ValidationError

    from baserow.contrib.builder.elements.service import ElementService

    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    elsewhere = data_fixture.create_builder_page(user=user)
    values = {
        "link": {"navigation_type": "page", "navigate_to_page_id": elsewhere.id},
        "menu": {
            "menu_items": [
                {
                    "type": "link",
                    "name": "Elsewhere",
                    "navigation_type": "page",
                    "navigate_to_page_id": elsewhere.id,
                }
            ]
        },
    }[element]
    element_type = element_type_registry.get(element)

    with pytest.raises(ValidationError):
        ElementService().create_element(user, element_type, page, **values)

    own = ElementService().create_element(user, element_type, page)
    with pytest.raises(ValidationError):
        ElementService().update_element(user, own, **values)


@pytest.mark.django_db
def test_element_refuses_to_turn_on_a_link_to_another_builders_page(data_fixture):
    from rest_framework.exceptions import ValidationError

    from baserow.contrib.builder.elements.service import ElementService

    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    elsewhere = data_fixture.create_builder_page(user=user)
    link = ElementService().create_element(
        user,
        element_type_registry.get("link"),
        page,
        navigation_type="custom",
        navigate_to_page_id=elsewhere.id,
    )

    with pytest.raises(ValidationError):
        ElementService().update_element(user, link, navigation_type="page")


@pytest.mark.django_db
def test_element_refuses_a_link_to_the_shared_page(data_fixture):
    from rest_framework.exceptions import ValidationError

    from baserow.contrib.builder.elements.service import ElementService

    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)

    with pytest.raises(ValidationError):
        ElementService().create_element(
            user,
            element_type_registry.get("link"),
            page,
            navigation_type="page",
            navigate_to_page_id=page.builder.shared_page.id,
        )


@pytest.mark.django_db
def test_get_end_position(data_fixture):
    page = data_fixture.create_builder_page()
    handler = ElementHandler()

    assert handler.get_end_position(page) == (None, GraphPointPosition.SOUTH, "")

    column = data_fixture.create_builder_column_element(page=page, column_amount=2)
    first, last = [
        data_fixture.create_builder_heading_element(
            page=page,
            parent_element_id=column.id,
            reference_element=column,
            position=GraphPointPosition.CHILD,
            place_in_container="1",
        )
        for _ in range(2)
    ]

    assert handler.get_end_position(page) == (column.id, GraphPointPosition.SOUTH, "")
    # The first child of a place names it; the next ones follow the last child.
    assert handler.get_end_position(page, column.id, "0") == (
        column.id,
        GraphPointPosition.CHILD,
        "0",
    )
    assert handler.get_end_position(page, column.id, "1") == (
        last.id,
        GraphPointPosition.SOUTH,
        "",
    )
    assert first.id != last.id
