"""
Lets Kuma write the PostgreSQL query of an object running one, e.g. a builder data
source or an automation node, from a request in the user's words, from the "Write
SQL with Kuma" link of its form. Only the structure of the tables is shared with
the model. The query is checked against the database before it's returned, and the
editor applies it, so it can be undone.
"""

from .handler import (
    run_postgresql_query_ideas_request,
    run_postgresql_query_request,
)

__all__ = [
    "run_postgresql_query_ideas_request",
    "run_postgresql_query_request",
]
