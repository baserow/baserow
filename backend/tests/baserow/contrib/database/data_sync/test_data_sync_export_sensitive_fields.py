import pytest

from baserow.contrib.database.data_sync.exceptions import SyncError
from baserow.contrib.database.data_sync.models import PostgreSQLDataSync
from baserow.contrib.database.data_sync.registries import data_sync_type_registry
from baserow.contrib.database.data_sync.utils import DATA_SYNC_NOT_CONNECTED_ERROR
from baserow.core.registries import ImportExportConfig


@pytest.mark.django_db
def test_export_serialized_excludes_sensitive_fields(data_fixture):
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    table = data_fixture.create_database_table(database=database, user=user)

    data_sync = PostgreSQLDataSync.objects.create(
        table=table,
        postgresql_host="db.example.com",
        postgresql_username="admin",
        postgresql_password="super-secret-password",
        postgresql_port=5432,
        postgresql_database="mydb",
        postgresql_schema="public",
        postgresql_table="users",
        postgresql_sslmode="prefer",
    )

    data_sync_type = data_sync_type_registry.get("postgresql")
    config = ImportExportConfig(include_permission_data=True)

    serialized = data_sync_type.export_serialized(data_sync, config)

    assert serialized["postgresql_host"] == "db.example.com"
    assert serialized["postgresql_username"] == "admin"
    assert serialized["postgresql_database"] == "mydb"
    assert serialized["postgresql_password"] == ""


@pytest.mark.django_db
def test_export_serialized_includes_sensitive_fields_when_not_excluded(data_fixture):
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    table = data_fixture.create_database_table(database=database, user=user)

    data_sync = PostgreSQLDataSync.objects.create(
        table=table,
        postgresql_host="db.example.com",
        postgresql_username="admin",
        postgresql_password="super-secret-password",
        postgresql_port=5432,
        postgresql_database="mydb",
        postgresql_schema="public",
        postgresql_table="users",
        postgresql_sslmode="prefer",
    )

    data_sync_type = data_sync_type_registry.get("postgresql")
    config = ImportExportConfig(
        include_permission_data=True, exclude_sensitive_data=False
    )

    serialized = data_sync_type.export_serialized(data_sync, config)

    assert serialized["postgresql_password"] == "super-secret-password"


@pytest.mark.django_db
def test_export_serialized_without_config_excludes_sensitive_fields(data_fixture):
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    table = data_fixture.create_database_table(database=database, user=user)

    data_sync = PostgreSQLDataSync.objects.create(
        table=table,
        postgresql_host="db.example.com",
        postgresql_username="admin",
        postgresql_password="super-secret-password",
        postgresql_port=5432,
        postgresql_database="mydb",
        postgresql_schema="public",
        postgresql_table="users",
        postgresql_sslmode="prefer",
    )

    data_sync_type = data_sync_type_registry.get("postgresql")

    serialized = data_sync_type.export_serialized(data_sync)

    assert serialized["postgresql_password"] == ""


@pytest.mark.django_db
def test_import_serialized_handles_null_password(data_fixture):
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    table = data_fixture.create_database_table(database=database, user=user)
    field = data_fixture.create_text_field(table=table)

    data_sync = PostgreSQLDataSync.objects.create(
        table=table,
        postgresql_host="db.example.com",
        postgresql_username="admin",
        postgresql_password="super-secret-password",
        postgresql_port=5432,
        postgresql_database="mydb",
        postgresql_schema="public",
        postgresql_table="users",
        postgresql_sslmode="prefer",
    )
    data_sync.synced_properties.create(key="id", field=field)

    data_sync_type = data_sync_type_registry.get("postgresql")
    config = ImportExportConfig(include_permission_data=True)

    serialized = data_sync_type.export_serialized(data_sync, config)
    assert serialized["postgresql_password"] == ""

    import_table = data_fixture.create_database_table(database=database, user=user)
    import_field = data_fixture.create_text_field(table=import_table)

    id_mapping = {"database_fields": {field.id: import_field.id}}
    # Older releases export None.
    serialized["postgresql_password"] = None
    imported = data_sync_type.import_serialized(
        import_table, serialized, id_mapping, config
    )

    assert imported.postgresql_host == "db.example.com"
    assert imported.postgresql_password == ""
    assert imported.postgresql_username == "admin"


@pytest.mark.django_db
def test_an_exported_ical_sync_leaves_its_url_out(data_fixture):
    url = "https://calendar.example.com/private-secret/basic.ics"
    data_sync = data_fixture.create_ical_data_sync(ical_url=url)
    ical_type = data_sync_type_registry.get("ical_calendar")

    excluded = ical_type.export_serialized(
        data_sync, ImportExportConfig(include_permission_data=True)
    )
    included = ical_type.export_serialized(
        data_sync,
        ImportExportConfig(include_permission_data=True, exclude_sensitive_data=False),
    )

    assert excluded["ical_url"] == ""
    assert included["ical_url"] == url

    data_sync.ical_url = ""
    with pytest.raises(SyncError, match=DATA_SYNC_NOT_CONNECTED_ERROR):
        list(ical_type.get_all_rows(data_sync))
