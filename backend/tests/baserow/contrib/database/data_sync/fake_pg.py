"""
A minimal PostgreSQL wire protocol server that can stop answering or report a row count
that differs from the rows it sends. It serves table `t(id int primary key, name text)`
on a free local port.

modes:
  hang_query   logs in, then never answers a query
  hang_select  answers the schema queries, never answers the fetch of the rows
  hang_insert, hang_commit  answers every other query, never answers that one
  drop_insert, drop_commit  answers every other query, closes the connection on that one
  reject_commit  answers a commit with a serialization failure
  lie_count    count(*) answers `count`, the select of the rows sends up to `rows` rows
"""

import random
import re
import socket
import struct
import threading

HANG_SECONDS = 60
ENCRYPTION_REQUEST_CODES = (80877103, 80877104)
PORTS_FITTING_A_SMALLINT = range(20000, 32768)


def message(kind, payload=b""):
    return kind + struct.pack("!I", len(payload) + 4) + payload


def text(value):
    return value.encode() + b"\0"


def row_description(columns):
    payload = struct.pack("!H", len(columns))
    for name, type_oid in columns:
        payload += text(name) + struct.pack("!IhIhih", 0, 0, type_oid, -1, -1, 0)
    return message(b"T", payload)


def data_row(values):
    payload = struct.pack("!H", len(values))
    for value in values:
        if value is None:
            payload += struct.pack("!i", -1)
        else:
            encoded = str(value).encode()
            payload += struct.pack("!i", len(encoded)) + encoded
    return message(b"D", payload)


def result(columns, rows, status):
    return (
        row_description(columns)
        + b"".join(data_row(row) for row in rows)
        + message(b"C", text(f"SELECT {len(rows)}"))
        + message(b"Z", status)
    )


def serialization_failure():
    fields = b"SERROR\0C40001\0Mcould not serialize access\0\0"
    return message(b"E", fields) + message(b"Z", b"I")


def receive(connection, size):
    data = b""
    while len(data) < size:
        chunk = connection.recv(size - len(data))
        if not chunk:
            raise ConnectionError
        data += chunk
    return data


def log_in(connection):
    while True:
        length = struct.unpack("!I", receive(connection, 4))[0]
        code = struct.unpack("!I", receive(connection, length - 4)[:4])[0]
        if code not in ENCRYPTION_REQUEST_CODES:
            break
        connection.sendall(b"N")
    answer = message(b"R", struct.pack("!I", 0))
    for key, value in [
        ("server_version", "14.9"),
        ("server_encoding", "UTF8"),
        ("client_encoding", "UTF8"),
        ("DateStyle", "ISO, MDY"),
        ("integer_datetimes", "on"),
        ("standard_conforming_strings", "on"),
        ("TimeZone", "UTC"),
    ]:
        answer += message(b"S", text(key) + text(value))
    connection.sendall(answer + message(b"Z", b"I"))


def listen():
    for port in random.sample(PORTS_FITTING_A_SMALLINT, 100):
        listener = socket.socket()
        try:
            listener.bind(("127.0.0.1", port))
        except OSError:
            listener.close()
            continue
        listener.listen(16)
        return listener
    raise RuntimeError("no free port")


class FakePostgreSQLServer:
    def __init__(self, mode, rows=1, count=1):
        self.mode = mode
        self.rows = rows
        self.count = count
        self.rows_sent = 0
        self.cursor_rows = []
        self.stopped = threading.Event()
        self.listener = listen()
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    @property
    def source(self):
        return {
            "postgresql_host": "127.0.0.1",
            "postgresql_username": "user",
            "postgresql_password": "password",
            "postgresql_port": self.port,
            "postgresql_database": "database",
            "postgresql_schema": "public",
            "postgresql_table": "t",
            "postgresql_sslmode": "disable",
        }

    def stop(self):
        self.stopped.set()
        self.listener.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop()

    def _accept(self):
        while True:
            try:
                connection, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(
                target=self._handle, args=(connection,), daemon=True
            ).start()

    def _handle(self, connection):
        try:
            self._serve(connection)
        except OSError:
            pass
        finally:
            connection.close()

    def _serve(self, connection):
        log_in(connection)
        status = b"I"
        while True:
            kind = receive(connection, 1)
            length = struct.unpack("!I", receive(connection, 4))[0]
            body = receive(connection, length - 4)
            if kind == b"X":
                return
            query = body.rstrip(b"\0").decode().strip().lower()
            reply = None if self.mode == "hang_query" else self._answer(query, status)
            if reply is None:
                if not self.mode.startswith("drop_"):
                    self.stopped.wait(HANG_SECONDS)
                return
            status = reply[-1:]
            connection.sendall(reply)

    def _answer(self, query, status):
        if query.startswith("begin"):
            return message(b"C", text("BEGIN")) + message(b"Z", b"T")
        action, _, statement = self.mode.partition("_")
        if statement in ("insert", "commit") and query.startswith(statement):
            return serialization_failure() if action == "reject" else None
        if query.startswith(("rollback", "commit")):
            return message(b"C", text(query.split()[0].upper())) + message(b"Z", b"I")
        if query.startswith("insert"):
            return result([("id", 23)], [[101]], status)
        if "set_config" in query:
            return result([("set_config", 25)], [["0"]], status)
        if "information_schema.tables" in query:
            return result([("exists", 16)], [["t"]], status)
        if "pg_index" in query or "table_constraints" in query:
            return result([("attname", 19)], [["id"]], status)
        if "information_schema.columns" in query:
            columns = [("column_name", 19), ("data_type", 25), ("numeric_scale", 23)]
            rows = [["id", "integer", "0"], ["name", "text", None]]
            return result(columns, rows, status)
        if "count(*)" in query:
            return result([("count", 20)], [[self.count]], status)
        if query.startswith("declare"):
            limit = re.search(r" limit (\d+)$", query)
            rows = [[i, f"row {i}"] for i in range(1, self.rows + 1)]
            self.cursor_rows = rows[: int(limit[1])] if limit else rows
            return message(b"C", text("DECLARE CURSOR")) + message(b"Z", status)
        if query.startswith("fetch"):
            if self.mode == "hang_select":
                return None
            size = int(re.search(r"fetch forward (\d+)", query)[1])
            rows, self.cursor_rows = self.cursor_rows[:size], self.cursor_rows[size:]
            self.rows_sent += len(rows)
            return result([("id", 23), ("name", 25)], rows, status)
        return message(b"C", text("SELECT 0")) + message(b"Z", status)
