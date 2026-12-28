from datetime import datetime, timezone
from decimal import Decimal
from time import time
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.core.cache import caches
from django.db import connection, models
from django.db.models import Field
from django.test.utils import CaptureQueriesContext

import pytest
from pytest_unordered import unordered

from baserow.contrib.database.fields.exceptions import (
    FilterFieldNotFound,
    OrderByFieldNotFound,
    OrderByFieldNotPossible,
)
from baserow.contrib.database.fields.field_sortings import DEFAULT_SORT_TYPE_KEY
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.rows.exceptions import RowDoesNotExist
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.search.handler import (
    ALL_SEARCH_MODES,
    SearchHandler,
    SearchMode,
)
from baserow.contrib.database.table.constants import LAST_MODIFIED_BY_COLUMN_NAME
from baserow.contrib.database.table.models import Table
from baserow.contrib.database.views.exceptions import (
    ViewFilterTypeDoesNotExist,
    ViewFilterTypeNotAllowedForField,
)
from baserow.core.cache import local_cache
from baserow.test_utils.helpers import setup_interesting_test_table


@pytest.mark.django_db
def test_workspace_user_get_next_order(data_fixture):
    database = data_fixture.create_database_application()
    database_2 = data_fixture.create_database_application()
    data_fixture.create_database_table(order=1, database=database)
    data_fixture.create_database_table(order=2, database=database)
    data_fixture.create_database_table(order=10, database=database_2)

    assert Table.get_last_order(database) == 3
    assert Table.get_last_order(database_2) == 11


@pytest.mark.django_db
def test_get_table_model(data_fixture):
    base_fields = [
        "id",
        "created_on",
        "updated_on",
        "trashed",
        "order",
        "created_by",
        "last_modified_by",
    ]
    default_model_fields_count = len(base_fields)

    table = data_fixture.create_database_table(name="Cars")
    text_field = data_fixture.create_text_field(
        table=table, order=0, name="Color", text_default="white"
    )
    number_field = data_fixture.create_number_field(
        table=table, order=1, name="Horsepower"
    )
    boolean_field = data_fixture.create_boolean_field(
        table=table, order=2, name="For sale"
    )

    model = table.get_model(attribute_names=True)
    assert model.__name__ == f"Table{table.id}Model"
    assert model._generated_table_model
    assert model._meta.db_table == f"database_table_{table.id}"
    assert len(model._meta.get_fields()) == 3 + default_model_fields_count

    color_field = model._meta.get_field("color")
    horsepower_field = model._meta.get_field("horsepower")
    for_sale_field = model._meta.get_field("for_sale")

    assert isinstance(color_field, models.TextField)
    assert color_field.verbose_name == "Color"
    assert color_field.db_column == f"field_{text_field.id}"
    assert color_field.default == "white"
    assert color_field.null

    assert isinstance(horsepower_field, models.DecimalField)
    assert horsepower_field.verbose_name == "Horsepower"
    assert horsepower_field.db_column == f"field_{number_field.id}"
    assert horsepower_field.null

    assert isinstance(for_sale_field, models.BooleanField)
    assert for_sale_field.verbose_name == "For sale"
    assert for_sale_field.db_column == f"field_{boolean_field.id}"
    assert not for_sale_field.default

    table_2 = data_fixture.create_database_table(name="House")
    data_fixture.create_number_field(
        table=table_2,
        order=0,
        name="Sale price",
        number_decimal_places=3,
        number_negative=True,
    )

    model = table_2.get_model(attribute_names=True)
    sale_price_field = model._meta.get_field("sale_price")
    assert isinstance(sale_price_field, models.DecimalField)
    assert sale_price_field.decimal_places == 3
    assert sale_price_field.null

    model_2 = table.get_model(
        fields=[number_field], field_ids=[text_field.id], attribute_names=True
    )
    assert len(model_2._meta.get_fields()) == 2 + default_model_fields_count

    color_field = model_2._meta.get_field("color")
    assert color_field
    assert color_field.db_column == f"field_{text_field.id}"

    horsepower_field = model_2._meta.get_field("horsepower")
    assert horsepower_field
    assert horsepower_field.db_column == f"field_{number_field.id}"

    model_3 = table.get_model()
    assert model_3._meta.db_table == f"database_table_{table.id}"
    assert len(model_3._meta.get_fields()) == 3 + default_model_fields_count

    field_1 = model_3._meta.get_field(f"field_{text_field.id}")
    assert isinstance(field_1, models.TextField)
    assert field_1.db_column == f"field_{text_field.id}"

    field_2 = model_3._meta.get_field(f"field_{number_field.id}")
    assert isinstance(field_2, models.DecimalField)
    assert field_2.db_column == f"field_{number_field.id}"

    field_3 = model_3._meta.get_field(f"field_{boolean_field.id}")
    assert isinstance(field_3, models.BooleanField)
    assert field_3.db_column == f"field_{boolean_field.id}"

    text_field_2 = data_fixture.create_text_field(
        table=table, order=3, name="Color", text_default="orange"
    )
    model = table.get_model(attribute_names=True)
    field_names = [f.name for f in model._meta.get_fields()]
    assert len(field_names) == 4 + default_model_fields_count
    assert f"{text_field.model_attribute_name}_field_{text_field.id}" in field_names
    assert f"{text_field_2.model_attribute_name}_field_{text_field.id}" in field_names

    # Test if the fields are also returns if requested.
    model = table.get_model()
    fields = model._field_objects
    assert len(fields.items()) == 4

    assert fields[text_field.id]["field"].id == text_field.id
    assert fields[text_field.id]["type"].type == "text"
    assert fields[text_field.id]["name"] == f"field_{text_field.id}"

    assert fields[number_field.id]["field"].id == number_field.id
    assert fields[number_field.id]["type"].type == "number"
    assert fields[number_field.id]["name"] == f"field_{number_field.id}"

    assert fields[boolean_field.id]["field"].id == boolean_field.id
    assert fields[boolean_field.id]["type"].type == "boolean"
    assert fields[boolean_field.id]["name"] == f"field_{boolean_field.id}"

    assert fields[text_field_2.id]["field"].id == text_field_2.id
    assert fields[text_field_2.id]["type"].type == "text"
    assert fields[text_field_2.id]["name"] == f"field_{text_field_2.id}"


@pytest.mark.django_db
def test_get_table_model_with_fulltext_search_enabled(data_fixture):
    table = data_fixture.create_database_table(name="Cars")
    text_field = data_fixture.create_text_field(
        table=table, order=0, name="Color", text_default="white"
    )
    number_field = data_fixture.create_number_field(
        table=table, order=1, name="Horsepower"
    )
    boolean_field = data_fixture.create_boolean_field(
        table=table, order=2, name="For sale"
    )

    model = table.get_model()
    base_fields = [
        "id",
        "created_on",
        "updated_on",
        "trashed",
        "order",
        "created_by",
        "last_modified_by",
    ]
    added_fields = [
        text_field.db_column,
        number_field.db_column,
        boolean_field.db_column,
    ]
    expected_fields = base_fields + added_fields
    field_names = [field.name for field in model._meta.get_fields()]
    assert sorted(field_names) == sorted(expected_fields)


@pytest.mark.django_db
def test_get_table_model_to_str(data_fixture):
    table = data_fixture.create_database_table()
    table_without_primary = data_fixture.create_database_table()
    text_field = data_fixture.create_text_field(table=table, primary=True)

    model = table.get_model()
    instance = model.objects.create(**{f"field_{text_field.id}": "Value"})
    assert str(instance) == "Value"

    model_without_primary = table_without_primary.get_model()
    instance = model_without_primary.objects.create()
    assert str(instance) == f"unnamed row {instance.id}"


@pytest.mark.django_db
def test_enhance_by_fields_queryset(data_fixture):
    table = data_fixture.create_database_table(name="Cars")
    field = data_fixture.create_text_field(table=table, order=0, name="Color")

    model = table.get_model(attribute_names=True)
    mocked_type = MagicMock()

    model._field_objects[field.id]["type"] = mocked_type
    model.objects.all().enhance_by_fields()

    mocked_type.enhance_queryset_in_bulk.assert_called()


@pytest.mark.django_db
@patch("baserow.contrib.database.table.models.TableModelQuerySet.pg_search")
@patch("baserow.contrib.database.table.models.TableModelQuerySet.compat_search")
def test_search_all_fields_compat_mode(compat_search, pg_search, data_fixture):
    table = data_fixture.create_database_table(name="Cars")
    model = table.get_model(attribute_names=True)
    model.objects.all().search_all_fields("bmw", search_mode=SearchMode.COMPAT)
    assert not pg_search.called
    assert compat_search.called


@pytest.mark.django_db
@patch("baserow.contrib.database.table.models.TableModelQuerySet.pg_search")
@patch("baserow.contrib.database.table.models.TableModelQuerySet.compat_search")
def test_search_all_fields_full_text_mode_count(compat_search, pg_search, data_fixture):
    table = data_fixture.create_database_table(name="Cars")
    model = table.get_model(attribute_names=True)
    model.objects.all().search_all_fields("bmw", search_mode=SearchMode.FT_WITH_COUNT)
    assert pg_search.called
    assert not compat_search.called


@pytest.mark.django_db
@patch("baserow.contrib.database.table.models.TableModelQuerySet.pg_search")
@patch("baserow.contrib.database.table.models.TableModelQuerySet.compat_search")
def test_search_all_fields_full_text_mode_count_with_full_text_disabled(
    compat_search, pg_search, data_fixture, disable_full_text_search
):
    table = data_fixture.create_database_table(name="Cars")
    model = table.get_model(attribute_names=True)
    model.objects.all().search_all_fields("bmw", search_mode=SearchMode.FT_WITH_COUNT)
    assert not pg_search.called
    assert compat_search.called


@pytest.mark.django_db
@patch("baserow.contrib.database.table.models.TableModelQuerySet.pg_search")
@patch("baserow.contrib.database.table.models.TableModelQuerySet.compat_search")
def test_search_all_fields_search_mode_not_implemented(
    compat_search, pg_search, data_fixture
):
    table = data_fixture.create_database_table(name="Cars")
    model = table.get_model(attribute_names=True)
    with pytest.raises(NotImplementedError):
        model.objects.all().search_all_fields("bmw", search_mode="foobar")
    assert not pg_search.called
    assert not compat_search.called


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("search_mode", ALL_SEARCH_MODES)
def test_search_all_fields_queryset(data_fixture, search_mode):
    table = data_fixture.create_database_table(name="Cars")
    data_fixture.create_text_field(table=table, order=0, name="Name")
    data_fixture.create_text_field(table=table, order=1, name="Color")
    data_fixture.create_number_field(table=table, order=2, name="Price")
    data_fixture.create_long_text_field(table=table, order=3, name="Description")
    data_fixture.create_date_field(table=table, order=4, name="Date", date_format="EU")
    data_fixture.create_date_field(
        table=table,
        order=5,
        name="DateTime",
        date_format="US",
        date_include_time=True,
        date_time_format="24",
    )
    data_fixture.create_file_field(table=table, order=6, name="File")
    select = data_fixture.create_single_select_field(
        table=table, order=7, name="select"
    )
    option_a = data_fixture.create_select_option(
        field=select, value="Option A", color="blue"
    )
    option_b = data_fixture.create_select_option(
        field=select, value="Option B", color="red"
    )
    data_fixture.create_phone_number_field(table=table, order=8, name="PhoneNumber")

    model = table.get_model(attribute_names=True)
    row_1 = model.objects.create(
        name="BMW",
        color="Blue",
        price="10000",
        description="This is the fastest car there is.",
        date="0005-05-05",
        datetime=datetime(4006, 7, 8, 0, 0, 0).replace(tzinfo=timezone.utc),
        file=[{"visible_name": "test_file.png"}],
        select=option_a,
        phonenumber="99999",
    )
    row_2 = model.objects.create(
        name="Audi",
        color="Orange",
        price="20500",
        description="This is the most expensive car we have.",
        date="2005-05-05",
        datetime=datetime(5, 5, 5, 0, 49, 0).replace(tzinfo=timezone.utc),
        file=[{"visible_name": "other_file.png"}],
        select=option_b,
        phonenumber="--++999999",
    )
    row_3 = model.objects.create(
        name="Volkswagen",
        color="White",
        price="2050",
        description="The oldest car that we have.",
        date="9999-05-05",
        datetime=datetime(5, 5, 5, 9, 49, 0).replace(tzinfo=timezone.utc),
        file=[],
        phonenumber="",
    )

    def dump_table(table_name):
        with connection.cursor() as cursor:
            query = f"SELECT * FROM {table_name}"
            cursor.execute(query)
            rows = cursor.fetchall()
            return rows

    dumped_rows = dump_table(f"database_table_{table.id}")
    for row in dumped_rows:
        print(row)

    SearchHandler.update_search_data(table)

    results = model.objects.all().search_all_fields("FASTEST", search_mode=search_mode)
    assert row_1 in results

    results = model.objects.all().search_all_fields("car", search_mode=search_mode)
    assert len(results) == 3
    assert row_1 in results
    assert row_2 in results
    assert row_3 in results

    results = model.objects.all().search_all_fields("oldest", search_mode=search_mode)
    assert len(results) == 1
    assert row_3 in results

    results = model.objects.all().search_all_fields("Audi", search_mode=search_mode)
    assert len(results) == 1
    assert row_2 in results

    results = model.objects.all().search_all_fields(
        str(row_1.id), search_mode=search_mode
    )
    assert len(results) == 1
    assert row_1 in results

    results = model.objects.all().search_all_fields(
        str(row_3.id), search_mode=search_mode
    )
    assert len(results) == 1
    assert row_3 in results

    results = model.objects.all().search_all_fields("205", search_mode=search_mode)
    assert len(results) == 2
    assert row_2 in results
    assert row_3 in results

    results = model.objects.all().search_all_fields(
        "0" + str(row_1.id), search_mode=search_mode
    )
    assert len(results) == 0

    results = model.objects.all().search_all_fields(
        "05/05/9999", search_mode=search_mode
    )
    assert len(results) == 1
    assert row_3 in results

    results = model.objects.all().search_all_fields(
        "07/08/4006", search_mode=search_mode
    )
    assert len(results) == 1
    assert row_1 in results

    results = model.objects.all().search_all_fields(":49", search_mode=search_mode)
    assert len(results) == 2
    assert row_2 in results
    assert row_3 in results

    results = model.objects.all().search_all_fields(".png", search_mode=search_mode)
    assert len(results) == 2
    assert row_1 in results
    assert row_2 in results

    results = model.objects.all().search_all_fields(
        "test_file", search_mode=search_mode
    )
    assert len(results) == 1
    assert row_1 in results

    results = model.objects.all().search_all_fields("Option", search_mode=search_mode)
    assert len(results) == 2
    assert row_1 in results
    assert row_2 in results

    results = model.objects.all().search_all_fields("Option B", search_mode=search_mode)
    assert len(results) == 1
    assert row_2 in results

    results = model.objects.all().search_all_fields("999999", search_mode=search_mode)
    assert len(results) == 1
    assert row_2 in results

    results = model.objects.all().search_all_fields("99999", search_mode=search_mode)
    assert len(results) == 2
    assert row_1 in results
    assert row_2 in results

    results = model.objects.all().search_all_fields(
        "white car", search_mode=search_mode
    )
    assert len(results) == 0


@pytest.mark.django_db
def test_order_by_fields_string_queryset(data_fixture):
    table = data_fixture.create_database_table(name="Cars")
    name_field = data_fixture.create_text_field(table=table, order=0, name="Name")
    color_field = data_fixture.create_text_field(table=table, order=1, name="Color")
    price_field = data_fixture.create_number_field(table=table, order=2, name="Price")
    description_field = data_fixture.create_long_text_field(
        table=table, order=3, name="Description"
    )
    password_field = data_fixture.create_password_field(
        table=table, order=4, name="Password"
    )
    single_select_field = data_fixture.create_single_select_field(
        table=table, name="Single"
    )
    multiple_select_field = data_fixture.create_multiple_select_field(
        table=table, name="Multi"
    )

    option_a = data_fixture.create_select_option(
        field=single_select_field, value="A", color="blue"
    )
    option_b = data_fixture.create_select_option(
        field=single_select_field, value="B", color="red"
    )
    option_c = data_fixture.create_select_option(
        field=multiple_select_field, value="C", color="blue"
    )
    option_d = data_fixture.create_select_option(
        field=multiple_select_field, value="D", color="red"
    )

    row_1, row_2, row_3, row_4 = (
        RowHandler()
        .force_create_rows(
            user=None,
            table=table,
            rows_values=[
                {
                    name_field.db_column: "BMW",
                    color_field.db_column: "Blue",
                    price_field.db_column: 10000,
                    description_field.db_column: "Sports car.",
                    single_select_field.db_column: option_a.id,
                    multiple_select_field.db_column: [option_c.id],
                },
                {
                    name_field.db_column: "Audi",
                    color_field.db_column: "Orange",
                    price_field.db_column: 20000,
                    description_field.db_column: "This is the most expensive car we have.",
                    single_select_field.db_column: option_b.id,
                    multiple_select_field.db_column: [option_d.id],
                },
                {
                    name_field.db_column: "Volkswagen",
                    color_field.db_column: "White",
                    price_field.db_column: 5000,
                    description_field.db_column: "A very old car.",
                },
                {
                    name_field.db_column: "Volkswagen",
                    color_field.db_column: "Green",
                    price_field.db_column: 4000,
                    description_field.db_column: "Strange color.",
                },
            ],
        )
        .created_rows
    )

    model = table.get_model()
    with pytest.raises(OrderByFieldNotFound):
        model.objects.all().order_by_fields_string("xxxx")

    with pytest.raises(OrderByFieldNotFound):
        model.objects.all().order_by_fields_string("id")

    with pytest.raises(OrderByFieldNotFound):
        model.objects.all().order_by_fields_string("field_99999")

    with pytest.raises(OrderByFieldNotFound):
        model.objects.all().order_by_fields_string(f"{name_field.name}")

    with pytest.raises(OrderByFieldNotFound):
        model.objects.all().order_by_fields_string(
            f"field_{name_field.id}", only_order_by_field_ids=[]
        )

    with pytest.raises(OrderByFieldNotPossible):
        model.objects.all().order_by_fields_string(f"field_{password_field.id}")

    results = model.objects.all().order_by_fields_string(f"-field_{price_field.id}")
    assert results[0].id == row_2.id
    assert results[1].id == row_1.id
    assert results[2].id == row_3.id
    assert results[3].id == row_4.id

    results = model.objects.all().order_by_fields_string(
        f"field_{name_field.id},-field_{price_field.id}"
    )
    assert results[0].id == row_2.id
    assert results[1].id == row_1.id
    assert results[2].id == row_3.id
    assert results[3].id == row_4.id

    results = model.objects.all().order_by_fields_string(
        f"{description_field.id},-field_{color_field.id}"
    )
    assert results[0].id == row_3.id
    assert results[1].id == row_1.id
    assert results[2].id == row_4.id
    assert results[3].id == row_2.id

    row_5 = RowHandler().force_create_row(
        user=None,
        table=table,
        values={
            name_field.db_column: "Audi",
            color_field.db_column: "Red",
            price_field.db_column: 2000,
            description_field.db_column: "Old times",
        },
        before=row_1,
    )

    row_2.order = Decimal("0.1")
    results = model.objects.all().order_by_fields_string(f"{name_field.id}")
    assert results[0].id == row_5.id
    assert results[1].id == row_2.id
    assert results[2].id == row_1.id
    assert results[3].id == row_3.id
    assert results[4].id == row_4.id

    results = model.objects.all().order_by_fields_string(f"{single_select_field.id}")
    assert results[0].id == row_5.id
    assert results[1].id == row_3.id
    assert results[2].id == row_4.id
    assert results[3].id == row_1.id
    assert results[4].id == row_2.id

    results = model.objects.all().order_by_fields_string(
        f"-field_{single_select_field.id}"
    )
    assert results[0].id == row_2.id
    assert results[1].id == row_1.id
    assert results[2].id == row_5.id
    assert results[3].id == row_3.id
    assert results[4].id == row_4.id

    results = model.objects.all().order_by_fields_string(f"{multiple_select_field.id}")
    assert results[0].id == row_5.id
    assert results[1].id == row_3.id
    assert results[2].id == row_4.id
    assert results[3].id == row_1.id
    assert results[4].id == row_2.id

    results = model.objects.all().order_by_fields_string(
        f"-field_{multiple_select_field.id}"
    )
    assert results[0].id == row_2.id
    assert results[1].id == row_1.id
    assert results[2].id == row_5.id
    assert results[3].id == row_3.id
    assert results[4].id == row_4.id


@pytest.mark.django_db
def test_order_by_fields_string_queryset_with_user_field_names(data_fixture):
    user = data_fixture.create_user()
    table, fields, rows = data_fixture.build_table(
        user=user,
        columns=[
            ("Name", "text"),
            ("My Color", "text"),
            ("-Weird FieldName", "number"),
            ("+Another Weird Field", "long_text"),
        ],
        rows=[
            ["BMW", "Blue", 10000, "Sports car."],
            ["Audi", "Orange", 20000, "This is the most expensive car we have."],
            ["Volkswagen", "White", 5000, "A very old car."],
            ["Volkswagen", "Green", 4000, "Strange color."],
        ],
    )
    password_field = data_fixture.create_password_field(table=table, name="Password")

    model = table.get_model()

    with pytest.raises(OrderByFieldNotFound):
        model.objects.all().order_by_fields_string("id", user_field_names=True)

    with pytest.raises(OrderByFieldNotFound):
        model.objects.all().order_by_fields_string(
            "Non Existent Field", user_field_names=True
        )

    with pytest.raises(OrderByFieldNotPossible):
        model.objects.all().order_by_fields_string(
            password_field.name, user_field_names=True
        )

    results = model.objects.all().order_by_fields_string(
        f"--Weird FieldName", user_field_names=True
    )
    assert results[0].id == rows[1].id
    assert results[1].id == rows[0].id
    assert results[2].id == rows[2].id
    assert results[3].id == rows[3].id

    results = model.objects.all().order_by_fields_string(
        f"Name,--Weird FieldName", user_field_names=True
    )
    assert results[0].id == rows[1].id
    assert results[1].id == rows[0].id
    assert results[2].id == rows[2].id
    assert results[3].id == rows[3].id

    results = model.objects.all().order_by_fields_string(
        f"++Another Weird Field,My Color", user_field_names=True
    )
    assert results[0].id == rows[2].id
    assert results[1].id == rows[0].id
    assert results[2].id == rows[3].id
    assert results[3].id == rows[1].id

    row_5 = model.objects.create(
        **{
            f"field_{fields[0].id}": "Audi",
            f"field_{fields[1].id}": 2000,
            f"field_{fields[3].id}": "Old times",
            "order": Decimal("0.1"),
        }
    )

    rows[1].order = Decimal("0.1")
    results = model.objects.all().order_by_fields_string(f"Name", user_field_names=True)
    assert results[0].id == row_5.id
    assert results[1].id == rows[1].id
    assert results[2].id == rows[0].id
    assert results[3].id == rows[2].id
    assert results[4].id == rows[3].id


@pytest.mark.django_db
def test_order_by_fields_string_queryset_with_type(data_fixture):
    table = data_fixture.create_database_table(name="Cars")
    name_field = data_fixture.create_text_field(table=table, order=0, name="Name")
    single_select_field = data_fixture.create_single_select_field(
        table=table, name="Single"
    )
    option_a = data_fixture.create_select_option(
        field=single_select_field, value="A", color="blue", order=2
    )
    option_b = data_fixture.create_select_option(
        field=single_select_field, value="B", color="red", order=1
    )

    row_1, row_2 = (
        RowHandler()
        .force_create_rows(
            user=None,
            table=table,
            rows_values=[
                {
                    name_field.db_column: "BMW",
                    single_select_field.db_column: option_a.id,
                },
                {
                    name_field.db_column: "Audi",
                    single_select_field.db_column: option_b.id,
                },
            ],
        )
        .created_rows
    )

    model = table.get_model()

    with pytest.raises(OrderByFieldNotPossible):
        model.objects.all().order_by_fields_string(
            f"field_{single_select_field.id}[unknown]"
        )

    results = model.objects.all().order_by_fields_string(
        f"field_{single_select_field.id}[default]"
    )
    assert results[0].id == row_1.id
    assert results[1].id == row_2.id

    results = model.objects.all().order_by_fields_string(
        f"-field_{single_select_field.id}[default]"
    )
    assert results[0].id == row_2.id
    assert results[1].id == row_1.id

    results = model.objects.all().order_by_fields_string(
        f"field_{single_select_field.id}[order]"
    )
    assert results[0].id == row_2.id
    assert results[1].id == row_1.id

    results = model.objects.all().order_by_fields_string(
        f"-field_{single_select_field.id}[order]"
    )
    assert results[0].id == row_1.id
    assert results[1].id == row_2.id


@pytest.mark.django_db
def test_filter_by_fields_object_queryset(data_fixture):
    table = data_fixture.create_database_table(name="Cars")
    data_fixture.create_database_table(database=table.database)
    name_field = data_fixture.create_text_field(table=table, order=0, name="Name")
    data_fixture.create_text_field(table=table, order=1, name="Color")
    price_field = data_fixture.create_number_field(table=table, order=2, name="Price")
    active_field = data_fixture.create_boolean_field(
        table=table, order=2, name="Active"
    )
    description_field = data_fixture.create_long_text_field(
        table=table, order=3, name="Description"
    )

    model = table.get_model(attribute_names=True)
    row_1 = model.objects.create(
        name="BMW", color="Blue", price=10000, description="Sports car."
    )
    row_2 = model.objects.create(
        name="Audi",
        color="Orange",
        price=20000,
        description="This is the most expensive car we have.",
    )
    model.objects.create(
        name="Volkswagen", color="White", price=5000, description="A very old car."
    )
    row_4 = model.objects.create(
        name="Volkswagen", color="Green", price=4000, description=""
    )

    with pytest.raises(ValueError):
        model.objects.all().filter_by_fields_object(
            filter_object={
                f"filter__field_999999__equal": ["BMW"],
            },
            filter_type="RANDOM",
        )

    with pytest.raises(FilterFieldNotFound):
        model.objects.all().filter_by_fields_object(
            filter_object={
                f"filter__field_999999__equal": ["BMW"],
            },
            filter_type="AND",
        )

    with pytest.raises(FilterFieldNotFound):
        model.objects.all().filter_by_fields_object(
            filter_object={
                f"filter__field_{name_field.id}__equal": ["BMW"],
            },
            filter_type="AND",
            only_filter_by_field_ids=[],
        )

    with pytest.raises(ViewFilterTypeDoesNotExist):
        model.objects.all().filter_by_fields_object(
            filter_object={
                f"filter__field_{name_field.id}__INVALID": ["BMW"],
            },
            filter_type="AND",
        )

    with pytest.raises(ViewFilterTypeNotAllowedForField):
        model.objects.all().filter_by_fields_object(
            filter_object={
                f"filter__field_{active_field.id}__contains": "10",
            },
            filter_type="AND",
        )

    # All the entries are not following the correct format and should be ignored.
    results = model.objects.all().filter_by_fields_object(
        filter_object={
            f"filter__not__equal": ["BMW"],
            f"filter__field_{price_field.id}_equal": "10000",
            f"filters__field_{price_field.id}__equal": "10000",
        },
        filter_type="AND",
    )
    assert len(results) == 4

    results = model.objects.all().filter_by_fields_object(
        filter_object={
            f"filter__field_{name_field.id}__equal": ["BMW"],
            f"filter__field_{price_field.id}__equal": "10000",
        },
        filter_type="AND",
    )
    assert len(results) == 1
    assert results[0].id == row_1.id

    results = model.objects.all().filter_by_fields_object(
        filter_object={
            f"filter__field_{name_field.id}__equal": ["BMW", "Audi"],
        },
        filter_type="AND",
    )
    assert len(results) == 0

    results = model.objects.all().filter_by_fields_object(
        filter_object={
            f"filter__field_{name_field.id}__equal": ["BMW", "Audi"],
        },
        filter_type="OR",
    )
    assert len(results) == 2
    assert results[0].id == row_1.id
    assert results[1].id == row_2.id

    results = model.objects.all().filter_by_fields_object(
        filter_object={
            f"filter__field_{price_field.id}__higher_than": "5500",
        },
        filter_type="AND",
    )
    assert len(results) == 2
    assert results[0].id == row_1.id
    assert results[1].id == row_2.id

    results = model.objects.all().filter_by_fields_object(
        filter_object={
            f"filter__field_{description_field.id}__empty": "",
        },
        filter_type="AND",
    )
    assert len(results) == 1
    assert results[0].id == row_4.id


@pytest.mark.django_db
def test_filter_by_fields_object_with_created_on_queryset(data_fixture):
    table = data_fixture.create_database_table(name="Cars")

    model = table.get_model()

    row_1 = model.objects.create()
    row_1.created_on = datetime(2021, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    row_1.save()

    row_2 = model.objects.create()
    row_2.created_on = datetime(2021, 1, 2, 12, 0, 0, tzinfo=timezone.utc)
    row_2.save()

    row_3 = model.objects.create()
    row_3.created_on = datetime(2021, 1, 3, 12, 0, 0, tzinfo=timezone.utc)
    row_3.save()

    print(row_1.created_on)
    print(row_2.created_on)
    print(row_3.created_on)

    results = model.objects.all().filter_by_fields_object(
        filter_object={
            f"filter__field_created_on__date_after": "2021-01-02 13:00",
        },
        filter_type="AND",
    )
    assert len(results) == 1
    assert results[0].id == row_3.id


@pytest.mark.django_db
def test_filter_by_fields_object_with_updated_on_queryset(data_fixture):
    table = data_fixture.create_database_table(name="Cars")

    model = table.get_model()

    row_1 = model.objects.create()
    row_2 = model.objects.create()
    row_3 = model.objects.create()

    model.objects.filter(id=row_1.id).update(
        updated_on=datetime(2021, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    )
    model.objects.filter(id=row_2.id).update(
        updated_on=datetime(2021, 1, 2, 12, 0, 0, tzinfo=timezone.utc)
    )
    model.objects.filter(id=row_3.id).update(
        updated_on=datetime(2021, 1, 3, 12, 0, 0, tzinfo=timezone.utc)
    )

    results = model.objects.all().filter_by_fields_object(
        filter_object={
            f"filter__field_updated_on__date_before": "2021-01-02 12:00",
        },
        filter_type="AND",
    )
    assert len(results) == 1
    assert results[0].id == row_1.id


@pytest.mark.django_db
def test_table_model_fields_requiring_refresh_on_insert(data_fixture):
    table = data_fixture.create_database_table(name="Cars")
    data_fixture.create_text_field(table=table, name="Color", text_default="white")
    model = table.get_model()
    assert model.fields_requiring_refresh_after_insert() == []

    formula_text = data_fixture.create_formula_field(
        table=table, name="Formula", formula="'a'", formula_type="text"
    )
    model_with_normal_formula_field = table.get_model()
    fields_from_normal_formula_model = (
        model_with_normal_formula_field.fields_requiring_refresh_after_insert()
    )
    assert fields_from_normal_formula_model == [formula_text.db_column]

    formula_row_id = data_fixture.create_formula_field(
        table=table,
        name="Formula2",
        formula="row_id()",
        formula_type="number",
        number_decimal_places=0,
    )
    model_with_normal_formula_field = table.get_model()
    fields_from_model_with_row_id_formula = (
        model_with_normal_formula_field.fields_requiring_refresh_after_insert()
    )
    assert fields_from_model_with_row_id_formula == unordered(
        formula_row_id.db_column, formula_text.db_column
    )


@pytest.mark.django_db
def test_table_model_fields_requiring_refresh_after_update(data_fixture):
    table = data_fixture.create_database_table(name="Cars")
    data_fixture.create_text_field(table=table, name="Color", text_default="white")
    model = table.get_model()
    assert model.fields_requiring_refresh_after_update() == []

    formula_field = data_fixture.create_formula_field(
        table=table, name="Formula", formula="'a'", formula_type="text"
    )
    model_with_normal_formula_field = table.get_model()
    fields_from_normal_formula_model = (
        model_with_normal_formula_field.fields_requiring_refresh_after_update()
    )
    assert len(fields_from_normal_formula_model) == 1
    assert fields_from_normal_formula_model[0] == f"field_{formula_field.id}"


@pytest.mark.django_db
def test_order_by_field_string_with_multiple_field_types_requiring_aggregations(
    data_fixture,
):
    table = data_fixture.create_database_table(name="Cars")
    multiple_select_field_a = data_fixture.create_multiple_select_field(
        table=table, name="Multi A"
    )
    multiple_select_field_b = data_fixture.create_multiple_select_field(
        table=table, name="Multi B"
    )

    option_a = data_fixture.create_select_option(
        field=multiple_select_field_a, value="A", color="blue"
    )
    option_b = data_fixture.create_select_option(
        field=multiple_select_field_a, value="B", color="red"
    )
    option_c = data_fixture.create_select_option(
        field=multiple_select_field_b, value="C", color="blue"
    )
    option_d = data_fixture.create_select_option(
        field=multiple_select_field_b, value="D", color="red"
    )

    model = table.get_model(attribute_names=True)
    row_1 = model.objects.create()
    row_1.multi_a.set([option_a.id])
    row_1.multi_b.set([option_c.id])
    row_2 = model.objects.create()
    row_2.multi_a.set([option_b.id])
    row_2.multi_b.set([option_d.id])

    results = model.objects.all().order_by_fields_string(
        f"field_{multiple_select_field_a.id},-field_{multiple_select_field_b.id}"
    )
    assert results[0].id == row_1.id
    assert results[1].id == row_2.id


@pytest.mark.django_db
def test_table_hierarchy(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    app = data_fixture.create_database_application(workspace=workspace, name="Test 1")
    table = data_fixture.create_database_table(name="Cars", database=app)

    assert table.get_parent() == app
    assert table.get_root() == workspace

    table_model = table.get_model()
    row = table_model.objects.create()
    assert row.get_parent() == table
    assert row.get_root() == workspace


if settings.CACHALOT_ENABLED:
    from cachalot.settings import cachalot_settings

    @pytest.mark.django_db(transaction=True)
    def test_cachalot_cache_only_count_query_correctly(data_fixture):
        user = data_fixture.create_user()
        workspace = data_fixture.create_workspace(user=user)
        app = data_fixture.create_database_application(
            workspace=workspace, name="Test 1"
        )
        table = data_fixture.create_database_table(name="Cars", database=app)
        cache = caches[settings.CACHALOT_CACHE]

        queries = {}

        def get_mocked_query_cache_key(compiler):
            sql, _ = compiler.as_sql()
            sql_lower = sql.lower()
            if "count(*)" in sql_lower:
                key = "count"
            elif f"database_table_{table.id}" in sql_lower:
                key = "select_table"
            else:
                key = f"{time()}"
            queries[key] = sql_lower
            return key

        cachalot_settings.CACHALOT_QUERY_KEYGEN = get_mocked_query_cache_key
        cachalot_settings.CACHALOT_TABLE_KEYGEN = lambda _, table: table.rsplit("_", 1)[
            1
        ]

        table_model = table.get_model()
        row = table_model.objects.create()

        # listing items should not cache the result
        assert [r.id for r in table_model.objects.all()] == [row.id]
        assert cache.get("select_table") is None, queries["select_table"]

        def assert_cachalot_cache_queryset_count_of(expected_count):
            # count() should save the result of the query in the cache
            assert table_model.objects.count() == expected_count

            # the count query has been cached
            inserted_cache_entry = cache.get("count")
            assert inserted_cache_entry is not None
            assert inserted_cache_entry[1][0] == expected_count

        assert_cachalot_cache_queryset_count_of(1)

        # creating a new row should invalidate the cache result
        table_model.objects.create()

        # cachalot invalidate the cache by setting the timestamp for the table
        # greater than the timestamp of the cache entry
        invalidation_timestamp = cache.get(table.id)
        assert invalidation_timestamp > cache.get("count")[0]

        assert_cachalot_cache_queryset_count_of(2)


@pytest.mark.django_db
def test_model_coming_out_of_cache_queries_correctly(
    data_fixture, django_assert_num_queries
):
    user = data_fixture.create_user()
    original_counter = Field.creation_counter
    try:
        Field.creation_counter = 0
        table = data_fixture.create_database_table(name="Cars", user=user)
        single_select_1 = data_fixture.create_single_select_field(
            table=table, name=f"Color 1"
        )
        single_select_2 = data_fixture.create_single_select_field(
            table=table, name=f"Color 1"
        )

        local_cache.clear()
        # One query prefetches the select options of the two single select fields
        # (a single query, since they share a content type).
        with django_assert_num_queries(4):
            original_model = table.get_model()

        RowHandler().create_row(user=user, table=table, values={})

        field_name_to_creation_counter_from_first_model_which_is_now_cached = {
            f.name: f.creation_counter
            for f in original_model._meta.get_fields()
            if not f.auto_created
        }
        Field.creation_counter = (
            field_name_to_creation_counter_from_first_model_which_is_now_cached[
                single_select_1.db_column
            ]
        )

        local_cache.clear()
        with django_assert_num_queries(1):
            model = table.get_model()

        field_name_to_creation_counter_for_cached_model = {
            f.name: f.creation_counter
            for f in model._meta.get_fields()
            if not f.auto_created
        }
        # The bug is caused when two model fields on a model have the same
        # field.creation_counter as if you look at how django implements it's
        # django.db.models.fields.Field.__eq__ method, it uses only this
        # creation_counter when comparing fields.
        assert_no_duplicate_values(field_name_to_creation_counter_for_cached_model)

        local_cache.clear()
        for row in model.objects.all():
            # One affect of this bug is that if you use this model with colliding
            # field.creation_counter values, when you access a value from a row
            # returned by it, Django will issue a second query per cell to get it as it
            # assumes
            # you deferred that field!!
            with django_assert_num_queries(0):
                assert getattr(row, single_select_1.db_column) is None
                assert getattr(row, single_select_2.db_column) is None
                assert row.order is not None
                assert row.id is not None

        # You can see what triggers this by literally looking at the SQL django
        # runs to select those rows, it doesn't include the two single selects!!!
        compiled_query_that_should_have_all_fields = str(model.objects.all().query)
        assert single_select_1.db_column in compiled_query_that_should_have_all_fields
        assert single_select_2.db_column in compiled_query_that_should_have_all_fields
    finally:
        Field.creation_counter = original_counter


def assert_no_duplicate_values(dictionary):
    value_to_keys = {}
    for key, value in dictionary.items():
        if value in value_to_keys:
            value_to_keys[value].append(key)
        else:
            value_to_keys[value] = [key]

    duplicates = {value: keys for value, keys in value_to_keys.items() if len(keys) > 1}

    assert not duplicates, f"Duplicate values found: {duplicates}"


@pytest.mark.django_db
def test_can_still_move_rows_in_table_with_lookup_of_lookup(data_fixture):
    user = data_fixture.create_user()
    table_a, table_b, table_a_to_b_link_field = data_fixture.create_two_linked_tables(
        user=user
    )
    table_c, _, table_c_to_b_link_field = data_fixture.create_two_linked_tables(
        user=user, table_b=table_b
    )

    table_b_to_c_link_field = table_c_to_b_link_field.link_row_related_field

    FieldHandler().update_field(user, table_a_to_b_link_field, has_related_field=False)
    lookup_of_linked_field = FieldHandler().create_field(
        user,
        table=table_a,
        type_name="formula",
        name="lookup_of_link_field",
        formula=f"lookup('{table_a_to_b_link_field.name}', "
        f"'{table_b_to_c_link_field.name}')",
    )
    assert lookup_of_linked_field.error is None
    table_a_row_1 = RowHandler().create_row(user, table_a, {})
    table_a_row_2 = RowHandler().create_row(user, table_a, {})
    RowHandler().move_row(user, table_a, table_a_row_2, table_a_row_1)


@pytest.mark.django_db
def test_last_modified_by_reference_doesnt_prevent_user_deletion(data_fixture):
    user = data_fixture.create_user()
    user_id = user.id
    table = data_fixture.create_database_table(name="db", user=user)
    model = table.get_model()
    row_data = {f"{LAST_MODIFIED_BY_COLUMN_NAME}": user}
    row = model.objects.create(**row_data)
    assert getattr(row, f"{LAST_MODIFIED_BY_COLUMN_NAME}_id") == user_id

    user.delete()

    row = model.objects.first()
    assert getattr(row, f"{LAST_MODIFIED_BY_COLUMN_NAME}_id") == user_id


@pytest.mark.django_db
def test_filter_by_fields_object_with_row_ids_queryset(data_fixture):
    table = data_fixture.create_database_table(name="Rockets")
    name_field = data_fixture.create_text_field(table=table, order=0, name="Name")
    price_field = data_fixture.create_number_field(table=table, order=1, name="Price")

    model = table.get_model()
    row_1 = model.objects.create(
        **{f"field_{name_field.id}": "Falcon Heavy", f"field_{price_field.id}": 10000}
    )
    row_2 = model.objects.create(
        **{f"field_{name_field.id}": "Falcon 9", f"field_{price_field.id}": 20000}
    )
    row_3 = model.objects.create(
        **{f"field_{name_field.id}": "Falcon 1", f"field_{price_field.id}": 5000}
    )

    results = model.objects.all().filter_by_fields_object(
        filter_object={
            "filter__field_id__in": [f"{str(row_1.id)},{str(row_2.id)}"],
        },
        filter_type="AND",
    )
    assert len(results) == 2
    assert results[0].id == row_1.id
    assert results[1].id == row_2.id

    results = model.objects.all().filter_by_fields_object(
        filter_object={
            "filter__field_id__in": [f"{str(row_1.id)},this-is-not-a-number"],
        },
    )
    assert len(results) == 1
    assert results[0].id == row_1.id

    results = model.objects.all().filter_by_fields_object(
        filter_object={
            "filter__field_id__in": ["invalid,not_a_number"],
        },
    )
    assert len(results) == 3

    results = model.objects.all().filter_by_fields_object(
        filter_object={
            "filter__field_id__in": "",
        },
    )
    assert len(results) == 3

    results = model.objects.all().filter_by_fields_object(
        filter_object={
            "filter__field_id__in": ["999999,888888"],
        },
    )
    assert len(results) == 0

    results = model.objects.all().filter_by_fields_object(
        filter_object={
            "filter__field_id__in": [f"{str(row_1.id)},{str(row_2.id)}"],
            f"filter__field_{price_field.id}__higher_than": "15000",
        },
    )
    assert len(results) == 1
    assert results[0].id == row_2.id


@pytest.mark.django_db
def test_update_returning_ids(data_fixture):
    table = data_fixture.create_database_table(name="Rockets")
    name_field = data_fixture.create_text_field(table=table, order=0, name="Name")
    price_field = data_fixture.create_number_field(table=table, order=1, name="Price")

    model = table.get_model()
    row_1 = model.objects.create(
        **{name_field.db_column: "Falcon Heavy", price_field.db_column: 10000}
    )
    row_2 = model.objects.create(
        **{name_field.db_column: "Falcon 9", price_field.db_column: 20000}
    )
    updated_row_ids = model.objects.all().update_returning_ids(
        **{name_field.db_column: "Falcon 1", price_field.db_column: 100}
    )
    assert set(updated_row_ids) == {row_1.id, row_2.id}


@pytest.mark.django_db
def test_update_returning_ids_with_provably_empty_filter(data_fixture):
    table = data_fixture.create_database_table(name="Rockets")
    name_field = data_fixture.create_text_field(table=table, order=0, name="Name")

    model = table.get_model()
    model.objects.create(**{name_field.db_column: "Falcon Heavy"})

    # An empty `id__in` list makes Django skip executing the query entirely,
    # which must result in an empty list of ids instead of an error.
    updated_row_ids = model.objects.filter(id__in=[]).update_returning_ids(
        **{name_field.db_column: "Falcon 1"}
    )
    assert updated_row_ids == []


@pytest.mark.django_db
@pytest.mark.parametrize("order_string", [None, ""])
def test_order_by_fields_string_without_fields(data_fixture, order_string):
    model = data_fixture.create_database_table().get_model()
    last, first, second = (model.objects.create(order=order) for order in (2, 1, 1))

    ordered = model.objects.all().order_by_fields_string(order_string)

    assert list(ordered) == [first, second, last]


@pytest.mark.django_db
def test_order_by_fields_string_without_group_by_string(data_fixture):
    """
    When group_by_string is not provided (the default), order_by_fields_string
    behaves identically to the pre-refactor version: all fields use get_order.
    """

    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    text_field = data_fixture.create_text_field(table=table, name="Name")
    number_field = data_fixture.create_number_field(
        table=table, name="Priority", number_decimal_places=0
    )

    model = table.get_model()
    row_b = model.objects.create(
        **{f"field_{text_field.id}": "B", f"field_{number_field.id}": 2}
    )
    row_a = model.objects.create(
        **{f"field_{text_field.id}": "A", f"field_{number_field.id}": 1}
    )
    row_c = model.objects.create(
        **{f"field_{text_field.id}": "C", f"field_{number_field.id}": 3}
    )

    results = model.objects.all().order_by_fields_string(f"field_{text_field.id}")
    assert [r.id for r in results] == [row_a.id, row_b.id, row_c.id]

    results = model.objects.all().order_by_fields_string(
        f"field_{text_field.id}", group_by_string=None
    )
    assert [r.id for r in results] == [row_a.id, row_b.id, row_c.id]


@pytest.mark.django_db
def test_order_by_fields_string_with_group_by_string_uses_group_by_sort_order(
    data_fixture,
):
    """
    When group_by_string is provided, those fields use get_group_by_sort_order
    (set-based ArrayAgg for M2M) while order_string fields use get_order
    (insertion-order StringAgg). This test verifies the dispatch by checking
    that rows with the same set of options in a multiple_select field are
    grouped adjacently when using group_by_string.
    """

    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    ms_field = FieldHandler().create_field(
        user=user, table=table, name="Tags", type_name="multiple_select"
    )
    option_a = data_fixture.create_select_option(field=ms_field, value="A", color="red")
    option_b = data_fixture.create_select_option(
        field=ms_field, value="B", color="blue"
    )
    option_c = data_fixture.create_select_option(
        field=ms_field, value="C", color="green"
    )

    # Row 1: A then C (insertion order: A, C)
    row1 = data_fixture.create_row_for_many_to_many_field(
        table=table, field=ms_field, values=[option_a.id, option_c.id], user=user
    )
    # Row 2: B only
    row2 = data_fixture.create_row_for_many_to_many_field(
        table=table, field=ms_field, values=[option_b.id], user=user
    )
    # Row 3: C then A (insertion order: C, A — same set as row 1)
    row3 = data_fixture.create_row_for_many_to_many_field(
        table=table, field=ms_field, values=[option_c.id, option_a.id], user=user
    )

    model = table.get_model()

    # With group_by_string: rows with same option set {A, C} must be adjacent
    results = model.objects.all().order_by_fields_string(
        "", group_by_string=f"field_{ms_field.id}"
    )
    result_ids = [r.id for r in results]
    assert result_ids == [row1.id, row3.id, row2.id], (
        f"Expected [{row1.id}, {row3.id}, {row2.id}] but got {result_ids}. "
        f"Rows with same set {{A,C}} must precede {{B}} and tie-break by order/id."
    )

    # With group_by_string for grouping + a second M2M sort field:
    # Exercises a second M2M join to verify isolated aggregates.
    # Cardinalities: row1={X,Y}(2), row2={X}(1), row3={Y}(1)
    ms_sort_field = FieldHandler().create_field(
        user=user, table=table, name="Priority", type_name="multiple_select"
    )
    option_x = data_fixture.create_select_option(
        field=ms_sort_field, value="X", color="red"
    )
    option_y = data_fixture.create_select_option(
        field=ms_sort_field, value="Y", color="blue"
    )

    handler = RowHandler()
    handler.update_row_by_id(
        user,
        table,
        row1.id,
        {f"field_{ms_sort_field.id}": [option_x.id, option_y.id]},
    )
    handler.update_row_by_id(
        user,
        table,
        row2.id,
        {f"field_{ms_sort_field.id}": [option_x.id]},
    )
    handler.update_row_by_id(
        user,
        table,
        row3.id,
        {f"field_{ms_sort_field.id}": [option_y.id]},
    )

    model = table.get_model()
    results = model.objects.all().order_by_fields_string(
        f"field_{ms_sort_field.id}",
        group_by_string=f"field_{ms_field.id}",
    )
    result_ids = [r.id for r in results]
    assert len(result_ids) == 3, (
        f"Expected 3 rows but got {len(result_ids)}: {result_ids}"
    )

    # Group {A,C} (row1, row3) before {B} (row2) in ASC.
    # Within {A,C}: row1 sort={X,Y} before row3 sort={Y} in ASC.
    assert result_ids == [row1.id, row3.id, row2.id], (
        f"Expected group-first then sort ordering [row1, row3, row2] "
        f"but got {result_ids}"
    )


def _model_with_field_subset(data_fixture, formula_count: int) -> tuple[int, list[str]]:
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    other_table = data_fixture.create_database_table(user=user, database=table.database)
    data_fixture.create_text_field(table=other_table, name="Name", primary=True)
    handler = FieldHandler()
    handler.create_field(
        user, table, "link_row", name="Link", link_row_table=other_table
    )
    handler.create_field(
        user,
        table,
        "lookup",
        name="Lookup",
        through_field_name="Link",
        target_field_name="Name",
    )
    for index in range(formula_count):
        handler.create_field(user, table, "text", name=f"Text {index}")
        handler.create_field(
            user,
            table,
            "formula",
            name=f"Formula {index}",
            formula=f"field('Text {index}')",
        )
    handler.create_field(
        user, table, "formula", name="Top", formula="field('Formula 0')"
    )
    requested = ["Top", "Lookup"] + [f"Formula {i}" for i in range(1, formula_count)]

    field_ids = list(
        table.field_set.filter(name__in=requested).values_list("id", flat=True)
    )

    with local_cache.context(), CaptureQueriesContext(connection) as queries:
        model = table.get_model(field_ids=field_ids)

    names = [
        field_object["field"].name for field_object in model._field_objects.values()
    ]
    return len(queries), names


@pytest.mark.django_db
def test_a_field_subset_model_adds_dependencies_in_a_fixed_number_of_queries(
    data_fixture,
):
    few_queries, few_names = _model_with_field_subset(data_fixture, 2)
    many_queries, many_names = _model_with_field_subset(data_fixture, 6)

    assert sorted(few_names) == sorted(
        ["Top", "Lookup", "Link", "Formula 0", "Text 0", "Formula 1", "Text 1"]
    )
    assert len(many_names) == 3 + 2 * 6
    assert many_queries == few_queries


@pytest.mark.django_db
@pytest.mark.parametrize("field_type", ["single_select", "multiple_select"])
def test_select_dependencies_batch_option_queries_for_model_defaults(
    data_fixture, field_type
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    handler = FieldHandler()
    formula_ids = []
    defaults = {}
    for i in range(3):
        field = handler.create_field(user, table, field_type, name=f"Select {i}")
        option = data_fixture.create_select_option(field=field)
        default = option.id if field_type == "single_select" else [option.id]
        handler.update_field(user, field, **{f"{field_type}_default": default})
        defaults[field.db_column] = default
        formula = handler.create_field(
            user,
            table,
            "formula",
            name=f"Formula {i}",
            formula=f"field('{field.name}')",
        )
        formula_ids.append(formula.id)

    with local_cache.context(), CaptureQueriesContext(connection) as few:
        table.get_model(field_ids=formula_ids[:1])
    with local_cache.context(), CaptureQueriesContext(connection) as many:
        model = table.get_model(field_ids=formula_ids)

    assert len(many) == len(few)
    for column, default in defaults.items():
        assert model._meta.get_field(column).default == default


def read_in_pages(ordered, size: int, after: str) -> list[int]:
    ids, last = [], None
    while True:
        following = ordered
        if last is not None and after == "row":
            following = ordered.after_row(last.id)
        elif last is not None:
            following = ordered.after_sort_values(last.sort_values, last.id)
        page = list(following.with_sort_values()[:size])
        if not page:
            return ids
        ids += [row.id for row in page]
        last = page[-1]


@pytest.mark.django_db
@pytest.mark.parametrize("after", ["row", "sort_values"])
def test_rows_continue_in_the_order_of_every_sortable_field(data_fixture, after):
    table, *_ = setup_interesting_test_table(data_fixture)
    model = table.get_model()
    # More empty rows, so that rows tie and the row ID decides.
    model.objects.create()
    model.objects.create()

    wrong = []
    for field_object in model._field_objects.values():
        field = field_object["field"]
        if not field_object["type"].check_can_order_by(field, DEFAULT_SORT_TYPE_KEY):
            continue
        for direction in ("", "-"):
            ordered = model.objects.all().order_by_fields_string(
                f"{direction}field_{field.id}"
            )
            expected = list(ordered.values_list("id", flat=True))
            if read_in_pages(ordered, 1, after) != expected:
                wrong.append(f"{direction}{field.name}")

    assert wrong == []


@pytest.mark.django_db
@pytest.mark.parametrize("after", ["row", "sort_values"])
@pytest.mark.parametrize("order", ["{text},-{number}", "-{text},{number}"])
def test_rows_continue_in_mixed_directions_with_ties_and_empty_values(
    data_fixture, order, after
):
    table = data_fixture.create_database_table()
    text = data_fixture.create_text_field(table=table)
    number = data_fixture.create_number_field(table=table)
    model = table.get_model()
    values = [("a", 1), ("a", None), ("b", 2), ("a", 1), (None, 2), ("b", None)]
    for text_value, number_value in values + [(None, None), (None, None)]:
        model.objects.create(
            **{text.db_column: text_value, number.db_column: number_value}
        )

    ordered = model.objects.all().order_by_fields_string(
        order.format(text=text.db_column, number=number.db_column)
    )

    expected = list(ordered.values_list("id", flat=True))
    assert read_in_pages(ordered, 3, after) == expected


@pytest.mark.django_db
def test_after_row_of_a_row_that_is_gone(data_fixture):
    table = data_fixture.create_database_table()
    text = data_fixture.create_text_field(table=table)
    model = table.get_model()
    old, trashed, deleted, new = (
        model.objects.create(**{text.db_column: name}) for name in "ABCD"
    )
    trashed.trashed = True
    trashed.save()
    deleted_id = deleted.id
    deleted.delete()
    by_text = model.objects_and_trash.all().order_by_fields_string(text.db_column)

    # A trashed row still has its values, and an ID needs no row.
    assert list(by_text.after_row(trashed.id)) == [new]
    assert list(model.objects.order_by("-id").after_row(deleted_id)) == [old]
    with pytest.raises(RowDoesNotExist):
        by_text.after_row(deleted_id)


@pytest.mark.django_db
def test_after_sort_values_of_a_row_that_changed_or_is_gone(data_fixture):
    table = data_fixture.create_database_table()
    text = data_fixture.create_text_field(table=table)
    model = table.get_model()
    _, b, c = (model.objects.create(**{text.db_column: name}) for name in "ABC")
    by_text = model.objects.all().order_by_fields_string(text.db_column)
    sort_values = by_text.with_sort_values().get(id=b.id).sort_values

    setattr(b, text.db_column, "Z")
    b.save()
    # It now follows the place it was read at.
    assert list(by_text.after_sort_values(sort_values, b.id)) == [c, b]

    b.delete()
    assert list(by_text.after_sort_values(sort_values, b.id)) == [c]
    with pytest.raises(ValueError):
        by_text.after_sort_values([], b.id)


@pytest.mark.django_db
def test_rows_after_an_id_are_sought_in_its_index(data_fixture):
    by_id = data_fixture.create_database_table().get_model().objects.order_by("id")

    for following in (by_id.after_row(5), by_id.after_sort_values([], 5)):
        sql = str(following.query)
        assert '"id" > 5' in sql
        assert "IS NULL" not in sql
