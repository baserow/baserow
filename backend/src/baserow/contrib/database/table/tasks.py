from django.db import transaction

from baserow.config.celery import app
from baserow.contrib.database.table.object_scopes import DatabaseTableObjectScopeType
from baserow.contrib.database.table.operations import (
    ListenToAllDatabaseTableEventsOperationType,
)
from baserow.contrib.database.table.signals import table_usage_updated
from baserow.contrib.database.ws.pages import TablePageType
from baserow.core.object_scopes import WorkspaceObjectScopeType
from baserow.core.registries import PermissionManagerType
from baserow.core.subjects import UserSubjectType
from baserow.ws.unsubscribe import unsubscribe_subject_from_pages


def unsubscribe_subject_from_tables_currently_subscribed_to(
    subject_id: int,
    subject_type_name: str,
    scope_id: int,
    scope_type_name: str,
    workspace_id: int,
    permission_manager: PermissionManagerType = None,
):
    """
    Unsubscribes all users associated to a subject from the tables they are currently
    subscribed to. Optionally you can also recheck their permissions before deciding
    to unsubscribe them.

    :param subject_id: The id for the subject we are trying to unsubscribe
    :param subject_type_name: The name of the subject type
    :param scope_id: The id of the scope the subject should be removed from
    :param scope_type_name: The name of the scope type
    :param workspace_id: The id of the workspace in which context this is executed
    :param permission_manager: Optional parameter used to check permissions
    """

    unsubscribe_subject_from_pages(
        subject_id,
        subject_type_name,
        scope_id,
        scope_type_name,
        workspace_id,
        get_objects=DatabaseTableObjectScopeType().get_all_context_objects_in_scope,
        page_type=TablePageType(),
        operation_type_name=ListenToAllDatabaseTableEventsOperationType.type,
        permission_manager=permission_manager,
    )


@app.task(bind=True)
def unsubscribe_user_from_tables_when_removed_from_workspace(
    self,
    user_id: int,
    workspace_id: int,
):
    """
    Task that will unsubscribe the provided user from web socket
    CoreConsumer pages that belong to the provided workspace.

    :param user_id: The id of the user that is supposed to be unsubscribed.
    :param workspace_id: The id of the workspace the user belonged to.
    """

    unsubscribe_subject_from_tables_currently_subscribed_to(
        user_id,
        UserSubjectType.type,
        workspace_id,
        WorkspaceObjectScopeType.type,
        workspace_id,
    )


@app.task(bind=True, queue="export")
def setup_created_by_and_last_modified_by_column(self, table_id: int):
    from baserow.contrib.database.table.handler import TableHandler

    with transaction.atomic():
        table = TableHandler().get_table_for_update(table_id)
        TableHandler().create_created_by_and_last_modified_by_fields(table)


@app.task(bind=True, queue="export")
def setup_m2m_field_indexes_if_not_exist(self, table_id: int):
    from baserow.contrib.database.db.schema import safe_django_schema_editor
    from baserow.contrib.database.table.handler import TableHandler

    with transaction.atomic():
        table = TableHandler().get_table_for_update(table_id)
        model = table.get_model()
        fields = model.get_fields()

        with safe_django_schema_editor(atomic=False) as schema_editor:
            for field in fields:
                model_field = model._meta.get_field(field.db_column)
                schema_editor.ensure_m2m_field_indexes(model_field)

        table.missing_m2m_indexes_added = True
        table.save(update_fields=["missing_m2m_indexes_added"])


@app.task(bind=True)
def update_table_usage(self, table_id: int, row_count: int = 0):
    from baserow.contrib.database.table.handler import TableUsageHandler

    TableUsageHandler.mark_table_for_usage_update(table_id, row_count)

    table_usage_updated.send(sender=self, table_id=table_id)


@app.task(bind=True)
def create_tables_usage_for_new_database(self, database_id: int):
    from baserow.contrib.database.table.handler import TableUsageHandler

    TableUsageHandler.create_tables_usage_for_new_database(database_id)
