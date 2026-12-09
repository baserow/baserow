from django.db import connection

import pytest

from baserow.core.postgresql.schema import (
    TableNotFound,
    describe_table,
    describe_table_and_related,
    list_tables,
    split_table_name,
    table_name,
)


@pytest.fixture
def shop_tables():
    with connection.cursor() as cursor:
        cursor.execute(
            """
            CREATE SCHEMA schema_test_sales;
            CREATE TABLE pg_schema_test_customers (
                customer_id SERIAL PRIMARY KEY, name TEXT NOT NULL, email TEXT
            );
            CREATE TABLE schema_test_sales.orders (
                order_id BIGSERIAL PRIMARY KEY,
                customer_id INT NOT NULL
                    REFERENCES pg_schema_test_customers (customer_id),
                total NUMERIC(10, 2),
                placed_at TIMESTAMPTZ
            );
            CREATE VIEW pg_schema_test_big_orders AS
                SELECT * FROM schema_test_sales.orders WHERE total > 100;
            """
        )
    yield


def test_split_table_name():
    assert split_table_name("orders") == ("public", "orders")
    assert split_table_name(" sales.orders ") == ("sales", "orders")
    assert table_name("public", "orders") == "orders"
    assert table_name("sales", "orders") == "sales.orders"


@pytest.mark.parametrize(
    "schema,table,name",
    [
        ("public", "my.table", '"my.table"'),
        ("my.schema", "orders", '"my.schema".orders'),
        ("sales", 'odd"name', 'sales."odd""name"'),
        ("public", "Orders", "Orders"),
    ],
)
def test_table_name_quotes_parts_with_a_dot_so_it_splits_back(schema, table, name):
    assert table_name(schema, table) == name
    assert split_table_name(name) == (schema, table)


@pytest.mark.django_db
def test_a_table_with_a_dot_in_its_name_is_listed_and_described(monkeypatch):
    # The test database can hold more tables than are listed.
    monkeypatch.setattr("baserow.core.postgresql.schema.MAX_LISTED_TABLES", 100_000)
    with connection.cursor() as cursor:
        cursor.execute('CREATE TABLE "pg_schema_test.dotted" (id INT PRIMARY KEY)')
        tables = list_tables(cursor)
        described = describe_table(cursor, '"pg_schema_test.dotted"')

    assert '"pg_schema_test.dotted"' in tables
    assert described["name"] == '"pg_schema_test.dotted"'
    assert described["columns"] == [
        {"name": "id", "type": "integer", "nullable": False}
    ]


@pytest.mark.django_db
def test_list_tables_lists_tables_and_views_public_first(shop_tables, monkeypatch):
    # The test database can hold more tables than are listed.
    monkeypatch.setattr("baserow.core.postgresql.schema.MAX_LISTED_TABLES", 100_000)
    with connection.cursor() as cursor:
        tables = list_tables(cursor)

    assert "pg_schema_test_customers" in tables
    assert "pg_schema_test_big_orders" in tables
    assert "schema_test_sales.orders" in tables
    # Tables of the public schema come before those of other schemas.
    assert tables.index("pg_schema_test_customers") < tables.index(
        "schema_test_sales.orders"
    )
    assert not any(
        table.startswith(("pg_catalog.", "information_schema.")) for table in tables
    )


@pytest.mark.django_db
def test_describe_table_returns_columns_primary_key_and_foreign_keys(shop_tables):
    with connection.cursor() as cursor:
        described = describe_table(cursor, "schema_test_sales.orders")

    assert described == {
        "name": "schema_test_sales.orders",
        "columns": [
            {"name": "order_id", "type": "bigint", "nullable": False},
            {"name": "customer_id", "type": "integer", "nullable": False},
            {"name": "total", "type": "numeric(10,2)", "nullable": True},
            {
                "name": "placed_at",
                "type": "timestamp with time zone",
                "nullable": True,
            },
        ],
        "primary_key": ["order_id"],
        "foreign_keys": [
            {
                "columns": ["customer_id"],
                "table": "pg_schema_test_customers",
                "table_columns": ["customer_id"],
            }
        ],
    }


@pytest.mark.django_db
def test_describe_table_of_a_view_has_no_primary_key(shop_tables):
    with connection.cursor() as cursor:
        described = describe_table(cursor, "pg_schema_test_big_orders")

    assert described["primary_key"] == []
    assert [column["name"] for column in described["columns"]] == [
        "order_id",
        "customer_id",
        "total",
        "placed_at",
    ]


@pytest.mark.django_db
def test_describe_table_refuses_unknown_and_system_tables(shop_tables):
    with connection.cursor() as cursor:
        with pytest.raises(TableNotFound):
            describe_table(cursor, "pg_schema_test_missing")
        with pytest.raises(TableNotFound):
            describe_table(cursor, "pg_catalog.pg_authid")
        # Without its schema, the table is looked up in public.
        with pytest.raises(TableNotFound):
            describe_table(cursor, "orders")


@pytest.mark.django_db
def test_describe_table_and_related_adds_the_foreign_key_tables(shop_tables):
    with connection.cursor() as cursor:
        described = describe_table_and_related(
            cursor, "schema_test_sales.orders", max_tables=5
        )
        only_the_table = describe_table_and_related(
            cursor, "schema_test_sales.orders", max_tables=1
        )

    assert [table["name"] for table in described] == [
        "schema_test_sales.orders",
        "pg_schema_test_customers",
    ]
    assert described[1]["primary_key"] == ["customer_id"]
    assert [table["name"] for table in only_the_table] == ["schema_test_sales.orders"]
