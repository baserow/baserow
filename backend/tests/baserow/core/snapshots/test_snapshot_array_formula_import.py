import pytest

from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.rows.handler import RowHandler
from baserow.core.handler import CoreHandler
from baserow.core.snapshots.handler import SnapshotHandler
from baserow.core.utils import Progress


@pytest.mark.django_db(transaction=True)
def test_snapshot_with_explicit_array_primary_dependency(data_fixture):
    """
    When the formula explicitly references the linked table's primary via
    lookup('LinkField', 'PrimaryField'), the dependency graph is complete
    and the snapshot import produces correct values.
    """

    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    parent_table = data_fixture.create_database_table(
        database=database, name="Parents", order=0
    )
    child_table = data_fixture.create_database_table(
        database=database, name="Children", order=1
    )
    detail_table = data_fixture.create_database_table(
        database=database, name="Details", order=2
    )
    data_fixture.create_text_field(table=parent_table, name="Name", primary=True)
    child_primary = data_fixture.create_text_field(
        table=child_table, name="ChildId", primary=True
    )
    detail_name = data_fixture.create_text_field(
        table=detail_table, name="Label", primary=True
    )
    is_active = data_fixture.create_boolean_field(table=child_table, name="IsActive")

    fh = FieldHandler()
    parent_link = fh.create_field(
        user,
        parent_table,
        "link_row",
        name="LinkedChildren",
        link_row_table=child_table,
    )
    detail_link = fh.create_field(
        user, child_table, "link_row", name="Detail", link_row_table=detail_table
    )
    child_primary = fh.update_field(
        user,
        child_primary,
        new_type_name="formula",
        formula="concat('ID-', field('Detail'))",
    )

    consumer = fh.create_field(
        user,
        parent_table,
        "formula",
        name="ActiveChildren",
        formula=(
            "filter(lookup('LinkedChildren', 'ChildId'), "
            "lookup('LinkedChildren', 'IsActive'))"
        ),
    )
    assert child_primary.formula_type == "array"
    assert "array_agg_unnesting" in consumer.internal_formula

    rh = RowHandler()
    detail_row = rh.create_row(user, detail_table, values={detail_name.db_column: "D1"})
    child_row = rh.create_row(
        user,
        child_table,
        values={is_active.db_column: True, detail_link.db_column: [detail_row.id]},
    )
    rh.create_row(user, parent_table, values={parent_link.db_column: [child_row.id]})

    expected = list(
        parent_table.get_model().objects.values_list(consumer.db_column, flat=True)
    )
    assert expected[0] and expected[0][0]["value"] == "ID-D1"

    snapshot = data_fixture.create_snapshot(
        snapshot_from_application=database, created_by=user
    )
    SnapshotHandler().perform_create(snapshot, Progress(total=100))
    snapshot.refresh_from_db()

    imported_parent = snapshot.snapshot_to_application.specific.table_set.get(
        name="Parents"
    )
    imported_consumer = imported_parent.field_set.get(name="ActiveChildren")
    actual = list(
        imported_parent.get_model().objects.values_list(
            imported_consumer.db_column, flat=True
        )
    )
    assert actual == expected


@pytest.mark.django_db(transaction=True)
def test_snapshot_with_implicit_array_primary_dependency(data_fixture):
    """
    When the formula uses field('LinkField') (implicit primary reference),
    the import-time dependency graph must still resolve the linked table's
    primary so recalculation order is correct and values are preserved.
    Previously this crashed with DataError because the consumer formula ran
    before the producer's column was populated.
    """

    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    parent_table = data_fixture.create_database_table(
        database=database, name="Parents", order=0
    )
    child_table = data_fixture.create_database_table(
        database=database, name="Children", order=1
    )
    detail_table = data_fixture.create_database_table(
        database=database, name="Details", order=2
    )
    data_fixture.create_text_field(table=parent_table, name="Name", primary=True)
    child_primary = data_fixture.create_text_field(
        table=child_table, name="ChildId", primary=True
    )
    detail_name = data_fixture.create_text_field(
        table=detail_table, name="Label", primary=True
    )
    is_active = data_fixture.create_boolean_field(table=child_table, name="IsActive")

    fh = FieldHandler()
    parent_link = fh.create_field(
        user,
        parent_table,
        "link_row",
        name="LinkedChildren",
        link_row_table=child_table,
    )
    detail_link = fh.create_field(
        user, child_table, "link_row", name="Detail", link_row_table=detail_table
    )
    child_primary = fh.update_field(
        user,
        child_primary,
        new_type_name="formula",
        formula="concat('ID-', field('Detail'))",
    )

    consumer = fh.create_field(
        user,
        parent_table,
        "formula",
        name="ActiveChildren",
        formula=(
            "filter(field('LinkedChildren'), lookup('LinkedChildren', 'IsActive'))"
        ),
    )
    assert child_primary.formula_type == "array"
    assert "array_agg_unnesting" in consumer.internal_formula

    rh = RowHandler()
    detail_row = rh.create_row(user, detail_table, values={detail_name.db_column: "D1"})
    child_row = rh.create_row(
        user,
        child_table,
        values={is_active.db_column: True, detail_link.db_column: [detail_row.id]},
    )
    rh.create_row(user, parent_table, values={parent_link.db_column: [child_row.id]})

    expected = list(
        parent_table.get_model().objects.values_list(consumer.db_column, flat=True)
    )
    assert expected[0] and expected[0][0]["value"] == "ID-D1"

    snapshot = data_fixture.create_snapshot(
        snapshot_from_application=database, created_by=user
    )
    SnapshotHandler().perform_create(snapshot, Progress(total=100))
    snapshot.refresh_from_db()

    imported_parent = snapshot.snapshot_to_application.specific.table_set.get(
        name="Parents"
    )
    imported_consumer = imported_parent.field_set.get(name="ActiveChildren")
    actual = list(
        imported_parent.get_model().objects.values_list(
            imported_consumer.db_column, flat=True
        )
    )
    assert actual == expected


@pytest.mark.django_db(transaction=True)
def test_snapshot_with_implicit_array_primary_dependency_two_links_deep(data_fixture):
    """
    The implied dependency may itself be deferred: here the linked table's primary
    is an array formula reading through a second link. Resolving one hop is not
    enough, the whole chain has to be ordered, otherwise the middle table's primary
    is still NULL when the consumer recalculates.
    """

    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    table_a = data_fixture.create_database_table(database=database, name="A", order=0)
    table_b = data_fixture.create_database_table(database=database, name="B", order=1)
    table_c = data_fixture.create_database_table(database=database, name="C", order=2)
    data_fixture.create_text_field(table=table_a, name="AName", primary=True)
    b_primary = data_fixture.create_text_field(table=table_b, name="BId", primary=True)
    c_label = data_fixture.create_text_field(table=table_c, name="CLabel", primary=True)

    fh = FieldHandler()
    a_link = fh.create_field(
        user, table_a, "link_row", name="ToB", link_row_table=table_b
    )
    b_link = fh.create_field(
        user, table_b, "link_row", name="ToC", link_row_table=table_c
    )
    b_primary = fh.update_field(
        user, b_primary, new_type_name="formula", formula="field('ToC')"
    )

    consumer = fh.create_field(
        user, table_a, "formula", name="AConsumer", formula="field('ToB')"
    )
    assert b_primary.formula_type == "array"
    assert "array_agg_unnesting" in consumer.internal_formula

    rh = RowHandler()
    c_row = rh.create_row(user, table_c, values={c_label.db_column: "C1"})
    b_row = rh.create_row(user, table_b, values={b_link.db_column: [c_row.id]})
    rh.create_row(user, table_a, values={a_link.db_column: [b_row.id]})

    expected = list(
        table_a.get_model().objects.values_list(consumer.db_column, flat=True)
    )
    assert expected[0] and expected[0][0]["value"] == "C1"

    snapshot = data_fixture.create_snapshot(
        snapshot_from_application=database, created_by=user
    )
    SnapshotHandler().perform_create(snapshot, Progress(total=100))
    snapshot.refresh_from_db()

    imported_a = snapshot.snapshot_to_application.specific.table_set.get(name="A")
    imported_consumer = imported_a.field_set.get(name="AConsumer")
    actual = list(
        imported_a.get_model().objects.values_list(
            imported_consumer.db_column, flat=True
        )
    )
    assert actual == expected


@pytest.mark.django_db(transaction=True)
def test_duplicate_application_with_implicit_array_primary_dependency(data_fixture):
    """
    Duplicating an application imports the serialized fields through the same
    dependency ordering, so the implicit `field('LinkField')` reference must be
    resolved there too.
    """

    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    parent_table = data_fixture.create_database_table(
        database=database, name="Parents", order=0
    )
    child_table = data_fixture.create_database_table(
        database=database, name="Children", order=1
    )
    detail_table = data_fixture.create_database_table(
        database=database, name="Details", order=2
    )
    data_fixture.create_text_field(table=parent_table, name="Name", primary=True)
    child_primary = data_fixture.create_text_field(
        table=child_table, name="ChildId", primary=True
    )
    detail_name = data_fixture.create_text_field(
        table=detail_table, name="Label", primary=True
    )
    is_active = data_fixture.create_boolean_field(table=child_table, name="IsActive")

    fh = FieldHandler()
    parent_link = fh.create_field(
        user,
        parent_table,
        "link_row",
        name="LinkedChildren",
        link_row_table=child_table,
    )
    detail_link = fh.create_field(
        user, child_table, "link_row", name="Detail", link_row_table=detail_table
    )
    child_primary = fh.update_field(
        user,
        child_primary,
        new_type_name="formula",
        formula="concat('ID-', field('Detail'))",
    )

    consumer = fh.create_field(
        user,
        parent_table,
        "formula",
        name="ActiveChildren",
        formula=(
            "filter(field('LinkedChildren'), lookup('LinkedChildren', 'IsActive'))"
        ),
    )
    assert child_primary.formula_type == "array"
    assert "array_agg_unnesting" in consumer.internal_formula

    rh = RowHandler()
    detail_row = rh.create_row(user, detail_table, values={detail_name.db_column: "D1"})
    child_row = rh.create_row(
        user,
        child_table,
        values={is_active.db_column: True, detail_link.db_column: [detail_row.id]},
    )
    rh.create_row(user, parent_table, values={parent_link.db_column: [child_row.id]})

    expected = list(
        parent_table.get_model().objects.values_list(consumer.db_column, flat=True)
    )
    assert expected[0] and expected[0][0]["value"] == "ID-D1"

    duplicated = CoreHandler().duplicate_application(user, database)

    duplicated_parent = duplicated.specific.table_set.get(name="Parents")
    duplicated_consumer = duplicated_parent.field_set.get(name="ActiveChildren")
    actual = list(
        duplicated_parent.get_model().objects.values_list(
            duplicated_consumer.db_column, flat=True
        )
    )
    assert actual == expected


def _cells(database):
    return {
        (table.name, field_object["field"].name, row.id): field_object[
            "type"
        ].get_human_readable_value(getattr(row, field_object["name"]), field_object)
        for table in database.table_set.all()
        for model in [table.get_model()]
        for row in model.objects.all()
        for field_object in model._field_objects.values()
    }


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "home_formula,copy",
    [
        ("lookup('Members', 'Name')", "snapshot"),
        ("join(lookup('Members', 'Name'), ' & ')", "duplicate"),
    ],
)
def test_copy_keeps_lookup_of_link_to_table_with_computed_primary(
    data_fixture, home_formula, copy
):
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    people = data_fixture.create_database_table(database=database, name="People")
    homes = data_fixture.create_database_table(database=database, name="Homes")
    contacts = data_fixture.create_database_table(database=database, name="Contacts")
    surname = data_fixture.create_text_field(table=people, name="Surname")
    name = data_fixture.create_text_field(table=people, name="Name", primary=True)
    home = data_fixture.create_text_field(table=homes, name="Home", primary=True)
    data_fixture.create_text_field(table=contacts, name="Contact", primary=True)

    fh = FieldHandler()
    fh.update_field(
        user, name, new_type_name="formula", formula="concat('Mr ', field('Surname'))"
    )
    members = fh.create_field(
        user, homes, "link_row", name="Members", link_row_table=people
    )
    fh.update_field(user, home, new_type_name="formula", formula=home_formula)
    person = fh.create_field(
        user, contacts, "link_row", name="Person", link_row_table=people
    )
    fh.create_field(
        user, contacts, "formula", name="Home", formula="lookup('Person', 'Homes')"
    )

    rh = RowHandler()
    jansen = rh.create_row(user, people, {surname.db_column: "Jansen"})
    smit = rh.create_row(user, people, {surname.db_column: "Smit"})
    rh.create_row(user, homes, {members.db_column: [jansen.id, smit.id]})
    contact = rh.create_row(user, contacts, {person.db_column: [jansen.id]})
    original = _cells(database)
    assert "Mr Smit" in original[("Contacts", "Home", contact.id)]

    if copy == "snapshot":
        snapshot = data_fixture.create_snapshot(
            snapshot_from_application=database, created_by=user
        )
        SnapshotHandler().perform_create(snapshot, Progress(total=100))
        copied = SnapshotHandler().perform_restore(snapshot, Progress(total=100))
    else:
        copied = CoreHandler().duplicate_application(user, database)

    assert _cells(copied.specific) == original
