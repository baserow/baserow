import json
from io import BytesIO
from unittest.mock import Mock

from django.db import transaction

import pytest

from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.views.models import SORT_ORDER_ASC, SORT_ORDER_DESC
from baserow.contrib.database.views.view_filters import ContainsViewFilterType
from baserow.contrib.integrations.local_baserow.mixins import (
    LocalBaserowTableServiceFilterableMixin,
    LocalBaserowTableServiceSearchableMixin,
    LocalBaserowTableServiceSortableMixin,
)
from baserow.contrib.integrations.local_baserow.service_types import (
    LocalBaserowTableServiceType,
)
from baserow.core.formula import BaserowFormulaObject
from baserow.core.handler import CoreHandler
from baserow.core.registries import ImportExportConfig
from baserow.core.services.exceptions import (
    ServiceFilterPropertyDoesNotExist,
    ServiceSortPropertyDoesNotExist,
)
from baserow.test_utils.pytest_conftest import FakeDispatchContext


@pytest.mark.django_db
@pytest.mark.parametrize(
    "filter_type",
    [
        "user_is",
        "user_is_not",
        "multiple_collaborators_has",
        "multiple_collaborators_has_not",
    ],
)
@pytest.mark.parametrize("is_user_template", [True, False])
@pytest.mark.parametrize("exclude_sensitive_data", [True, False])
@pytest.mark.parametrize(
    "expression,mode,keep",
    [
        ("123", "raw", False),
        ("123", "advanced", False),
        ("'123'", "simple", False),
        ('get("user.id")', "simple", True),
        ("GET('user.id')", "advanced", True),
        ("get ('user.id')", "advanced", False),
        ('get("user.id")', "raw", False),
        ('concat(get("user.id"), "123")', "simple", False),
        ('if(true, get("user.id"), 123)', "advanced", False),
        ('get(concat("user.", "id"))', "advanced", False),
        ('get("user.id", "123")', "advanced", False),
        ('get("user.id"', "advanced", False),
    ],
)
def test_external_member_filters_keep_only_direct_variable_references(
    data_fixture,
    filter_type,
    is_user_template,
    exclude_sensitive_data,
    expression,
    mode,
    keep,
):
    """Sensitive exports retain runtime user references without retaining member IDs."""

    table = data_fixture.create_database_table()
    field = data_fixture.create_created_by_field(table=table)
    service = data_fixture.create_local_baserow_list_rows_service(table=table)
    group = data_fixture.create_local_baserow_table_service_filter_group(
        service=service
    )
    original = BaserowFormulaObject.create(expression, mode=mode)
    condition = data_fixture.create_local_baserow_table_service_filter(
        service=service, field=field, type=filter_type, value=original, group=group
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=service, field=field, type="equal", value=original
    )
    service_type = service.get_type()
    config = ImportExportConfig(
        include_permission_data=False,
        is_user_template=is_user_template,
        exclude_sensitive_data=exclude_sensitive_data,
    )
    exported = service_type.export_serialized(service, config)
    expected = (
        original
        if keep or not exclude_sensitive_data
        else {"formula": "", "mode": "raw", "version": "0.1"}
    )
    assert exported["filters"][0] == {
        "field_id": field.id,
        "type": filter_type,
        "group": group.id,
        "value": expected,
    }
    assert exported["filters"][1]["value"] == original
    imported = service_type.import_serialized(
        None,
        exported,
        {"database_fields": {field.id: field.id}},
        import_export_config=config,
    )
    assert list(imported.service_filters.values_list("value", flat=True)) == [
        expected,
        original,
    ]
    condition.refresh_from_db()
    assert condition.value == original


def get_test_service_type(mixin_class):
    class FakeServiceType(mixin_class, LocalBaserowTableServiceType):
        model_class = Mock()

    return FakeServiceType()


@pytest.mark.django_db
def test_local_baserow_table_service_filterable_mixin_get_table_queryset(
    data_fixture,
):
    service_type = get_test_service_type(LocalBaserowTableServiceFilterableMixin)
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_text_field(name="Names", table=table)
    table_model = table.get_model()
    service = data_fixture.create_local_baserow_list_rows_service(table=table)

    [alessia, alex, alastair, alexandra] = (
        RowHandler()
        .create_rows(
            user,
            table,
            rows_values=[
                {f"field_{field.id}": "Alessia"},
                {f"field_{field.id}": "Alex"},
                {f"field_{field.id}": "Alastair"},
                {f"field_{field.id}": "Alexandra"},
            ],
        )
        .created_rows
    )

    dispatch_context = FakeDispatchContext()

    # No filters of any kind.
    assert [
        row.id
        for row in service_type.get_table_queryset(
            service, table, dispatch_context, table_model
        )
    ] == [alessia.id, alex.id, alastair.id, alexandra.id]

    # Service filter ensures that the name contains "Ale",
    # which matches Alex, Alexandra and Alessia
    data_fixture.create_local_baserow_table_service_filter(
        service=service,
        field=field,
        value="Ale",
        type=ContainsViewFilterType.type,
        value_is_formula=False,
    )

    assert [
        row.id
        for row in service_type.get_table_queryset(
            service, table, dispatch_context, table_model
        )
    ] == [alessia.id, alex.id, alexandra.id]

    # Adhoc filter ensures that we also filter on "Alexa", which matches Alexandra.
    dispatch_context = Mock()
    dispatch_context.get_runtime_filters.return_value = []
    dispatch_context.filters.return_value = json.dumps(
        {
            "groups": [],
            "filter_type": "AND",
            "filters": [
                {
                    "field": field.id,
                    "type": ContainsViewFilterType.type,
                    "value": "Alexa",
                }
            ],
        }
    )

    assert [
        row.id
        for row in service_type.get_table_queryset(
            service, table, dispatch_context, table_model
        )
    ] == [alexandra.id]


@pytest.mark.django_db(transaction=True)
def test_local_baserow_table_service_filterable_mixin_import_export(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(workspace=workspace)
    database = data_fixture.create_database_application(workspace=workspace)

    table = data_fixture.create_database_table(database=database)
    text_field = data_fixture.create_text_field(name="Text", table=table)
    single_select_field = data_fixture.create_single_select_field(
        table=table, name="Single", order=1
    )
    single_option = data_fixture.create_select_option(
        field=single_select_field, value="A", color="blue"
    )
    page = data_fixture.create_builder_page(builder=builder)
    integration = data_fixture.create_local_baserow_integration(application=builder)
    data_source = data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=page, table=table, integration=integration
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=data_source.service,
        field=text_field,
        value="'foobar'",
        order=0,
        value_is_formula=True,
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=data_source.service,
        field=text_field,
        value="123",
        order=1,
        value_is_formula=True,
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=data_source.service,
        field=single_select_field,
        value_is_formula=False,
        value=str(single_option.id),
        order=2,
    )
    data_fixture.create_builder_table_element(
        page=page,
        data_source=data_source,
        fields=[
            {
                "name": "Click me",
                "type": "button",
                "config": {"label": "'Click'"},
            },
        ],
    )

    config = ImportExportConfig(include_permission_data=False)
    exported_applications = CoreHandler().export_workspace_applications(
        workspace, BytesIO(), config
    )

    # Ensure the values are json serializable
    try:
        json.dumps(exported_applications)
    except Exception as e:
        pytest.fail(f"Exported applications are not json serializable: {e}")

    imported_applications, _ = CoreHandler().import_applications_to_workspace(
        workspace, exported_applications, BytesIO(), config, None
    )
    imported_database, imported_builder = imported_applications

    # Pluck out the imported database records.
    imported_table = imported_database.table_set.get()
    imported_text_field = imported_table.field_set.get(name="Text")
    imported_single_select_field = imported_table.field_set.get(name="Single").specific
    imported_select_option = imported_single_select_field.select_options.get()

    # Pluck out the imported builder records.
    imported_page = imported_builder.visible_pages.get()
    imported_datasource = imported_page.datasource_set.get()
    imported_filters = [
        {
            "field_id": sf.field_id,
            "value": sf.value,
        }
        for sf in imported_datasource.service.service_filters.all()
    ]

    assert imported_filters == [
        {
            "field_id": imported_text_field.id,
            "value": {"mode": "simple", "version": "0.1", "formula": "'foobar'"},
        },
        {
            "field_id": imported_text_field.id,
            "value": {"mode": "simple", "version": "0.1", "formula": "123"},
        },
        {
            "field_id": imported_single_select_field.id,
            "value": {
                "mode": "raw",
                "version": "0.1",
                "formula": str(imported_select_option.id),
            },
        },
    ]


@pytest.mark.django_db()
def test_local_baserow_table_service_filterable_mixin_compat():
    mixin = LocalBaserowTableServiceFilterableMixin()

    id_mapping = {
        "database_field_select_options": {1: 42},
        "database_fields": {1: 41, 2: 42, 3: 43, 4: 44, 5: 45},
    }

    value_to_test = [
        {"field_id": 1, "value": "'Formula as string'", "value_is_formula": True},
        {"field_id": 2, "value": "1", "value_is_formula": False},
        {"field_id": 3, "value": "", "value_is_formula": True},
        {
            "field_id": 4,
            "value": {"mode": "simple", "version": "0.1", "formula": "'foobar'"},
            "value_is_formula": True,
        },
        {
            "field_id": 5,
            "value": {"mode": "raw", "version": "0.1", "formula": "1"},
        },
    ]

    result = json.loads(
        json.dumps(mixin.deserialize_filters(value_to_test, id_mapping))
    )

    assert result == [
        {
            "field_id": 41,
            "value": {
                "formula": "'Formula as string'",
                "mode": "simple",
                "version": "0.1",
            },
        },
        {
            "field_id": 42,
            "value": {"formula": "42", "mode": "raw", "version": "0.1"},
        },
        {
            "field_id": 43,
            "value": {"formula": "", "mode": "simple", "version": "0.1"},
        },
        {
            "field_id": 44,
            "value": {"mode": "simple", "version": "0.1", "formula": "'foobar'"},
        },
        {
            "field_id": 45,
            "value": {"mode": "raw", "version": "0.1", "formula": "42"},
        },
    ]


@pytest.mark.django_db
def test_local_baserow_table_service_filterable_mixin_get_used_field_names(
    data_fixture,
):
    service_type = get_test_service_type(LocalBaserowTableServiceFilterableMixin)
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_text_field(name="Names", table=table)
    service = data_fixture.create_local_baserow_list_rows_service(table=table)
    service_filter = data_fixture.create_local_baserow_table_service_filter(
        service=service,
        field=field,
        value="'A'",
        order=0,
    )

    field_names = {
        "all": {service.id: []},
        "external": {service.id: []},
        "internal": {},
    }

    dispatch_context = FakeDispatchContext(public_allowed_properties=field_names)

    result = service_type.get_used_field_names(service, dispatch_context)

    assert result == [field.db_column]


@pytest.mark.django_db
def test_local_baserow_table_service_filterable_mixin_get_dispatch_filters_raises_exception_on_trashed_field(
    data_fixture,
):
    service_type = get_test_service_type(LocalBaserowTableServiceFilterableMixin)
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    model = table.get_model(field_ids=[])
    field = data_fixture.create_text_field(name="Surname", table=table, trashed=True)

    service = data_fixture.create_local_baserow_list_rows_service(table=table)
    data_fixture.create_local_baserow_table_service_filter(
        service=service,
        field=field,
        value="'A'",
        order=0,
    )

    with pytest.raises(ServiceFilterPropertyDoesNotExist) as exc:
        service_type.get_dispatch_filters(service, [], model, FakeDispatchContext())

    assert exc.value.args[0] == f"One or more filtered properties no longer exist."


@pytest.mark.django_db
def test_local_baserow_table_service_sortable_mixin_get_table_queryset(
    data_fixture,
):
    service_type = get_test_service_type(LocalBaserowTableServiceSortableMixin)
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_text_field(name="Names", table=table)
    table_model = table.get_model()
    service = data_fixture.create_local_baserow_list_rows_service(table=table)

    [aardvark, badger, crow, dragonfly] = (
        RowHandler()
        .create_rows(
            user,
            table,
            rows_values=[
                {f"field_{field.id}": "Aardvark"},
                {f"field_{field.id}": "Badger"},
                {f"field_{field.id}": "Crow"},
                {f"field_{field.id}": "Dragonfly"},
            ],
        )
        .created_rows
    )

    dispatch_context = FakeDispatchContext()

    # No sorts of any kind.
    assert [
        row.id
        for row in service_type.get_table_queryset(
            service, table, dispatch_context, table_model
        )
    ] == [aardvark.id, badger.id, crow.id, dragonfly.id]

    # Service sort ensures that the names are sorted DESC.
    data_fixture.create_local_baserow_table_service_sort(
        service=service, field=field, order_by=SORT_ORDER_DESC, order=0
    )

    assert [
        row.id
        for row in service_type.get_table_queryset(
            service, table, dispatch_context, table_model
        )
    ] == [dragonfly.id, crow.id, badger.id, aardvark.id]

    # Adhoc sort overrides the service sort.
    dispatch_context = Mock()
    dispatch_context.filters.return_value = None
    dispatch_context.sortings.return_value = field.db_column

    assert [
        row.id
        for row in service_type.get_table_queryset(
            service, table, dispatch_context, table_model
        )
    ] == [aardvark.id, badger.id, crow.id, dragonfly.id]


@pytest.mark.django_db
def test_local_baserow_table_service_sortable_mixin_get_used_field_names(
    data_fixture,
):
    service_type = get_test_service_type(LocalBaserowTableServiceSortableMixin)
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_text_field(name="Names", table=table)
    service = data_fixture.create_local_baserow_list_rows_service(table=table)
    service_sort = data_fixture.create_local_baserow_table_service_sort(
        service=service, field=field, order_by=SORT_ORDER_ASC, order=0
    )
    field_names = {
        "all": {service.id: []},
        "external": {service.id: []},
        "internal": {},
    }

    dispatch_context = FakeDispatchContext(public_allowed_properties=field_names)

    result = service_type.get_used_field_names(service, dispatch_context)

    assert result == [field.db_column]


@pytest.mark.django_db
def test_local_baserow_table_service_sortable_mixin_get_dispatch_sorts_raises_exception_on_trashed_field(
    data_fixture,
):
    service_type = get_test_service_type(LocalBaserowTableServiceSortableMixin)
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    model = table.get_model(field_ids=[])
    field = data_fixture.create_text_field(name="Surname", table=table, trashed=True)

    service = data_fixture.create_local_baserow_list_rows_service(table=table)
    data_fixture.create_local_baserow_table_service_sort(
        service=service, field=field, order_by=SORT_ORDER_ASC, order=0
    )

    with pytest.raises(ServiceSortPropertyDoesNotExist) as exc:
        service_type.get_dispatch_sorts(service, [], model)

    assert exc.value.args[0] == f"One or more sorted properties no longer exist."


@pytest.mark.django_db(transaction=True)
@pytest.mark.enable_signals(
    "baserow.contrib.database.search.tasks.schedule_update_search_data.delay",
    "baserow.contrib.database.search.tasks.update_search_data.delay",
)
def test_local_baserow_table_service_searchable_mixin_get_table_queryset(
    data_fixture,
):
    service_type = get_test_service_type(LocalBaserowTableServiceSearchableMixin)

    with transaction.atomic():
        user = data_fixture.create_user()
        table = data_fixture.create_database_table(user=user)
        field = data_fixture.create_text_field(name="Names", table=table)
        service = data_fixture.create_local_baserow_list_rows_service(table=table)
        [alessia, alex, alastair, alexandra] = (
            RowHandler()
            .create_rows(
                user,
                table,
                rows_values=[
                    {f"field_{field.id}": "Alessia"},
                    {f"field_{field.id}": "Alex"},
                    {f"field_{field.id}": "Alastair"},
                    {f"field_{field.id}": "Alexandra"},
                ],
            )
            .created_rows
        )

    table_model = table.get_model()
    dispatch_context = FakeDispatchContext()

    # No search query of any kind.
    assert [
        row.id
        for row in service_type.get_table_queryset(
            service, table, dispatch_context, table_model
        )
    ] == [alessia.id, alex.id, alastair.id, alexandra.id]

    # Add a service level search query
    service.search_query = BaserowFormulaObject(
        formula="'Ale'", mode="simple", version="0.1"
    )

    assert [
        row.id
        for row in service_type.get_table_queryset(
            service, table, dispatch_context, table_model
        )
    ] == [alessia.id, alex.id, alexandra.id]

    # Adhoc search queries extend the service search query.
    dispatch_context = FakeDispatchContext(
        searchable_fields=[field.db_column], search_query="Alexa"
    )

    assert [
        row.id
        for row in service_type.get_table_queryset(
            service, table, dispatch_context, table_model
        )
    ] == [alexandra.id]


@pytest.mark.django_db
def test_local_baserow_table_service_searchable_mixin_get_used_field_names(
    data_fixture,
):
    service_type = get_test_service_type(LocalBaserowTableServiceSearchableMixin)
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_text_field(name="Names", table=table)
    service = data_fixture.create_local_baserow_list_rows_service(
        table=table, search_query="'a'"
    )
    field_names = {
        "all": {service.id: []},
        "external": {service.id: []},
        "internal": {},
    }

    dispatch_context = FakeDispatchContext(public_allowed_properties=field_names)

    result = service_type.get_used_field_names(service, dispatch_context)

    assert result == []


@pytest.mark.parametrize("is_duplicate,unmapped_field_id", [(False, None), (True, 2)])
def test_local_baserow_table_service_refinements_with_an_unmapped_field(
    is_duplicate, unmapped_field_id
):
    config = ImportExportConfig(include_permission_data=True, is_duplicate=is_duplicate)
    id_mapping = {"database_fields": {1: 41}}
    value = {"mode": "simple", "version": "0.1", "formula": "'foo'"}
    expected_field_ids = [41] if unmapped_field_id is None else [41, 2]

    filters = LocalBaserowTableServiceFilterableMixin().deserialize_filters(
        [{"field_id": 1, "value": value}, {"field_id": 2, "value": value}],
        id_mapping,
        config,
    )
    sorts = LocalBaserowTableServiceSortableMixin().deserialize_sorts(
        [{"field_id": 1, "order_by": "ASC"}, {"field_id": 2, "order_by": "ASC"}],
        id_mapping,
        config,
    )

    assert [f["field_id"] for f in filters] == expected_field_ids
    assert [s["field_id"] for s in sorts] == expected_field_ids


def test_local_baserow_table_service_refinements_without_field_mapping():
    sorts = [{"field_id": 2, "order_by": "ASC"}]

    assert LocalBaserowTableServiceSortableMixin().deserialize_sorts(sorts, {}) == sorts


@pytest.mark.django_db
@pytest.mark.parametrize("mode,legacy_flag", [("raw", True), ("simple", False)])
def test_prepared_filter_values_omit_legacy_flag_and_restore_old_records(
    data_fixture, mode, legacy_flag
):
    """New undo values omit the flag; old records restore authoritative formulas."""
    table = data_fixture.create_database_table()
    field = data_fixture.create_text_field(table=table)
    service = data_fixture.create_local_baserow_list_rows_service(table=table)
    condition = data_fixture.create_local_baserow_table_service_filter(
        service=service,
        field=field,
        value=BaserowFormulaObject.create("'example'", mode=mode),
    )
    service.service_filters.filter(pk=condition.pk).update(value_is_formula=legacy_flag)
    service_type = service.get_type()
    values = service_type.export_prepared_values(service)
    assert "value_is_formula" not in values["service_filters"][0]
    assert values["service_filters"][0]["value"]["mode"] == mode

    # Simulate a saved 3.0 undo record, whose flag can disagree with formula mode.
    values["service_filters"][0]["value_is_formula"] = legacy_flag
    service_type.after_update(service, values, {})
    restored = service.service_filters.get()
    assert restored.value == BaserowFormulaObject.create("'example'", mode=mode)
    assert restored.field_id == field.pk
    assert restored.value_is_formula is False
    assert values["service_filters"][0]["value_is_formula"] is legacy_flag
