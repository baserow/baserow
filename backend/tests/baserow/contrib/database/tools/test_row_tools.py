"""Tests for the row tools shared by MCP and the Agent Builder."""

import json
from base64 import urlsafe_b64decode, urlsafe_b64encode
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
            {"table_id", "search", "order_by", "cursor", "size"},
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
    names, cursor = [], None
    while True:
        listed = rows.list_table_rows(ctx, table_id, cursor=cursor, size=2, **kwargs)
        names += [row["Name"] for row in listed["results"]]
        cursor = listed.get("cursor")
        if cursor is None:
            return names
        if between_calls:
            between_calls()
            between_calls = None


@pytest.mark.django_db
def test_rows_listed_by_id_are_each_read_once_while_others_change(data_fixture):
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

    names = read_all_rows(ctx, table.id, change_rows, order_by="id")

    assert names == ["A", "B", "C", "D", "E"]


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
@pytest.mark.parametrize("order_by", [None, "Score"])
def test_listed_rows_follow_the_table_order_while_a_row_is_moved(
    data_fixture, order_by
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    data_fixture.create_text_field(name="Name", table=table, primary=True)
    data_fixture.create_number_field(name="Score", table=table)
    model = table.get_model(attribute_names=True)
    _, _, c, _ = (
        model.objects.create(name=name, score=7, order=order)
        for name, order in zip("ABCD", (4, 3, 2, 1))
    )
    ctx = ToolContext(user=user, workspace=table.database.workspace)

    def move_last_row_received():
        c.order = 5
        c.save()

    names = read_all_rows(ctx, table.id, move_last_row_received, order_by=order_by)

    assert names == ["D", "C", "B", "A", "C"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "change,expected",
    [
        # A row that moved after the place it was read at is read again there.
        (lambda row: setattr(row, "name", "Z") or row.save(), "ABCDZ"),
        (lambda row: setattr(row, "name", "0") or row.save(), "ABCD"),
        (lambda row: row.delete(), "ABCD"),
    ],
    ids=["moved-later", "moved-earlier", "deleted"],
)
def test_listed_rows_continue_where_the_last_row_was_when_it_was_read(
    data_fixture, change, expected
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    data_fixture.create_text_field(name="Name", table=table, primary=True)
    model = table.get_model(attribute_names=True)
    _, b, *_ = (model.objects.create(name=name) for name in "ABCD")
    ctx = ToolContext(user=user, workspace=table.database.workspace)

    names = read_all_rows(ctx, table.id, lambda: change(b), order_by="Name")

    assert names == list(expected)


@pytest.mark.django_db
def test_a_cursor_too_long_to_repeat_names_its_row(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    data_fixture.create_text_field(name="Name", table=table, primary=True)
    for name in ("One", "Two"):
        data_fixture.create_text_field(name=name, table=table)
    model = table.get_model(attribute_names=True)
    long = "x" * 199
    names = [long + letter for letter in "ABCD"]
    _, b, *_ = (model.objects.create(name=name, one=name, two=name) for name in names)
    ctx = ToolContext(user=user, workspace=table.database.workspace)
    order_by = "One,Two,Name"

    assert read_all_rows(ctx, table.id, order_by=order_by) == names

    cursor = rows.list_table_rows(ctx, table.id, order_by=order_by, size=2)["cursor"]
    assert len(cursor) <= rows.MAX_CURSOR_LENGTH
    b.delete()
    with pytest.raises(ToolInputError, match="cursor can't be used"):
        rows.list_table_rows(ctx, table.id, order_by=order_by, cursor=cursor)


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
    rows.create_rows(
        ctx,
        table.id,
        [
            {"Name": "Apple 1", "Link": links, "Tags": options},
            {"Name": "Apple 2", "Link": links[:1], "Tags": options},
            {"Name": "Apple 3", "Tags": options},
        ],
    )

    names = read_all_rows(ctx, table.id, search="Apple", order_by="-Link")

    assert names == ["Apple 3", "Apple 1", "Apple 2"]
    # A linked row sorts by more than one value, and still counts as one field.
    rows.list_table_rows(ctx, table.id, order_by="Link,-Link,Name")


@pytest.mark.django_db
def test_listed_rows_are_counted_on_the_first_call_only(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    data_fixture.create_text_field(name="Name", table=table, primary=True)
    model = table.get_model(attribute_names=True)
    for name in "ABC":
        model.objects.create(name=name)
    ctx = ToolContext(user=user, workspace=table.database.workspace)

    first = rows.list_table_rows(ctx, table.id, size=1)
    following = rows.list_table_rows(ctx, table.id, cursor=first["cursor"])

    assert first["count"] == 3
    assert "count" not in following
    assert "cursor" not in following


@pytest.mark.django_db
def test_a_cursor_takes_an_empty_order_for_none(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    model = table.get_model()
    _, second = (model.objects.create() for _ in range(2))
    ctx = ToolContext(user=user, workspace=table.database.workspace)

    cursor = rows.list_table_rows(ctx, table.id, size=1)["cursor"]
    following = rows.list_table_rows(ctx, table.id, order_by="", cursor=cursor)

    assert [row["id"] for row in following["results"]] == [second.id]


@pytest.mark.django_db
def test_list_rows_names_an_order_or_a_cursor_it_cannot_use(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    data_fixture.create_text_field(name="Name", table=table, primary=True)
    data_fixture.create_file_field(name="Files", table=table)
    data_fixture.create_number_field(name="Score", table=table)
    model = table.get_model(attribute_names=True)
    for name in "AB":
        model.objects.create(name=name, score=1)
    ctx = ToolContext(user=user, workspace=table.database.workspace)

    with pytest.raises(ToolInputError, match="Missing was not found"):
        rows.list_table_rows(ctx, table.id, order_by="Missing")
    with pytest.raises(ToolInputError, match="not possible to order by Files"):
        rows.list_table_rows(ctx, table.id, order_by="Files")
    rows.list_table_rows(ctx, table.id, order_by="Name,-Name,Name")
    with pytest.raises(ToolInputError, match="at most 3 fields"):
        rows.list_table_rows(ctx, table.id, order_by="Name,-Name,Name,-Name")

    def changed(order_by: str, sort_values: list[str]) -> str:
        cursor = rows.list_table_rows(ctx, table.id, order_by=order_by, size=1)
        values = json.loads(urlsafe_b64decode(cursor["cursor"] + "=="))
        values["sort_values"] = sort_values
        return urlsafe_b64encode(json.dumps(values).encode()).decode()

    unusable = {
        "Name": rows.list_table_rows(ctx, table.id, order_by="Score", size=1)["cursor"],
        "Score": changed("Score", ["not a number"]),
        "-Name": changed("-Name", ["\x00"]),
        "id": "not a cursor",
    }
    for order_by, cursor in unusable.items():
        with pytest.raises(ToolInputError, match="cursor can't be used") as error:
            rows.list_table_rows(ctx, table.id, order_by=order_by, cursor=cursor)
        assert error.value.hint == "List again without cursor."
    # The cursor the database refused left the transaction usable.
    assert model.objects.count() == 2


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
