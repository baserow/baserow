from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID

import pytest

from baserow.core.postgresql.query import (
    InvalidQuery,
    check_parameters_bound,
    describe,
    has_order_by,
    json_schema_for_oid,
    parameter_values,
    to_json_value,
    validate_select,
    wrap,
)


@pytest.mark.parametrize(
    "query",
    [
        "SELECT 1",
        "select id, name from customers where id = :id",
        "WITH recent AS (SELECT * FROM orders) SELECT * FROM recent",
        "SELECT * FROM a UNION SELECT * FROM b",
        "SELECT 1;",
        "-- the latest orders\nSELECT * FROM orders",
    ],
)
def test_validate_select_accepts_a_read(query):
    validated = validate_select(query)

    assert validated.sql
    assert "--" not in validated.sql


@pytest.mark.parametrize(
    "query",
    [
        "",
        "   ",
        "SELECT 1; SELECT 2",
        "SELECT 1; DROP TABLE customers",
        "DELETE FROM customers",
        "UPDATE customers SET name = 'x'",
        "INSERT INTO customers (name) VALUES ('x')",
        "WITH gone AS (DELETE FROM customers RETURNING *) SELECT * FROM gone",
        "SELECT * INTO copy FROM customers",
        "SELECT * FROM customers FOR UPDATE",
        "VALUES (1)",
        "COMMIT",
        "SET search_path TO evil",
        "TRUNCATE customers",
        "CREATE TABLE x (id int)",
        "SELECT * FROM customers WHERE id = $1",
        "SELECT * FROM customers WHERE id = ?",
        "SELECT * FROM",
    ],
)
def test_validate_select_refuses_anything_but_one_read(query):
    with pytest.raises(InvalidQuery):
        validate_select(query)


@pytest.mark.parametrize(
    "query",
    [
        'SELECT EXTRACT("epoch FROM now())) AS a; COMMIT; DELETE FROM customers; --" '
        "FROM now())",
        'SELECT score::DECIMAL("6, 2)) AS a; DELETE FROM customers; --", 2) '
        "FROM customers",
        'SELECT created::TIMESTAMP("0)) AS a; DELETE FROM customers; --") '
        "FROM customers",
        'SELECT 1 OPERATOR(pg_catalog."+) 2) AS a; DELETE FROM customers; --") 2',
        'SELECT f("a => 1)) AS a; DELETE FROM customers; --" => 1)',
        'SELECT EXTRACT("epoch FROM now()) + (SELECT 1" FROM now())',
    ],
)
def test_validate_select_refuses_sql_that_is_not_generated_as_one_read(query):
    with pytest.raises(InvalidQuery):
        validate_select(query)


@pytest.mark.parametrize(
    "query,sql",
    [
        (
            'SELECT EXTRACT("epoch" FROM created) FROM orders',
            "SELECT EXTRACT(EPOCH FROM created) FROM orders",
        ),
        (
            'SELECT "Order Id" AS "Total; paid" FROM "My Orders" WHERE "a); x" = :id',
            'SELECT "Order Id" AS "Total; paid" FROM "My Orders" '
            'WHERE "a); x" = %(p_id)s',
        ),
        (
            "SELECT score::DECIMAL(6, 2), make_interval(days => 3) FROM orders "
            "LIMIT :n",
            "SELECT CAST(score AS DECIMAL(6, 2)), MAKE_INTERVAL(days => 3) "
            "FROM orders LIMIT %(p_n)s",
        ),
        (
            "SELECT '; DROP TABLE x' AS a, $$b;c$$ AS d",
            "SELECT '; DROP TABLE x' AS a, 'b;c' AS d",
        ),
    ],
)
def test_validate_select_generates_one_read(query, sql):
    assert validate_select(query).sql == sql


def test_validate_select_binds_named_parameters():
    validated = validate_select(
        "SELECT * FROM customers WHERE id = :id AND name = :name OR id = :id"
    )

    assert validated.parameter_names == ("id", "name")
    assert "%(p_id)s" in validated.sql
    assert "%(p_name)s" in validated.sql
    assert ":id" not in validated.sql
    assert parameter_values(validated, {"id": 1, "name": "Ada", "other": 2}) == {
        "p_id": 1,
        "p_name": "Ada",
    }


def test_validate_select_escapes_percent_signs():
    validated = validate_select("SELECT * FROM customers WHERE name LIKE '%Ada%'")

    assert "'%%Ada%%'" in validated.sql


def test_parameter_values_requires_every_parameter():
    validated = validate_select("SELECT * FROM customers WHERE id = :id")

    with pytest.raises(InvalidQuery, match=":id"):
        parameter_values(validated, {})


def test_wrap_limits_the_rows():
    validated = validate_select("SELECT 1 AS a")

    # Without a sort the rows aren't sorted again, so PostgreSQL can stop
    # reading them once it has the page.
    assert wrap(validated) == (
        "SELECT * FROM (SELECT *, row_number() OVER () - 1 AS __baserow_position "
        f"FROM ({validated.sql}) AS baserow_source) AS baserow_query "
        "LIMIT %(limit)s OFFSET %(offset)s"
    )
    assert "ORDER BY" not in wrap(validated, "baserow_query.a = 1")
    assert "WHERE baserow_query.a = 1" in wrap(validated, "baserow_query.a = 1")
    assert "ORDER BY baserow_query.a DESC, __baserow_position" in wrap(
        validated, order_by="baserow_query.a DESC"
    )


def test_json_schema_for_oid():
    assert json_schema_for_oid(23) == {"type": "integer"}
    assert json_schema_for_oid(701) == {"type": "number"}
    assert json_schema_for_oid(16) == {"type": "boolean"}
    assert json_schema_for_oid(1082) == {"type": "string", "format": "date"}
    assert json_schema_for_oid(1184) == {"type": "string", "format": "date-time"}
    assert json_schema_for_oid(1007) == {
        "type": "array",
        "items": {"type": "integer"},
    }
    assert json_schema_for_oid(3802) == {}
    # numeric keeps its precision as text.
    assert json_schema_for_oid(1700) == {"type": "string"}
    assert json_schema_for_oid(None) == {"type": "string"}


def test_to_json_value():
    assert to_json_value(Decimal("1.10")) == "1.10"
    assert to_json_value(date(2026, 1, 2)) == "2026-01-02"
    assert (
        to_json_value(datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc))
        == "2026-01-02T03:04:00+00:00"
    )
    assert (
        to_json_value(UUID("12345678-1234-5678-1234-567812345678"))
        == "12345678-1234-5678-1234-567812345678"
    )
    assert to_json_value(b"\x01\xff") == "\\x01ff"
    assert to_json_value([Decimal("1"), None]) == ["1", None]
    assert to_json_value({"a": Decimal("2")}) == {"a": "2"}


@pytest.mark.parametrize(
    "query",
    [
        "SELECT * FROM t WHERE name = :value_1",
        "SELECT * FROM t WHERE name LIKE '%' || :value_1 || '%'",
        "SELECT * FROM t WHERE id = ANY(:value_1)",
        "SELECT :value_1::int",
        # A placeholder which isn't a parameter of the query is left alone.
        "SELECT ':other' FROM t WHERE name = :value_1",
    ],
)
def test_check_parameters_bound_accepts_values(query):
    check_parameters_bound(query, validate_select(query), ["value_1"])


@pytest.mark.parametrize(
    "query",
    [
        "SELECT * FROM t WHERE name LIKE '%:value_1%'",
        'SELECT "a:value_1" FROM t',
        "SELECT $$ :value_1 $$",
        "SELECT * FROM t -- :value_1",
        "SELECT * FROM t /* :value_1 */",
        "SELECT * FROM t WHERE name = :value_2 OR name = ':value_1'",
    ],
)
def test_check_parameters_bound_refuses_values_that_are_text(query):
    with pytest.raises(InvalidQuery):
        check_parameters_bound(query, validate_select(query), ["value_1", "value_2"])


@pytest.mark.parametrize(
    "query,expected",
    [
        ("SELECT * FROM orders ORDER BY id", True),
        ("WITH r AS (SELECT * FROM orders) SELECT * FROM r ORDER BY id DESC", True),
        ("SELECT id FROM a UNION SELECT id FROM b ORDER BY id", True),
        ("SELECT * FROM orders", False),
        ("SELECT * FROM (SELECT * FROM orders ORDER BY id) AS o", False),
        ("(SELECT * FROM orders ORDER BY id)", True),
        ("((SELECT * FROM orders ORDER BY id))", True),
        ("(SELECT * FROM orders)", False),
    ],
)
def test_has_order_by(query, expected):
    assert has_order_by(query) is expected


@pytest.mark.django_db
def test_describe_refuses_the_position_column_name():
    from django.db import connection

    with connection.cursor() as cursor:
        assert describe(cursor, validate_select("SELECT 1 AS a, 'b' AS b")) == [
            {"name": "a", "oid": 23},
            {"name": "b", "oid": 25},
        ]
        with pytest.raises(InvalidQuery, match="__baserow_position"):
            describe(cursor, validate_select("SELECT 1 AS __baserow_position"))
