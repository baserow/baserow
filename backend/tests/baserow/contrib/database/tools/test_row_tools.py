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
from baserow.core.tools.errors import ToolInputError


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
        "list_table_rows": (
            {"table_id", "search", "order_by", "after_id", "size"},
            ["table_id"],
        ),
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
@pytest.mark.parametrize("order_by,expected", [("id", "123"), ("-Name", "321")])
def test_listed_rows_continue_within_the_search(data_fixture, order_by, expected):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    data_fixture.create_text_field(name="Name", table=table, primary=True)
    model = table.get_model(attribute_names=True)
    for name in ("Apple 1", "Pear", "Apple 2", "Apple 3"):
        model.objects.create(name=name)
    ctx = ToolContext(user=user, workspace=table.database.workspace)

    names = read_all_rows(ctx, table.id, search="Apple", order_by=order_by)

    assert names == [f"Apple {number}" for number in expected]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "order_by,expected",
    [
        ("-Name", ["D", "C", "Bb", "B", "A"]),
        ("Name", ["A", "B", "Bb", "D", "E"]),
        ("-id", ["D", "C", "B", "A"]),
    ],
)
def test_listed_rows_continue_in_the_asked_order_while_others_change(
    data_fixture, order_by, expected
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    data_fixture.create_text_field(name="Name", table=table, primary=True)
    model = table.get_model(attribute_names=True)
    *_, c, _ = (model.objects.create(name=name) for name in "ABCD")
    ctx = ToolContext(user=user, workspace=table.database.workspace)

    def change_rows():
        # C is the last row received when the order is descending.
        c.trashed = True
        c.save()
        model.objects.create(name="E")
        model.objects.create(name="Bb")

    assert read_all_rows(ctx, table.id, change_rows, order_by=order_by) == expected


@pytest.mark.django_db
def test_listed_rows_with_equal_values_continue_after_a_row_was_moved(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    data_fixture.create_text_field(name="Name", table=table, primary=True)
    data_fixture.create_number_field(name="Score", table=table)
    model = table.get_model(attribute_names=True)
    _, b, *_ = (
        model.objects.create(name=name, score=7, order=order)
        for order, name in enumerate("ABCD")
    )
    ctx = ToolContext(user=user, workspace=table.database.workspace)

    def move_last_row_received():
        b.order = 5
        b.save()

    names = read_all_rows(ctx, table.id, move_last_row_received, order_by="Score")

    assert names == ["A", "B", "C", "D"]


@pytest.mark.django_db
def test_listed_rows_end_when_the_search_joins_what_rows_sort_by(data_fixture):
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    table, linked = (
        data_fixture.create_database_table(user=user, database=database)
        for _ in range(2)
    )
    for name_table in (table, linked):
        data_fixture.create_text_field(name="Name", table=name_table, primary=True)
    data_fixture.create_link_row_field(name="Link", table=table, link_row_table=linked)
    tags = data_fixture.create_multiple_select_field(name="Tags", table=table)
    options = [data_fixture.create_select_option(field=tags).id for _ in range(2)]
    ctx = ToolContext(user=user, workspace=database.workspace)
    links = [
        row["id"]
        for row in rows.create_rows(ctx, linked.id, [{"Name": "A"}, {"Name": "B"}])
    ]
    [last] = rows.create_rows(
        ctx, table.id, [{"Name": "Apple", "Link": links, "Tags": options}]
    )

    following = rows.list_table_rows(
        ctx, table.id, search="Apple", order_by="-Link", after_id=last["id"]
    )

    assert following["results"] == []


@pytest.mark.django_db
def test_listed_rows_are_counted_on_the_first_call_only(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    data_fixture.create_text_field(name="Name", table=table, primary=True)
    model = table.get_model(attribute_names=True)
    first, *_ = (model.objects.create(name=name) for name in "ABC")
    ctx = ToolContext(user=user, workspace=table.database.workspace)

    assert rows.list_table_rows(ctx, table.id, size=1)["count"] == 3
    assert "count" not in rows.list_table_rows(ctx, table.id, after_id=first.id)


@pytest.mark.django_db
def test_list_rows_names_an_order_or_a_position_it_cannot_use(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    data_fixture.create_text_field(name="Name", table=table, primary=True)
    data_fixture.create_file_field(name="Files", table=table)
    ctx = ToolContext(user=user, workspace=table.database.workspace)

    with pytest.raises(ToolInputError, match="Missing was not found"):
        rows.list_table_rows(ctx, table.id, order_by="Missing")
    with pytest.raises(ToolInputError, match="not possible to order by Files"):
        rows.list_table_rows(ctx, table.id, order_by="Files")
    rows.list_table_rows(ctx, table.id, order_by="Name,-Name,Name")
    with pytest.raises(ToolInputError, match="at most 3 fields"):
        rows.list_table_rows(ctx, table.id, order_by="Name,-Name,Name,-Name")
    with pytest.raises(ToolInputError, match="Row 99 no longer exists") as error:
        rows.list_table_rows(ctx, table.id, order_by="Name", after_id=99)
    assert error.value.hint == "List again without after_id."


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
