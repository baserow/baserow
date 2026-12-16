"""Tests for the row tools shared by MCP and the Agent Builder."""

from typing import get_type_hints

from django.conf import settings
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

import pytest
from asgiref.sync import async_to_sync
from mcp.shared.memory import (
    create_connected_server_and_client_session as client_session,
)
from pydantic import TypeAdapter, ValidationError

from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.tools import rows
from baserow.core.mcp import BaserowMCPServer, current_key
from baserow.core.tools import ToolContext


@pytest.mark.django_db
def test_row_tools_over_mcp_keep_their_arguments(data_fixture):
    endpoint = data_fixture.create_mcp_endpoint()

    async def inner():
        token = current_key.set(endpoint.key)
        try:
            async with client_session(BaserowMCPServer()._mcp_server) as client:
                return await client.list_tools()
        finally:
            current_key.reset(token)

    with transaction.atomic():
        listed = async_to_sync(inner)()

    schemas = {tool.name: tool.inputSchema for tool in listed.tools}
    assert {
        name: (set(schemas[name]["properties"]), schemas[name]["required"])
        for name in ("list_table_rows", "create_rows", "update_rows", "delete_rows")
    } == {
        "list_table_rows": ({"table_id", "search", "after_id", "size"}, ["table_id"]),
        "create_rows": ({"table_id", "rows"}, ["table_id", "rows"]),
        "update_rows": ({"table_id", "rows"}, ["table_id", "rows"]),
        "delete_rows": ({"table_id", "row_ids"}, ["table_id", "row_ids"]),
    }
    # The REST API's batch limit.
    assert (
        schemas["delete_rows"]["properties"]["row_ids"]["maxItems"]
        == settings.BATCH_ROWS_SIZE_LIMIT
    )


def read_all_rows(ctx: ToolContext, table_id: int, between_calls=None, **kwargs):
    names, after_id = [], None
    while listed := rows.list_table_rows(
        ctx, table_id, after_id=after_id, size=2, **kwargs
    )["results"]:
        names += [row["Name"] for row in listed]
        after_id = listed[-1]["id"]
        if between_calls:
            between_calls()
            between_calls = None
    return names


@pytest.mark.django_db
def test_listed_rows_are_each_read_once_while_others_change(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    data_fixture.create_text_field(name="Name", table=table, primary=True)
    model = table.get_model(attribute_names=True)
    a, b, c, d = (
        model.objects.create(name=name, order=i) for i, name in enumerate("ABCD")
    )
    ctx = ToolContext(user=user, workspace=table.database.workspace)

    def change_rows():
        a.delete()
        d.order = -1
        d.save()
        model.objects.create(name="E", order=-2)

    assert read_all_rows(ctx, table.id, change_rows) == ["A", "B", "C", "D", "E"]


@pytest.mark.django_db
def test_listed_rows_continue_within_the_search(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    data_fixture.create_text_field(name="Name", table=table, primary=True)
    model = table.get_model(attribute_names=True)
    for name in ("Apple 1", "Pear", "Apple 2", "Apple 3"):
        model.objects.create(name=name)
    ctx = ToolContext(user=user, workspace=table.database.workspace)

    assert read_all_rows(ctx, table.id, search="Apple") == [
        "Apple 1",
        "Apple 2",
        "Apple 3",
    ]


@pytest.mark.django_db(transaction=True)
def test_create_rows_keeps_rich_text_mentions(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    data_fixture.create_text_field(name="Name", table=table, primary=True)
    data_fixture.create_long_text_field(
        name="Notes", table=table, long_text_enable_rich_text=True
    )
    ctx = ToolContext(user=user, workspace=table.database.workspace)

    [created] = rows.create_rows(
        ctx, table.id, [{"Name": "Test", "Notes": f"Hello @{user.id} check this"}]
    )

    assert created["Name"] == "Test"
    assert f"@{user.id}" in created["Notes"]


@pytest.mark.parametrize(
    "function,arguments",
    [
        (rows.create_rows, {"table_id": 1, "rows": []}),
        (rows.update_rows, {"table_id": 1, "rows": []}),
        (rows.delete_rows, {"table_id": 1, "row_ids": []}),
    ],
)
def test_row_tools_refuse_empty_lists(function, arguments):
    name = next(key for key in arguments if key != "table_id")
    annotation = get_type_hints(function, include_extras=True)[name]
    with pytest.raises(ValidationError):
        TypeAdapter(annotation).validate_python(arguments[name])


@pytest.mark.django_db
def test_list_table_rows_queries_do_not_grow_with_rows(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    select = data_fixture.create_single_select_field(table=table)
    option = data_fixture.create_select_option(field=select)
    ctx = ToolContext(user=user, workspace=table.database.workspace)

    def count_queries(rows_count):
        RowHandler().create_rows(user, table, [{select.db_column: option.id}])
        rows.list_table_rows(ctx, table.id)
        with CaptureQueriesContext(connection) as captured:
            listed = rows.list_table_rows(ctx, table.id)
        assert len(listed["results"]) == rows_count
        return len(captured.captured_queries)

    one_row = count_queries(1)
    RowHandler().create_rows(user, table, [{select.db_column: option.id}])
    assert count_queries(3) == one_row
