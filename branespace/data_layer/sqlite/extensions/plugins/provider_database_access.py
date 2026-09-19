"""Bounded provider-facing access to a plugin-owned SQLite database."""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Callable
from contextlib import suppress
from enum import StrEnum
from typing import Any, Protocol

from branespace.data_layer.sqlite.extensions.plugins.migrations import PLUGIN_MIGRATION_TABLE

MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON = "memory provider database unavailable."

_MAX_STATEMENTS = 32
_MAX_MAINTENANCE_STATEMENTS = 512
_MAX_SQL_BYTES = 16_384
_MAX_PARAMETERS = 128
_MAX_PARAMETER_BYTES = 1_048_576
_MAX_FETCH_ROWS = 256
_MAX_RESULT_CELLS = 4_096
_MAX_RESULT_BYTES = 1_048_576
_MAX_TOTAL_CHANGES = 4_096
_MAX_MAINTENANCE_TOTAL_CHANGES = 65_536
_MAX_EXECUTE_MANY_ITEMS = 512
_PROGRESS_HANDLER_OPCODE_INTERVAL = 100
_MAX_PROGRESS_HANDLER_CALLS = 100_000

_SQLITE_SCALAR_TYPES = frozenset((type(None), int, float, str, bytes))
_WRITE_KEYWORDS = frozenset(("DELETE", "INSERT", "UPDATE"))


class MemoryProviderDatabaseUnavailable(RuntimeError):
    """Fixed, sanitized error visible at the provider-facing boundary."""


class _KnownDatabaseFailure(RuntimeError):
    """Internal failure for which no provider write committed."""


class _DatabaseAccessMode(StrEnum):
    """Storage-private modes shared by bounded plugin database controllers."""

    READ = "read"
    WRITE = "write"
    MAINTENANCE = "maintenance"


class _DatabaseTransactionContext(Protocol):
    def _progress(self) -> int: ...

    def _request_stop(self) -> None: ...

    def _require_live(self) -> None: ...


class _ReadDatabaseFacade:
    __slots__ = ("__active", "__fetch_all", "__fetch_one", "__poison")

    def __init__(
        self,
        *,
        fetch_one: Callable[[str, tuple[Any, ...]], tuple[Any, ...] | None],
        fetch_all: Callable[[str, tuple[Any, ...]], tuple[tuple[Any, ...], ...]],
        poison: Callable[[], None],
    ) -> None:
        self.__active = True
        self.__fetch_one = fetch_one
        self.__fetch_all = fetch_all
        self.__poison = poison

    def fetch_one(
        self,
        sql: str,
        parameters: tuple[Any, ...] = (),
    ) -> tuple[Any, ...] | None:
        try:
            if not self.__active:
                raise _KnownDatabaseFailure
            result = self.__fetch_one(sql, parameters)
        except Exception:
            self.__poison()
        else:
            return result
        raise _database_unavailable() from None

    def fetch_all(
        self,
        sql: str,
        parameters: tuple[Any, ...] = (),
    ) -> tuple[tuple[Any, ...], ...]:
        try:
            if not self.__active:
                raise _KnownDatabaseFailure
            result = self.__fetch_all(sql, parameters)
        except Exception:
            self.__poison()
        else:
            return result
        raise _database_unavailable() from None

    def _revoke(self) -> None:
        self.__active = False
        self.__fetch_one = _revoked_fetch_one
        self.__fetch_all = _revoked_fetch_all

    def __repr__(self) -> str:
        return "<revocable memory provider database read session>"


class _WriteDatabaseFacade(_ReadDatabaseFacade):
    __slots__ = ("__execute", "__poison_write")

    def __init__(
        self,
        *,
        fetch_one: Callable[[str, tuple[Any, ...]], tuple[Any, ...] | None],
        fetch_all: Callable[[str, tuple[Any, ...]], tuple[tuple[Any, ...], ...]],
        execute: Callable[[str, tuple[Any, ...]], int],
        poison: Callable[[], None],
    ) -> None:
        super().__init__(fetch_one=fetch_one, fetch_all=fetch_all, poison=poison)
        self.__execute = execute
        self.__poison_write = poison

    def execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> int:
        try:
            result = self.__execute(sql, parameters)
        except Exception:
            self.__poison_write()
        else:
            return result
        raise _database_unavailable() from None

    def _revoke(self) -> None:
        super()._revoke()
        self.__execute = _revoked_execute

    def __repr__(self) -> str:
        return "<revocable memory provider database write session>"


class _MaintenanceDatabaseFacade(_WriteDatabaseFacade):
    __slots__ = ("__execute_many", "__poison_maintenance")

    def __init__(
        self,
        *,
        fetch_one: Callable[[str, tuple[Any, ...]], tuple[Any, ...] | None],
        fetch_all: Callable[[str, tuple[Any, ...]], tuple[tuple[Any, ...], ...]],
        execute: Callable[[str, tuple[Any, ...]], int],
        execute_many: Callable[[str, tuple[tuple[Any, ...], ...]], int],
        poison: Callable[[], None],
    ) -> None:
        super().__init__(
            fetch_one=fetch_one,
            fetch_all=fetch_all,
            execute=execute,
            poison=poison,
        )
        self.__execute_many = execute_many
        self.__poison_maintenance = poison

    def execute_many(
        self,
        sql: str,
        parameter_sets: tuple[tuple[Any, ...], ...],
    ) -> int:
        try:
            result = self.__execute_many(sql, parameter_sets)
        except Exception:
            self.__poison_maintenance()
        else:
            return result
        raise _database_unavailable() from None

    def _revoke(self) -> None:
        super()._revoke()
        self.__execute_many = _revoked_execute_many

    def __repr__(self) -> str:
        return "<revocable memory provider database maintenance session>"


class _DatabaseTransactionAccess:
    __slots__ = (
        "_connection",
        "_context",
        "_current_operation",
        "_deadline_progress_calls",
        "_mode",
        "_parameter_bytes",
        "_result_bytes",
        "_result_cells",
        "_sql_bytes",
        "_start_total_changes",
        "_statement_count",
    )

    def __init__(
        self,
        *,
        connection: sqlite3.Connection,
        context: _DatabaseTransactionContext,
        mode: _DatabaseAccessMode,
    ) -> None:
        if type(mode) is not _DatabaseAccessMode:
            raise _KnownDatabaseFailure
        self._connection = connection
        self._context = context
        self._current_operation: str | None = None
        self._deadline_progress_calls = 0
        self._mode = mode
        self._parameter_bytes = 0
        self._result_bytes = 0
        self._result_cells = 0
        self._sql_bytes = 0
        self._start_total_changes = connection.total_changes
        self._statement_count = 0

    def fetch_one(
        self,
        sql: str,
        parameters: tuple[Any, ...],
    ) -> tuple[Any, ...] | None:
        self._begin_statement("fetch", sql, parameters, expected_keyword="SELECT")
        cursor: sqlite3.Cursor | None = None
        try:
            cursor = self._connection.execute(sql, parameters)
            rows = cursor.fetchmany(2)
            if len(rows) > 1:
                raise _KnownDatabaseFailure
            result = None if not rows else self._snapshot_row(rows[0])
            self.require_live()
            return result
        except Exception as exc:
            if isinstance(exc, _KnownDatabaseFailure):
                raise
            raise _KnownDatabaseFailure from exc
        finally:
            if cursor is not None:
                with suppress(sqlite3.Error):
                    cursor.close()
            self._end_statement()

    def fetch_all(
        self,
        sql: str,
        parameters: tuple[Any, ...],
    ) -> tuple[tuple[Any, ...], ...]:
        self._begin_statement("fetch", sql, parameters, expected_keyword="SELECT")
        cursor: sqlite3.Cursor | None = None
        try:
            cursor = self._connection.execute(sql, parameters)
            rows = cursor.fetchmany(_MAX_FETCH_ROWS + 1)
            if len(rows) > _MAX_FETCH_ROWS:
                raise _KnownDatabaseFailure
            result = tuple(self._snapshot_row(row) for row in rows)
            self.require_live()
            return result
        except Exception as exc:
            if isinstance(exc, _KnownDatabaseFailure):
                raise
            raise _KnownDatabaseFailure from exc
        finally:
            if cursor is not None:
                with suppress(sqlite3.Error):
                    cursor.close()
            self._end_statement()

    def execute(self, sql: str, parameters: tuple[Any, ...]) -> int:
        if self._mode is _DatabaseAccessMode.READ:
            raise _KnownDatabaseFailure
        keyword = _first_sql_keyword(sql)
        if keyword not in _WRITE_KEYWORDS:
            raise _KnownDatabaseFailure
        self._begin_statement("execute", sql, parameters, expected_keyword=keyword)
        cursor: sqlite3.Cursor | None = None
        try:
            before_changes = self._connection.total_changes
            cursor = self._connection.execute(sql, parameters)
            row_count = self._validate_write_cursor(cursor, before_changes=before_changes)
            self.require_live()
            return row_count
        except Exception as exc:
            if isinstance(exc, _KnownDatabaseFailure):
                raise
            raise _KnownDatabaseFailure from exc
        finally:
            if cursor is not None:
                with suppress(sqlite3.Error):
                    cursor.close()
            self._end_statement()

    def execute_many(
        self,
        sql: str,
        parameter_sets: tuple[tuple[Any, ...], ...],
    ) -> int:
        if self._mode is not _DatabaseAccessMode.MAINTENANCE:
            raise _KnownDatabaseFailure
        if (
            type(parameter_sets) is not tuple
            or not 1 <= len(parameter_sets) <= _MAX_EXECUTE_MANY_ITEMS
        ):
            raise _KnownDatabaseFailure
        keyword = _first_sql_keyword(sql)
        if keyword not in _WRITE_KEYWORDS:
            raise _KnownDatabaseFailure
        parameter_bytes = sum(_validate_parameters(item) for item in parameter_sets)
        self._begin_statement(
            "execute_many",
            sql,
            (),
            expected_keyword=keyword,
            execution_count=len(parameter_sets),
            parameter_bytes=parameter_bytes,
        )
        cursor: sqlite3.Cursor | None = None
        try:
            before_changes = self._connection.total_changes
            cursor = self._connection.executemany(sql, parameter_sets)
            row_count = self._validate_write_cursor(cursor, before_changes=before_changes)
            self.require_live()
            return row_count
        except Exception as exc:
            if isinstance(exc, _KnownDatabaseFailure):
                raise
            raise _KnownDatabaseFailure from exc
        finally:
            if cursor is not None:
                with suppress(sqlite3.Error):
                    cursor.close()
            self._end_statement()

    def authorizer(
        self,
        action_code: int,
        arg1: str | None,
        arg2: str | None,
        database_name: str | None,
        source_name: str | None,
    ) -> int:
        try:
            operation = self._current_operation
            if operation not in {"fetch", "execute", "execute_many"} or source_name is not None:
                return sqlite3.SQLITE_DENY
            if action_code == sqlite3.SQLITE_SELECT:
                return sqlite3.SQLITE_OK
            if action_code == sqlite3.SQLITE_FUNCTION:
                function_name = (arg1 or arg2 or "").casefold()
                return (
                    sqlite3.SQLITE_DENY if function_name == "load_extension" else sqlite3.SQLITE_OK
                )
            if action_code == sqlite3.SQLITE_READ:
                return (
                    sqlite3.SQLITE_OK
                    if database_name == "main" and _provider_table_name_allowed(arg1)
                    else sqlite3.SQLITE_DENY
                )
            if (
                operation in {"execute", "execute_many"}
                and self._mode is not _DatabaseAccessMode.READ
                and action_code
                in {sqlite3.SQLITE_DELETE, sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE}
                and database_name == "main"
                and _provider_table_name_allowed(arg1)
            ):
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY
        except BaseException:
            return sqlite3.SQLITE_DENY

    def progress(self) -> int:
        self._deadline_progress_calls += 1
        if self._deadline_progress_calls > _MAX_PROGRESS_HANDLER_CALLS:
            self._context._request_stop()
            return 1
        return self._context._progress()

    def require_live(self) -> None:
        self._context._require_live()
        total_changes = self._connection.total_changes - self._start_total_changes
        if total_changes < 0 or total_changes > self._max_total_changes:
            raise _KnownDatabaseFailure

    @property
    def _max_total_changes(self) -> int:
        return (
            _MAX_MAINTENANCE_TOTAL_CHANGES
            if self._mode is _DatabaseAccessMode.MAINTENANCE
            else _MAX_TOTAL_CHANGES
        )

    def _begin_statement(
        self,
        operation: str,
        sql: str,
        parameters: tuple[Any, ...],
        *,
        expected_keyword: str,
        execution_count: int = 1,
        parameter_bytes: int | None = None,
    ) -> None:
        self.require_live()
        if self._current_operation is not None:
            raise _KnownDatabaseFailure
        statement_bytes = _validate_one_statement(sql, expected_keyword=expected_keyword)
        if parameter_bytes is None:
            parameter_bytes = _validate_parameters(parameters)
        self._statement_count += execution_count
        self._sql_bytes += statement_bytes
        self._parameter_bytes += parameter_bytes
        max_statements = (
            _MAX_MAINTENANCE_STATEMENTS
            if self._mode is _DatabaseAccessMode.MAINTENANCE
            else _MAX_STATEMENTS
        )
        if (
            self._statement_count > max_statements
            or self._sql_bytes > _MAX_SQL_BYTES
            or self._parameter_bytes > _MAX_PARAMETER_BYTES
        ):
            raise _KnownDatabaseFailure
        self._current_operation = operation

    def _end_statement(self) -> None:
        self._current_operation = None

    def _snapshot_row(self, row: Any) -> tuple[Any, ...]:
        values = tuple(row)
        self._result_cells += len(values)
        if self._result_cells > _MAX_RESULT_CELLS:
            raise _KnownDatabaseFailure
        frozen = []
        for value in values:
            scalar, byte_count = _snapshot_sqlite_scalar(value)
            self._result_bytes += byte_count
            if self._result_bytes > _MAX_RESULT_BYTES:
                raise _KnownDatabaseFailure
            frozen.append(scalar)
        return tuple(frozen)

    def _validate_write_cursor(
        self,
        cursor: sqlite3.Cursor,
        *,
        before_changes: int,
    ) -> int:
        if cursor.description is not None or type(cursor.rowcount) is not int:
            raise _KnownDatabaseFailure
        changes = self._connection.total_changes - before_changes
        total_changes = self._connection.total_changes - self._start_total_changes
        if (
            cursor.rowcount < 0
            or cursor.rowcount > self._max_total_changes
            or changes < 0
            or changes > self._max_total_changes
            or total_changes < 0
            or total_changes > self._max_total_changes
        ):
            raise _KnownDatabaseFailure
        return cursor.rowcount


def _configure_connection_limits(connection: sqlite3.Connection) -> None:
    limits = (
        (sqlite3.SQLITE_LIMIT_LENGTH, _MAX_PARAMETER_BYTES + _MAX_RESULT_BYTES),
        (sqlite3.SQLITE_LIMIT_SQL_LENGTH, _MAX_SQL_BYTES),
        (sqlite3.SQLITE_LIMIT_COLUMN, _MAX_RESULT_CELLS),
        (sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 64),
        (sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 8),
        (sqlite3.SQLITE_LIMIT_VDBE_OP, 500_000),
        (sqlite3.SQLITE_LIMIT_FUNCTION_ARG, 32),
        (sqlite3.SQLITE_LIMIT_ATTACHED, 0),
        (sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, 1_024),
        (sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, _MAX_PARAMETERS),
        (sqlite3.SQLITE_LIMIT_TRIGGER_DEPTH, 0),
        (sqlite3.SQLITE_LIMIT_WORKER_THREADS, 0),
    )
    for category, limit in limits:
        connection.setlimit(category, limit)


def _validate_one_statement(sql: str, *, expected_keyword: str) -> int:
    if type(sql) is not str or not sql or sql != sql.strip() or "\x00" in sql:
        raise _KnownDatabaseFailure
    encoded_length = len(sql.encode("utf-8"))
    if encoded_length > _MAX_SQL_BYTES:
        raise _KnownDatabaseFailure
    statements: list[str] = []
    buffer: list[str] = []
    complete_sql = sql if sqlite3.complete_statement(sql) else sql + ";"
    for character in complete_sql:
        buffer.append(character)
        candidate = "".join(buffer).strip()
        if sqlite3.complete_statement(candidate):
            statements.append(candidate)
            buffer.clear()
    if "".join(buffer).strip() or len(statements) != 1:
        raise _KnownDatabaseFailure
    if _first_sql_keyword(statements[0]) != expected_keyword:
        raise _KnownDatabaseFailure
    return encoded_length


def _first_sql_keyword(statement: str) -> str:
    text = statement.lstrip()
    while text:
        if text.startswith("--"):
            newline = text.find("\n")
            if newline < 0:
                return ""
            text = text[newline + 1 :].lstrip()
            continue
        if text.startswith("/*"):
            comment_end = text.find("*/")
            if comment_end < 0:
                return ""
            text = text[comment_end + 2 :].lstrip()
            continue
        break
    keyword = []
    for character in text:
        if not (character.isascii() and (character.isalpha() or character == "_")):
            break
        keyword.append(character)
    return "".join(keyword).upper()


def _validate_parameters(parameters: tuple[Any, ...]) -> int:
    if type(parameters) is not tuple or len(parameters) > _MAX_PARAMETERS:
        raise _KnownDatabaseFailure
    total_bytes = 0
    for value in parameters:
        _snapshot, byte_count = _snapshot_sqlite_scalar(value)
        total_bytes += byte_count
        if total_bytes > _MAX_PARAMETER_BYTES:
            raise _KnownDatabaseFailure
    return total_bytes


def _snapshot_sqlite_scalar(value: Any) -> tuple[Any, int]:
    value_type = type(value)
    if value_type not in _SQLITE_SCALAR_TYPES or value_type is bool:
        raise _KnownDatabaseFailure
    if value is None:
        return None, 0
    if value_type is int:
        if not -(2**63) <= value <= 2**63 - 1:
            raise _KnownDatabaseFailure
        return value, 8
    if value_type is float:
        if not math.isfinite(value):
            raise _KnownDatabaseFailure
        return value, 8
    if value_type is str:
        snapshot = str.__str__(value)
        return snapshot, len(snapshot.encode("utf-8"))
    snapshot = bytes(value)
    return snapshot, len(snapshot)


def _provider_table_name_allowed(value: str | None) -> bool:
    if type(value) is not str or not value:
        return False
    normalized = value.casefold()
    return not (
        normalized == PLUGIN_MIGRATION_TABLE.casefold()
        or normalized.startswith("sqlite_")
        or normalized.startswith("pragma_")
    )


def _pragma_integer(connection: sqlite3.Connection, name: str) -> int:
    row = connection.execute(f"PRAGMA {name}").fetchone()
    if row is None or type(row[0]) is not int or row[0] < 0:
        raise _KnownDatabaseFailure
    return row[0]


def _database_unavailable() -> MemoryProviderDatabaseUnavailable:
    return MemoryProviderDatabaseUnavailable(MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON)


def _revoked_fetch_one(
    _sql: str,
    _parameters: tuple[Any, ...],
) -> tuple[Any, ...] | None:
    raise _database_unavailable()


def _revoked_fetch_all(
    _sql: str,
    _parameters: tuple[Any, ...],
) -> tuple[tuple[Any, ...], ...]:
    raise _database_unavailable()


def _revoked_execute(_sql: str, _parameters: tuple[Any, ...]) -> int:
    raise _database_unavailable()


def _revoked_execute_many(
    _sql: str,
    _parameter_sets: tuple[tuple[Any, ...], ...],
) -> int:
    raise _database_unavailable()
