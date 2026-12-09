"""
Tests for grouped service filters on Local Baserow services. Filter groups let
service filters be nested and combined with their own AND/OR operator, mirroring the
database grid view. Ungrouped filters must keep behaving exactly as before.
"""

import pytest

from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.table.handler import TableHandler
from baserow.contrib.integrations.local_baserow.service_types import (
    LocalBaserowListRowsUserServiceType,
)
from baserow.core.formula.types import (
    BASEROW_FORMULA_MODE_RAW,
    BaserowFormulaObject,
)
from baserow.core.services.handler import ServiceHandler
from baserow.core.services.registries import service_type_registry
from baserow.test_utils.pytest_conftest import FakeDispatchContext, fake_import_formula


def raw_formula(value):
    return BaserowFormulaObject.create(value, mode=BASEROW_FORMULA_MODE_RAW)


def _build_ingredient_cost_table(data_fixture, user):
    builder = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )
    database = data_fixture.create_database_application(workspace=builder.workspace)
    table = TableHandler().create_table_and_fields(
        user=user,
        database=database,
        name=data_fixture.fake.name(),
        fields=[
            ("Ingredient", "text", {}),
            ("Cost", "number", {}),
        ],
    )
    ingredient = table.field_set.get(name="Ingredient")
    cost = table.field_set.get(name="Cost")
    rows = (
        RowHandler()
        .create_rows(
            user,
            table,
            rows_values=[
                {f"field_{ingredient.id}": "Duck", f"field_{cost.id}": 50},
                {f"field_{ingredient.id}": "Goose", f"field_{cost.id}": 150},
                {f"field_{ingredient.id}": "Beef", f"field_{cost.id}": 250},
            ],
        )
        .created_rows
    )
    return integration, table, ingredient, cost, rows


@pytest.mark.django_db
def test_builder_list_filter_values_keep_string_conversion(data_fixture):
    user = data_fixture.create_user()
    integration, table, ingredient, cost, _ = _build_ingredient_cost_table(
        data_fixture, user
    )
    combined = RowHandler().create_row(
        user, table, {ingredient.db_column: "Duck,Goose", cost.db_column: 300}
    )
    service = data_fixture.create_local_baserow_list_rows_service(
        table=table, integration=integration
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=service,
        field=ingredient,
        type="equal",
        value=BaserowFormulaObject.create("split('Duck|Goose', '|')"),
    )
    service_type = LocalBaserowListRowsUserServiceType()
    context = FakeDispatchContext()
    values = service_type.resolve_service_formulas(service, context)
    result = service_type.dispatch_data(service, values, context)
    assert [row.id for row in result["results"]] == [combined.id]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "value, matches",
    [("2026-11-30", False), ("America/New_York?2026-11-30?exact_date", True)],
)
def test_builder_date_filter_requires_an_explicit_operator(
    data_fixture, value, matches
):
    user = data_fixture.create_user()
    integration, table, *_ = _build_ingredient_cost_table(data_fixture, user)
    field = data_fixture.create_date_field(table=table, date_include_time=True)
    order = RowHandler().create_row(
        user, table, {field.db_column: "2026-12-01T04:59:59Z"}
    )
    service = data_fixture.create_local_baserow_list_rows_service(
        table=table, integration=integration
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=service, field=field, type="date_is", value=raw_formula(value)
    )
    service_type = LocalBaserowListRowsUserServiceType()
    context = FakeDispatchContext()
    values = service_type.resolve_service_formulas(service, context)
    result = service_type.dispatch_data(service, values, context)
    assert [row.id for row in result["results"]] == ([order.id] if matches else [])


@pytest.mark.django_db
@pytest.mark.parametrize(
    "with_filters,with_groups,nested",
    [
        pytest.param(True, True, False, id="grouped-filters"),
        pytest.param(False, True, False, id="groups-only"),
        pytest.param(True, True, True, id="nested-child-first"),
        pytest.param(True, False, False, id="ungrouped-filters"),
    ],
)
def test_create_service_with_filter_groups(
    data_fixture, with_filters, with_groups, nested
):
    """Creation preserves groups, parent links, and filter membership."""

    user = data_fixture.create_user()
    integration, table, ingredient, _cost, _rows = _build_ingredient_cost_table(
        data_fixture, user
    )
    values = {}
    if with_groups:
        values["service_filter_groups"] = [
            {"id": "outer", "filter_type": "OR", "parent_group_id": None}
        ]
        if nested:
            values["service_filter_groups"].insert(
                0,
                {"id": "inner", "filter_type": "AND", "parent_group_id": "outer"},
            )
    if with_filters:
        values["service_filters"] = [
            {
                "field": ingredient,
                "type": "equal",
                "value": raw_formula("Duck"),
                "value_is_formula": False,
                "group_id": ("inner" if nested else "outer") if with_groups else None,
            }
        ]

    service = ServiceHandler().create_service(
        service_type_registry.get("local_baserow_list_rows"),
        integration=integration,
        table=table,
        **values,
    )
    service.refresh_from_db()

    assert service.service_filter_groups.count() == (2 if nested else int(with_groups))
    expected_group_id = None
    if with_groups:
        outer = service.service_filter_groups.get(parent_group__isnull=True)
        assert outer.filter_type == "OR"
        expected_group_id = outer.id
        if nested:
            inner = service.service_filter_groups.get(parent_group=outer)
            assert inner.filter_type == "AND"
            expected_group_id = inner.id

    assert service.service_filters.count() == int(with_filters)
    if with_filters:
        service_filter = service.service_filters.get()
        assert service_filter.field_id == ingredient.id
        assert service_filter.value == raw_formula("Duck")
        assert service_filter.group_id == expected_group_id


@pytest.mark.django_db
def test_dispatch_with_filter_groups(data_fixture):
    """
    (ingredient=Duck AND cost=50) OR (ingredient=Goose AND cost=150) should match
    the first two rows, but not Beef.
    """

    user = data_fixture.create_user()
    integration, table, ingredient, cost, rows = _build_ingredient_cost_table(
        data_fixture, user
    )
    [duck, goose, _beef] = rows

    service = data_fixture.create_local_baserow_list_rows_service(
        table=table, integration=integration, filter_type="OR"
    )

    group_duck = data_fixture.create_local_baserow_table_service_filter_group(
        service=service, filter_type="AND"
    )
    group_goose = data_fixture.create_local_baserow_table_service_filter_group(
        service=service, filter_type="AND"
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=service,
        field=ingredient,
        value=raw_formula("Duck"),
        order=0,
        group=group_duck,
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=service,
        field=cost,
        value=raw_formula("50"),
        order=1,
        group=group_duck,
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=service,
        field=ingredient,
        value=raw_formula("Goose"),
        order=2,
        group=group_goose,
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=service,
        field=cost,
        value=raw_formula("150"),
        order=3,
        group=group_goose,
    )

    service_type = LocalBaserowListRowsUserServiceType()
    dispatch_context = FakeDispatchContext()
    dispatch_values = service_type.resolve_service_formulas(service, dispatch_context)
    dispatch_data = service_type.dispatch_data(
        service, dispatch_values, dispatch_context
    )
    assert [r.id for r in dispatch_data["results"]] == [duck.id, goose.id]


@pytest.mark.django_db
def test_dispatch_with_nested_filter_groups(data_fixture):
    """
    ingredient=Beef OR (cost=50 OR cost=150). A subgroup nested under a group, both OR,
    with the root AND-ing a single (always-true here) condition. Matches all 3 rows.
    """

    user = data_fixture.create_user()
    integration, table, ingredient, cost, rows = _build_ingredient_cost_table(
        data_fixture, user
    )
    [duck, goose, beef] = rows

    service = data_fixture.create_local_baserow_list_rows_service(
        table=table, integration=integration, filter_type="OR"
    )

    outer = data_fixture.create_local_baserow_table_service_filter_group(
        service=service, filter_type="OR"
    )
    inner = data_fixture.create_local_baserow_table_service_filter_group(
        service=service, filter_type="OR", parent_group=outer
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=service,
        field=ingredient,
        value=raw_formula("Beef"),
        order=0,
        group=outer,
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=service,
        field=cost,
        value=raw_formula("50"),
        order=1,
        group=inner,
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=service,
        field=cost,
        value=raw_formula("150"),
        order=2,
        group=inner,
    )

    service_type = LocalBaserowListRowsUserServiceType()
    dispatch_context = FakeDispatchContext()
    dispatch_values = service_type.resolve_service_formulas(service, dispatch_context)
    dispatch_data = service_type.dispatch_data(
        service, dispatch_values, dispatch_context
    )
    assert sorted(r.id for r in dispatch_data["results"]) == sorted(
        [duck.id, goose.id, beef.id]
    )


@pytest.mark.django_db
def test_dispatch_ungrouped_filters_unchanged(data_fixture):
    """
    Backward-compat: filters without a group are combined under the service's
    top-level filter_type, exactly as before groups existed.
    """

    user = data_fixture.create_user()
    integration, table, ingredient, cost, rows = _build_ingredient_cost_table(
        data_fixture, user
    )
    [duck, goose, _beef] = rows

    service = data_fixture.create_local_baserow_list_rows_service(
        table=table, integration=integration, filter_type="OR"
    )
    # ingredient=Duck OR ingredient=Goose, no groups.
    data_fixture.create_local_baserow_table_service_filter(
        service=service, field=ingredient, value=raw_formula("Duck"), order=0
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=service, field=ingredient, value=raw_formula("Goose"), order=1
    )

    service_type = LocalBaserowListRowsUserServiceType()
    dispatch_context = FakeDispatchContext()
    dispatch_values = service_type.resolve_service_formulas(service, dispatch_context)
    dispatch_data = service_type.dispatch_data(
        service, dispatch_values, dispatch_context
    )
    assert sorted(r.id for r in dispatch_data["results"]) == sorted([duck.id, goose.id])


@pytest.mark.django_db
def test_export_import_preserves_filter_groups(data_fixture):
    user = data_fixture.create_user()
    integration, table, ingredient, cost, _rows = _build_ingredient_cost_table(
        data_fixture, user
    )
    service = data_fixture.create_local_baserow_list_rows_service(
        table=table, integration=integration, filter_type="OR"
    )
    outer = data_fixture.create_local_baserow_table_service_filter_group(
        service=service, filter_type="AND"
    )
    inner = data_fixture.create_local_baserow_table_service_filter_group(
        service=service, filter_type="OR", parent_group=outer
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=service, field=ingredient, value="'Duck'", order=0, group=outer
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=service, field=cost, value="'50'", order=1, group=inner
    )

    service_type = service_type_registry.get("local_baserow_list_rows")
    exported = service_type.export_serialized(service)

    assert len(exported["filter_groups"]) == 2
    assert len(exported["filters"]) == 2

    imported_service = service_type.import_serialized(
        integration, exported, {}, import_formula=fake_import_formula
    )

    groups = list(imported_service.service_filter_groups.order_by("id"))
    assert len(groups) == 2
    imported_outer, imported_inner = groups
    assert imported_outer.filter_type == "AND"
    assert imported_outer.parent_group_id is None
    assert imported_inner.filter_type == "OR"
    # The nested group's parent was remapped to the newly-created outer group.
    assert imported_inner.parent_group_id == imported_outer.id

    filters = list(imported_service.service_filters.order_by("order"))
    assert filters[0].group_id == imported_outer.id
    assert filters[1].group_id == imported_inner.id


@pytest.mark.django_db
def test_update_service_filters_with_groups_via_correlation_ids(data_fixture):
    """
    The PATCH path deletes and recreates all filters and groups, linking them via
    opaque correlation ids (client-generated strings for new items).
    """

    user = data_fixture.create_user()
    integration, table, ingredient, cost, _rows = _build_ingredient_cost_table(
        data_fixture, user
    )
    service = data_fixture.create_local_baserow_list_rows_service(
        table=table, integration=integration, filter_type="AND"
    )
    service_type = LocalBaserowListRowsUserServiceType()

    service_filter_groups = [
        {"id": "group-a", "filter_type": "OR", "parent_group_id": None},
        {"id": "group-b", "filter_type": "AND", "parent_group_id": "group-a"},
    ]
    service_filters = [
        {
            "field": ingredient,
            "type": "equal",
            "value": {"formula": "Duck", "mode": "raw", "version": "0.1"},
            "value_is_formula": False,
            "group_id": "group-a",
        },
        {
            "field": cost,
            "type": "equal",
            "value": {"formula": "50", "mode": "raw", "version": "0.1"},
            "value_is_formula": False,
            "group_id": "group-b",
        },
    ]

    service_type.update_service_filters(
        service,
        service_filters=service_filters,
        service_filter_groups=service_filter_groups,
    )

    groups = list(service.service_filter_groups.order_by("id"))
    assert len(groups) == 2
    group_a, group_b = groups
    assert group_a.parent_group_id is None
    assert group_b.parent_group_id == group_a.id

    filters = list(service.service_filters.order_by("order"))
    assert filters[0].group_id == group_a.id
    assert filters[1].group_id == group_b.id


@pytest.mark.django_db
def test_group_only_updates_preserve_filter_links_and_resolve_forward_parents(
    data_fixture,
):
    """Shared persistence keeps existing IDs across independent group/filter edits."""
    field = data_fixture.create_text_field()
    service = data_fixture.create_local_baserow_list_rows_service(table=field.table)
    service_type = service.get_type()
    service_type.update_service_filters(
        service,
        service_filter_groups=[
            {"id": "child", "parent_group_id": "parent", "filter_type": "AND"},
            {"id": "parent", "parent_group_id": None, "filter_type": "OR"},
        ],
        service_filters=[
            {
                "field": field,
                "type": "equal",
                "value": raw_formula("first"),
                "group_id": "child",
            }
        ],
    )
    parent = service.service_filter_groups.get(parent_group=None)
    child = service.service_filter_groups.get(parent_group=parent)
    condition = service.service_filters.get()
    assert condition.group_id == child.id
    service_type.update_service_filters(
        service,
        service_filter_groups=[
            {
                "id": str(child.id),
                "parent_group_id": str(parent.id),
                "filter_type": "OR",
            },
            {"id": str(parent.id), "parent_group_id": None, "filter_type": "AND"},
        ],
    )
    condition.refresh_from_db()
    child.refresh_from_db()
    assert condition.group_id == child.id
    assert child.parent_group_id == parent.id
    assert child.filter_type == "OR"
    service_type.update_service_filters(
        service,
        service_filters=[
            {
                "field": field,
                "type": "contains",
                "value": raw_formula("second"),
                "group_id": str(child.id),
            }
        ],
    )
    assert set(service.service_filter_groups.values_list("id", flat=True)) == {
        parent.id,
        child.id,
    }
    updated = service.service_filters.get()
    assert updated.group_id == child.id
    assert updated.value == raw_formula("second")
    assert service_type.serialize_filters(service) == [
        {
            "field_id": field.id,
            "type": "contains",
            "value": raw_formula("second"),
            "group": child.id,
        }
    ]


@pytest.mark.django_db
def test_unresolved_legacy_service_groups_are_retained_at_root(data_fixture):
    """Preserve the service repair policy independently of strict widget validation."""
    service = data_fixture.create_local_baserow_list_rows_service()
    service.get_type().update_service_filters(
        service,
        service_filter_groups=[
            {"id": "orphan", "parent_group_id": "missing", "filter_type": "OR"}
        ],
    )
    group = service.service_filter_groups.get()
    assert group.parent_group_id is None
    assert group.filter_type == "OR"
