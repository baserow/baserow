from concurrent.futures import ThreadPoolExecutor

from django.db import connections, transaction

import pytest

from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.table.models import Table
from baserow.core.cache import local_cache


def create_field_in_other_request(user, table, **kwargs):
    """Creates and commits a field on another connection, with its own local cache."""

    def create_field():
        try:
            return FieldHandler().create_field(
                user, Table.objects.get(id=table.id), name="New", **kwargs
            )
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(create_field).result(timeout=30)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "new_field,expected",
    [
        ({"type_name": "formula", "formula": "concat(field('Name'), '!')"}, "a!"),
        # Not updated as a dependant of another field, so the insert must fill it.
        ({"type_name": "formula", "formula": "'constant'"}, "constant"),
        # The column doesn't accept null.
        ({"type_name": "boolean", "boolean_default": True}, True),
    ],
)
def test_create_row_when_field_is_created_after_model_was_built(
    data_fixture, new_field, expected
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    name = data_fixture.create_text_field(table=table, name="Name", primary=True)

    with local_cache.context(), transaction.atomic():
        model = table.get_model()
        field = create_field_in_other_request(user, table, **new_field)
        row = RowHandler().create_row(user, table, {name.db_column: "a"}, model=model)

    row = table.get_model().objects.get(id=row.id)
    assert getattr(row, name.db_column) == "a"
    assert getattr(row, field.db_column) == expected


@pytest.mark.django_db(transaction=True)
def test_update_row_when_formula_is_created_after_model_was_built(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    name = data_fixture.create_text_field(table=table, name="Name", primary=True)
    row = RowHandler().create_row(user, table, {name.db_column: "a"})

    with local_cache.context(), transaction.atomic():
        model = table.get_model()
        field = create_field_in_other_request(
            user, table, type_name="formula", formula="concat(field('Name'), '!')"
        )
        RowHandler().update_rows(
            user, table, [{"id": row.id, name.db_column: "b"}], model=model
        )

    row = table.get_model().objects.get(id=row.id)
    assert getattr(row, field.db_column) == "b!"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("operation,expected", [("update", "b"), ("delete", "")])
def test_change_row_when_formula_is_created_in_linked_table_after_model_was_built(
    data_fixture, operation, expected
):
    user = data_fixture.create_user()
    table_a, table_b, link_a_to_b = data_fixture.create_two_linked_tables(user=user)
    name_b = table_b.get_primary_field()
    row_b = RowHandler().create_row(user, table_b, {name_b.db_column: "a"})
    row_a = RowHandler().create_row(user, table_a, {link_a_to_b.db_column: [row_b.id]})

    with local_cache.context(), transaction.atomic():
        model_b = table_b.get_model()
        # The request can remember the model of the other table too.
        table_a.get_model()
        field = create_field_in_other_request(
            user,
            table_a,
            type_name="formula",
            formula=f"join(lookup('{link_a_to_b.name}', '{name_b.name}'), ',')",
        )
        if operation == "update":
            RowHandler().update_rows(
                user, table_b, [{"id": row_b.id, name_b.db_column: "b"}], model=model_b
            )
        else:
            RowHandler().delete_rows(user, table_b, [row_b.id], model=model_b)

    row_a = table_a.get_model().objects.get(id=row_a.id)
    assert (getattr(row_a, field.db_column) or "") == expected
