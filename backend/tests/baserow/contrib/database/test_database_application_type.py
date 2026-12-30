import io
import json
import os
from datetime import datetime, timezone
from unittest.mock import patch

from django.core.files.storage import FileSystemStorage
from django.db import connection
from django.test.utils import CaptureQueriesContext

import pytest
from freezegun import freeze_time

from baserow.contrib.database.application_types import DatabaseApplicationType
from baserow.contrib.database.fields.models import FormulaField, TextField
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.table.handler import TableHandler
from baserow.contrib.database.table.models import Table
from baserow.contrib.database.views.handler import ViewHandler
from baserow.core.action.models import Action
from baserow.core.action.registries import action_type_registry
from baserow.core.actions import CreateApplicationActionType
from baserow.core.handler import CoreHandler
from baserow.core.import_export.exceptions import ImportExportResourceInvalidFile
from baserow.core.import_export.utils import json_chunk_generator
from baserow.core.models import Template
from baserow.core.registries import ImportExportConfig, application_type_registry
from baserow.core.snapshots.handler import SnapshotHandler
from baserow.core.trash.handler import TrashHandler
from baserow.core.utils import Progress
from baserow.test_utils.helpers import setup_interesting_test_database


@pytest.mark.django_db
def test_import_export_database(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace()
    workspace_user = data_fixture.create_user_workspace(workspace=workspace, user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    text_field = data_fixture.create_text_field(table=table, name="text")
    formula_field = data_fixture.create_formula_field(
        table=table,
        name="formula",
        formula=f"field('{text_field.name}')",
        formula_type="text",
    )
    data_fixture.create_link_row_field(table=table, link_row_table=table)
    view = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_filter(view=view, field=text_field, value="Test")
    data_fixture.create_view_sort(view=view, field=text_field)

    with freeze_time("2021-01-01 12:30"):
        row = (
            RowHandler()
            .force_create_rows(
                user,
                table,
                [
                    {f"field_{text_field.id}": "Test"},
                    {f"field_{text_field.id}": "Test 2"},
                ],
            )
            .created_rows[0]
        )

    with freeze_time("2021-01-02 13:30"):
        row = (
            RowHandler()
            .force_update_rows(
                user, table, [{"id": row.id, f"field_{text_field.id}": "Test"}]
            )
            .updated_rows[0]
        )

    database_type = application_type_registry.get("database")
    config = ImportExportConfig(include_permission_data=True)
    serialized = database_type.export_serialized(database, config)

    # Delete the updated on, because the import should also be compatible with
    # without these values present.
    del serialized["tables"][0]["rows"][1]["created_on"]
    del serialized["tables"][0]["rows"][1]["updated_on"]

    imported_workspace = data_fixture.create_workspace()
    imported_workspace_user = data_fixture.create_user_workspace(
        workspace=imported_workspace, user=user
    )
    id_mapping = {}

    with freeze_time("2022-01-01 12:00"):
        imported_database = database_type.import_serialized(
            imported_workspace,
            serialized,
            config,
            id_mapping,
            None,
            None,
        )

    assert imported_database.id != database.id
    assert imported_database.workspace_id == imported_workspace.id
    assert imported_database.name == database.name
    assert imported_database.order == database.order
    assert imported_database.table_set.all().count() == 1

    imported_table = imported_database.table_set.all().first()
    assert imported_table.id != table.id
    assert imported_table.name == table.name
    assert imported_table.order == table.order
    assert imported_table.field_set.all().count() == 3
    assert imported_table.view_set.all().count() == 1

    imported_view = imported_table.view_set.all().first()
    assert imported_view.viewfilter_set.all().count() == 1
    assert imported_view.viewsort_set.all().count() == 1

    imported_model = imported_table.get_model()
    assert imported_model.objects.all().count() == 2
    imported_row = imported_model.objects.all().first()
    imported_row_2 = imported_model.objects.all().last()

    imported_text_field = TextField.objects.get(table=imported_table)
    imported_formula_field = FormulaField.objects.get(table=imported_table)
    assert imported_formula_field.formula == f"field('{imported_text_field.name}')"

    # Because the rows have unique id within the table, we expect the row id to be the
    # same.
    assert imported_row.id == row.id
    assert imported_row.order == row.order
    assert imported_row.created_on == datetime(2021, 1, 1, 12, 30, tzinfo=timezone.utc)
    assert imported_row.updated_on == datetime(2021, 1, 2, 13, 30, tzinfo=timezone.utc)
    assert imported_row.last_modified_by == row.last_modified_by
    assert getattr(
        imported_row, f"field_{id_mapping['database_fields'][text_field.id]}"
    ) == (getattr(row, f"field_{text_field.id}"))
    assert (
        imported_formula_field.internal_formula == f"error_to_null(field('"
        f"{imported_text_field.db_column}'))"
    )
    assert imported_formula_field.formula_type == "text"
    assert getattr(
        imported_row, f"field_{id_mapping['database_fields'][formula_field.id]}"
    ) == (getattr(row, f"field_{formula_field.id}"))

    # Because the created on and updated on were not provided, we expect these values
    # to be equal to "now", which was frozen by freezegun during the import.
    assert imported_row_2.created_on == datetime(2022, 1, 1, 12, 0, tzinfo=timezone.utc)
    assert imported_row_2.updated_on == datetime(2022, 1, 1, 12, 0, tzinfo=timezone.utc)

    # It must still be possible to create a new row in the imported table
    row_3 = imported_model.objects.create()
    assert row_3.id == 3


@pytest.mark.django_db
def test_import_export_database_with_rows_in_temporary_file(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    text_field = data_fixture.create_text_field(table=table, name="text")
    link_field = data_fixture.create_link_row_field(table=table, link_row_table=table)
    rows = (
        RowHandler()
        .force_create_rows(
            user, table, [{f"field_{text_field.id}": f"Row {i}"} for i in range(5)]
        )
        .created_rows
    )
    # The first row links to the last one, which is imported in a later batch.
    RowHandler().force_update_rows(
        user,
        table,
        [
            {"id": rows[0].id, f"field_{link_field.id}": [rows[4].id]},
            {"id": rows[3].id, f"field_{link_field.id}": [rows[1].id, rows[2].id]},
        ],
    )

    database_type = application_type_registry.get("database")
    serialized = database_type.export_serialized(
        database, ImportExportConfig(include_permission_data=True)
    )
    config = ImportExportConfig(
        include_permission_data=True, rows_in_temporary_file=True
    )
    with patch(
        "baserow.contrib.database.application_types.EXPORT_SERIALIZED_ROWS_BATCH_SIZE",
        2,
    ):
        spooled = database_type.export_serialized(database, config)

    spooled_rows = spooled["tables"][0]["rows"]
    assert not isinstance(spooled_rows, list)
    assert len(spooled_rows) == 5
    assert list(spooled_rows) == serialized["tables"][0]["rows"]
    # The rows can be read again.
    assert list(spooled_rows) == serialized["tables"][0]["rows"]

    imported_workspace = data_fixture.create_workspace()
    id_mapping = {}
    with patch(
        "baserow.contrib.database.application_types.IMPORT_SERIALIZED_ROWS_BATCH_SIZE",
        2,
    ):
        imported_database = database_type.import_serialized(
            imported_workspace, spooled, config, id_mapping, None, None
        )

    imported_table = imported_database.table_set.get()
    imported_text_field = imported_table.field_set.get(name="text").specific
    imported_link_field = imported_table.field_set.get(name=link_field.name).specific
    imported_model = imported_table.get_model()
    imported_rows = list(imported_model.objects.all().order_by("id"))
    assert [
        getattr(row, f"field_{imported_text_field.id}") for row in imported_rows
    ] == [f"Row {i}" for i in range(5)]
    assert [
        sorted(
            getattr(row, f"field_{imported_link_field.id}").values_list("id", flat=True)
        )
        for row in imported_rows
    ] == [[rows[4].id], [], [], [rows[1].id, rows[2].id], []]

    # The id sequence continues after the imported rows.
    new_row = RowHandler().force_create_row(user=user, table=imported_table)
    assert new_row.id == rows[4].id + 1


@pytest.mark.django_db
def test_export_database_fetches_relations_of_a_batch_of_rows_at_a_time(
    data_fixture,
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    link_field = data_fixture.create_link_row_field(table=table, link_row_table=table)
    select_field = data_fixture.create_multiple_select_field(table=table)
    option = data_fixture.create_select_option(field=select_field)
    collaborators_field = data_fixture.create_multiple_collaborators_field(table=table)
    rows = RowHandler().force_create_rows(user, table, [{} for _ in range(5)])
    rows = rows.created_rows
    RowHandler().force_update_rows(
        user,
        table,
        [
            {
                "id": rows[0].id,
                f"field_{link_field.id}": [rows[4].id],
                f"field_{collaborators_field.id}": [{"id": user.id}],
            },
            {
                "id": rows[3].id,
                # Exported in the order they were added in.
                f"field_{link_field.id}": [rows[2].id, rows[1].id],
                f"field_{select_field.id}": [option.id],
            },
        ],
    )

    database_type = application_type_registry.get("database")
    with (
        patch(
            "baserow.contrib.database.application_types.EXPORT_SERIALIZED_ROWS_BATCH_SIZE",
            2,
        ),
        CaptureQueriesContext(connection) as queries,
    ):
        serialized = database_type.export_serialized(
            database, ImportExportConfig(include_permission_data=True)
        )

    serialized_rows = serialized["tables"][0]["rows"]
    assert [row[f"field_{link_field.id}"] for row in serialized_rows] == [
        [rows[4].id],
        [],
        [],
        [rows[2].id, rows[1].id],
        [],
    ]
    assert [row[f"field_{select_field.id}"] for row in serialized_rows] == [
        [],
        [],
        [],
        [option.id],
        [],
    ]
    assert [row[f"field_{collaborators_field.id}"] for row in serialized_rows] == [
        [user.email],
        [],
        [],
        [],
        [],
    ]
    for field in [link_field, select_field, collaborators_field]:
        relation_queries = [
            query["sql"]
            for query in queries
            if f'FROM "{field.through_table_name}"' in query["sql"]
            and "ANY(ARRAY[" in query["sql"]
        ]
        # The five rows are exported in three batches.
        assert len(relation_queries) == 3
        assert f"ANY(ARRAY[{rows[0].id},{rows[1].id}]" in relation_queries[0]
        assert f"ANY(ARRAY[{rows[4].id}]" in relation_queries[2]


@pytest.mark.django_db
def test_export_database_skips_links_to_missing_rows_in_every_batch(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    linked_table = data_fixture.create_database_table(database=database)
    link_fields = [
        data_fixture.create_link_row_field(table=table, link_row_table=linked_table)
        for _ in range(2)
    ]
    kept, trashed, deleted = (
        RowHandler().force_create_rows(user, linked_table, [{}, {}, {}]).created_rows
    )
    values = {
        f"field_{field.id}": [trashed.id, deleted.id, kept.id] for field in link_fields
    }
    RowHandler().force_create_rows(user, table, [values for _ in range(5)])
    RowHandler().delete_row_by_id(user, linked_table, trashed.id)
    RowHandler().delete_row_by_id(user, linked_table, deleted.id)
    TrashHandler.permanently_delete(
        linked_table.get_model().trash.get(id=deleted.id), linked_table.id
    )
    # The relations of a permanently deleted row can stay behind.
    through_model = (
        table.get_model()._meta.get_field(link_fields[0].db_column).remote_field.through
    )
    assert through_model.objects.count() == 15

    def export(batch_size):
        with (
            patch(
                "baserow.contrib.database.application_types"
                ".EXPORT_SERIALIZED_ROWS_BATCH_SIZE",
                batch_size,
            ),
            CaptureQueriesContext(connection) as queries,
        ):
            serialized = application_type_registry.get("database").export_serialized(
                database, ImportExportConfig(include_permission_data=True)
            )
        rows = next(t for t in serialized["tables"] if t["id"] == table.id)["rows"]
        assert len(rows) == 5
        for row in rows:
            for field in link_fields:
                assert row[f"field_{field.id}"] == [kept.id]
        return [query["sql"] for query in queries if "NOT EXISTS" in query["sql"]]

    # Fetched once per field, and not at all if there is only one batch.
    assert len(export(batch_size=2)) == 2
    assert len(export(batch_size=5)) == 0


@pytest.mark.django_db
def test_export_database_fetches_all_relations_at_once_without_the_indexes(
    data_fixture,
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    link_field = data_fixture.create_link_row_field(table=table, link_row_table=table)
    rows = RowHandler().force_create_rows(user, table, [{} for _ in range(5)])
    rows = rows.created_rows
    RowHandler().force_update_rows(
        user, table, [{"id": rows[4].id, f"field_{link_field.id}": [rows[0].id]}]
    )
    Table.objects.filter(id=table.id).update(missing_m2m_indexes_added=False)

    with (
        patch(
            "baserow.contrib.database.application_types.EXPORT_SERIALIZED_ROWS_BATCH_SIZE",
            2,
        ),
        CaptureQueriesContext(connection) as queries,
    ):
        serialized = application_type_registry.get("database").export_serialized(
            database, ImportExportConfig(include_permission_data=True)
        )

    assert [
        row[f"field_{link_field.id}"] for row in serialized["tables"][0]["rows"]
    ] == [[], [], [], [], [rows[0].id]]
    relation_queries = [
        query
        for query in queries
        if f'FROM "{link_field.through_table_name}"' in query["sql"]
    ]
    assert len(relation_queries) == 1


@pytest.mark.django_db
def test_export_database_shares_the_cache_between_the_batches_of_a_table(
    data_fixture,
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    data_fixture.create_text_field(table=table)
    RowHandler().force_create_rows(user, table, [{} for _ in range(5)])

    caches = []

    def get_export_serialized_value(self, row, field_name, cache, *args, **kwargs):
        caches.append(cache)

    with (
        patch(
            "baserow.contrib.database.application_types.EXPORT_SERIALIZED_ROWS_BATCH_SIZE",
            2,
        ),
        patch(
            "baserow.contrib.database.fields.field_types.TextFieldType"
            ".get_export_serialized_value",
            get_export_serialized_value,
        ),
    ):
        application_type_registry.get("database").export_serialized(
            database, ImportExportConfig(include_permission_data=True)
        )

    # The names of the files in the zip are for example kept in there.
    assert len(caches) == 5
    assert all(cache is caches[0] for cache in caches)


@pytest.mark.django_db
def test_import_database_does_not_fetch_the_rows_updated_by_a_formula(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    number_field = data_fixture.create_number_field(table=table, name="number")
    data_fixture.create_formula_field(
        table=table, name="formula", formula="field('number') * 2"
    )
    RowHandler().force_create_rows(
        user, table, [{f"field_{number_field.id}": i} for i in range(3)]
    )

    database_type = application_type_registry.get("database")
    config = ImportExportConfig(include_permission_data=True)
    serialized = database_type.export_serialized(database, config)
    with CaptureQueriesContext(connection) as queries:
        imported_database = database_type.import_serialized(
            data_fixture.create_workspace(), serialized, config, {}, None, None
        )

    imported_table = imported_database.table_set.get()
    imported_formula_field = imported_table.field_set.get(name="formula")
    assert [
        getattr(row, f"field_{imported_formula_field.id}")
        for row in imported_table.get_model().objects.all().order_by("id")
    ] == [0, 2, 4]
    assert not [query for query in queries if "RETURNING id" in query["sql"]]


@pytest.mark.django_db
def test_import_export_database_file_with_number_view_default_values(data_fixture):
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    table = data_fixture.create_database_table(database=database)
    integer_field = data_fixture.create_number_field(table=table, name="integer")
    decimal_field = data_fixture.create_number_field(
        table=table, name="decimal", number_decimal_places=2
    )
    view = data_fixture.create_grid_view(table=table)
    # An integer that doesn't fit in 64 bits.
    ViewHandler().update_view_default_values(
        user=user,
        view=view,
        items=[
            {"field": integer_field.id, "enabled": True, "value": 10**20},
            {"field": decimal_field.id, "enabled": True, "value": 1.5},
        ],
    )

    database_type = application_type_registry.get("database")
    config = ImportExportConfig(
        include_permission_data=True, rows_in_temporary_file=True
    )
    content = b"".join(
        json_chunk_generator(database_type.export_serialized(database, config))
    )
    assert b"100000000000000000000" in content

    imported_database = database_type.import_serialized(
        data_fixture.create_workspace(user=user),
        database_type.load_serialized(io.BytesIO(content)),
        config,
        {},
        None,
        None,
    )

    imported_table = imported_database.table_set.get()
    imported_default_values = {
        default_value.field.name: default_value.value
        for default_value in ViewHandler().get_view_default_values(
            imported_table.view_set.get()
        )
    }
    assert imported_default_values == {
        default_value.field.name: default_value.value
        for default_value in ViewHandler().get_view_default_values(view)
    }
    assert imported_default_values["integer"] == 10**20
    assert imported_default_values["decimal"] == 1.5


def test_load_serialized_invalid_database_does_not_expose_the_content():
    content = b'{"name": "Private name", "tables": [{"rows": [{"id": 1}, {"id": }]}]}'

    with pytest.raises(ImportExportResourceInvalidFile) as error:
        application_type_registry.get("database").load_serialized(io.BytesIO(content))

    assert "Private" not in str(error.value)
    # Also not as the cause, because that's logged with it.
    assert error.value.__cause__ is None
    assert error.value.__suppress_context__ is True


def test_load_serialized_database_keeps_rows_in_temporary_file():
    serialized = {
        "id": 1,
        "name": "Database",
        "tables": [
            {"id": 1, "fields": [{"id": 1}], "rows": [{"id": 1}, {"id": 2}, {"id": 3}]},
            {"id": 2, "fields": [], "rows": []},
        ],
    }

    with patch(
        "baserow.contrib.database.application_types.EXPORT_SERIALIZED_ROWS_BATCH_SIZE",
        2,
    ):
        loaded = application_type_registry.get("database").load_serialized(
            io.BytesIO(json.dumps(serialized).encode())
        )

    rows = [table.pop("rows") for table in loaded["tables"]]
    assert not isinstance(rows[0], list)
    assert [len(table_rows) for table_rows in rows] == [3, 0]
    assert [list(table_rows) for table_rows in rows] == [
        [{"id": 1}, {"id": 2}, {"id": 3}],
        [],
    ]
    for table in serialized["tables"]:
        del table["rows"]
    assert loaded == serialized


@pytest.mark.django_db
def test_create_application_and_init_with_data(data_fixture):
    core_handler = CoreHandler()
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database_1 = core_handler.create_application(
        user, workspace, "database", name="Database 1"
    )
    assert Table.objects.filter(database=database_1).count() == 0

    database_2 = core_handler.create_application(
        user, workspace, "database", True, name="Database 2"
    )
    assert Table.objects.filter(database=database_2).count() == 1


@pytest.mark.django_db
@patch("baserow.core.signals.application_created.send")
def test_install_template_sets_last_modified_by_none(
    send_mock, tmpdir, data_fixture, settings
):
    settings.APPLICATION_TEMPLATES_DIR = os.path.join(
        settings.BASE_DIR, "../../../tests/templates"
    )
    storage = FileSystemStorage(location=str(tmpdir), base_url="http://localhost")

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)

    handler = CoreHandler()
    handler.sync_templates(storage=storage)

    template = Template.objects.get(slug="example-template")
    applications, id_mapping = handler.install_template(
        user, workspace, template, storage=storage
    )

    assert len(applications) == 1
    assert applications[0].workspace_id == workspace.id
    assert applications[0].name == "Event marketing"

    template_tables = TableHandler().list_workspace_tables(
        workspace=workspace, user=user
    )
    template_example_table = template_tables[0]
    table_model = template_example_table.get_model()
    assert table_model.objects.all()[0].last_modified_by is None
    assert table_model.objects.all()[1].last_modified_by is None


@pytest.mark.django_db
def test_database_application_creation_does_register_an_action(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    assert Action.objects.count() == 0
    action_type_registry.get_by_type(CreateApplicationActionType).do(
        user,
        workspace,
        DatabaseApplicationType.type,
        name="Actions please",
        init_with_data=False,
    )
    assert Action.objects.count() == 1


@pytest.mark.django_db
def test_perform_create_interesting_database(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = setup_interesting_test_database(
        data_fixture, user=user, workspace=workspace, name="db"
    )
    snapshot = data_fixture.create_snapshot(
        snapshot_from_application=database,
        name="snapshot",
        created_by=user,
    )
    progress = Progress(total=100)

    SnapshotHandler().perform_create(snapshot, progress)

    snapshot.refresh_from_db()
    for table_name in ["A", "B", "C"]:
        snapshotted_table = Table.objects.get(
            database=snapshot.snapshot_to_application, name=table_name
        )
        model = snapshotted_table.get_model()
        assert model.objects.count() == 2

    assert progress.progress == 100


@pytest.mark.django_db
def test_perform_restore_interesting_database(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    application = data_fixture.create_database_application(workspace=workspace, order=1)

    database = setup_interesting_test_database(
        data_fixture, user=user, workspace=workspace, name="db"
    )
    database.workspace = None
    database.save(update_fields=["workspace"])

    snapshot = data_fixture.create_snapshot(
        snapshot_from_application=application,
        snapshot_to_application=database,
        name="snapshot",
        created_by=user,
    )
    progress = Progress(total=100)

    restored = SnapshotHandler().perform_restore(snapshot, progress)
    snapshot.refresh_from_db()
    for table_name in ["A", "B", "C"]:
        snapshotted_table = Table.objects.get(database=restored, name=table_name)
        model = snapshotted_table.get_model()
        assert model.objects.count() == 2
    assert progress.progress == 100
