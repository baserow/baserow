from django.db import connection
from django.shortcuts import reverse
from django.test.utils import CaptureQueriesContext

import pytest
from rest_framework.status import HTTP_200_OK, HTTP_401_UNAUTHORIZED

from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.table.handler import TableHandler
from baserow.contrib.database.views.handler import ViewHandler
from baserow.contrib.database.workflow_actions.models import OpenUrlWorkflowAction
from baserow.core.cache import local_cache
from baserow.core.trash.handler import TrashHandler
from baserow_enterprise.role.handler import RoleAssignmentHandler
from baserow_enterprise.role.models import Role
from baserow_premium.row_comments.models import RowComment


@pytest.fixture(autouse=True)
def enable_enterprise_for_all_tests_here(enable_enterprise, synced_roles):
    pass


def _create_tables_with_trash(data_fixture, user, database, prefix):
    """
    Creates two tables. The first one stays and has a deleted field, view, row and
    pair of rows, the second one is deleted itself.

    :return: The two tables, and the names that their trash entries show.
    """

    table = data_fixture.create_database_table(
        user=user, database=database, name=f"{prefix} table"
    )
    primary = data_fixture.create_text_field(table=table, primary=True, name="Name")
    field = data_fixture.create_text_field(table=table, name=f"{prefix} field")
    view = data_fixture.create_grid_view(table=table, name=f"{prefix} view")
    row, row_2, row_3 = (
        RowHandler()
        .create_rows(
            user,
            table,
            [{primary.db_column: f"{prefix} row {i}"} for i in range(1, 4)],
        )
        .created_rows
    )
    deleted_table = data_fixture.create_database_table(
        user=user, database=database, name=f"{prefix} deleted table"
    )

    RowHandler().delete_row_by_id(user, table, row.id)
    RowHandler().delete_rows(user, table, [row_2.id, row_3.id])
    ViewHandler().delete_view(user, view)
    FieldHandler().delete_field(user, field)
    TableHandler().delete_table(user, deleted_table)

    names = {
        f"{prefix} field",
        f"{prefix} view",
        f"{prefix} row 1",
        f"{prefix} row 2",
        f"{prefix} row 3",
        f"{prefix} deleted table",
    }
    return [table, deleted_table], names


@pytest.mark.django_db
@pytest.mark.parametrize(
    "no_access_on,list_application",
    [("database", False), ("tables", False), ("tables", True)],
    ids=[
        "no-access-on-database-workspace-trash",
        "no-access-on-tables-workspace-trash",
        "no-access-on-tables-application-trash",
    ],
)
def test_trash_contents_only_list_entries_of_accessible_databases_and_tables(
    api_client, data_fixture, no_access_on, list_application
):
    admin = data_fixture.create_user()
    member, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    database = data_fixture.create_database_application(workspace=workspace)
    if no_access_on == "database":
        other_database = data_fixture.create_database_application(workspace=workspace)
    else:
        other_database = database

    _, accessible_names = _create_tables_with_trash(
        data_fixture, admin, database, "Accessible"
    )
    other_tables, other_names = _create_tables_with_trash(
        data_fixture, admin, other_database, "Other"
    )

    builder = Role.objects.get(uid="BUILDER")
    no_access = Role.objects.get(uid="NO_ACCESS")
    role_handler = RoleAssignmentHandler()
    role_handler.assign_role(member, workspace, role=builder, scope=workspace)
    scopes = (
        [other_database.application_ptr] if no_access_on == "database" else other_tables
    )
    for scope in scopes:
        role_handler.assign_role(member, workspace, role=no_access, scope=scope)

    # The role applies to the rows that are not deleted.
    response = api_client.get(
        reverse("api:database:rows:list", kwargs={"table_id": other_tables[0].id}),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_401_UNAUTHORIZED

    response = api_client.get(
        reverse("api:trash:contents", kwargs={"workspace_id": workspace.id}),
        {"application_id": database.id} if list_application else {},
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK

    listed_names = set()
    for entry in response.json()["results"]:
        listed_names.update(entry["names"] or [entry["name"]])

    assert accessible_names <= listed_names
    assert sorted(listed_names & other_names) == []


def _assign(member, workspace, role_uid, scope):
    RoleAssignmentHandler().assign_role(
        member, workspace, role=Role.objects.get(uid=role_uid), scope=scope
    )


def _listed(user, workspace, application=None):
    entries = TrashHandler.get_trash_contents(
        user, workspace.id, application.id if application else None
    )
    listed = {(entry.trash_item_type, entry.trash_item_id) for entry in entries}
    assert entries.count() == len(listed)
    return listed


@pytest.mark.django_db
def test_trash_contents_follow_a_role_given_on_a_lower_scope(data_fixture):
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    database = data_fixture.create_database_application(workspace=workspace)
    accessible_table = data_fixture.create_database_table(user=admin, database=database)
    other_table = data_fixture.create_database_table(user=admin, database=database)
    view_table = data_fixture.create_database_table(user=admin, database=database)
    field = data_fixture.create_text_field(table=accessible_table)
    view = data_fixture.create_grid_view(table=accessible_table)
    other_view = data_fixture.create_grid_view(table=accessible_table)
    accessible_view = data_fixture.create_grid_view(table=view_table)
    items = [
        field,
        view,
        other_view,
        accessible_view,
        data_fixture.create_text_field(table=other_table),
        data_fixture.create_grid_view(table=other_table),
        data_fixture.create_text_field(table=view_table),
        data_fixture.create_grid_view(table=view_table),
        accessible_table,
        other_table,
        database,
    ]

    _assign(member, workspace, "BUILDER", workspace)
    _assign(member, workspace, "NO_ACCESS", database.application_ptr)
    _assign(member, workspace, "BUILDER", accessible_table)
    _assign(member, workspace, "NO_ACCESS", other_view.view_ptr)
    _assign(member, workspace, "VIEWER", accessible_view.view_ptr)

    for item in items:
        TrashHandler.trash(admin, workspace, database, item)

    # The database and `accessible_table` are in the trash too, which doesn't change
    # who can see the items inside them.
    assert _listed(member, workspace) == {
        ("application", database.id),
        ("table", accessible_table.id),
        ("field", field.id),
        ("view", view.id),
        ("view", accessible_view.id),
    }
    assert len(_listed(admin, workspace)) == len(items)


@pytest.mark.django_db
def test_trash_contents_apply_roles_to_every_type_of_item(
    data_fixture, enterprise_data_fixture
):
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])

    def create_items(comment_author):
        database = data_fixture.create_database_application(workspace=workspace)
        table = data_fixture.create_database_table(user=admin, database=database)
        button = data_fixture.create_button_field(table=table)
        action = data_fixture.create_database_workflow_action(
            OpenUrlWorkflowAction, field=button
        )
        row = table.get_model().objects.create()
        comment = RowComment.objects.create(
            table=table, row_id=row.id, user=comment_author
        )
        builder = data_fixture.create_builder_application(workspace=workspace)
        page = data_fixture.create_builder_page(builder=builder)
        automation = data_fixture.create_automation_application(workspace=workspace)
        workflow = data_fixture.create_automation_workflow(
            user=admin, automation=automation
        )
        for application, item in [
            (database, action),
            (database, comment),
            (builder, page),
            (automation, workflow),
            (automation, automation),
        ]:
            TrashHandler.trash(admin, workspace, application, item)
        scopes = [table, builder.application_ptr, automation.application_ptr]
        return scopes, {
            ("database_workflow_action", action.id),
            ("row_comment", comment.id),
            ("builder_page", page.id),
            ("automation_workflow", workflow.id),
            ("application", automation.id),
        }

    _, accessible_items = create_items(member)
    other_scopes, other_items = create_items(member)
    team = enterprise_data_fixture.create_team(workspace=workspace)
    TrashHandler.trash(admin, workspace, None, team)
    accessible_items.add(("team", team.id))

    _assign(member, workspace, "BUILDER", workspace)
    assert _listed(member, workspace) == accessible_items | other_items

    for scope in other_scopes:
        _assign(member, workspace, "NO_ACCESS", scope)
    # An item of the workspace itself, like a team, isn't in any application.
    assert _listed(member, workspace) == accessible_items


@pytest.mark.django_db
def test_trash_contents_query_count_does_not_depend_on_the_number_of_entries(
    data_fixture,
):
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    _assign(member, workspace, "BUILDER", workspace)
    database = data_fixture.create_database_application(workspace=workspace)

    def add_trash(index):
        other_tables, _ = _create_tables_with_trash(
            data_fixture, admin, database, f"Other {index}"
        )
        _create_tables_with_trash(data_fixture, admin, database, f"Accessible {index}")
        for table in other_tables:
            _assign(member, workspace, "NO_ACCESS", table)

    def list_trash():
        with local_cache.context(), CaptureQueriesContext(connection) as captured:
            entries = list(TrashHandler.get_trash_contents(member, workspace.id, None))
        return len(entries), len(captured)

    add_trash(1)
    list_trash()
    entry_count, query_count = list_trash()
    for index in range(2, 5):
        add_trash(index)

    assert list_trash() == (entry_count * 4, query_count)
