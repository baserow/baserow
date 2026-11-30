from unittest.mock import Mock

from django.db import transaction

import pytest
from rest_framework.exceptions import ValidationError as DRFValidationError

from baserow.contrib.database.api.fields.serializers import FieldSerializer
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.fields.registries import field_type_registry
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.table.handler import TableHandler
from baserow.contrib.integrations.local_baserow.service_types import (
    LocalBaserowAggregateRowsUserServiceType,
    LocalBaserowCreateRowsServiceType,
    LocalBaserowDeleteRowServiceType,
    LocalBaserowFieldsUpdatedTriggerServiceType,
    LocalBaserowGetRowUserServiceType,
    LocalBaserowListRowsUserServiceType,
    LocalBaserowRowsCreatedTriggerServiceType,
    LocalBaserowRowsDeletedTriggerServiceType,
    LocalBaserowRowsUpdatedTriggerServiceType,
    LocalBaserowServiceType,
    LocalBaserowTableServiceType,
    LocalBaserowUpdateRowsServiceType,
    LocalBaserowUpsertRowServiceType,
    LocalBaserowViewServiceType,
)
from baserow.core.cache import local_cache
from baserow.core.services.exceptions import (
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.services.registries import DispatchTypes, service_type_registry
from baserow.test_utils.helpers import setup_interesting_test_table
from baserow.test_utils.pytest_conftest import FakeDispatchContext


def test_local_baserow_service_type_dispatch_types():
    local_baserow_dispatch_types = {
        service_type.type: service_type.dispatch_types
        for service_type in service_type_registry.get_all()
        if isinstance(service_type, LocalBaserowServiceType)
    }
    assert local_baserow_dispatch_types == {
        LocalBaserowGetRowUserServiceType.type: [
            DispatchTypes.DATA,
            DispatchTypes.ACTION,
        ],
        LocalBaserowListRowsUserServiceType.type: [
            DispatchTypes.DATA,
            DispatchTypes.ACTION,
        ],
        LocalBaserowAggregateRowsUserServiceType.type: [
            DispatchTypes.DATA,
            DispatchTypes.ACTION,
        ],
        LocalBaserowUpsertRowServiceType.type: [
            DispatchTypes.ACTION,
        ],
        LocalBaserowCreateRowsServiceType.type: [
            DispatchTypes.ACTION,
        ],
        LocalBaserowUpdateRowsServiceType.type: [
            DispatchTypes.ACTION,
        ],
        LocalBaserowDeleteRowServiceType.type: [
            DispatchTypes.ACTION,
        ],
        LocalBaserowRowsCreatedTriggerServiceType.type: [DispatchTypes.EVENT],
        LocalBaserowRowsUpdatedTriggerServiceType.type: [DispatchTypes.EVENT],
        LocalBaserowRowsDeletedTriggerServiceType.type: [DispatchTypes.EVENT],
        LocalBaserowFieldsUpdatedTriggerServiceType.type: [DispatchTypes.EVENT],
        "local_baserow_row_comment_posted": [DispatchTypes.EVENT],
        "local_baserow_grouped_aggregate_rows": [DispatchTypes.DATA],
        "local_baserow_semantic_search": [DispatchTypes.DATA, DispatchTypes.ACTION],
    }


@pytest.mark.django_db
def test_local_baserow_table_service_before_dispatch_validation_error(
    data_fixture,
):
    cls = LocalBaserowTableServiceType
    cls.model_class = Mock()

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    trashed_table = data_fixture.create_database_table(
        user, database=database, trashed=True
    )
    trashed_database = data_fixture.create_database_application(
        workspace=workspace, trashed=True
    )
    table_in_trashed_database = data_fixture.create_database_table(
        user, database=trashed_database
    )

    service_without_table = Mock(table_id=None)
    dispatch_context = FakeDispatchContext()
    with pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc:
        cls().resolve_service_formulas(service_without_table, dispatch_context)
    assert exc.value.args[0] == "No table selected"

    service_with_trashed_table = Mock(table_id=trashed_table.id, table=trashed_table)
    with pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc:
        cls().resolve_service_formulas(service_with_trashed_table, dispatch_context)
    assert exc.value.args[0] == "The selected table is trashed"

    service_with_table_in_trashed_database = Mock(
        table_id=table_in_trashed_database.id, table=table_in_trashed_database
    )
    with pytest.raises(ServiceImproperlyConfiguredDispatchException) as exc:
        cls().resolve_service_formulas(
            service_with_table_in_trashed_database, dispatch_context
        )
    assert exc.value.args[0] == "The selected table is trashed"


@pytest.mark.django_db
def test_local_baserow_table_service_generate_schema_with_no_table(data_fixture):
    user = data_fixture.create_user()
    builder = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )

    get_row_service_type = LocalBaserowGetRowUserServiceType()
    get_row_service = data_fixture.create_local_baserow_get_row_service(
        integration=integration
    )
    assert get_row_service_type.generate_schema(get_row_service) is None

    list_rows_service_type = LocalBaserowListRowsUserServiceType()
    list_rows_service = data_fixture.create_local_baserow_list_rows_service(
        integration=integration
    )
    assert list_rows_service_type.generate_schema(list_rows_service) is None


@pytest.mark.django_db
def test_local_baserow_table_service_generate_schema_with_interesting_test_table(
    data_fixture,
):
    def reset_metadata(schema, field_name):
        # Responsible for resetting a schema's `metadata`,
        # it's simply a nested serialized field. Clearing it makes
        # testing this much simpler.
        for field_id, obj in schema[field_name].items():
            obj["metadata"] = {}

    user = data_fixture.create_user()
    builder = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )
    table, _, _, _, _ = setup_interesting_test_table(
        data_fixture,
        user,
    )
    field_db_column_by_name = {
        field.name: field.db_column for field in table.field_set.all()
    }
    expected_local_baserow_table_service_schema_fields = {
        field_db_column_by_name["text"]: {
            "title": "text",
            "default": "",
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "text",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["long_text"]: {
            "title": "long_text",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "long_text",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["url"]: {
            "title": "url",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "url",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["email"]: {
            "title": "email",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "email",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["negative_int"]: {
            "title": "negative_int",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "number",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["positive_int"]: {
            "title": "positive_int",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "number",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["negative_decimal"]: {
            "title": "negative_decimal",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "number",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["positive_decimal"]: {
            "title": "positive_decimal",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "number",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["decimal_with_default"]: {
            "title": "decimal_with_default",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "number",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["rating"]: {
            "title": "rating",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "rating",
            "metadata": {},
            "type": "number",
        },
        field_db_column_by_name["boolean"]: {
            "title": "boolean",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "boolean",
            "metadata": {},
            "type": "boolean",
        },
        field_db_column_by_name["boolean_with_default"]: {
            "title": "boolean_with_default",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "boolean",
            "metadata": {},
            "type": "boolean",
        },
        field_db_column_by_name["datetime_us"]: {
            "title": "datetime_us",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "date",
            "metadata": {},
            "type": "string",
            "format": "date-time",
        },
        field_db_column_by_name["date_us"]: {
            "title": "date_us",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "date",
            "metadata": {},
            "type": "string",
            "format": "date",
        },
        field_db_column_by_name["datetime_eu"]: {
            "title": "datetime_eu",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "date",
            "metadata": {},
            "type": "string",
            "format": "date-time",
        },
        field_db_column_by_name["date_eu"]: {
            "title": "date_eu",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "date",
            "metadata": {},
            "type": "string",
            "format": "date",
        },
        field_db_column_by_name["datetime_eu_tzone_visible"]: {
            "title": "datetime_eu_tzone_visible",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "date",
            "metadata": {},
            "type": "string",
            "format": "date-time",
        },
        field_db_column_by_name["datetime_eu_tzone_hidden"]: {
            "title": "datetime_eu_tzone_hidden",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "date",
            "metadata": {},
            "type": "string",
            "format": "date-time",
        },
        field_db_column_by_name["last_modified_datetime_us"]: {
            "title": "last_modified_datetime_us",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "last_modified",
            "metadata": {},
            "type": "string",
            "format": "date-time",
        },
        field_db_column_by_name["last_modified_date_us"]: {
            "title": "last_modified_date_us",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "last_modified",
            "metadata": {},
            "type": "string",
            "format": "date-time",
        },
        field_db_column_by_name["last_modified_datetime_eu"]: {
            "title": "last_modified_datetime_eu",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "last_modified",
            "metadata": {},
            "type": "string",
            "format": "date-time",
        },
        field_db_column_by_name["last_modified_date_eu"]: {
            "title": "last_modified_date_eu",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "last_modified",
            "metadata": {},
            "type": "string",
            "format": "date-time",
        },
        field_db_column_by_name["last_modified_datetime_eu_tzone"]: {
            "title": "last_modified_datetime_eu_tzone",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "last_modified",
            "metadata": {},
            "type": "string",
            "format": "date-time",
        },
        field_db_column_by_name["created_on_datetime_us"]: {
            "title": "created_on_datetime_us",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "created_on",
            "metadata": {},
            "type": "string",
            "format": "date-time",
        },
        field_db_column_by_name["created_on_date_us"]: {
            "title": "created_on_date_us",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "created_on",
            "metadata": {},
            "type": "string",
            "format": "date-time",
        },
        field_db_column_by_name["created_on_datetime_eu"]: {
            "title": "created_on_datetime_eu",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "created_on",
            "metadata": {},
            "type": "string",
            "format": "date-time",
        },
        field_db_column_by_name["created_on_date_eu"]: {
            "title": "created_on_date_eu",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "created_on",
            "metadata": {},
            "type": "string",
            "format": "date-time",
        },
        field_db_column_by_name["created_on_datetime_eu_tzone"]: {
            "title": "created_on_datetime_eu_tzone",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "created_on",
            "metadata": {},
            "type": "string",
            "format": "date-time",
        },
        field_db_column_by_name["last_modified_by"]: {
            "default": None,
            "metadata": {},
            "searchable": True,
            "sortable": True,
            "filterable": False,
            "original_type": "last_modified_by",
            "properties": {
                "id": {"title": "id", "type": "number"},
                "name": {"title": "name", "type": "string"},
            },
            "title": "last_modified_by",
            "type": "object",
        },
        field_db_column_by_name["created_by"]: {
            "default": None,
            "metadata": {},
            "searchable": True,
            "sortable": True,
            "filterable": False,
            "original_type": "created_by",
            "properties": {
                "id": {"title": "id", "type": "number"},
                "name": {"title": "name", "type": "string"},
            },
            "title": "created_by",
            "type": "object",
        },
        field_db_column_by_name["link_row"]: {
            "title": "link_row",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": False,
            "original_type": "link_row",
            "metadata": {},
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"title": "id", "type": "number"},
                    "value": {"title": "value", "type": "string"},
                    "order": {"title": "order", "type": "string"},
                },
            },
        },
        field_db_column_by_name["self_link_row"]: {
            "title": "self_link_row",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": False,
            "original_type": "link_row",
            "metadata": {},
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"title": "id", "type": "number"},
                    "value": {"title": "value", "type": "string"},
                    "order": {"title": "order", "type": "string"},
                },
            },
        },
        field_db_column_by_name["link_row_without_related"]: {
            "title": "link_row_without_related",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": False,
            "original_type": "link_row",
            "metadata": {},
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"title": "id", "type": "number"},
                    "value": {"title": "value", "type": "string"},
                    "order": {"title": "order", "type": "string"},
                },
            },
        },
        field_db_column_by_name["decimal_link_row"]: {
            "title": "decimal_link_row",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": False,
            "original_type": "link_row",
            "metadata": {},
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"title": "id", "type": "number"},
                    "value": {"title": "value", "type": "string"},
                    "order": {"title": "order", "type": "string"},
                },
            },
        },
        field_db_column_by_name["file_link_row"]: {
            "title": "file_link_row",
            "default": None,
            "searchable": True,
            "sortable": False,
            "filterable": False,
            "original_type": "link_row",
            "metadata": {},
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"title": "id", "type": "number"},
                    "value": {"title": "value", "type": "string"},
                    "order": {"title": "order", "type": "string"},
                },
            },
        },
        field_db_column_by_name["multiple_collaborators_link_row"]: {
            "title": "multiple_collaborators_link_row",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": False,
            "original_type": "link_row",
            "metadata": {},
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"title": "id", "type": "number"},
                    "value": {"title": "value", "type": "string"},
                    "order": {"title": "order", "type": "string"},
                },
            },
        },
        field_db_column_by_name["file"]: {
            "title": "file",
            "default": None,
            "searchable": True,
            "sortable": False,
            "filterable": True,
            "original_type": "file",
            "metadata": {},
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "url": {"title": "url", "type": "string"},
                    "visible_name": {"title": "visible_name", "type": "string"},
                    "name": {"title": "name", "type": "string"},
                    "size": {"title": "size", "type": "number"},
                    "mime_type": {"title": "mime_type", "type": "string"},
                    "is_image": {"title": "is_image", "type": "boolean"},
                    "image_width": {"title": "image_width", "type": "number"},
                    "image_height": {"title": "image_height", "type": "number"},
                    "uploaded_at": {
                        "title": "uploaded_at",
                        "type": "string",
                        "format": "date-time",
                    },
                },
            },
        },
        field_db_column_by_name["single_select"]: {
            "title": "single_select",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "single_select",
            "metadata": {},
            "type": "object",
            "properties": {
                "id": {"title": "id", "type": "number"},
                "value": {"title": "value", "type": "string"},
                "color": {"title": "color", "type": "string"},
            },
        },
        field_db_column_by_name["single_select_with_default"]: {
            "title": "single_select_with_default",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "single_select",
            "metadata": {},
            "type": "object",
            "properties": {
                "id": {"title": "id", "type": "number"},
                "value": {"title": "value", "type": "string"},
                "color": {"title": "color", "type": "string"},
            },
        },
        field_db_column_by_name["multiple_select"]: {
            "title": "multiple_select",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "multiple_select",
            "metadata": {},
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"title": "id", "type": "number"},
                    "value": {"title": "value", "type": "string"},
                    "color": {"title": "color", "type": "string"},
                },
            },
        },
        field_db_column_by_name["multiple_select_with_default"]: {
            "title": "multiple_select_with_default",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "multiple_select",
            "metadata": {},
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"title": "id", "type": "number"},
                    "value": {"title": "value", "type": "string"},
                    "color": {"title": "color", "type": "string"},
                },
            },
        },
        field_db_column_by_name["multiple_collaborators"]: {
            "title": "multiple_collaborators",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": False,
            "original_type": "multiple_collaborators",
            "metadata": {},
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"title": "id", "type": "number"},
                    "name": {"title": "name", "type": "string"},
                },
            },
        },
        field_db_column_by_name["phone_number"]: {
            "title": "phone_number",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "phone_number",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["formula_text"]: {
            "title": "formula_text",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "formula",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["formula_int"]: {
            "title": "formula_int",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "formula",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["formula_bool"]: {
            "title": "formula_bool",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "formula",
            "metadata": {},
            "type": "boolean",
        },
        field_db_column_by_name["formula_decimal"]: {
            "title": "formula_decimal",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "formula",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["formula_dateinterval"]: {
            "title": "formula_dateinterval",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "formula",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["formula_date"]: {
            "title": "formula_date",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "formula",
            "metadata": {},
            "type": "string",
            "format": "date",
        },
        field_db_column_by_name["formula_singleselect"]: {
            "title": "formula_singleselect",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "formula",
            "metadata": {},
            "type": "object",
            "properties": {
                "id": {"title": "id", "type": "number"},
                "value": {"title": "value", "type": "string"},
                "color": {"title": "color", "type": "string"},
            },
        },
        field_db_column_by_name["formula_email"]: {
            "title": "formula_email",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "formula",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["formula_link_with_label"]: {
            "title": "formula_link_with_label",
            "default": None,
            "searchable": True,
            "sortable": False,
            "filterable": False,
            "original_type": "formula",
            "metadata": {},
            "type": "object",
            "properties": {
                "url": {"title": "url", "type": "string"},
                "label": {"title": "label", "type": "string"},
            },
        },
        field_db_column_by_name["formula_link_url_only"]: {
            "title": "formula_link_url_only",
            "default": None,
            "searchable": True,
            "sortable": False,
            "filterable": False,
            "original_type": "formula",
            "metadata": {},
            "type": "object",
            "properties": {
                "url": {"title": "url", "type": "string"},
                "label": {"title": "label", "type": "string"},
            },
        },
        field_db_column_by_name["formula_multipleselect"]: {
            "title": "formula_multipleselect",
            "default": None,
            "searchable": True,
            "sortable": False,
            "filterable": True,
            "original_type": "formula",
            "metadata": {},
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"title": "id", "type": "number"},
                    "value": {"title": "value", "type": "string"},
                    "color": {"title": "color", "type": "string"},
                },
            },
        },
        field_db_column_by_name["formula_multiple_collaborators"]: {
            "title": "formula_multiple_collaborators",
            "default": None,
            "searchable": True,
            "sortable": False,
            "filterable": True,
            "original_type": "formula",
            "metadata": {},
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"title": "id", "type": "number"},
                    "name": {"title": "name", "type": "string"},
                },
            },
        },
        field_db_column_by_name["count"]: {
            "title": "count",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "count",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["rollup"]: {
            "title": "rollup",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "rollup",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["duration_rollup_sum"]: {
            "default": None,
            "metadata": {},
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "rollup",
            "title": "duration_rollup_sum",
            "type": "string",
        },
        field_db_column_by_name["duration_rollup_avg"]: {
            "default": None,
            "metadata": {},
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "rollup",
            "title": "duration_rollup_avg",
            "type": "string",
        },
        field_db_column_by_name["lookup"]: {
            "title": "lookup",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "lookup",
            "metadata": {},
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"title": "id", "type": "number"},
                    "value": {"title": "value", "type": "string"},
                },
            },
        },
        field_db_column_by_name["multiple_collaborators_lookup"]: {
            "title": "multiple_collaborators_lookup",
            "default": None,
            "searchable": True,
            "sortable": False,
            "filterable": True,
            "original_type": "lookup",
            "metadata": {},
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"title": "id", "type": "number"},
                    "value": {
                        "title": "value",
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"title": "id", "type": "number"},
                                "name": {"title": "name", "type": "string"},
                            },
                        },
                    },
                },
            },
        },
        field_db_column_by_name["uuid"]: {
            "title": "uuid",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "uuid",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["autonumber"]: {
            "title": "autonumber",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "autonumber",
            "metadata": {},
            "type": "number",
        },
        field_db_column_by_name["duration_hm"]: {
            "title": "duration_hm",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "duration",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["duration_hms"]: {
            "title": "duration_hms",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "duration",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["duration_hms_s"]: {
            "title": "duration_hms_s",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "duration",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["duration_hms_ss"]: {
            "title": "duration_hms_ss",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "duration",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["duration_hms_sss"]: {
            "title": "duration_hms_sss",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "duration",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["duration_dh"]: {
            "title": "duration_dh",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "duration",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["duration_dhm"]: {
            "title": "duration_dhm",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "duration",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["duration_dhms"]: {
            "title": "duration_dhms",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "duration",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["password"]: {
            "title": "password",
            "default": None,
            "searchable": False,
            "sortable": False,
            "filterable": True,  # Only by `EmptyViewFilterType`
            "original_type": "password",
            "metadata": {},
            "type": "boolean",
        },
        field_db_column_by_name["form_view_edit_row"]: {
            "title": "form_view_edit_row",
            "default": None,
            "searchable": False,
            "sortable": False,
            "filterable": False,
            "original_type": "form_view_edit_row",
            "metadata": {},
            "type": None,
        },
        field_db_column_by_name["button"]: {
            "title": "button",
            "default": None,
            "searchable": False,
            "sortable": False,
            "filterable": False,
            "original_type": "button",
            "metadata": {},
            "type": None,
        },
        field_db_column_by_name["ai"]: {
            "title": "ai",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "ai",
            "metadata": {},
            "type": "string",
        },
        field_db_column_by_name["ai_choice"]: {
            "title": "ai_choice",
            "default": None,
            "searchable": True,
            "sortable": True,
            "filterable": True,
            "original_type": "ai",
            "metadata": {},
            "properties": {
                "color": {"title": "color", "type": "string"},
                "id": {"title": "id", "type": "number"},
                "value": {"title": "value", "type": "string"},
            },
            "type": "object",
        },
        "id": {
            "type": "number",
            "title": "Id",
            "metadata": {},
            "sortable": False,
            "filterable": False,
            "searchable": False,
        },
    }

    get_row_service_type = LocalBaserowGetRowUserServiceType()
    get_row_service = data_fixture.create_local_baserow_get_row_service(
        integration=integration, table=table
    )
    get_row_schema = get_row_service_type.generate_schema((get_row_service))
    reset_metadata(get_row_schema, "properties")

    assert get_row_schema["type"] == "object"
    assert (
        get_row_schema["properties"]
        == expected_local_baserow_table_service_schema_fields
    )

    list_rows_service_type = LocalBaserowListRowsUserServiceType()
    list_rows_service = data_fixture.create_local_baserow_list_rows_service(
        integration=integration, table=table
    )
    # Another request starts with an empty local cache, so this schema isn't the
    # object whose metadata was reset above.
    with local_cache.context():
        list_rows_schema = list_rows_service_type.generate_schema(list_rows_service)
    reset_metadata(list_rows_schema["items"], "properties")

    assert list_rows_schema["type"] == "array"
    assert (
        list_rows_schema["items"]["properties"]
        == expected_local_baserow_table_service_schema_fields
    )


def test_local_baserow_service_type_get_schema_for_return_type():
    mock_service = Mock(id=123)
    cls = LocalBaserowServiceType
    cls.model_class = Mock()
    properties = {"1": {"field": "value"}}

    cls._returns_list = True
    assert cls().get_schema_for_return_type(mock_service, properties) == {
        "type": "array",
        "items": {"properties": properties, "type": "object"},
        "title": "Service123Schema",
    }

    cls._returns_list = False
    assert cls().get_schema_for_return_type(mock_service, properties) == {
        "type": "object",
        "properties": properties,
        "title": "Service123Schema",
    }


def test_local_baserow_table_service_type_schema_name():
    mock_service = Mock(table_id=123)
    assert (
        LocalBaserowGetRowUserServiceType().get_schema_name(mock_service)
        == "Table123Schema"
    )
    assert (
        LocalBaserowListRowsUserServiceType().get_schema_name(mock_service)
        == "Table123Schema"
    )


def test_local_baserow_table_service_type_after_update_table_change_deletes_filters_and_sorts(
    monkeypatch,
):
    mock_instance = Mock()
    mock_from_table = Mock()
    mock_to_table = Mock()
    change_table_from_Table_to_None = {"table": (mock_from_table, None)}
    change_table_from_None_to_Table = {"table": (None, mock_to_table)}
    change_table_from_Table_to_Table = {"table": (mock_from_table, mock_to_table)}

    service_type_cls = LocalBaserowListRowsUserServiceType
    monkeypatch.setattr(service_type_cls, "model_class", Mock())
    service_type = service_type_cls()

    service_type.after_update(mock_instance, {}, change_table_from_Table_to_None)
    assert not mock_instance.service_filters.all.return_value.delete.called
    assert not mock_instance.service_sorts.all.return_value.delete.called

    service_type.after_update(mock_instance, {}, change_table_from_None_to_Table)
    assert not mock_instance.service_filters.all.return_value.delete.called
    assert not mock_instance.service_sorts.all.return_value.delete.called

    service_type.after_update(mock_instance, {}, change_table_from_Table_to_Table)
    assert mock_instance.service_filters.all.return_value.delete.called
    assert mock_instance.service_sorts.all.return_value.delete.called


@pytest.mark.django_db
def test_local_baserow_table_service_type_get_context_data(data_fixture):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    database = data_fixture.create_database_application(
        workspace=page.builder.workspace
    )
    integration = data_fixture.create_local_baserow_integration(
        application=page.builder, user=user
    )
    table = TableHandler().create_table_and_fields(
        user=user,
        database=database,
        name=data_fixture.fake.name(),
        fields=[
            ("Ingredient", "text", {}),
        ],
    )
    field_handler = FieldHandler()
    field = field_handler.create_field(
        user=user,
        table=table,
        type_name="single_select",
        name="Category",
        select_options=[
            {
                "value": "Bakery",
                "color": "red",
            },
            {
                "value": "Grocery",
                "color": "green",
            },
        ],
    )

    service_type = LocalBaserowGetRowUserServiceType()
    service = data_fixture.create_local_baserow_upsert_row_service(
        integration=integration,
        table=table,
    )

    context_data = service_type.get_context_data(service)

    # The first field is a text field, so we ignore it when generating the schema
    assert "field_1" not in context_data

    # The second field should contain all the available select options
    assert context_data[f"field_{field.id}"] == list(
        field.select_options.values("id", "color", "value")
    )


@pytest.mark.django_db
def test_local_baserow_table_service_type_get_context_data_schema(data_fixture):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    database = data_fixture.create_database_application(
        workspace=page.builder.workspace
    )
    integration = data_fixture.create_local_baserow_integration(
        application=page.builder, user=user
    )
    table = TableHandler().create_table_and_fields(
        user=user,
        database=database,
        name=data_fixture.fake.name(),
        fields=[("Ingredient", "text", {})],
    )
    field_handler = FieldHandler()
    field = field_handler.create_field(
        user=user,
        table=table,
        type_name="single_select",
        name="Category",
        select_options=[
            {
                "value": "Bakery",
                "color": "red",
            },
            {
                "value": "Grocery",
                "color": "green",
            },
        ],
    )

    service_type = LocalBaserowGetRowUserServiceType()
    service = data_fixture.create_local_baserow_upsert_row_service(
        integration=integration,
        table=table,
    )

    schema = service_type.get_context_data_schema(service)

    # The first field is a text field, so we ignore it when generating the schema
    assert "field_1" not in schema["properties"]

    # The second field should have the JSON schema with the available choices
    assert schema["properties"][f"field_{field.id}"] == {
        "type": "array",
        "title": "Category",
        "default": None,
        "items": {
            "type": "object",
            "properties": {
                "value": {"type": "string"},
                "id": {"type": "number"},
                "color": {"type": "string"},
            },
        },
    }


@pytest.mark.django_db
def test_local_baserow_view_service_type_prepare_values(data_fixture):
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    table_a = data_fixture.create_database_table(database=database)
    view_a = data_fixture.create_grid_view(table=table_a)
    table_b = data_fixture.create_database_table(database=database)
    view_b = data_fixture.create_grid_view(table=table_b)

    # We're just testing the `ViewServiceType`'s `prepare_values`, we don't
    # want to test any additional requirements for list rows.
    service_type = LocalBaserowViewServiceType
    service_type.model_class = Mock()
    instance = data_fixture.create_local_baserow_list_rows_service(
        table=table_a, view=view_a
    )

    # Providing a `view_id` that does not exist. Compute an ID guaranteed to be
    # free (higher than any view created here) instead of hardcoding one, which
    # can collide with a real view ID when DB sequences are high (e.g. parallel
    # CI runs), sending us down a different validation branch.
    nonexistent_view_id = view_b.id + 1
    with pytest.raises(DRFValidationError) as exc:
        service_type().prepare_values(
            {"view_id": str(nonexistent_view_id)}, user, instance
        )
    assert (
        str(exc.value.detail["detail"])
        == f"The view with ID {nonexistent_view_id} does not exist."
    )

    # Providing a `table`, no `view_id`, when the instance already
    # points to a view, will cause the `view` values to be `None`.
    assert service_type().prepare_values({"table": table_b}, user, instance) == {
        "table": table_b,
        "view": None,
    }

    # Providing a `view_id` and `table_id` when none have previously been set.
    instance.view_id = None
    instance.table_id = None
    instance.save()
    assert service_type().prepare_values(
        {"table": table_a, "view_id": view_a.id}, user, instance
    ) == {
        "view": view_a.view_ptr,
        "table": table_a,
    }

    # Providing a `view_id` when the instance and values don't contain a table.
    with pytest.raises(DRFValidationError) as exc:
        service_type().prepare_values({"view_id": view_a.id}, user, instance)
    assert (
        str(exc.value.detail["detail"])
        == "A table ID is required alongside the view ID."
    )

    # Providing a `view_id` when a `table_id` has previously been set, and the
    # view belongs to the instance's table.
    instance.view_id = view_a.id
    instance.table_id = table_a.id
    instance.save()
    assert service_type().prepare_values({"view_id": view_a.id}, user, instance) == {
        "view": view_a.view_ptr,
        "table": table_a,
    }

    # Providing a `view_id` when a `table_id` has previously been set, and the
    # view doesn't belong to the instance's table.
    with pytest.raises(DRFValidationError) as exc:
        service_type().prepare_values({"view_id": view_b.id}, user, instance)
    assert (
        str(exc.value.detail["detail"])
        == f"The view with ID {view_b.id} is not related to the given table {instance.table_id}."
    )

    # Providing a `view_id` and `table_id` when none was previously been set,
    # and the view belongs to the provided table.
    instance.view_id = None
    instance.table_id = None
    instance.save()
    assert service_type().prepare_values(
        {"view_id": view_a.id, "table": table_a}, user, instance
    ) == {
        "view": view_a.view_ptr,
        "table": table_a,
    }

    # Providing a `view_id` and `table_id` when none was previously been set,
    # and the `view_id` doesn't belong to the provided `table`.
    with pytest.raises(DRFValidationError) as exc:
        service_type().prepare_values(
            {"view_id": view_a.id, "table": table_b}, user, instance
        )
    assert (
        str(exc.value.detail["detail"])
        == f"The view with ID {view_a.id} is not related to the given table {table_b.id}."
    )


@pytest.mark.django_db
def test_local_baserow_view_service_type_prepare_values_clearing_table_resets_view(
    data_fixture,
):
    """
    Clearing the table (`table_id: None`) without an accompanying `view_id` must
    reset the view, rather than raise an `AttributeError` when comparing the
    instance's view table against the now-`None` table.
    """

    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    view = data_fixture.create_grid_view(table=table)
    service_type = LocalBaserowViewServiceType
    service_type.model_class = Mock()
    instance = data_fixture.create_local_baserow_list_rows_service(
        table=table, view=view
    )

    assert service_type().prepare_values({"table_id": None}, user, instance) == {
        "table": None,
        "view": None,
    }


@pytest.fixture
def local_baserow_get_context_data_fixture(data_fixture):
    """
    Fixture to help test LocalBaserowTableServiceType's get_context_data()
    and get_context_data_schema() methods.
    """

    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    database = data_fixture.create_database_application(
        workspace=page.builder.workspace
    )
    integration = data_fixture.create_local_baserow_integration(
        application=page.builder, user=user
    )
    table = TableHandler().create_table_and_fields(
        user=user,
        database=database,
        name=data_fixture.fake.name(),
        fields=[("Ingredient", "text", {})],
    )
    field_handler = FieldHandler()
    field = field_handler.create_field(
        user=user,
        table=table,
        type_name="single_select",
        name="Category",
        select_options=[
            {
                "value": "Doom Red",
                "color": "red",
            },
            {
                "value": "Quake Green",
                "color": "green",
            },
            {
                "value": "Warcraft Blue",
                "color": "blue",
            },
        ],
    )

    service_type = LocalBaserowGetRowUserServiceType()
    service = data_fixture.create_local_baserow_get_row_service(
        integration=integration,
        table=table,
    )

    return {
        "user": user,
        "table": table,
        "field": field,
        "service": service,
        "service_type": service_type,
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "allowed_fields_type,expect_none",
    [
        (
            [],
            True,
        ),
        (
            None,
            False,
        ),
        (
            [0],
            False,
        ),
    ],
)
def test_local_baserow_table_service_type_get_context_data_schema_excludes_fields(
    local_baserow_get_context_data_fixture,
    allowed_fields_type,
    expect_none,
):
    """
    Test the LocalBaserowTableServiceType's get_context_data_schema() method.

    Ensure that when the optional allowed_fields list is supplied, any field
    not in the list are excluded from the schema.
    """

    field = local_baserow_get_context_data_fixture["field"]
    service = local_baserow_get_context_data_fixture["service"]
    service_type = local_baserow_get_context_data_fixture["service_type"]

    if allowed_fields_type is None:
        allowed_fields = None
    elif allowed_fields_type == []:
        allowed_fields = []
    else:
        allowed_fields = [field.db_column]

    schema = service_type.get_context_data_schema(
        service, allowed_fields=allowed_fields
    )

    if expect_none:
        assert schema is None
    else:
        assert schema == {
            "properties": {
                field.db_column: {
                    "default": None,
                    "items": {
                        "properties": {
                            "color": {
                                "type": "string",
                            },
                            "id": {
                                "type": "number",
                            },
                            "value": {
                                "type": "string",
                            },
                        },
                        "type": "object",
                    },
                    "title": "Category",
                    "type": "array",
                },
            },
            "title": service.table.name,
            "type": "object",
        }


@pytest.mark.django_db
def test_local_baserow_table_service_type_get_context_data_schema_excludes_fields_with_cache(
    local_baserow_get_context_data_fixture,
):
    """
    Test the LocalBaserowTableServiceType's get_context_data_schema() method.

    Ensure that when the optional allowed_fields list is supplied it works with cache.
    """

    field = local_baserow_get_context_data_fixture["field"]
    service = local_baserow_get_context_data_fixture["service"]
    service_type = local_baserow_get_context_data_fixture["service_type"]

    allowed_fields = []
    schema = service_type.get_context_data_schema(
        service, allowed_fields=allowed_fields
    )

    assert schema is None

    allowed_fields = [field.db_column]
    schema = service_type.get_context_data_schema(
        service, allowed_fields=allowed_fields
    )

    assert schema == {
        "properties": {
            field.db_column: {
                "default": None,
                "items": {
                    "properties": {
                        "color": {
                            "type": "string",
                        },
                        "id": {
                            "type": "number",
                        },
                        "value": {
                            "type": "string",
                        },
                    },
                    "type": "object",
                },
                "title": "Category",
                "type": "array",
            },
        },
        "title": service.table.name,
        "type": "object",
    }


@pytest.mark.django_db
def test_local_baserow_table_service_type_get_context_data_schema_cache_invalidation(
    local_baserow_get_context_data_fixture,
):
    """
    Test the LocalBaserowTableServiceType's get_context_data_schema() method.

    Ensure that the cache is invalidated when table schema changes.
    """

    field = local_baserow_get_context_data_fixture["field"]
    service = local_baserow_get_context_data_fixture["service"]
    service_type = local_baserow_get_context_data_fixture["service_type"]
    table = local_baserow_get_context_data_fixture["table"]
    user = local_baserow_get_context_data_fixture["user"]

    schema = service_type.get_context_data_schema(service, allowed_fields=None)

    assert schema == {
        "properties": {
            field.db_column: {
                "default": None,
                "items": {
                    "properties": {
                        "color": {
                            "type": "string",
                        },
                        "id": {
                            "type": "number",
                        },
                        "value": {
                            "type": "string",
                        },
                    },
                    "type": "object",
                },
                "title": "Category",
                "type": "array",
            },
        },
        "title": service.table.name,
        "type": "object",
    }

    field2 = FieldHandler().create_field(
        user=user,
        table=table,
        type_name="single_select",
        name="New field",
        select_options=[
            {
                "value": "Option 1",
                "color": "red",
            },
            {
                "value": "Option 2",
                "color": "green",
            },
        ],
    )

    schema = service_type.get_context_data_schema(service, allowed_fields=None)

    assert schema == {
        "properties": {
            field.db_column: {
                "default": None,
                "items": {
                    "properties": {
                        "color": {
                            "type": "string",
                        },
                        "id": {
                            "type": "number",
                        },
                        "value": {
                            "type": "string",
                        },
                    },
                    "type": "object",
                },
                "title": "Category",
                "type": "array",
            },
            field2.db_column: {
                "default": None,
                "items": {
                    "properties": {
                        "color": {"type": "string"},
                        "id": {"type": "number"},
                        "value": {"type": "string"},
                    },
                    "type": "object",
                },
                "title": "New field",
                "type": "array",
            },
        },
        "title": service.table.name,
        "type": "object",
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "allowed_fields_id_indexes,expect_empty_dict",
    [
        (
            [],
            True,
        ),
        (
            [0],
            False,
        ),
        (
            None,
            False,
        ),
    ],
)
def test_local_baserow_table_service_type_get_context_data_excludes_fields(
    local_baserow_get_context_data_fixture,
    allowed_fields_id_indexes,
    expect_empty_dict,
):
    """
    Test the LocalBaserowTableServiceType's get_context_data() method.

    Ensure that when the optional allowed_fields list is supplied, any field
    not in the list are excluded from the schema.
    """

    field = local_baserow_get_context_data_fixture["field"]
    service = local_baserow_get_context_data_fixture["service"]
    service_type = local_baserow_get_context_data_fixture["service_type"]

    select_options = field.select_options.all()

    if allowed_fields_id_indexes is None:
        allowed_fields = None
    elif allowed_fields_id_indexes == []:
        allowed_fields = []
    else:
        allowed_fields = [field.db_column]

    schema = service_type.get_context_data(service, allowed_fields=allowed_fields)

    if expect_empty_dict:
        assert schema == {}
    else:
        assert schema == {
            field.db_column: [
                {
                    "color": option.color,
                    "value": option.value,
                    "id": option.id,
                }
                for option in select_options
            ]
        }


@pytest.mark.django_db
def test_local_baserow_table_service_type_get_context_data_excludes_fields_with_cache(
    local_baserow_get_context_data_fixture,
):
    """
    Test the LocalBaserowTableServiceType's get_context_data() method.
    """

    field = local_baserow_get_context_data_fixture["field"]
    service = local_baserow_get_context_data_fixture["service"]
    service_type = local_baserow_get_context_data_fixture["service_type"]

    select_options = field.select_options.all()

    # First populate cache
    allowed_fields = []
    schema = service_type.get_context_data(service, allowed_fields=allowed_fields)

    assert schema == {}

    # Check it's still working
    allowed_fields = [field.db_column]
    schema = service_type.get_context_data(service, allowed_fields=allowed_fields)

    assert schema == {
        field.db_column: [
            {
                "color": option.color,
                "value": option.value,
                "id": option.id,
            }
            for option in select_options
        ]
    }


@pytest.mark.django_db
def test_local_baserow_table_service_type_get_context_data_cache_invalidation(
    local_baserow_get_context_data_fixture,
):
    """
    Test the LocalBaserowTableServiceType's get_context_data() method.

    Ensure that when the optional allowed_fields list is supplied, any field
    not in the list are excluded from the schema.
    """

    field = local_baserow_get_context_data_fixture["field"]
    service = local_baserow_get_context_data_fixture["service"]
    service_type = local_baserow_get_context_data_fixture["service_type"]
    user = local_baserow_get_context_data_fixture["user"]
    table = local_baserow_get_context_data_fixture["table"]

    select_options = field.select_options.all()

    schema = service_type.get_context_data(service, allowed_fields=None)

    assert schema == {
        field.db_column: [
            {
                "color": option.color,
                "value": option.value,
                "id": option.id,
            }
            for option in select_options
        ]
    }

    field2 = FieldHandler().create_field(
        user=user,
        table=table,
        type_name="single_select",
        name="New field",
        select_options=[
            {
                "value": "Option 1",
                "color": "red",
            },
            {
                "value": "Option 2",
                "color": "green",
            },
        ],
    )

    schema = service_type.get_context_data(service, allowed_fields=None)

    select_options2 = field2.select_options.all()

    assert schema == {
        field.db_column: [
            {
                "color": option.color,
                "value": option.value,
                "id": option.id,
            }
            for option in select_options
        ],
        field2.db_column: [
            {
                "color": option.color,
                "value": option.value,
                "id": option.id,
            }
            for option in select_options2
        ],
    }


@pytest.mark.django_db
def test_local_baserow_table_agg_service_type_get_context_data_excludes_fields(
    data_fixture,
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_number_field(table=table)
    serialized_field = field_type_registry.get_serializer(
        field, FieldSerializer, extra_params={"data_schema": True}
    ).data
    service = data_fixture.create_local_baserow_aggregate_rows_service(
        table=table, field=field, aggregation_type="sum"
    )
    service_type = service.get_type()

    assert service_type.get_context_data(service, allowed_fields=[]) == {}
    expected_context = {"field": serialized_field}
    assert (
        service_type.get_context_data(service, allowed_fields=None) == expected_context
    )
    assert (
        service_type.get_context_data(service, allowed_fields=["result"])
        == expected_context
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "allowed_fields_id_indexes,expect_empty_dict",
    [
        (
            [],
            True,
        ),
        (
            [0],
            False,
        ),
        (
            None,
            False,
        ),
    ],
)
def test_local_baserow_table_service_type_generate_schema_excludes_fields(
    local_baserow_get_context_data_fixture,
    allowed_fields_id_indexes,
    expect_empty_dict,
):
    """
    Test the LocalBaserowTableServiceType's generate_schema() method.

    Ensure that when the optional allowed_fields list is supplied, any field
    not in the list are excluded from the schema.
    """

    field = local_baserow_get_context_data_fixture["field"]
    service = local_baserow_get_context_data_fixture["service"]
    service_type = local_baserow_get_context_data_fixture["service_type"]

    select_options = field.select_options.all()

    if allowed_fields_id_indexes is None:
        allowed_fields = None
    elif allowed_fields_id_indexes == []:
        allowed_fields = []
    else:
        allowed_fields = [field.db_column]

    schema = service_type.generate_schema(service, allowed_fields=allowed_fields)

    if expect_empty_dict:
        assert schema == {
            "properties": {},
            "title": f"Table{service.table_id}Schema",
            "type": "object",
        }
    else:
        expected_select_options = [
            {
                "color": option.color,
                "value": option.value,
                "id": option.id,
            }
            for option in select_options
        ]
        expected_field_properties = {
            "color": {"title": "color", "type": "string"},
            "id": {"title": "id", "type": "number"},
            "value": {"title": "value", "type": "string"},
        }

        assert (
            schema["properties"][field.db_column]["metadata"]["select_options"]
            == expected_select_options
        )
        assert (
            schema["properties"][field.db_column]["properties"]
            == expected_field_properties
        )


@pytest.mark.django_db
def test_local_baserow_table_service_type_generate_schema_excludes_fields_with_cache(
    local_baserow_get_context_data_fixture,
):
    """
    Test the LocalBaserowTableServiceType's generate_schema() method.

    Ensure that when we have a cached value for certain allowed fields we still can
    change the allowed fields.
    """

    field = local_baserow_get_context_data_fixture["field"]
    service = local_baserow_get_context_data_fixture["service"]
    service_type = local_baserow_get_context_data_fixture["service_type"]

    # No allowed field -> schema should be empty
    allowed_fields = []
    schema = service_type.generate_schema(service, allowed_fields=allowed_fields)

    assert schema == {
        "properties": {},
        "title": f"Table{service.table_id}Schema",
        "type": "object",
    }

    # Again with allowed fields, even if the value was cached it should return the
    # right schema
    allowed_fields = [field.db_column]
    schema = service_type.generate_schema(service, allowed_fields=allowed_fields)

    expected_field_properties = {
        "color": {"title": "color", "type": "string"},
        "id": {"title": "id", "type": "number"},
        "value": {"title": "value", "type": "string"},
    }

    assert (
        schema["properties"][field.db_column]["properties"] == expected_field_properties
    )


@pytest.mark.django_db
def test_local_baserow_table_service_type_generate_schema_cache_invalidation(
    local_baserow_get_context_data_fixture,
):
    """
    Test the LocalBaserowTableServiceType's generate_schema() method.

    Ensure that when we have a cached value for certain allowed fields we still can
    change the allowed fields.
    """

    field = local_baserow_get_context_data_fixture["field"]
    service = local_baserow_get_context_data_fixture["service"]
    service_type = local_baserow_get_context_data_fixture["service_type"]
    table = local_baserow_get_context_data_fixture["table"]
    user = local_baserow_get_context_data_fixture["user"]

    schema = service_type.generate_schema(service, allowed_fields=None)

    expected_field_properties = {
        "color": {"title": "color", "type": "string"},
        "id": {"title": "id", "type": "number"},
        "value": {"title": "value", "type": "string"},
    }

    assert (
        schema["properties"][field.db_column]["properties"] == expected_field_properties
    )

    field2 = FieldHandler().create_field(
        user=user,
        table=table,
        type_name="single_select",
        name="New field",
        select_options=[
            {
                "value": "Option 1",
                "color": "red",
            },
            {
                "value": "Option 2",
                "color": "green",
            },
        ],
    )

    schema = service_type.generate_schema(service, allowed_fields=None)

    expected_field_properties = {
        "color": {"title": "color", "type": "string"},
        "id": {"title": "id", "type": "number"},
        "value": {"title": "value", "type": "string"},
    }

    assert (
        schema["properties"][field.db_column]["properties"] == expected_field_properties
    )


@pytest.mark.django_db
def test_local_baserow_agg_service_type_generate_schema_excludes_fields(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_number_field(table=table)
    service = data_fixture.create_local_baserow_aggregate_rows_service(
        table=table, field=field, aggregation_type="sum"
    )
    service_type = service.get_type()

    assert service_type.generate_schema(service, allowed_fields=[]) == {}
    expected_schema = {
        "title": f"Aggregation{service.id}Schema",
        "type": "object",
        "properties": {"result": {"title": f"{field.name} result", "type": "string"}},
    }
    assert service_type.generate_schema(service, allowed_fields=None) == expected_schema
    assert (
        service_type.generate_schema(service, allowed_fields=["result"])
        == expected_schema
    )


@pytest.mark.django_db(transaction=True)
def test_local_baserow_rows_created_trigger_service_type_handler(data_fixture):
    mocked_on_event = Mock()
    user = data_fixture.create_user()
    service_type = service_type_registry.get(
        LocalBaserowRowsCreatedTriggerServiceType.type
    )
    service_type.on_event = mocked_on_event
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_text_field(user, table=table)
    data_fixture.create_local_baserow_rows_created_service(
        table=table,
    )
    RowHandler().create_rows(
        user=user,
        table=table,
        model=table.get_model(),
        rows_values=[
            {f"field_{field.id}": "Community Engagement"},
            {f"field_{field.id}": "Construction"},
        ],
        skip_search_update=True,
    )
    mocked_on_event.assert_called_once()


@pytest.mark.django_db(transaction=True)
def test_local_baserow_rows_updated_trigger_service_type_handler(data_fixture):
    mocked_on_event = Mock()
    user = data_fixture.create_user()
    service_type = service_type_registry.get(
        LocalBaserowRowsUpdatedTriggerServiceType.type
    )
    service_type.on_event = mocked_on_event
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_text_field(user, table=table)
    model = table.get_model()
    row1 = model.objects.create()
    row2 = model.objects.create()
    data_fixture.create_local_baserow_rows_updated_service(
        table=table,
    )
    with transaction.atomic():
        RowHandler().update_rows(
            user=user,
            table=table,
            model=model,
            rows_values=[
                {"id": row1.id, f"field_{field.id}": "updated"},
                {"id": row2.id, f"field_{field.id}": "updated"},
            ],
            skip_search_update=True,
        )
    mocked_on_event.assert_called_once()


@pytest.mark.django_db(transaction=True)
def test_local_baserow_rows_deleted_trigger_service_type_handler(data_fixture):
    mocked_on_event = Mock()
    user = data_fixture.create_user()
    service_type = service_type_registry.get(
        LocalBaserowRowsDeletedTriggerServiceType.type
    )
    service_type.on_event = mocked_on_event
    table = data_fixture.create_database_table(user=user)
    model = table.get_model()
    row1 = model.objects.create()
    row2 = model.objects.create()
    data_fixture.create_local_baserow_rows_updated_service(
        table=table,
    )
    RowHandler().delete_rows(
        user=user,
        table=table,
        model=model,
        row_ids=[row1.id, row2.id],
    )
    mocked_on_event.assert_called_once()


@pytest.mark.django_db(transaction=True)
def test_local_baserow_fields_updated_trigger_fires_when_watched_field_changes(
    data_fixture,
):
    mocked_on_event = Mock()
    user = data_fixture.create_user()
    service_type = service_type_registry.get(
        LocalBaserowFieldsUpdatedTriggerServiceType.type
    )
    service_type.on_event = mocked_on_event
    table = data_fixture.create_database_table(user=user)
    watched_field = data_fixture.create_text_field(user, table=table)
    model = table.get_model()
    row = model.objects.create()
    data_fixture.create_local_baserow_fields_updated_service(
        table=table,
        fields=[watched_field],
    )
    with transaction.atomic():
        RowHandler().update_rows(
            user=user,
            table=table,
            model=model,
            rows_values=[
                {"id": row.id, f"field_{watched_field.id}": "updated"},
            ],
            skip_search_update=True,
        )
    mocked_on_event.assert_called_once()


@pytest.mark.django_db(transaction=True)
def test_local_baserow_fields_updated_trigger_ignores_other_field_changes(
    data_fixture,
):
    mocked_on_event = Mock()
    user = data_fixture.create_user()
    service_type = service_type_registry.get(
        LocalBaserowFieldsUpdatedTriggerServiceType.type
    )
    service_type.on_event = mocked_on_event
    table = data_fixture.create_database_table(user=user)
    watched_field = data_fixture.create_text_field(user, table=table)
    other_field = data_fixture.create_text_field(user, table=table)
    model = table.get_model()
    row = model.objects.create()
    data_fixture.create_local_baserow_fields_updated_service(
        table=table,
        fields=[watched_field],
    )
    with transaction.atomic():
        RowHandler().update_rows(
            user=user,
            table=table,
            model=model,
            rows_values=[
                {"id": row.id, f"field_{other_field.id}": "updated"},
            ],
            skip_search_update=True,
        )
    mocked_on_event.assert_not_called()


@pytest.mark.django_db(transaction=True)
def test_local_baserow_fields_updated_trigger_ignores_when_no_field_configured(
    data_fixture,
):
    mocked_on_event = Mock()
    user = data_fixture.create_user()
    service_type = service_type_registry.get(
        LocalBaserowFieldsUpdatedTriggerServiceType.type
    )
    service_type.on_event = mocked_on_event
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_text_field(user, table=table)
    model = table.get_model()
    row = model.objects.create()
    # No `field` configured on the service.
    data_fixture.create_local_baserow_fields_updated_service(table=table)
    with transaction.atomic():
        RowHandler().update_rows(
            user=user,
            table=table,
            model=model,
            rows_values=[
                {"id": row.id, f"field_{field.id}": "updated"},
            ],
            skip_search_update=True,
        )
    mocked_on_event.assert_not_called()


@pytest.mark.django_db(transaction=True)
def test_local_baserow_fields_updated_trigger_fires_when_any_watched_field_changes(
    data_fixture,
):
    user = data_fixture.create_user()
    service_type = service_type_registry.get(
        LocalBaserowFieldsUpdatedTriggerServiceType.type
    )
    table = data_fixture.create_database_table(user=user)
    watched_a = data_fixture.create_text_field(user, table=table)
    watched_b = data_fixture.create_text_field(user, table=table)
    other_field = data_fixture.create_text_field(user, table=table)
    model = table.get_model()
    row = model.objects.create()
    data_fixture.create_local_baserow_fields_updated_service(
        table=table, fields=[watched_a, watched_b]
    )

    def update(field):
        with transaction.atomic():
            RowHandler().update_rows(
                user=user,
                table=table,
                model=model,
                rows_values=[{"id": row.id, f"field_{field.id}": "updated"}],
                skip_search_update=True,
            )

    # Changing either watched field fires the trigger.
    for watched_field in (watched_a, watched_b):
        mocked_on_event = Mock()
        service_type.on_event = mocked_on_event
        update(watched_field)
        mocked_on_event.assert_called_once()

    # Changing a non-watched field does not.
    mocked_on_event = Mock()
    service_type.on_event = mocked_on_event
    update(other_field)
    mocked_on_event.assert_not_called()


@pytest.mark.django_db
def test_local_baserow_fields_updated_prepare_values_validates_field_table(
    data_fixture,
):
    user = data_fixture.create_user()
    service_type = service_type_registry.get(
        LocalBaserowFieldsUpdatedTriggerServiceType.type
    )
    table = data_fixture.create_database_table(user=user)
    field_in_table = data_fixture.create_text_field(user, table=table)
    other_table = data_fixture.create_database_table(user=user)
    field_in_other_table = data_fixture.create_text_field(user, table=other_table)

    # Fields belonging to the chosen table are accepted.
    values = service_type.prepare_values(
        {"table": table, "field_ids": [field_in_table.id]}, user
    )
    assert values["field_ids"] == [field_in_table.id]

    # A field belonging to a different table is rejected.
    with pytest.raises(DRFValidationError):
        service_type.prepare_values(
            {"table": table, "field_ids": [field_in_other_table.id]}, user
        )


@pytest.mark.django_db
def test_local_baserow_fields_updated_prepare_values_resets_field_on_table_change(
    data_fixture,
):
    user = data_fixture.create_user()
    service_type = service_type_registry.get(
        LocalBaserowFieldsUpdatedTriggerServiceType.type
    )
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_text_field(user, table=table)
    new_table = data_fixture.create_database_table(database=table.database, user=user)
    service = data_fixture.create_local_baserow_fields_updated_service(
        table=table, fields=[field]
    )

    # Changing the table (without providing new fields) resets the fields.
    values = service_type.prepare_values({"table": new_table}, user, instance=service)
    assert values["field_ids"] == []


@pytest.mark.django_db
def test_local_baserow_fields_updated_export_prepared_values_is_json_serializable(
    data_fixture,
):
    import json

    from baserow.core.encoders import JSONEncoderSupportingDataClasses

    user = data_fixture.create_user()
    service_type = service_type_registry.get(
        LocalBaserowFieldsUpdatedTriggerServiceType.type
    )
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_text_field(user, table=table)
    field_2 = data_fixture.create_text_field(user, table=table)
    service = data_fixture.create_local_baserow_fields_updated_service(
        table=table, fields=[field, field_2]
    )

    values = service_type.export_prepared_values(service)

    # The watched fields must be exported as plain ids, never model instances,
    # so undo/redo action params can be JSON serialized.
    assert values["field_ids"] == sorted([field.id, field_2.id])
    assert "fields" not in values
    json.dumps(values, cls=JSONEncoderSupportingDataClasses)


@pytest.mark.django_db
def test_local_baserow_fields_updated_generate_schema(data_fixture):
    user = data_fixture.create_user()
    service_type = service_type_registry.get(
        LocalBaserowFieldsUpdatedTriggerServiceType.type
    )
    table = data_fixture.create_database_table(user=user)
    watched_a = data_fixture.create_text_field(user, table=table, name="Watched A")
    watched_b = data_fixture.create_text_field(user, table=table, name="Watched B")
    # Another field on the same table that must NOT appear in the schema.
    data_fixture.create_text_field(user, table=table, name="Ignored")

    service = data_fixture.create_local_baserow_fields_updated_service(
        table=table, fields=[watched_a, watched_b]
    )

    schema = service_type.generate_schema(service)

    # The schema is a list (array), exposing only the row id and the watched fields.
    assert schema["type"] == "array"
    properties = schema["items"]["properties"]
    assert set(properties.keys()) == {
        "id",
        f"field_{watched_a.id}",
        f"field_{watched_b.id}",
    }
    assert properties[f"field_{watched_a.id}"]["title"] == "Watched A"
    assert properties[f"field_{watched_b.id}"]["title"] == "Watched B"


@pytest.mark.django_db
def test_local_baserow_fields_updated_serialized_rows_only_include_watched_field(
    data_fixture,
):
    user = data_fixture.create_user()
    service_type = service_type_registry.get(
        LocalBaserowFieldsUpdatedTriggerServiceType.type
    )
    table = data_fixture.create_database_table(user=user)
    watched_a = data_fixture.create_text_field(user, table=table, name="Watched A")
    watched_b = data_fixture.create_text_field(user, table=table, name="Watched B")
    other_field = data_fixture.create_text_field(user, table=table, name="Other")
    service = data_fixture.create_local_baserow_fields_updated_service(
        table=table, fields=[watched_a, watched_b]
    )

    model = table.get_model()
    # Multiple rows, e.g. a batch update, must all be serialized.
    rows = [
        model.objects.create(
            **{
                f"field_{watched_a.id}": f"a-{i}",
                f"field_{watched_b.id}": f"b-{i}",
                f"field_{other_field.id}": f"other-{i}",
            }
        )
        for i in range(3)
    ]

    results = service_type._serialize_signal_rows(
        service, model, model.objects.order_by("id")
    )

    # Every row is included, and only the row id and the watched fields are
    # present (no `order`, no other fields), matching `generate_schema`.
    assert results == [
        {"id": rows[0].id, "Watched A": "a-0", "Watched B": "b-0"},
        {"id": rows[1].id, "Watched A": "a-1", "Watched B": "b-1"},
        {"id": rows[2].id, "Watched A": "a-2", "Watched B": "b-2"},
    ]


@pytest.mark.django_db
def test_local_baserow_fields_updated_generate_schema_without_field_or_table(
    data_fixture,
):
    user = data_fixture.create_user()
    service_type = service_type_registry.get(
        LocalBaserowFieldsUpdatedTriggerServiceType.type
    )
    table = data_fixture.create_database_table(user=user)

    # No table configured at all.
    no_table_service = data_fixture.create_local_baserow_fields_updated_service()
    assert service_type.generate_schema(no_table_service) is None

    # Table configured, but no field selected yet.
    no_field_service = data_fixture.create_local_baserow_fields_updated_service(
        table=table
    )
    assert service_type.generate_schema(no_field_service) is None
