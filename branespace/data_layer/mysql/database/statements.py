"""Bound values and short-lived MySQL cursors; no dialect translation."""

import heapq
import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from pymysql import Connection
from pymysql.cursors import DictCursor

Parameters = Mapping[str, Any] | Sequence[Any] | None


def _bindings(statement, parameters):
    if (
        parameters is not None
        and not isinstance(parameters, Mapping)
        and re.search(r"%\([0-9]+\)s", statement)
    ):
        return numbered_bindings(parameters)
    return parameters


def numbered_bindings(values):
    return {str(index): value for index, value in enumerate(values, 1)}


def execute(connection: Connection, statement: str, parameters: Parameters = None) -> int:
    with connection.cursor() as cursor:
        cursor.execute(statement, _bindings(statement, parameters))
        if cursor.description is not None:
            raise ValueError("A row-producing MySQL statement requires a reader.")
        return cursor.rowcount


def execute_many(connection: Connection, statement: str, parameter_rows) -> int:
    values = tuple(_bindings(statement, parameters) for parameters in parameter_rows)
    if not values:
        return 0
    with connection.cursor() as cursor:
        cursor.executemany(statement, values)
        return cursor.rowcount


def row(connection: Connection, statement: str, parameters: Parameters = None) -> dict | None:
    with connection.cursor(DictCursor) as cursor:
        cursor.execute(statement, _bindings(statement, parameters))
        return cursor.fetchone()


def rows(connection: Connection, statement: str, parameters: Parameters = None) -> tuple[dict, ...]:
    with connection.cursor(DictCursor) as cursor:
        cursor.execute(statement, _bindings(statement, parameters))
        return tuple(cursor.fetchall())


def iter_rows(
    connection: Connection, statement: str, parameters: Parameters = None
) -> Iterator[dict]:
    # Buffered cursors permit participating reads on this same connection.
    # Streaming cursors require a separate ownership contract before adoption.
    with connection.cursor(DictCursor) as cursor:
        cursor.execute(statement, _bindings(statement, parameters))
        # Let the context own cleanup. Delegated `yield from` forwards close()
        # to the cursor before __exit__, invalidating its still-active facade.
        for record in cursor:  # noqa: UP028 -- generator close must not delegate to the cursor.
            yield record


def ordered_text_keys(connection, statement, parameters, *, key, limit):
    # MySQL sorts LONGTEXT only up to max_sort_length. Order complete keys for
    # interfaces with unrestricted text, retaining bounded candidate count.
    with connection.cursor(DictCursor) as cursor:
        cursor.execute(statement, _bindings(statement, parameters))
        return tuple(
            sorted(cursor, key=key) if limit is None else heapq.nsmallest(limit, cursor, key=key)
        )
