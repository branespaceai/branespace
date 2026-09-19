"""Validation primitives for the test-only Memory Gate A database proof."""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Callable
from types import MappingProxyType
from typing import Any, Literal, Protocol

from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    PLUGIN_MIGRATION_TABLE,
)

MEMORY_GATE_A_DATABASE_UNAVAILABLE_REASON = "memory proof database unavailable."

MEMORY_GATE_A_READ_MODE = "read"
MEMORY_GATE_A_WRITE_MODE = "write"
MemoryGateADatabaseMode = Literal["read", "write"]

MEMORY_GATE_A_FAULT_AFTER_OPEN = "after_open"
MEMORY_GATE_A_FAULT_AFTER_BEGIN = "after_begin"
MEMORY_GATE_A_FAULT_AFTER_WORK = "after_work"
MEMORY_GATE_A_FAULT_BEFORE_READ_END = "before_read_end"
MEMORY_GATE_A_FAULT_AFTER_READ_END = "after_read_end"
MEMORY_GATE_A_FAULT_BEFORE_ROLLBACK = "before_rollback"
MEMORY_GATE_A_FAULT_AFTER_ROLLBACK = "after_rollback"
MEMORY_GATE_A_FAULT_BEFORE_COMMIT = "before_commit"
MEMORY_GATE_A_FAULT_AFTER_COMMIT = "after_commit"

_DATABASE_BUSY_TIMEOUT_MS = 250
_MAX_STATEMENTS = 8
_MAX_SQL_BYTES = 4_096
_MAX_PARAMETERS = 24
_MAX_PARAMETER_BYTES = 128 * 1024
_MAX_RESULT_CELLS = 64
_MAX_RESULT_BYTES = 128 * 1024
_MAX_INERT_DEPTH = 8
_MAX_INERT_ITEMS = 128
_MAX_INERT_BYTES = 128 * 1024
_MAX_TOTAL_CHANGES = 32
_MAX_DATABASE_GROWTH_BYTES = 1024 * 1024
_MAX_ELAPSED_SECONDS = 5.0
_PROGRESS_HANDLER_OPCODE_INTERVAL = 100
_MAX_PROGRESS_HANDLER_CALLS = 5_000

_MAPPING_PROXY_TYPE = type(MappingProxyType({}))
_SQLITE_SCALAR_TYPES = frozenset((type(None), int, float, str, bytes))
_HEX_DIGITS = frozenset("0123456789abcdef")
_TERMINAL_STATES = frozenset(
    (
        "known_read",
        "known_committed",
        "known_replay",
        "failed",
        "outcome_unknown",
    )
)


class MemoryGateADatabaseUnavailable(RuntimeError):
    """Sanitized denial returned to the selected proof provider."""


class _KnownDatabaseFailure(RuntimeError):
    """Internal marker for a failure with no uncertain write outcome."""


class _DatabaseOutcomeUnknown(RuntimeError):
    """Internal marker for a private write whose outcome cannot be asserted."""


class MemoryGateADatabaseFaultHook(Protocol):
    """Host-owned fault injection; the provider never receives this hook."""

    def __call__(self, stage: str) -> None: ...


def _configure_connection_limits(connection: sqlite3.Connection) -> None:
    limits = (
        (sqlite3.SQLITE_LIMIT_LENGTH, _MAX_PARAMETER_BYTES + _MAX_RESULT_BYTES),
        (sqlite3.SQLITE_LIMIT_SQL_LENGTH, _MAX_SQL_BYTES),
        (sqlite3.SQLITE_LIMIT_COLUMN, _MAX_RESULT_CELLS),
        (sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 32),
        (sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 4),
        (sqlite3.SQLITE_LIMIT_VDBE_OP, 200_000),
        (sqlite3.SQLITE_LIMIT_FUNCTION_ARG, 8),
        (sqlite3.SQLITE_LIMIT_ATTACHED, 0),
        (sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, 256),
        (sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, _MAX_PARAMETERS),
        (sqlite3.SQLITE_LIMIT_TRIGGER_DEPTH, 0),
        (sqlite3.SQLITE_LIMIT_WORKER_THREADS, 0),
    )
    for category, limit in limits:
        connection.setlimit(category, limit)


def _validate_one_statement(sql: str, *, expected_keyword: str) -> int:
    if type(sql) is not str:
        raise _KnownDatabaseFailure
    if not sql or sql != sql.strip() or "\x00" in sql:
        raise _KnownDatabaseFailure
    encoded_length = len(sql.encode("utf-8"))
    if encoded_length > _MAX_SQL_BYTES:
        raise _KnownDatabaseFailure
    statements = []
    buffer = []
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


def _snapshot_inert(value: Any) -> Any:
    counters = {"items": 0, "bytes": 0}
    return _snapshot_inert_value(value, depth=0, active=set(), counters=counters)


def _snapshot_inert_value(
    value: Any,
    *,
    depth: int,
    active: set[int],
    counters: dict[str, int],
) -> Any:
    if depth > _MAX_INERT_DEPTH:
        raise _KnownDatabaseFailure
    value_type = type(value)
    if value is None or value_type is bool:
        return value
    if value_type in {int, float, str, bytes}:
        snapshot, byte_count = _snapshot_sqlite_scalar(value)
        counters["bytes"] += byte_count
        if counters["bytes"] > _MAX_INERT_BYTES:
            raise _KnownDatabaseFailure
        return snapshot
    if value_type not in {dict, list, tuple}:
        raise _KnownDatabaseFailure
    value_id = id(value)
    if value_id in active:
        raise _KnownDatabaseFailure
    active.add(value_id)
    try:
        if value_type is dict:
            frozen: dict[str, Any] = {}
            for key, nested in dict.items(value):
                if type(key) is not str or key in frozen:
                    raise _KnownDatabaseFailure
                counters["items"] += 1
                counters["bytes"] += len(key.encode("utf-8"))
                if counters["items"] > _MAX_INERT_ITEMS or counters["bytes"] > _MAX_INERT_BYTES:
                    raise _KnownDatabaseFailure
                frozen[key] = _snapshot_inert_value(
                    nested,
                    depth=depth + 1,
                    active=active,
                    counters=counters,
                )
            return MappingProxyType(frozen)
        iterator = list.__iter__(value) if value_type is list else tuple.__iter__(value)
        frozen_values = []
        for nested in iterator:
            counters["items"] += 1
            if counters["items"] > _MAX_INERT_ITEMS:
                raise _KnownDatabaseFailure
            frozen_values.append(
                _snapshot_inert_value(
                    nested,
                    depth=depth + 1,
                    active=active,
                    counters=counters,
                )
            )
        return tuple(frozen_values)
    finally:
        active.remove(value_id)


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


def _call_fault(hook: MemoryGateADatabaseFaultHook | None, stage: str) -> None:
    if hook is not None:
        hook(stage)


def _required_text(name: str, value: Any) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(f"{name} must be a non-empty canonical string.")
    return value


def _required_sha256(name: str, value: Any) -> str:
    digest = _required_text(name, value)
    if (
        len(digest) != 71
        or not digest.startswith("sha256:")
        or any(character not in _HEX_DIGITS for character in digest[7:])
    ):
        raise ValueError(f"{name} must be a canonical sha256 digest.")
    return digest


def _database_unavailable() -> MemoryGateADatabaseUnavailable:
    return MemoryGateADatabaseUnavailable(MEMORY_GATE_A_DATABASE_UNAVAILABLE_REASON)


def _revoked_database_work(_work: Callable[[Any], Any]) -> Any:
    raise _database_unavailable()


def _revoked_fetch_one(
    _sql: str,
    _parameters: tuple[Any, ...],
) -> tuple[Any, ...] | None:
    raise _database_unavailable()


def _revoked_execute(_sql: str, _parameters: tuple[Any, ...]) -> Any:
    raise _database_unavailable()
