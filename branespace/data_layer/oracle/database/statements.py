"""Short-lived native cursors; SQL and bind names remain Oracle-owned."""

from __future__ import annotations

import heapq
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import closing
from typing import Any

from oracledb import DB_TYPE_CLOB, DB_TYPE_LONG, Connection


def _raw_json_text(cursor, metadata):
    # IS JSON normally asks python-oracledb to decode eagerly. Preserve the
    # original text for Core's duplicate-key, finite-number and depth checks.
    # A cached CLOB definition can become LONG after an earlier empty fetch.
    # Both native text representations must bypass eager JSON conversion.
    if metadata.is_json and metadata.type_code in (DB_TYPE_CLOB, DB_TYPE_LONG):
        return cursor.var(DB_TYPE_LONG, arraysize=cursor.arraysize)


def rows(
    connection: Connection,
    statement: str,
    parameters: Mapping[str, Any] | Sequence[Any] | None = None,
    *,
    clob_parameters: tuple[str, ...] = (),
) -> tuple[dict[str, Any], ...]:
    with connection.cursor() as cursor:
        cursor.prefetchrows = 17
        cursor.outputtypehandler = _raw_json_text
        cursor.execute(
            statement, _read_parameters(connection, parameters, clob_parameters), fetch_lobs=False
        )
        names = tuple(column.name.lower() for column in cursor.description)
        # This API already materializes the complete result. Fetch it as one
        # native batch rather than crossing the driver/lease boundary per row.
        return tuple(dict(zip(names, values, strict=True)) for values in cursor.fetchall())


def row(
    connection: Connection,
    statement: str,
    parameters: Mapping[str, Any] | Sequence[Any] | None = None,
    *,
    clob_parameters: tuple[str, ...] = (),
) -> dict[str, Any] | None:
    with connection.cursor() as cursor:
        cursor.arraysize = 1
        cursor.outputtypehandler = _raw_json_text
        cursor.execute(
            statement, _read_parameters(connection, parameters, clob_parameters), fetch_lobs=False
        )
        values = cursor.fetchone()
        if values is None:
            return None
        return dict(
            zip((column.name.lower() for column in cursor.description), values, strict=True)
        )


def _read_parameters(connection, parameters, clob_parameters):
    if not clob_parameters:
        return parameters
    # Short nonempty text fits a value bind without creating a locator that
    # retires the connection lease. Keep empty CLOB distinct from Oracle's NULL
    # empty VARCHAR2. Long SELECT inputs still require temporary LOB locators;
    # LOB.close() is not a temporary-LOB free operation.
    result = dict(parameters) if isinstance(parameters, Mapping) else list(parameters)
    for name in clob_parameters:
        key = name if isinstance(result, dict) else int(name) - 1
        value = result[key]
        if value is None or (
            type(value) is str and 0 < len(value) <= 4000 and len(value.encode("utf-8")) <= 4000
        ):
            continue
        result[key] = connection.createlob(DB_TYPE_CLOB, value)
    return result


def dml_parameters(connection, parameters, clob_parameters):
    """SQL INSERT/UPDATE bind long text directly; preserve empty CLOBs."""
    if not clob_parameters:
        return parameters
    result = dict(parameters) if isinstance(parameters, Mapping) else list(parameters)
    for name in clob_parameters:
        key = name if isinstance(result, dict) else int(name) - 1
        value = result[key]
        # Unlike SQL expressions and PL/SQL inputs, DML value binds do not
        # require an explicit locator for long text. Empty VARCHAR2 is NULL,
        # so retain the existing locator/discard path for an empty CLOB.
        if value is None or type(value) is str and value:
            continue
        result[key] = connection.createlob(DB_TYPE_CLOB, value)
    return result


def execute(
    connection: Connection,
    statement: str,
    parameters: Mapping[str, Any] | Sequence[Any] | None = None,
    *,
    clob_parameters: tuple[str, ...] = (),
) -> int:
    with connection.cursor() as cursor:
        cursor.execute(statement, _read_parameters(connection, parameters, clob_parameters))
        return cursor.rowcount


def execute_returning(connection, statement, parameters, *, outputs):
    """Return generated columns from one native single-row DML, without rereading."""
    with connection.cursor() as cursor:
        variables = {name: cursor.var(value_type) for name, value_type in outputs}
        cursor.execute(statement, dict(parameters, **variables))
        result = {name: variable.getvalue() for name, variable in variables.items()}
        if cursor.rowcount != 1 or any(
            type(values) is not list or len(values) != 1 for values in result.values()
        ):
            raise ValueError("Oracle DML did not return exactly one row.")
        return {name: values[0] for name, values in result.items()}


def iter_rows(
    connection: Connection,
    statement: str,
    parameters: Mapping[str, Any] | Sequence[Any] | None = None,
    *,
    clob_parameters: tuple[str, ...] = (),
) -> Iterator[dict[str, Any]]:
    """Stream native rows; callers close this iterator even when consumption fails."""
    with connection.cursor() as cursor:
        cursor.outputtypehandler = _raw_json_text
        cursor.arraysize = 64
        cursor.prefetchrows = 17
        cursor.execute(
            statement, _read_parameters(connection, parameters, clob_parameters), fetch_lobs=False
        )
        names = tuple(column.name.lower() for column in cursor.description)
        # Keep the bounded stream, but cross the native lease once per batch.
        # Per-row __next__ repeated custody bookkeeping for every graph fact.
        while batch := cursor.fetchmany(64):
            for values in batch:
                yield dict(zip(names, values, strict=True))


def ordered_text_keys(
    connection: Connection,
    statement: str,
    parameters: Mapping[str, Any] | Sequence[Any] | None,
    *,
    key: Callable[[dict[str, Any]], str],
    limit: int | None,
    clob_parameters: tuple[str, ...] = (),
) -> tuple[dict[str, Any], ...]:
    # Oracle cannot ORDER BY an unbounded CLOB. Scan only the exact inventory's
    # keys, retain at most `limit` candidates, then let the owner fetch payloads.
    # Never substitute a truncated prefix or impose an extra interface length cap.
    with closing(iter_rows(connection, statement, parameters,
                           clob_parameters=clob_parameters)) as records:
        selected = (
            sorted(records, key=key) if limit is None else heapq.nsmallest(limit, records, key=key)
        )
    return tuple(selected)


def numbered_bindings(values):
    """Bind a positional sequence once per numeric name, including reused predicates."""
    return {str(index): value for index, value in enumerate(values, 1)}
