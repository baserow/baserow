# A PostgreSQL query data source returns at most this many rows at once, and this
# many when the element showing them doesn't ask for a number.
POSTGRESQL_QUERY_DEFAULT_RESULT_LIMIT = 20
POSTGRESQL_QUERY_MAX_RESULT_LIMIT = 100

# Seconds a PostgreSQL query data source may run, beyond the connect timeout.
POSTGRESQL_QUERY_STATEMENT_TIMEOUT = 10

# The most tables described for a query to be written from: the table and the
# tables its foreign keys point to.
POSTGRESQL_QUERY_MAX_DESCRIBED_TABLES = 5
