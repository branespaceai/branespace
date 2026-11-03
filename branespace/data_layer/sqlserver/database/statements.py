"""SQL Server native statements; named value bindings become ODBC parameters."""

import heapq
import re
from collections.abc import Mapping

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def identifier(value):
    if type(value) is not str or re.fullmatch(r"[a-z][a-z0-9_]{0,127}", value) is None:
        raise CoreStorageUnavailable("SQL Server recovery identifier is invalid.")
    return "[" + value + "]"


def _bind(statement, parameters, *, literal_nulls=False):
    if parameters is None:
        return statement, ()
    if not isinstance(parameters, Mapping):
        parameters = {str(i): value for i, value in enumerate(parameters, 1)}
    values = []

    # Match literals before placeholders. This changes binding notation only;
    # every statement and dialect-specific expression is owned by this adapter.
    def substitute(match):
        if match[1] is None:
            return match[0]
        value = parameters[match[1]]
        if literal_nulls and value is None:
            # NULL has no private content. Leaving it as an untyped ODBC
            # parameter makes each new cursor describe the whole statement
            # before execution. SQL supplies the same contextual target type.
            # Every non-null value remains a driver binding, never SQL text.
            return "NULL"
        values.append(value)
        return "?"

    sql = re.sub(r"'(?:[^']|'')*'|%\(([A-Za-z0-9_]+)\)s", substitute, statement)
    return sql, tuple(values)


def _qualified(connection, statement):
    # Qualify this adapter's native functions in the selected physical schema.
    # Values are bound afterward, so user content is never interpolated here.
    return re.sub(
        r"\'(?:[^\']|\'\')*\'|\[__core__\]",
        lambda match: (
            "[" + connection.destination.namespace + "]" if match[0] == "[__core__]" else match[0]
        ),
        statement,
    )


def _execute(connection, cursor, statement, parameters):
    sql, values = _bind(_qualified(connection, statement), parameters, literal_nulls=True)
    cursor.execute(sql, *values)
    return cursor


def _cursor(connection):
    from branespace.data_layer.sqlserver.database.connection import owned_cursor

    return owned_cursor(connection)


def execute(connection, statement, parameters=None):
    with _cursor(connection) as cursor:
        _execute(connection, cursor, statement, parameters)
        if cursor.description is not None:
            raise ValueError("SQL Server row-producing statements require a reader.")
        return cursor.rowcount


def execute_many(connection, statement, parameter_rows):
    statement = _qualified(connection, statement)
    bound = tuple(_bind(statement, parameters) for parameters in parameter_rows)
    if not bound:
        return 0
    sql = bound[0][0]
    if any(item[0] != sql for item in bound):
        raise ValueError("SQL Server batch statements must have identical bindings.")
    with _cursor(connection) as cursor:
        cursor.executemany(sql, [values for _, values in bound])
        return cursor.rowcount


def rows(connection, statement, parameters=None):
    with _cursor(connection) as cursor:
        _execute(connection, cursor, statement, parameters)
        while cursor.description is None:
            if not cursor.nextset():
                raise ValueError("SQL Server statement returned no rowset.")
        names = tuple(column[0].lower() for column in cursor.description)
        return tuple(dict(zip(names, value, strict=True)) for value in cursor)


def row(connection, statement, parameters=None):
    with _cursor(connection) as cursor:
        _execute(connection, cursor, statement, parameters)
        while cursor.description is None:
            if not cursor.nextset():
                raise ValueError("SQL Server statement returned no rowset.")
        value = cursor.fetchone()
        return (
            None
            if value is None
            else dict(zip((c[0].lower() for c in cursor.description), value, strict=True))
        )


def iter_rows(connection, statement, parameters=None):
    # Participating readers may issue another query during iteration. Retain the
    # already-read rows before releasing the one active native result set.
    yield from rows(connection, statement, parameters)


def ordered_text_keys(connection, statement, parameters, *, key, limit):
    records = rows(connection, statement, parameters)
    return tuple(
        sorted(records, key=key) if limit is None else heapq.nsmallest(limit, records, key=key)
    )


def numbered_bindings(values):
    return {str(index): value for index, value in enumerate(values, 1)}


def native_error_number(error):
    for message in reversed(error.args):
        if type(message) is str:
            numbers = re.findall(r"\(([0-9]+)\)", message)
            if numbers:
                return int(numbers[-1])
    return None
