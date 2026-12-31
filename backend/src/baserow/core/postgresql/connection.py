"""
Connections to PostgreSQL databases that users configure, shared by the PostgreSQL
data sync and the PostgreSQL integration. The user picks the host, so every
connection goes through the same SSRF protection: the hostname is resolved once,
each address is checked, and the connection is pinned to the checked addresses.
"""

import contextlib
import ipaddress
import os
import socket
import threading
import time
from dataclasses import dataclass
from typing import Iterator, List, Optional

from django.conf import settings
from django.db import DatabaseError, connections, transaction

from loguru import logger

from baserow.core.psycopg import psycopg
from baserow.core.task_limits import task_checkpoint, task_timeout
from baserow.core.utils import (
    are_hostnames_same,
    get_all_ips,
    resolve_and_validate_hostname,
)

SSLMODE_CHOICES = (
    ("disable", "disable"),
    ("allow", "allow"),
    ("prefer", "prefer"),
    ("require", "require"),
    ("verify-ca", "verify-ca"),
    ("verify-full", "verify-full"),
)
DEFAULT_SSLMODE = "prefer"
DEFAULT_PORT = 5432
CONNECT_TIMEOUT = 10


class PostgreSQLConnectionError(Exception):
    """
    Raised when a connection to a user configured PostgreSQL database can't be
    made or a query on it fails. The message is safe to show to the user: the
    details only go to the logs.
    """

    default_message = "A database error occurred."

    def __init__(self, message: str | None = None):
        super().__init__(message or self.default_message)


class PostgreSQLHostNotAllowed(PostgreSQLConnectionError):
    default_message = "It's not allowed to connect to this hostname."


class PostgreSQLConnectionFailed(PostgreSQLConnectionError):
    default_message = (
        "Could not connect to the PostgreSQL database. Please verify the "
        "hostname, port, credentials, and SSL mode."
    )


class PostgreSQLStatementTimeout(PostgreSQLConnectionError):
    default_message = "The query exceeded the statement timeout."


class PostgreSQLQueryError(PostgreSQLConnectionError):
    default_message = "A database error occurred while running the query."

    def __init__(self, message: str | None = None, detail: str = ""):
        super().__init__(message)
        # What PostgreSQL said was wrong with the query, such as a missing
        # table. Only for whoever wrote the query, as it can name its tables.
        self.detail = detail


class PostgreSQLServerSilent(PostgreSQLConnectionError):
    default_message = "The PostgreSQL server did not answer in time."


@dataclass(frozen=True)
class PostgreSQLConnectionConfig:
    host: str
    port: int
    database: str
    username: str
    password: str
    sslmode: str = DEFAULT_SSLMODE
    allow_private_address: bool = False
    """
    Whether the host may resolve to a private network address. The data sync and
    the integrations each have their own setting for it.
    """


def normalize_ip(ip_str: str) -> str:
    """
    Normalize an IP string so that IPv4-mapped IPv6 addresses
    (e.g. ``::ffff:172.18.0.2``) are reduced to their IPv4 equivalent.
    """

    ip_obj = ipaddress.ip_address(ip_str)
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped:
        return str(ip_obj.ipv4_mapped)
    return ip_str


def check_host_not_blocked(host: str, validated_ips: List[str]):
    """
    Checks whether the target host overlaps with the application database
    or any blacklisted hostname. When *validated_ips* is available (non-test
    mode), IP sets are compared directly to avoid a second DNS lookup of
    the user-supplied hostname. In test mode, falls back to hostname-based
    comparison.

    IPv4-mapped IPv6 addresses are normalized before comparison so that
    ``::ffff:<ip>`` cannot bypass the check.

    :raises PostgreSQLHostNotAllowed: When the host is blocked.
    """

    validated_set = (
        set(normalize_ip(ip) for ip in validated_ips) if validated_ips else None
    )

    def _overlaps(other_hostname):
        if validated_set is not None:
            return bool(
                validated_set
                & set(normalize_ip(ip) for ip in get_all_ips(other_hostname))
            )
        return are_hostnames_same(host, other_hostname)

    if settings.BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE:
        for database in settings.DATABASES.values():
            if database.get("HOST") and _overlaps(database["HOST"]):
                raise PostgreSQLHostNotAllowed()

    for blacklisted in settings.BASEROW_POSTGRESQL_HOST_BLACKLIST:
        if _overlaps(blacklisted):
            raise PostgreSQLHostNotAllowed()


SERVER_ID_QUERY = "SELECT system_identifier FROM pg_catalog.pg_control_system()"


def _own_server_ids() -> set[int]:
    """
    :return: The system identifiers of the database servers Baserow itself uses.
    """

    server_ids = set()
    for alias in connections:
        try:
            with (
                transaction.atomic(using=alias),
                connections[alias].cursor() as cursor,
            ):
                cursor.execute(SERVER_ID_QUERY)
                server_ids.add(cursor.fetchone()[0])
        except DatabaseError:
            continue
    return server_ids


def _source_server_id(cursor) -> Optional[int]:
    """
    :return: The system identifier of the server the cursor is connected to, or
        None when the user can't read it.
    """

    cursor.execute("SAVEPOINT source_server_id")
    try:
        cursor.execute(SERVER_ID_QUERY)
    except psycopg.Error:
        cursor.execute("ROLLBACK TO SAVEPOINT source_server_id")
        return None
    server_id = cursor.fetchone()[0]
    cursor.execute("RELEASE SAVEPOINT source_server_id")
    return server_id


def check_not_own_server(cursor):
    """
    Checks the connected server isn't one Baserow itself uses, whatever the
    hostname it was reached by.

    :raises PostgreSQLHostNotAllowed: When it is.
    """

    if not settings.BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE:
        return

    source_server_id = _source_server_id(cursor)
    if source_server_id is not None and source_server_id in _own_server_ids():
        raise PostgreSQLHostNotAllowed()


def validate_host(host: str, allow_private_address: bool = False) -> List[str]:
    """
    Resolves the host and checks it may be connected to.

    :param allow_private_address: Whether the host may resolve to a private
        network address.

    :return: The validated IP addresses the connection must be pinned to, or an
        empty list in tests, where the host is used as is.
    :raises PostgreSQLHostNotAllowed: When the host can't be resolved, resolves to
        an address that isn't allowed, or is blocked.
    """

    validated_ips = []
    if not settings.TESTS:
        try:
            validated_ips = resolve_and_validate_hostname(
                host,
                allow_private=allow_private_address,
            )
        except ValueError:
            raise PostgreSQLHostNotAllowed()

    check_host_not_blocked(host, validated_ips)
    return validated_ips


class CursorWithDeadline:
    """
    A cursor whose queries and commit give up when the server doesn't answer in
    time. A server that stops answering ignores its own `statement_timeout`, so the
    client ends the wait by shutting down the connection's socket.
    """

    def __init__(self, connection, seconds_per_query=None, seconds_in_total=None):
        """
        :param seconds_per_query: How long each query and the commit may wait.
        :param seconds_in_total: How long all of them together may wait.
        """

        self._cursor = connection.cursor()
        self._socket = socket.socket(fileno=os.dup(connection.fileno()))
        self._lock = threading.Lock()
        self._timer = None
        self._went_silent = False
        self._seconds_per_query = seconds_per_query
        if seconds_in_total is not None:
            self._start_timer(seconds_in_total)

    def execute(self, *args, **kwargs):
        return self.run_before_deadline(self._cursor.execute, *args, **kwargs)

    def commit(self):
        return self.run_before_deadline(self._cursor.connection.commit)

    def run_before_deadline(self, call, *args, **kwargs):
        if self._seconds_per_query:
            self._start_timer(task_timeout(self._seconds_per_query))
        try:
            return call(*args, **kwargs)
        except psycopg.Error:
            if self._went_silent:
                task_checkpoint()
                logger.warning("PostgreSQL server did not answer in time")
                raise PostgreSQLServerSilent()
            raise
        finally:
            if self._seconds_per_query:
                with self._lock:
                    self._timer.cancel()
                    self._timer = None

    def close(self):
        with self._lock:
            if self._timer:
                self._timer.cancel()
            self._socket.close()
        self._cursor.close()

    def __getattr__(self, name):
        return getattr(self._cursor, name)

    def _start_timer(self, seconds):
        self._timer = threading.Timer(seconds, self._end_connection)
        self._timer.daemon = True
        self._timer.start()

    def _end_connection(self):
        with self._lock:
            ended_call = threading.current_thread() is not self._timer
            if ended_call or self._socket.fileno() == -1:
                return
            self._went_silent = True
            with contextlib.suppress(OSError):
                self._socket.shutdown(socket.SHUT_RDWR)


@contextlib.contextmanager
def postgresql_cursor(
    config: PostgreSQLConnectionConfig,
    statement_timeout: int,
    seconds_per_query: Optional[float] = None,
    seconds_in_total: Optional[float] = None,
) -> Iterator[CursorWithDeadline]:
    """
    Opens a connection to the configured database and yields a cursor in a
    transaction whose statements time out after `statement_timeout` seconds. The
    caller commits if it writes; the connection is always closed afterwards.

    Errors raised by psycopg, also by the caller's queries, become a
    `PostgreSQLConnectionError` subclass with a message safe for the user.

    A server that stops answering raises `PostgreSQLServerSilent` once
    `seconds_per_query` or `seconds_in_total` have passed. In a Celery task, no wait
    lasts longer than the time the task has left.

    :param config: Where and how to connect.
    :param statement_timeout: The statement timeout in seconds.
    :param seconds_per_query: How long each query and the commit may wait for the
        server.
    :param seconds_in_total: How long all the queries together may wait for it.
    """

    validated_ips = validate_host(config.host, config.allow_private_address)

    cursor = None
    connection = None
    try:
        connect_kwargs = dict(
            dbname=config.database,
            user=config.username,
            password=config.password,
            port=config.port,
            sslmode=config.sslmode,
            connect_timeout=CONNECT_TIMEOUT,
        )

        if validated_ips:
            # Use libpq's ordered multi-address support: repeat the
            # hostname for each IP so TLS SNI works, and pin the actual
            # addresses via hostaddr. libpq tries them in order and stops
            # on the first successful connection (or auth error).
            connect_kwargs["host"] = ",".join([config.host] * len(validated_ips))
            connect_kwargs["hostaddr"] = ",".join(validated_ips)
        else:
            connect_kwargs["host"] = config.host

        connection = psycopg.connect(**connect_kwargs)

        if seconds_in_total:
            seconds_in_total = task_timeout(seconds_in_total)
        elif not seconds_per_query and (deadline := task_checkpoint()) is not None:
            seconds_in_total = deadline - time.monotonic()
        cursor = CursorWithDeadline(connection, seconds_per_query, seconds_in_total)
        cursor.execute(
            "SELECT set_config('statement_timeout', %s, true)",
            [str(statement_timeout * 1000)],
        )
        check_not_own_server(cursor)
        yield cursor
    except psycopg.errors.QueryCanceled:
        logger.warning("PostgreSQL statement timeout", exc_info=True)
        raise PostgreSQLStatementTimeout()
    except psycopg.OperationalError:
        logger.warning("PostgreSQL connection error", exc_info=True)
        raise PostgreSQLConnectionFailed()
    except psycopg.Error as e:
        logger.warning("PostgreSQL query error", exc_info=True)
        diag = getattr(e, "diag", None)
        raise PostgreSQLQueryError(detail=getattr(diag, "message_primary", None) or "")
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()
