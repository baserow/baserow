from contextlib import contextmanager
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.files.base import ContentFile
from django.db import connection, transaction
from django.utils import timezone

import pytest
from PIL import Image

from baserow.contrib.automation.nodes.node_types import (
    LocalBaserowFieldsUpdatedTriggerNodeType,
)
from baserow.contrib.builder.elements.models import (
    ChoiceElement,
    Element,
    ImageElement,
)
from baserow.contrib.builder.models import Builder
from baserow.contrib.builder.theme.models import PageThemeConfigBlock
from baserow.contrib.database.application_types import DatabaseApplicationType
from baserow.contrib.database.data_sync.models import PostgreSQLDataSync
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.fields.models import (
    FileField,
    LongTextField,
    PasswordField,
)
from baserow.contrib.database.fields.rich_text_utils import extract_user_file_names
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.table.models import Table
from baserow.contrib.database.views.models import FormView, ViewDefaultValue
from baserow.contrib.integrations.local_baserow.models import LocalBaserowAggregateRows
from baserow.core.action.registries import action_type_registry
from baserow.core.cache import local_cache
from baserow.core.exceptions import PermissionDenied
from baserow.core.handler import CoreHandler
from baserow.core.import_export.handler import ImportExportHandler
from baserow.core.job_types import InstallTemplateJobType
from baserow.core.jobs.exceptions import JobNotCancellable
from baserow.core.jobs.handler import JobHandler
from baserow.core.jobs.tasks import run_async_job
from baserow.core.models import Template, TemplateCategory, UserFile
from baserow.core.notifications.models import NotificationRecipient
from baserow.core.operations import ExportWorkspaceOperationType
from baserow.core.storage import get_default_storage
from baserow.core.user_files.handler import UserFileHandler
from baserow.core.user_files.template_files import (
    template_file_owner,
    template_file_prefix,
)
from baserow.core.user_templates.actions import (
    ApproveUserTemplateAdminActionType,
    BlockUserTemplateAdminActionType,
    RejectUserTemplateAdminActionType,
    UnblockUserTemplateAdminActionType,
    UpdateUserTemplateVisibilityActionType,
)
from baserow.core.user_templates.archive import (
    new_template_archive_name,
    template_archive_dir,
)
from baserow.core.user_templates.constants import USER_TEMPLATE_DELETION_GRACE_PERIOD
from baserow.core.user_templates.handler import UserTemplateHandler
from baserow.core.user_templates.job_types import (
    CreateUserTemplateJobType,
    DownloadUserTemplateJobType,
)
from baserow.core.user_templates.models import CreateUserTemplateJob
from baserow.core.user_templates.tasks import delete_orphaned_user_template_workspaces

ICON = "iconoir-view-grid"
OTHER_ICON = "iconoir-calendar"

# The install serializes in its own transactions, so it runs outside a test
# transaction.
install_test = [
    pytest.mark.import_export_workspace,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("use_tmp_media_root"),
]

CLEARED_KEYS = {
    "table_id",
    "field_id",
    "view_id",
    "authorized_subject_type",
    "authorized_subject_id",
    "password",
}


def serialized_content(revision):
    return UserTemplateHandler().serialize_template_content(revision)


def find_values(data, keys):
    if isinstance(data, dict):
        for key, value in data.items():
            if key in keys:
                yield key, value
            yield from find_values(value, keys)
    elif isinstance(data, list):
        for item in data:
            yield from find_values(item, keys)


def request_and_run(user, **kwargs):
    """Requests the job in a transaction, like the jobs endpoint, so that it starts
    when the transaction commits."""

    with transaction.atomic():
        job = JobHandler().create_and_start_job(
            user, CreateUserTemplateJobType.type, **kwargs
        )
    return type(job).objects.get(id=job.id)


def start_job(user, workspace, applications, **kwargs):
    kwargs.setdefault("name", "My template")
    kwargs.setdefault("description", "What it does")
    kwargs.setdefault("icon", ICON)
    if "category_ids" not in kwargs:
        kwargs["category_ids"] = [TemplateCategory.objects.create(name="Cat").id]
    return request_and_run(
        user,
        workspace_id=workspace.id,
        application_ids=[application.id for application in applications],
        **kwargs,
    )


def update_details(user, template, **kwargs):
    kwargs.setdefault("name", "Renamed")
    kwargs.setdefault("description", "What it does now")
    kwargs.setdefault("icon", OTHER_ICON)
    if "category_ids" not in kwargs:
        kwargs["category_ids"] = [TemplateCategory.objects.create(name="New").id]
    return request_and_run(
        user,
        template_id=template.id,
        **kwargs,
    )


def update_content(user, template, workspace, applications, **kwargs):
    return request_and_run(
        user,
        template_id=template.id,
        workspace_id=workspace.id,
        application_ids=[application.id for application in applications],
        **kwargs,
    )


def queued():
    """Starts jobs without running them, like jobs waiting for a worker."""

    return patch("baserow.core.jobs.handler.run_async_job")


def run_job(job):
    """Runs the task of the job like a worker, and returns the job as it ended."""

    # A worker clears the local cache before each task, see `config/celery.py`.
    local_cache.clear()
    run_async_job(job.id)
    return type(job).objects.get(id=job.id)


def install_marks(test):
    for mark in reversed(install_test):
        test = mark(test)
    return test


def request_install(user, workspace, template, latest=False):
    """Requests an install without running it, like a job waiting in the queue."""

    with queued():
        return JobHandler().create_and_start_job(
            user,
            InstallTemplateJobType.type,
            workspace_id=workspace.id,
            template_id=template.id,
            latest=latest,
        )


def install(user, workspace, template, latest=False):
    return run_job(request_install(user, workspace, template, latest))


def request_download(user, template, revision=None):
    """
    Requests a download of `revision`, the template itself by default, without
    running it, like a job waiting in the queue.
    """

    with queued():
        return JobHandler().create_and_start_job(
            user,
            DownloadUserTemplateJobType.type,
            slug=template.slug,
            revision_id=(revision or template).id,
        )


def download(user, template, revision=None):
    return run_job(request_download(user, template, revision))


def create_template_with_content(data_fixture, user=None, **kwargs):
    """A user template whose workspace holds a table with a row and a grid view."""

    workspace = data_fixture.create_workspace(name="Content")
    table = data_fixture.create_template_table(workspace, "Projects", "First")
    view = data_fixture.create_grid_view(table=table)
    template = data_fixture.create_user_template(
        user=user, workspace=workspace, **kwargs
    )
    return template, table, view


def create_template(data_fixture, user, state="private", **kwargs):
    workspace = data_fixture.create_workspace(name="Content")
    data_fixture.create_database_application(workspace=workspace)
    kwargs.setdefault("icon", ICON)
    template = data_fixture.create_user_template(
        user=user, workspace=workspace, **kwargs
    )
    if state == "private":
        return template
    return data_fixture.set_user_template_state(template, state)


def revision_ids(root):
    return list(
        Template.objects.filter_by_root(id=root.id)
        .order_by("version")
        .values_list("id", flat=True)
    )


@contextmanager
def recorded_actions():
    actions = []

    def record(*args, action_type, action_params, **kwargs):
        actions.append((action_type.type, action_params))

    with patch("baserow.core.action.signals.action_done.send", side_effect=record):
        yield actions


@contextmanager
def template_row_writes():
    """Yields a dict filled, on exit, with how often each template row was updated."""

    writes = {}
    with connection.cursor() as cursor:
        cursor.execute("CREATE TEMP TABLE template_writes (id int)")
        cursor.execute(
            "CREATE FUNCTION pg_temp.log_template_write() RETURNS trigger AS $$ "
            "BEGIN INSERT INTO template_writes VALUES (NEW.id); RETURN NEW; END $$ "
            "LANGUAGE plpgsql"
        )
        cursor.execute(
            "CREATE TRIGGER log_template_write AFTER UPDATE ON core_template "
            "FOR EACH ROW EXECUTE FUNCTION pg_temp.log_template_write()"
        )
    try:
        yield writes
        with connection.cursor() as cursor:
            cursor.execute("SELECT id, count(*) FROM template_writes GROUP BY id")
            writes.update(cursor.fetchall())
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DROP TRIGGER log_template_write ON core_template")
            cursor.execute("DROP FUNCTION pg_temp.log_template_write()")
            cursor.execute("DROP TABLE template_writes")


def make_public(user, template):
    """Makes the template public, with the consent of its author."""

    return action_type_registry.get_by_type(UpdateUserTemplateVisibilityActionType).do(
        user, template.id, True, public_listing_consent=True
    )


def make_private(user, template):
    return action_type_registry.get_by_type(UpdateUserTemplateVisibilityActionType).do(
        user, template.id, False, public_listing_consent=False
    )


def cache_settings(settings):
    settings.BASEROW_CACHE_TTL_SECONDS = 60
    CoreHandler().get_settings()


def turn_user_templates(data_fixture, on):
    admin = data_fixture.create_user(is_staff=True)
    CoreHandler().update_settings(admin, allow_user_templates=on)


def get_state(root):
    latest = UserTemplateHandler().get_latest_revision(Template.objects.get(id=root.id))
    return UserTemplateHandler().get_template_state(latest)[0]


CURRENT = object()


def review(
    action,
    admin,
    root,
    revision_id,
    seen_state=None,
    seen_listed=None,
    seen_reviewed_on=CURRENT,
):
    seen_state = seen_state or get_state(root)
    if seen_listed is None:
        seen_listed = Template.objects.get(id=root.id).public_revision_id is not None
    if seen_reviewed_on is CURRENT:
        seen_reviewed_on = Template.objects.get(id=revision_id).reviewed_on
    seen = (seen_state, seen_listed, seen_reviewed_on)
    if action == "approve":
        return action_type_registry.get_by_type(ApproveUserTemplateAdminActionType).do(
            admin, root.id, revision_id, *seen
        )
    return action_type_registry.get_by_type(RejectUserTemplateAdminActionType).do(
        admin, root.id, revision_id, "Off topic", *seen
    )


def latest_id(root):
    return UserTemplateHandler().get_latest_revision(root).id


def block(admin, root, reason="Spam", revision_id=None):
    return action_type_registry.get_by_type(BlockUserTemplateAdminActionType).do(
        admin, root.id, revision_id or latest_id(root), reason
    )


def unblock(admin, root, revision_id=None):
    return action_type_registry.get_by_type(UnblockUserTemplateAdminActionType).do(
        admin, root.id, revision_id or latest_id(root)
    )


def notified(notification_type):
    return list(
        NotificationRecipient.objects.filter(notification__type=notification_type.type)
        .order_by("recipient_id", "notification_id")
        .values_list("recipient_id", "notification__data")
    )


def store_archive(name="template.zip"):
    return get_default_storage().save(
        f"template-revisions/{name}", ContentFile(b"archive")
    )


def store_template_archive(revision):
    """
    Stores a file as the current archive of the revision, like a build does,
    without exporting anything.
    """

    name = get_default_storage().save(
        new_template_archive_name(revision.id), ContentFile(b"archive")
    )
    Template.objects.filter(id=revision.id).update(archive=name)
    revision.archive.name = name
    return name


def template_archive_names(revision):
    """The names of the files in the directory of the archives of the revision."""

    directory = template_archive_dir(revision.id)
    try:
        _, files = get_default_storage().listdir(directory)
    except FileNotFoundError:
        return []
    return sorted(f"{directory}{file_name}" for file_name in files)


def import_archive(data_fixture, user, name):
    """
    Imports the archive like a user importing a downloaded file into a new
    workspace of theirs, and returns the imported applications.
    """

    resource = data_fixture.create_import_export_resource(
        created_by=user, original_name="template.zip", is_valid=True
    )
    with get_default_storage().open(name, "rb") as archive:
        data_fixture.create_import_export_resource_file(
            resource=resource, content=archive.read()
        )
    workspace = data_fixture.create_workspace(user=user, name="Imported")
    return ImportExportHandler().import_workspace_applications(
        user=user, workspace=workspace, resource=resource
    )


def create_content(data_fixture, name="Content", archive="template.zip"):
    """A workspace with a database and an archive, like the content of a revision."""

    workspace = data_fixture.create_workspace(name=name)
    data_fixture.create_database_application(workspace=workspace)
    return workspace, store_archive(archive)


def create_unfinished_job(data_fixture, user, **kwargs):
    """A create job with the copy it made, as a job holds it before it ends."""

    template_workspace, archive_name = create_content(
        data_fixture, "Copy", "unfinished.zip"
    )
    if "source_workspace" not in kwargs:
        kwargs["source_workspace"] = data_fixture.create_workspace(user=user)
    return CreateUserTemplateJob.objects.create(
        user=user,
        name="Copy",
        icon=ICON,
        template_workspace=template_workspace,
        archive_name=archive_name,
        **kwargs,
    )


def long_ago():
    """Before the grace period of a template deleted now."""

    return timezone.now() - USER_TEMPLATE_DELETION_GRACE_PERIOD - timedelta(hours=1)


def purge():
    UserTemplateHandler().delete_marked_templates()


def purge_after_the_grace_period():
    """Lets the grace period of the deleted templates pass, then runs the cleanup."""

    Template.objects.filter(marked_for_deletion_at__isnull=False).update(
        marked_for_deletion_at=long_ago()
    )
    delete_orphaned_user_template_workspaces()


def deny_export():
    """Refuses the export of a workspace, like a role that can't export."""

    check_permissions = CoreHandler.check_permissions

    def check_permissions_without_export(self, actor, operation_name, *args, **kw):
        if operation_name == ExportWorkspaceOperationType.type:
            raise PermissionDenied()
        return check_permissions(self, actor, operation_name, *args, **kw)

    return patch.object(
        CoreHandler, "check_permissions", check_permissions_without_export
    )


def fail_on_import(exception, on_call=2, before=None):
    """
    Patches the import of a database so that the import of the `on_call`-th
    database raises `exception`, if given, after calling `before`, if given.
    """

    import_serialized = DatabaseApplicationType.import_serialized
    calls = []

    def import_serialized_raising(self, *args, **kwargs):
        calls.append(args)
        if len(calls) == on_call:
            if before is not None:
                before()
            if exception is not None:
                raise exception
        return import_serialized(self, *args, **kwargs)

    return patch.object(
        DatabaseApplicationType, "import_serialized", import_serialized_raising
    )


def cancel_in_another_connection(outcome, job_model, **lookup):
    """
    Cancels the job, like a request in its own connection, from a test thread, and
    records in `outcome["cancel"]` whether the cancel was accepted or refused.
    """

    try:
        JobHandler.cancel_job(job_model.objects.get(**lookup))
        outcome["cancel"] = "accepted"
    except JobNotCancellable:
        outcome["cancel"] = "refused"
    finally:
        connection.close()


def create_database_source(data_fixture):
    """A workspace of a user with only a database, for tests of the job flow."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    return {"user": user, "workspace": workspace, "database": database}


def create_source(data_fixture):
    """
    A workspace of two members with a database, a builder and an automation, each
    holding something the copy must not carry over.
    """

    user = data_fixture.create_user(email="owner@example.com")
    member = data_fixture.create_user(email="member@example.com")
    workspace = data_fixture.create_workspace(user=user, members=[member])

    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    text_field = data_fixture.create_text_field(table=table, primary=True)
    collaborators_field = data_fixture.create_multiple_collaborators_field(table=table)
    RowHandler().create_row(
        user,
        table,
        values={
            text_field.db_column: "Row",
            collaborators_field.db_column: [{"id": user.id}, {"id": member.id}],
        },
    )
    view = data_fixture.create_grid_view(table=table, name="Shared")
    for owner in [user, member]:
        data_fixture.create_grid_view(
            table=table,
            name=f"Personal of {owner.email}",
            ownership_type="personal",
            owned_by=owner,
        )

    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    integration = data_fixture.create_local_baserow_integration(
        application=builder, user=user
    )
    list_rows = data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=page, integration=integration, table=table, view=view, name="List"
    )
    data_fixture.create_local_baserow_table_service_sort(
        service=list_rows.service, field=text_field, order_by="ASC", order=0
    )
    data_fixture.create_local_baserow_table_service_filter(
        service=list_rows.service, field=text_field, value="Row"
    )
    data_fixture.create_builder_choice_element(
        page=page,
        option_type=ChoiceElement.OPTION_TYPE.FORMULAS,
        formula_value=(
            f"get('data_source_context.{list_rows.id}.{text_field.db_column}.*.value')"
        ),
    )
    data_fixture.create_builder_data_source(
        page=page,
        service_model_class=LocalBaserowAggregateRows,
        integration=integration,
        table=table,
        field=text_field,
        aggregation_type="empty_count",
        name="Aggregate",
    )

    dashboard = data_fixture.create_dashboard_application(workspace=workspace)
    data_fixture.create_dashboard_local_baserow_aggregate_rows_data_source(
        dashboard=dashboard,
        integration_args={"authorized_user": user},
        table=table,
        field=text_field,
        aggregation_type="empty_count",
    )

    automation = data_fixture.create_automation_application(workspace=workspace)
    workflow = data_fixture.create_automation_workflow(
        automation=automation, create_trigger=False
    )
    data_fixture.create_core_http_trigger_node(workflow=workflow)
    data_fixture.create_automation_node(
        workflow=data_fixture.create_automation_workflow(
            automation=automation, create_trigger=False
        ),
        type=LocalBaserowFieldsUpdatedTriggerNodeType.type,
        service=data_fixture.create_local_baserow_fields_updated_service(
            integration=data_fixture.create_local_baserow_integration(
                application=automation, user=user
            ),
            table=table,
            fields=[text_field],
        ),
    )
    data_fixture.create_smtp_integration(
        application=automation, username="smtp-user", password="smtp-secret"
    )

    return {
        "user": user,
        "workspace": workspace,
        "database": database,
        "table": table,
        "text_field": text_field,
        "builder": builder,
        "dashboard": dashboard,
        "automation": automation,
    }


def copied_applications(template):
    return {
        application.get_type().type: application.specific
        for application in template.workspace.application_set.all()
    }


PASSWORD_DEFAULT = "default secret"
NOTE_DEFAULT = "keep me"


def add_password_data(data_fixture, table, view):
    """
    Adds a password field to the table with a hash in every row, and gives the view
    a default value for it and for the primary field.
    """

    password_field = data_fixture.create_password_field(table=table, name="Password")
    password = make_password("source secret")
    table.get_model().objects.update(**{password_field.db_column: password})
    primary_field = table.field_set.get(primary=True)
    ViewDefaultValue.objects.create(
        view=view, field=password_field, value=PASSWORD_DEFAULT, field_type="password"
    )
    ViewDefaultValue.objects.create(
        view=view, field=primary_field, value=NOTE_DEFAULT, field_type="text"
    )
    return password_field, password


def assert_password_data_left_out(table):
    """
    Asserts that the copied table kept its password field, with every cell empty,
    and that no view of it has a default value for that field.
    """

    password_field = table.field_set.get(name="Password").specific
    assert isinstance(password_field, PasswordField)
    values = list(
        table.get_model().objects.values_list(password_field.db_column, flat=True)
    )
    assert values and all(value is None for value in values)
    primary_field = table.field_set.get(primary=True)
    defaults = ViewDefaultValue.objects.filter(view__table=table)
    assert [(default.field_id, default.value) for default in defaults] == [
        (primary_field.id, NOTE_DEFAULT)
    ]


LAST_SYNC = datetime(2026, 1, 1, tzinfo=dt_timezone.utc)
POSTGRESQL_LEFT_OUT = {
    "postgresql_host": "",
    "postgresql_username": "",
    "postgresql_port": 5432,
    "postgresql_database": "",
    "postgresql_schema": "public",
    "postgresql_table": "",
    "postgresql_sslmode": "prefer",
    "two_way_sync": False,
    "last_error": None,
    "last_sync": LAST_SYNC,
}
PLAIN_MENTION = "Call @42"


def add_source_leftovers(data_fixture, database, user):
    synced_table = data_fixture.create_database_table(
        user=user, database=database, name="PostgreSQL"
    )
    key_field = data_fixture.create_text_field(
        table=synced_table, primary=True, name="Key", read_only=True
    )
    name_field = data_fixture.create_text_field(table=synced_table, name="Title")
    data_fixture.create_text_field(table=synced_table, name="Own notes")
    synced_table.get_model().objects.create(
        **{key_field.db_column: "1", name_field.db_column: "Synced"}
    )
    data_sync = PostgreSQLDataSync.objects.create(
        table=synced_table,
        last_sync=LAST_SYNC,
        last_error="Connection refused",
        postgresql_host="db.example.com",
        postgresql_username="admin",
        postgresql_port=6543,
        postgresql_database="crm",
        postgresql_schema="sales",
        postgresql_table="people",
        postgresql_sslmode="require",
        two_way_sync=True,
    )
    data_sync.synced_properties.create(key="key", field=key_field, unique_primary=True)
    data_sync.synced_properties.create(key="title", field=name_field)
    shared_table = data_fixture.create_database_table(
        user=user, database=database, name="Shared"
    )
    data_fixture.create_text_field(table=shared_table, primary=True, name="Name")
    notes_field = data_fixture.create_long_text_field(
        table=shared_table, name="Notes", long_text_enable_rich_text=True
    )
    plain_field = data_fixture.create_long_text_field(table=shared_table, name="Plain")
    shared_table.get_model().objects.create(
        **{
            notes_field.db_column: f"Ask @{user.id}",
            plain_field.db_column: PLAIN_MENTION,
        }
    )
    grid_view = data_fixture.create_grid_view(table=shared_table, public=True)
    ViewDefaultValue.objects.create(
        view=grid_view,
        field=notes_field,
        value=f"Ask @{user.id}",
        field_type="long_text",
    )
    data_fixture.create_form_view(table=shared_table, public=True)


def assert_source_leftovers_left_out(database):
    synced_table = database.table_set.get(name="PostgreSQL")
    data_sync = synced_table.data_sync.specific
    assert isinstance(data_sync, PostgreSQLDataSync)
    assert {key: getattr(data_sync, key) for key in POSTGRESQL_LEFT_OUT} == (
        POSTGRESQL_LEFT_OUT
    )
    assert {f.name: f.read_only for f in synced_table.field_set.all()} == {
        "Key": True,
        "Title": True,
        "Own notes": False,
    }
    assert synced_table.get_model().objects.count() == 1
    shared_table = database.table_set.get(name="Shared")
    assert [view.public for view in shared_table.view_set.all()] == [False, False]
    notes_field = shared_table.field_set.get(name="Notes")
    plain_field = shared_table.field_set.get(name="Plain")
    row = shared_table.get_model().objects.get()
    assert getattr(row, notes_field.db_column) == "Ask @user"
    assert getattr(row, plain_field.db_column) == PLAIN_MENTION
    defaults = ViewDefaultValue.objects.filter(view__table=shared_table)
    assert [default.value for default in defaults] == ["Ask @user"]


def add_unique_rich_text(data_fixture, database, user, values):
    table = data_fixture.create_database_table(
        database=database, user=user, name="Questions"
    )
    data_fixture.create_text_field(table=table, primary=True, name="Name")
    field = FieldHandler().create_field(
        user=user,
        table=table,
        type_name="long_text",
        name="Question",
        long_text_enable_rich_text=True,
        field_constraints=[{"type_name": "unique_with_empty"}],
    )
    model = table.get_model()
    for value in values:
        model.objects.create(**{field.db_column: value})


def stored_paths():
    media_root = Path(settings.MEDIA_ROOT)
    return {p.relative_to(media_root) for p in media_root.rglob("*") if p.is_file()}


def _upload_image(user, name, color):
    buffer = BytesIO()
    Image.new("RGB", (4, 4), color).save(buffer, format="PNG")
    buffer.seek(0)
    return UserFileHandler().upload_user_file(user, name, buffer)


def upload_images(*colors, template_workspace_id=None):
    """Uploads an image per color, as files of the template workspace if given."""

    with template_file_owner(template_workspace_id):
        return [_upload_image(None, f"{color}.png", color) for color in colors]


def live_template_files(workspace_id=None):
    return set(
        UserFile.objects.template_files(workspace_id).filter(deleted_at__isnull=True)
    )


def assert_template_files_deleted(workspace_id):
    assert UserFile.objects.template_files(workspace_id).exists()
    assert not live_template_files(workspace_id)
    prefix = template_file_prefix(workspace_id)
    assert not [path for path in stored_paths() if path.name.startswith(prefix)]


def assert_files_kept(user_files):
    storage = get_default_storage()
    handler = UserFileHandler()
    for user_file in user_files:
        user_file.refresh_from_db()
        assert user_file.deleted_at is None
        assert storage.exists(handler.user_file_path(user_file))
        assert storage.exists(handler.user_file_thumbnail_path(user_file, "tiny"))


def add_files_to_source(data_fixture, source):
    user, table, builder = source["user"], source["table"], source["builder"]
    files = {
        "cell": _upload_image(user, "cell.png", "red"),
        "rich_text": _upload_image(user, "rich_text.png", "green"),
        "form_cover": _upload_image(user, "form_cover.png", "blue"),
        "form_logo": _upload_image(user, "form_logo.png", "purple"),
        "view_default": _upload_image(user, "view_default.png", "orange"),
        "rich_text_default": _upload_image(user, "rich_text_default.png", "gray"),
        "image_element": _upload_image(user, "image_element.png", "yellow"),
        "element_background": _upload_image(user, "element_background.png", "white"),
        "page_background": _upload_image(user, "page_background.png", "black"),
    }

    file_field = data_fixture.create_file_field(table=table, name="File")
    rich_text_field = data_fixture.create_long_text_field(
        table=table, name="Notes", long_text_enable_rich_text=True
    )
    with transaction.atomic():
        for _ in range(2):
            RowHandler().create_row(
                user,
                table,
                values={
                    file_field.db_column: [{"name": files["cell"].name}],
                    rich_text_field.db_column: (
                        f"See ![img][{files['rich_text'].name}] "
                        f"and ![cover][{files['form_cover'].name}]"
                    ),
                },
            )
    data_fixture.create_form_view(
        table=table,
        cover_image=files["form_cover"],
        logo_image=files["form_logo"],
        order=1,
    )
    view_with_defaults = data_fixture.create_grid_view(
        table=table, name="With a default file"
    )
    ViewDefaultValue.objects.create(
        view=view_with_defaults,
        field=rich_text_field,
        value=f"![default][{files['rich_text_default'].name}]",
        field_type="long_text",
    )
    ViewDefaultValue.objects.create(
        view=view_with_defaults,
        field=file_field,
        value=[
            {
                "name": files["view_default"].name,
                "visible_name": "Default.png",
                "url": UserFileHandler().get_user_file_url(files["view_default"]),
                "size": files["view_default"].size,
            }
        ],
        field_type="file",
    )

    page = builder.page_set.exclude(shared=True).first()
    data_fixture.create_builder_image_element(
        page=page,
        image_source_type="upload",
        image_file=files["image_element"],
        style_background_file=files["element_background"],
    )
    builder.favicon_file = files["image_element"]
    builder.save(update_fields=["favicon_file"])
    PageThemeConfigBlock.objects.update_or_create(
        builder=builder, defaults={"page_background_file": files["page_background"]}
    )

    return files


def user_files_referenced_in(workspace):
    names = set()
    for table in Table.objects.filter(database__workspace=workspace):
        model = table.get_model()
        for field in FileField.objects.filter(table=table):
            for value in model.objects.values_list(field.db_column, flat=True):
                names.update(file["name"] for file in value or [])
        for field in LongTextField.objects.filter(
            table=table, long_text_enable_rich_text=True
        ):
            for value in model.objects.values_list(field.db_column, flat=True):
                names.update(extract_user_file_names(value))
    for default in ViewDefaultValue.objects.filter(
        view__table__database__workspace=workspace, field_type="file"
    ):
        names.update(file["name"] for file in default.value or [])
    for default in ViewDefaultValue.objects.filter(
        view__table__database__workspace=workspace, field_type="long_text"
    ):
        names.update(extract_user_file_names(default.value or ""))

    ids = set()
    for queryset, columns in [
        (
            FormView.objects.filter(table__database__workspace=workspace),
            ["cover_image_id", "logo_image_id"],
        ),
        (Builder.objects.filter(workspace=workspace), ["favicon_file_id"]),
        (
            Element.objects.filter(page__builder__workspace=workspace),
            ["style_background_file_id"],
        ),
        (
            ImageElement.objects.filter(page__builder__workspace=workspace),
            ["image_file_id"],
        ),
        (
            PageThemeConfigBlock.objects.filter(builder__workspace=workspace),
            ["page_background_file_id"],
        ),
    ]:
        for row in queryset.values_list(*columns):
            ids.update(file_id for file_id in row if file_id is not None)

    files = set(UserFile.objects.filter(id__in=ids))
    if names:
        by_name = set(UserFile.objects.all().name(*names))
        assert {user_file.name for user_file in by_name} == names
        files |= by_name
    return files
