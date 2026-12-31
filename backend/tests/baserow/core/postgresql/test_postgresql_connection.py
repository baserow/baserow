from unittest.mock import patch

from django.conf import settings
from django.test.utils import override_settings

import pytest

from baserow.core.postgresql.connection import (
    PostgreSQLConnectionConfig,
    PostgreSQLConnectionFailed,
    PostgreSQLHostNotAllowed,
    PostgreSQLQueryError,
    PostgreSQLServerSilent,
    PostgreSQLStatementTimeout,
    check_host_not_blocked,
    normalize_ip,
    postgresql_cursor,
    validate_host,
)
from tests.baserow.contrib.database.data_sync.fake_pg import FakePostgreSQLServer


def _default_database_config(**overrides) -> PostgreSQLConnectionConfig:
    database = settings.DATABASES["default"]
    values = dict(
        host=database["HOST"],
        port=database["PORT"] or 5432,
        database=database["NAME"],
        username=database["USER"],
        password=database["PASSWORD"],
        sslmode=database["OPTIONS"].get("sslmode", "prefer"),
    )
    values.update(overrides)
    return PostgreSQLConnectionConfig(**values)


def test_check_host_not_blocked_ipv4_mapped_bypass():
    """IPv4-mapped IPv6 addresses are normalized before blacklist comparison,
    preventing ::ffff:<ip> from bypassing the app-database check."""

    with override_settings(
        BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE=True,
        DATABASES={"default": {"HOST": "172.18.0.2"}},
    ):
        # Direct IPv4 is blocked
        with pytest.raises(PostgreSQLHostNotAllowed):
            check_host_not_blocked("172.18.0.2", ["172.18.0.2"])

        # IPv4-mapped IPv6 of the same address is also blocked
        with pytest.raises(PostgreSQLHostNotAllowed):
            check_host_not_blocked("::ffff:172.18.0.2", ["::ffff:172.18.0.2"])


def test_check_host_not_blocked_read_replica():
    with override_settings(
        BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE=True,
        DATABASES={"default": {"HOST": "10.9.9.8"}, "read_1": {"HOST": "10.9.9.9"}},
    ):
        with pytest.raises(PostgreSQLHostNotAllowed):
            check_host_not_blocked("10.9.9.9", ["10.9.9.9"])


def test_check_host_not_blocked_ipv4_mapped_blacklist():
    """IPv4-mapped addresses are also caught by the blacklist."""

    with override_settings(
        BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE=False,
        BASEROW_POSTGRESQL_HOST_BLACKLIST=["10.0.0.5"],
    ):
        with pytest.raises(PostgreSQLHostNotAllowed):
            check_host_not_blocked("::ffff:10.0.0.5", ["::ffff:10.0.0.5"])


def test_check_host_not_blocked_allows_other_hosts():
    with override_settings(
        BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE=True,
        DATABASES={"default": {"HOST": "172.18.0.2"}},
        BASEROW_POSTGRESQL_HOST_BLACKLIST=["10.0.0.5"],
    ):
        check_host_not_blocked("10.0.0.6", ["10.0.0.6"])


def test_normalize_ip():
    assert normalize_ip("::ffff:10.0.0.1") == "10.0.0.1"
    assert normalize_ip("10.0.0.1") == "10.0.0.1"
    assert normalize_ip("2001:db8::1") == "2001:db8::1"


def test_postgresql_cursor_rejects_private_host():
    config = _default_database_config(host="192.168.1.1")
    with override_settings(TESTS=False):
        with pytest.raises(PostgreSQLHostNotAllowed):
            with postgresql_cursor(config, statement_timeout=10):
                pass


def test_validate_host_allows_a_private_host_only_when_the_config_does():
    with override_settings(TESTS=False):
        with pytest.raises(PostgreSQLHostNotAllowed):
            validate_host("192.168.1.1")
        assert validate_host("192.168.1.1", allow_private_address=True) == [
            "192.168.1.1"
        ]


def test_postgresql_cursor_rejects_unresolvable_host():
    config = _default_database_config(host="does-not-exist.invalid")
    with override_settings(TESTS=False):
        with pytest.raises(PostgreSQLHostNotAllowed):
            with postgresql_cursor(config, statement_timeout=10):
                pass


def test_postgresql_cursor_pins_validated_addresses():
    config = _default_database_config(host="db.example.com")
    with (
        override_settings(TESTS=False),
        patch(
            "baserow.core.postgresql.connection.resolve_and_validate_hostname",
            return_value=["203.0.113.1", "203.0.113.2"],
        ),
        patch(
            "baserow.core.postgresql.connection.check_host_not_blocked"
        ) as check_host,
        patch("baserow.core.postgresql.connection.psycopg.connect") as connect,
        patch("baserow.core.postgresql.connection.os.dup"),
        patch("baserow.core.postgresql.connection.socket.socket"),
    ):
        with postgresql_cursor(config, statement_timeout=7):
            pass

    check_host.assert_called_once_with("db.example.com", ["203.0.113.1", "203.0.113.2"])
    kwargs = connect.call_args.kwargs
    assert kwargs["host"] == "db.example.com,db.example.com"
    assert kwargs["hostaddr"] == "203.0.113.1,203.0.113.2"
    assert kwargs["connect_timeout"] == 10
    cursor = connect.return_value.cursor.return_value
    cursor.execute.assert_called_once_with(
        "SELECT set_config('statement_timeout', %s, true)", ["7000"]
    )
    cursor.close.assert_called_once()
    connect.return_value.close.assert_called_once()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "deadline", [{"seconds_per_query": 1}, {"seconds_in_total": 1}]
)
def test_postgresql_cursor_gives_up_when_the_server_stops_answering(deadline):
    with FakePostgreSQLServer("hang_query") as server:
        config = _default_database_config(
            host=server.source["postgresql_host"],
            port=server.source["postgresql_port"],
            database="database",
            username="user",
            password="password",
            sslmode="disable",
        )
        with pytest.raises(PostgreSQLServerSilent):
            with postgresql_cursor(config, statement_timeout=60, **deadline):
                pass


@pytest.mark.django_db(transaction=True)
def test_postgresql_cursor_runs_queries():
    with override_settings(BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE=False):
        with postgresql_cursor(_default_database_config(), statement_timeout=5) as c:
            c.execute("SELECT current_setting('statement_timeout')")
            assert c.fetchone()[0] == "5s"
            c.execute("SELECT 1 + 1")
            assert c.fetchone()[0] == 2


@pytest.mark.django_db(transaction=True)
def test_postgresql_cursor_wrong_password():
    with override_settings(BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE=False):
        with pytest.raises(PostgreSQLConnectionFailed) as exc:
            with postgresql_cursor(
                _default_database_config(password="wrong"), statement_timeout=5
            ):
                pass
    assert "wrong" not in str(exc.value)


@pytest.mark.django_db(transaction=True)
def test_postgresql_cursor_query_error():
    with override_settings(BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE=False):
        with pytest.raises(PostgreSQLQueryError):
            with postgresql_cursor(
                _default_database_config(), statement_timeout=5
            ) as c:
                c.execute("SELECT * FROM table_that_does_not_exist")


@pytest.mark.django_db(transaction=True)
def test_postgresql_cursor_statement_timeout():
    with override_settings(BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE=False):
        with pytest.raises(PostgreSQLStatementTimeout):
            with postgresql_cursor(
                _default_database_config(), statement_timeout=1
            ) as c:
                c.execute("SELECT pg_sleep(3)")


def test_postgresql_cursor_blocks_application_database():
    with override_settings(BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE=True):
        with pytest.raises(PostgreSQLHostNotAllowed):
            with postgresql_cursor(_default_database_config(), statement_timeout=5):
                pass
