"""SQLite custody for operation-scoped Memory provider database transactions.

This adapter is a hygiene membrane for trusted same-process provider code, not a
Python sandbox.  The host retains the database path, connection, authorizer, and
transaction lifecycle; a provider receives only a short-lived SQL facade.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import math
import sqlite3
import stat
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path, PurePosixPath
from threading import RLock, get_ident
from typing import Any, Protocol

from branespace.data_layer.sqlite.plugins.migrations import (
    PLUGIN_MIGRATION_TABLE,
    applied_plugin_migrations,
    plugin_database_path,
)
from branespace.kernel.domain.memory_active_generation_pins import (
    MemoryActiveGenerationPinDatabaseBinding,
    MemoryRevectorizationActiveGenerationPinDatabaseBinding,
    revalidate_memory_active_generation_pin_database_binding,
    revalidate_memory_revectorization_active_generation_pin_database_binding,
)
from branespace.kernel.domain.memory_operations import (
    MemoryProviderDatabaseBinding,
    MemoryProviderDatabaseMigration,
    MemoryProviderDatabaseMode,
    revalidate_memory_provider_database_binding,
)

MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON = "memory provider database unavailable."

MEMORY_PROVIDER_DATABASE_FAULT_AFTER_OPEN = "after_open"
MEMORY_PROVIDER_DATABASE_FAULT_AFTER_BEGIN = "after_begin"
MEMORY_PROVIDER_DATABASE_FAULT_AFTER_WORK = "after_work"
MEMORY_PROVIDER_DATABASE_FAULT_BEFORE_READ_END = "before_read_end"
MEMORY_PROVIDER_DATABASE_FAULT_AFTER_READ_END = "after_read_end"
MEMORY_PROVIDER_DATABASE_FAULT_BEFORE_ROLLBACK = "before_rollback"
MEMORY_PROVIDER_DATABASE_FAULT_AFTER_ROLLBACK = "after_rollback"
MEMORY_PROVIDER_DATABASE_FAULT_BEFORE_COMMIT = "before_commit"
MEMORY_PROVIDER_DATABASE_FAULT_AFTER_COMMIT = "after_commit"
MEMORY_PROVIDER_DATABASE_FAULT_BEFORE_READBACK = "before_readback"
MEMORY_PROVIDER_DATABASE_FAULT_AFTER_READBACK = "after_readback"

_DATABASE_BUSY_TIMEOUT_MS = 250
_DEFAULT_DEADLINE_SECONDS = 5.0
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
_MAX_DATABASE_GROWTH_BYTES = 8 * 1_048_576
_MAX_MAINTENANCE_DATABASE_GROWTH_BYTES = 64 * 1_048_576
_MAX_EXECUTE_MANY_ITEMS = 512
_PROGRESS_HANDLER_OPCODE_INTERVAL = 100
_MAX_PROGRESS_HANDLER_CALLS = 100_000

_SQLITE_SCALAR_TYPES = frozenset((type(None), int, float, str, bytes))
_WRITE_KEYWORDS = frozenset(("DELETE", "INSERT", "UPDATE"))

_MemoryActiveGenerationPinDatabaseBinding = (
    MemoryActiveGenerationPinDatabaseBinding
    | MemoryRevectorizationActiveGenerationPinDatabaseBinding
)


class MemoryProviderDatabaseUnavailable(RuntimeError):
    """Fixed, sanitized error visible at the provider-facing boundary."""


class MemoryProviderDatabaseFaultHook(Protocol):
    """Host-only deterministic fault hook; never pass it to provider code."""

    def __call__(self, stage: str) -> None: ...


class MemoryProviderDatabaseSessionOutcome(StrEnum):
    """Host-observed terminal truth for one database transaction."""

    KNOWN_READ = "known_read"
    KNOWN_COMMITTED = "known_committed"
    KNOWN_ROLLED_BACK = "known_rolled_back"
    OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True, slots=True)
class MemoryProviderDatabaseSessionSnapshot:
    ordinal: int
    mode: MemoryProviderDatabaseMode
    outcome: MemoryProviderDatabaseSessionOutcome


@dataclass(frozen=True, slots=True)
class MemoryProviderDatabaseControllerSnapshot:
    sessions: tuple[MemoryProviderDatabaseSessionSnapshot, ...]
    revoked: bool

    @property
    def outcome_unknown(self) -> bool:
        return any(
            session.outcome is MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN
            for session in self.sessions
        )


@dataclass(frozen=True, slots=True)
class _SQLiteDatabaseFileIdentity:
    device: int
    inode: int


@dataclass(frozen=True, slots=True)
class SQLiteMemoryProviderDatabaseBinding:
    """Host-only binding to one verified, already-existing plugin database."""

    operation_binding: MemoryProviderDatabaseBinding
    app_home: Path = field(repr=False)
    database_path: Path = field(repr=False)
    database_identity: _SQLiteDatabaseFileIdentity = field(repr=False)
    seal_digest: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class SQLiteMemoryActiveGenerationPinDatabaseBinding:
    """Host-only binding for one verified active-generation preflight read."""

    preflight_binding: _MemoryActiveGenerationPinDatabaseBinding
    app_home: Path = field(repr=False)
    database_path: Path = field(repr=False)
    database_identity: _SQLiteDatabaseFileIdentity = field(repr=False)
    seal_digest: str = field(repr=False)


_SQLiteMemoryDatabaseBinding = (
    SQLiteMemoryProviderDatabaseBinding | SQLiteMemoryActiveGenerationPinDatabaseBinding
)


class _KnownDatabaseFailure(RuntimeError):
    """Internal failure for which no provider write committed."""


class _DatabaseOutcomeUnknown(RuntimeError):
    """Internal failure after a write outcome ceased to be provable."""


class _DatabaseControlFlow(BaseException):
    """Preserve host control flow while carrying transaction truth to the controller."""

    def __init__(
        self,
        error: BaseException,
        outcome: MemoryProviderDatabaseSessionOutcome,
    ) -> None:
        super().__init__()
        self.error = error
        self.outcome = outcome


def seal_existing_memory_provider_database(
    *,
    app_home: Path,
    binding: MemoryProviderDatabaseBinding,
) -> SQLiteMemoryProviderDatabaseBinding:
    """Verify and bind an existing migration-current own-plugin database.

    This operation deliberately never creates, migrates, journals, or repairs a
    database.  Activation/provisioning remains a separate host responsibility.
    """

    try:
        if type(binding) is not MemoryProviderDatabaseBinding:
            raise _KnownDatabaseFailure
        revalidate_memory_provider_database_binding(binding)
        normalized_home = _normalize_existing_home(app_home)
        database_file = plugin_database_path(
            normalized_home,
            plugin_id=binding.provider_plugin_id,
        )
        if database_file != database_file.resolve(strict=True):
            raise _KnownDatabaseFailure
        identity = _read_database_file_identity(database_file)
        unsealed = SQLiteMemoryProviderDatabaseBinding(
            operation_binding=binding,
            app_home=normalized_home,
            database_path=database_file,
            database_identity=identity,
            seal_digest="sha256:" + ("0" * 64),
        )
        sealed = SQLiteMemoryProviderDatabaseBinding(
            operation_binding=binding,
            app_home=normalized_home,
            database_path=database_file,
            database_identity=identity,
            seal_digest=_sqlite_binding_digest(unsealed),
        )
        _revalidate_sqlite_binding(sealed, allow_rollback_journal=False)
        connection = _open_unmanaged_existing_database(
            sealed,
            mode=MemoryProviderDatabaseMode.READ,
        )
        connection.close()
    except Exception:
        pass
    else:
        return sealed
    raise _database_unavailable() from None


def seal_existing_memory_active_generation_pin_database(
    *,
    app_home: Path,
    binding: _MemoryActiveGenerationPinDatabaseBinding,
) -> SQLiteMemoryActiveGenerationPinDatabaseBinding:
    """Verify and bind the existing own-plugin DB for one preflight read."""

    try:
        _revalidate_active_generation_pin_preflight_binding(binding)
        normalized_home = _normalize_existing_home(app_home)
        database_file = plugin_database_path(
            normalized_home,
            plugin_id=binding.provider_plugin_id,
        )
        if database_file != database_file.resolve(strict=True):
            raise _KnownDatabaseFailure
        identity = _read_database_file_identity(database_file)
        unsealed = SQLiteMemoryActiveGenerationPinDatabaseBinding(
            preflight_binding=binding,
            app_home=normalized_home,
            database_path=database_file,
            database_identity=identity,
            seal_digest="sha256:" + ("0" * 64),
        )
        sealed = SQLiteMemoryActiveGenerationPinDatabaseBinding(
            preflight_binding=binding,
            app_home=normalized_home,
            database_path=database_file,
            database_identity=identity,
            seal_digest=_sqlite_binding_digest(unsealed),
        )
        _revalidate_sqlite_binding(sealed, allow_rollback_journal=False)
        connection = _open_unmanaged_existing_database(
            sealed,
            mode=MemoryProviderDatabaseMode.READ,
        )
        connection.close()
    except Exception:
        pass
    else:
        return sealed
    raise _database_unavailable() from None


class SQLiteMemoryProviderDatabaseController:
    """Host controller for sequential, fresh, operation-scoped transactions."""

    __slots__ = (
        "_active",
        "_binding",
        "_cancelled",
        "_connection",
        "_deadline",
        "_fault_hook",
        "_frozen_snapshot",
        "_in_flight",
        "_in_flight_ordinal",
        "_lock",
        "_next_ordinal",
        "_owner_thread_id",
        "_revalidate",
        "_sessions",
        "_stop_requested",
        "_transaction_deadline_seconds",
    )

    def __init__(
        self,
        *,
        binding: _SQLiteMemoryDatabaseBinding,
        cancelled: Callable[[], bool] | None = None,
        revalidate: Callable[[], None] | None = None,
        deadline_seconds: float = _DEFAULT_DEADLINE_SECONDS,
        fault_hook: MemoryProviderDatabaseFaultHook | None = None,
    ) -> None:
        try:
            _revalidate_sqlite_binding(binding, allow_rollback_journal=False)
        except Exception:
            valid_binding = False
        else:
            valid_binding = True
        if not valid_binding:
            raise _database_unavailable() from None
        if cancelled is not None and not callable(cancelled):
            raise TypeError("cancelled must be callable.")
        if revalidate is not None and not callable(revalidate):
            raise TypeError("revalidate must be callable.")
        if fault_hook is not None and not callable(fault_hook):
            raise TypeError("fault_hook must be callable.")
        if (
            type(deadline_seconds) not in {int, float}
            or isinstance(deadline_seconds, bool)
            or not math.isfinite(float(deadline_seconds))
            or float(deadline_seconds) <= 0
        ):
            raise ValueError("deadline_seconds must be a positive finite number.")

        self._active = True
        self._binding = binding
        self._cancelled = cancelled
        self._connection: sqlite3.Connection | None = None
        self._deadline: float | None = None
        self._fault_hook = fault_hook
        self._frozen_snapshot: MemoryProviderDatabaseControllerSnapshot | None = None
        self._in_flight = False
        self._in_flight_ordinal: int | None = None
        self._lock = RLock()
        self._next_ordinal = 1
        self._owner_thread_id = get_ident()
        self._revalidate = revalidate
        self._sessions: list[MemoryProviderDatabaseSessionSnapshot] = []
        self._stop_requested = False
        self._transaction_deadline_seconds = float(deadline_seconds)

    def with_transaction(self, work: Callable[[Any], Any]) -> Any:
        """Run one same-thread callback in a fresh host-owned transaction."""

        connection_to_interrupt: sqlite3.Connection | None = None
        with self._lock:
            if (
                not self._active
                or self._stop_requested
                or self._in_flight
                or get_ident() != self._owner_thread_id
                or not callable(work)
                or _is_async_callable(work)
            ):
                connection_to_interrupt = self._revoke_locked()
                ordinal = None
            else:
                ordinal = self._next_ordinal
                self._next_ordinal += 1
                self._in_flight = True
                self._in_flight_ordinal = ordinal
                self._deadline = time.monotonic() + self._transaction_deadline_seconds
        _interrupt_best_effort(connection_to_interrupt)
        if ordinal is None:
            raise _database_unavailable() from None

        failure: MemoryProviderDatabaseSessionOutcome | None = None
        control_flow: _DatabaseControlFlow | None = None
        try:
            result, outcome = _run_database_transaction(self, work)
        except _DatabaseOutcomeUnknown:
            failure = MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN
        except _DatabaseControlFlow as exc:
            control_flow = exc
        except Exception:
            failure = MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK

        if control_flow is not None:
            self._finish_session(
                ordinal,
                control_flow.outcome,
                stop=True,
            )
            raise control_flow.error

        if failure is not None:
            self._finish_session(
                ordinal,
                failure,
                stop=(
                    self._stop_requested
                    or failure is MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN
                ),
            )
            raise _database_unavailable() from None

        self._finish_session(ordinal, outcome, stop=self._stop_requested)
        return result

    def freeze_and_revoke(self) -> MemoryProviderDatabaseControllerSnapshot:
        """Revoke the controller and interrupt any active SQLite statement."""

        with self._lock:
            if self._frozen_snapshot is not None:
                return self._frozen_snapshot
            connection = self._revoke_locked()
            if self._in_flight and self._in_flight_ordinal is not None:
                provisional = (
                    MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK
                    if _sqlite_binding_mode(self._binding) is MemoryProviderDatabaseMode.READ
                    else MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN
                )
                self._append_session_locked(self._in_flight_ordinal, provisional)
            self._frozen_snapshot = MemoryProviderDatabaseControllerSnapshot(
                sessions=tuple(self._sessions),
                revoked=True,
            )
            snapshot = self._frozen_snapshot
        _interrupt_best_effort(connection)
        return snapshot

    def interrupt_and_revoke(self) -> MemoryProviderDatabaseControllerSnapshot:
        """Explicit runtime-shutdown spelling for revocation plus interruption."""

        return self.freeze_and_revoke()

    @property
    def mode(self) -> MemoryProviderDatabaseMode:
        return _sqlite_binding_mode(self._binding)

    def _require_live(self) -> None:
        with self._lock:
            if (
                not self._active
                or self._stop_requested
                or not self._in_flight
                or get_ident() != self._owner_thread_id
            ):
                raise _KnownDatabaseFailure
        deadline = self._deadline
        if deadline is None or time.monotonic() > deadline:
            self._request_stop()
            raise _KnownDatabaseFailure
        cancelled = self._cancelled
        if cancelled is not None:
            try:
                requested = cancelled()
            except Exception as exc:
                self._request_stop()
                raise _KnownDatabaseFailure from exc
            if type(requested) is not bool or requested:
                self._request_stop()
                raise _KnownDatabaseFailure
        revalidate = self._revalidate
        if revalidate is not None:
            try:
                result = revalidate()
            except Exception as exc:
                self._request_stop()
                raise _KnownDatabaseFailure from exc
            if result is not None:
                self._request_stop()
                raise _KnownDatabaseFailure
        with self._lock:
            if not self._active or self._stop_requested or not self._in_flight:
                raise _KnownDatabaseFailure

    def _progress(self) -> int:
        deadline = self._deadline
        if deadline is None or time.monotonic() > deadline:
            self._request_stop()
            return 1
        cancelled = self._cancelled
        if cancelled is not None:
            try:
                requested = cancelled()
            except BaseException:
                self._request_stop()
                return 1
            if type(requested) is not bool or requested:
                self._request_stop()
                return 1
        with self._lock:
            if not self._active or self._stop_requested or not self._in_flight:
                return 1
        return 0

    def _register_connection(self, connection: sqlite3.Connection) -> None:
        with self._lock:
            if (
                not self._active
                or self._stop_requested
                or not self._in_flight
                or self._connection is not None
                or get_ident() != self._owner_thread_id
            ):
                raise _KnownDatabaseFailure
            self._connection = connection

    def _unregister_connection(self, connection: sqlite3.Connection) -> None:
        with self._lock:
            if self._connection is connection:
                self._connection = None

    def _request_stop(self) -> None:
        with self._lock:
            self._stop_requested = True

    def _finish_session(
        self,
        ordinal: int,
        outcome: MemoryProviderDatabaseSessionOutcome,
        *,
        stop: bool,
    ) -> None:
        with self._lock:
            self._append_session_locked(ordinal, outcome)
            self._in_flight = False
            self._in_flight_ordinal = None
            self._deadline = None
            if stop or outcome is MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN:
                self._active = False

    def _append_session_locked(
        self,
        ordinal: int,
        outcome: MemoryProviderDatabaseSessionOutcome,
    ) -> None:
        if any(session.ordinal == ordinal for session in self._sessions):
            return
        self._sessions.append(
            MemoryProviderDatabaseSessionSnapshot(
                ordinal=ordinal,
                mode=_sqlite_binding_mode(self._binding),
                outcome=outcome,
            )
        )

    def _revoke_locked(self) -> sqlite3.Connection | None:
        self._active = False
        self._stop_requested = True
        return self._connection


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
        context: SQLiteMemoryProviderDatabaseController,
    ) -> None:
        self._connection = connection
        self._context = context
        self._current_operation: str | None = None
        self._deadline_progress_calls = 0
        self._mode = context.mode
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
        if self._mode is MemoryProviderDatabaseMode.READ:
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
        if self._mode is not MemoryProviderDatabaseMode.MAINTENANCE:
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
                and self._mode is not MemoryProviderDatabaseMode.READ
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
            if self._mode is MemoryProviderDatabaseMode.MAINTENANCE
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
            if self._mode is MemoryProviderDatabaseMode.MAINTENANCE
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


def _run_database_transaction(
    context: SQLiteMemoryProviderDatabaseController,
    work: Callable[[Any], Any],
) -> tuple[Any, MemoryProviderDatabaseSessionOutcome]:
    connection: sqlite3.Connection | None = None
    access: _DatabaseTransactionAccess | None = None
    facade: _ReadDatabaseFacade | _WriteDatabaseFacade | _MaintenanceDatabaseFacade | None = None
    transaction_started = False
    commit_dispatched = False
    commit_completed = False
    initial_pages = 0
    page_size = 0

    try:
        context._require_live()
        connection = _open_managed_existing_database(context, mode=context.mode)
        _call_fault(context._fault_hook, MEMORY_PROVIDER_DATABASE_FAULT_AFTER_OPEN)
        context._require_live()
        initial_pages = _pragma_integer(connection, "page_count")
        page_size = _pragma_integer(connection, "page_size")
        connection.execute(
            "BEGIN" if context.mode is MemoryProviderDatabaseMode.READ else "BEGIN IMMEDIATE"
        )
        transaction_started = True
        _call_fault(context._fault_hook, MEMORY_PROVIDER_DATABASE_FAULT_AFTER_BEGIN)

        access = _DatabaseTransactionAccess(connection=connection, context=context)
        connection.set_authorizer(access.authorizer)
        connection.set_progress_handler(
            access.progress,
            _PROGRESS_HANDLER_OPCODE_INTERVAL,
        )
        common = {
            "fetch_one": access.fetch_one,
            "fetch_all": access.fetch_all,
            "poison": context._request_stop,
        }
        if context.mode is MemoryProviderDatabaseMode.READ:
            facade = _ReadDatabaseFacade(**common)
        elif context.mode is MemoryProviderDatabaseMode.WRITE:
            facade = _WriteDatabaseFacade(execute=access.execute, **common)
        else:
            facade = _MaintenanceDatabaseFacade(
                execute=access.execute,
                execute_many=access.execute_many,
                **common,
            )
        try:
            result = work(facade)
        finally:
            facade._revoke()
        if inspect.isawaitable(result):
            if inspect.iscoroutine(result):
                result.close()
            raise _KnownDatabaseFailure
        _call_fault(context._fault_hook, MEMORY_PROVIDER_DATABASE_FAULT_AFTER_WORK)
        access.require_live()

        connection.set_authorizer(None)
        facade = None
        _revalidate_open_database(
            connection,
            binding=context._binding,
            mode=context.mode,
            allow_rollback_journal=context.mode is not MemoryProviderDatabaseMode.READ,
        )
        access.require_live()
        final_pages = _pragma_integer(connection, "page_count")
        max_growth = (
            _MAX_MAINTENANCE_DATABASE_GROWTH_BYTES
            if context.mode is MemoryProviderDatabaseMode.MAINTENANCE
            else _MAX_DATABASE_GROWTH_BYTES
        )
        if (final_pages - initial_pages) * page_size > max_growth:
            raise _KnownDatabaseFailure
        access.require_live()

        if context.mode is MemoryProviderDatabaseMode.READ:
            _call_fault(context._fault_hook, MEMORY_PROVIDER_DATABASE_FAULT_BEFORE_READ_END)
            connection.execute("ROLLBACK")
            transaction_started = False
            if connection.in_transaction:
                raise _KnownDatabaseFailure
            _call_fault(context._fault_hook, MEMORY_PROVIDER_DATABASE_FAULT_AFTER_READ_END)
            _revalidate_open_database(
                connection,
                binding=context._binding,
                mode=context.mode,
                allow_rollback_journal=False,
            )
            access.require_live()
            _close_managed_connection(context, connection)
            connection = None
            return result, MemoryProviderDatabaseSessionOutcome.KNOWN_READ

        access.require_live()
        _call_fault(context._fault_hook, MEMORY_PROVIDER_DATABASE_FAULT_BEFORE_COMMIT)
        access.require_live()
        commit_dispatched = True
        try:
            connection.execute("COMMIT")
        except BaseException:
            raise
        if connection.in_transaction:
            raise _DatabaseOutcomeUnknown
        transaction_started = False
        commit_completed = True
        _call_fault(context._fault_hook, MEMORY_PROVIDER_DATABASE_FAULT_AFTER_COMMIT)

        _close_managed_connection(context, connection)
        connection = None
        context._require_live()
        _call_fault(context._fault_hook, MEMORY_PROVIDER_DATABASE_FAULT_BEFORE_READBACK)
        readback = _open_managed_existing_database(
            context,
            mode=MemoryProviderDatabaseMode.READ,
        )
        try:
            context._require_live()
            _close_managed_connection(context, readback)
        except BaseException:
            if context._connection is readback:
                context._unregister_connection(readback)
            with suppress(BaseException):
                readback.close()
            raise
        _call_fault(context._fault_hook, MEMORY_PROVIDER_DATABASE_FAULT_AFTER_READBACK)
        context._require_live()
        return result, MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED
    except _DatabaseOutcomeUnknown:
        raise
    except BaseException as exc:
        outcome_unknown = commit_completed or (
            commit_dispatched and (connection is None or not connection.in_transaction)
        )
        if not outcome_unknown and connection is not None and transaction_started:
            try:
                if context.mode is MemoryProviderDatabaseMode.READ:
                    _rollback_read_best_effort(connection)
                else:
                    _rollback_write_or_raise_unknown(connection, context._fault_hook)
            except _DatabaseOutcomeUnknown:
                outcome_unknown = True
        if not isinstance(exc, Exception):
            outcome = (
                MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN
                if outcome_unknown
                else MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK
            )
            raise _DatabaseControlFlow(exc, outcome) from None
        if outcome_unknown:
            raise _DatabaseOutcomeUnknown from exc
        raise _KnownDatabaseFailure from exc
    finally:
        if facade is not None:
            facade._revoke()
        if connection is not None:
            with suppress(BaseException):
                connection.set_progress_handler(None, 0)
            with suppress(BaseException):
                connection.set_authorizer(None)
            context._unregister_connection(connection)
            with suppress(BaseException):
                connection.close()


def _open_managed_existing_database(
    context: SQLiteMemoryProviderDatabaseController,
    *,
    mode: MemoryProviderDatabaseMode,
) -> sqlite3.Connection:
    context._require_live()
    _revalidate_sqlite_binding(context._binding, allow_rollback_journal=False)
    connection = _connect_existing_database(context._binding.database_path, mode=mode)
    try:
        context._register_connection(connection)
        connection.set_progress_handler(context._progress, _PROGRESS_HANDLER_OPCODE_INTERVAL)
        _revalidate_open_database(
            connection,
            binding=context._binding,
            mode=mode,
            allow_rollback_journal=False,
        )
        context._require_live()
        return connection
    except BaseException:
        context._unregister_connection(connection)
        with suppress(BaseException):
            connection.set_progress_handler(None, 0)
        with suppress(BaseException):
            connection.close()
        raise


def _open_unmanaged_existing_database(
    binding: _SQLiteMemoryDatabaseBinding,
    *,
    mode: MemoryProviderDatabaseMode,
) -> sqlite3.Connection:
    _revalidate_sqlite_binding(binding, allow_rollback_journal=False)
    connection = _connect_existing_database(binding.database_path, mode=mode)
    try:
        _revalidate_open_database(
            connection,
            binding=binding,
            mode=mode,
            allow_rollback_journal=False,
        )
        return connection
    except BaseException:
        with suppress(BaseException):
            connection.close()
        raise


def _connect_existing_database(
    path: Path,
    *,
    mode: MemoryProviderDatabaseMode,
) -> sqlite3.Connection:
    sqlite_mode = "ro" if mode is MemoryProviderDatabaseMode.READ else "rw"
    connection = sqlite3.connect(
        f"{path.as_uri()}?mode={sqlite_mode}&cache=private",
        uri=True,
        isolation_level=None,
        timeout=_DATABASE_BUSY_TIMEOUT_MS / 1000,
        cached_statements=0,
    )
    try:
        connection.row_factory = sqlite3.Row
        connection.execute(f"PRAGMA busy_timeout = {_DATABASE_BUSY_TIMEOUT_MS}")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA trusted_schema = OFF")
        if mode is MemoryProviderDatabaseMode.READ:
            connection.execute("PRAGMA query_only = ON")
        _configure_connection_limits(connection)
        disable_extension = getattr(connection, "enable_load_extension", None)
        if disable_extension is not None:
            disable_extension(False)
        return connection
    except BaseException:
        connection.close()
        raise


def _close_managed_connection(
    context: SQLiteMemoryProviderDatabaseController,
    connection: sqlite3.Connection,
) -> None:
    connection.set_progress_handler(None, 0)
    connection.set_authorizer(None)
    connection.close()
    context._unregister_connection(connection)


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


def _revalidate_open_database(
    connection: sqlite3.Connection,
    *,
    binding: _SQLiteMemoryDatabaseBinding,
    mode: MemoryProviderDatabaseMode,
    allow_rollback_journal: bool,
) -> None:
    _revalidate_sqlite_binding(
        binding,
        allow_rollback_journal=allow_rollback_journal,
    )
    database_list = connection.execute("PRAGMA database_list").fetchall()
    main_databases = [row for row in database_list if row[1] == "main"]
    if len(main_databases) != 1 or any(
        row[1] != "main" and (row[1] != "temp" or row[2] != "") for row in database_list
    ):
        raise _KnownDatabaseFailure
    database_path_value = main_databases[0][2]
    if (
        type(database_path_value) is not str
        or Path(database_path_value).resolve(strict=True) != binding.database_path
    ):
        raise _KnownDatabaseFailure
    journal_mode = connection.execute("PRAGMA journal_mode").fetchone()
    if journal_mode is None or str(journal_mode[0]).casefold() != "delete":
        raise _KnownDatabaseFailure
    if _pragma_integer(connection, "foreign_keys") != 1:
        raise _KnownDatabaseFailure
    expected_query_only = 1 if mode is MemoryProviderDatabaseMode.READ else 0
    if _pragma_integer(connection, "query_only") != expected_query_only:
        raise _KnownDatabaseFailure
    integrity = tuple(tuple(row) for row in connection.execute("PRAGMA quick_check(1)"))
    if integrity != (("ok",),):
        raise _KnownDatabaseFailure
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise _KnownDatabaseFailure
    _validate_migration_ledger(connection, binding=binding)


def _validate_migration_ledger(
    connection: sqlite3.Connection,
    *,
    binding: _SQLiteMemoryDatabaseBinding,
) -> None:
    expected_migrations = _sqlite_binding_migrations(binding)
    provider_plugin_id = _sqlite_binding_provider_plugin_id(binding)
    applied = applied_plugin_migrations(connection)
    if len(applied) != len(expected_migrations):
        raise _KnownDatabaseFailure
    for sequence, (actual, expected) in enumerate(
        zip(applied, expected_migrations, strict=True),
        start=1,
    ):
        if (
            type(actual.sequence) is not int
            or actual.sequence != sequence
            or actual.migration_path != expected.migration_path
            or actual.name != PurePosixPath(expected.migration_path).stem
            or actual.checksum != expected.checksum
            or actual.plugin_id != provider_plugin_id
        ):
            raise _KnownDatabaseFailure


def _revalidate_sqlite_binding(
    binding: _SQLiteMemoryDatabaseBinding,
    *,
    allow_rollback_journal: bool,
) -> None:
    if type(binding) is SQLiteMemoryProviderDatabaseBinding:
        revalidate_memory_provider_database_binding(binding.operation_binding)
    elif type(binding) is SQLiteMemoryActiveGenerationPinDatabaseBinding:
        _revalidate_active_generation_pin_preflight_binding(binding.preflight_binding)
    else:
        raise _KnownDatabaseFailure
    if _sqlite_binding_digest(binding) != binding.seal_digest:
        raise _KnownDatabaseFailure
    expected_path = plugin_database_path(
        binding.app_home,
        plugin_id=_sqlite_binding_provider_plugin_id(binding),
    )
    if expected_path != binding.database_path:
        raise _KnownDatabaseFailure
    _revalidate_database_path(
        binding,
        allow_rollback_journal=allow_rollback_journal,
    )


def _revalidate_database_path(
    binding: _SQLiteMemoryDatabaseBinding,
    *,
    allow_rollback_journal: bool,
) -> None:
    database_file = binding.database_path
    file_stat = database_file.lstat()
    if (
        stat.S_ISLNK(file_stat.st_mode)
        or not stat.S_ISREG(file_stat.st_mode)
        or file_stat.st_nlink != 1
        or database_file.resolve(strict=True) != database_file
        or _SQLiteDatabaseFileIdentity(file_stat.st_dev, file_stat.st_ino)
        != binding.database_identity
    ):
        raise _KnownDatabaseFailure
    parent = database_file.parent
    while parent != binding.app_home:
        parent_stat = parent.lstat()
        if stat.S_ISLNK(parent_stat.st_mode) or not stat.S_ISDIR(parent_stat.st_mode):
            raise _KnownDatabaseFailure
        if parent.parent == parent:
            raise _KnownDatabaseFailure
        parent = parent.parent
    home_stat = binding.app_home.lstat()
    if stat.S_ISLNK(home_stat.st_mode) or not stat.S_ISDIR(home_stat.st_mode):
        raise _KnownDatabaseFailure
    if Path(f"{database_file}-wal").exists() or Path(f"{database_file}-shm").exists():
        raise _KnownDatabaseFailure
    if not allow_rollback_journal and Path(f"{database_file}-journal").exists():
        raise _KnownDatabaseFailure


def _normalize_existing_home(value: Path) -> Path:
    if not isinstance(value, Path):
        raise _KnownDatabaseFailure
    expanded = value.expanduser()
    resolved = expanded.resolve(strict=True)
    metadata = resolved.lstat()
    if (
        not resolved.is_absolute()
        or stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISDIR(metadata.st_mode)
    ):
        raise _KnownDatabaseFailure
    return resolved


def _read_database_file_identity(path: Path) -> _SQLiteDatabaseFileIdentity:
    metadata = path.lstat()
    if (
        stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISREG(metadata.st_mode)
        or metadata.st_nlink != 1
    ):
        raise _KnownDatabaseFailure
    return _SQLiteDatabaseFileIdentity(metadata.st_dev, metadata.st_ino)


def _sqlite_binding_digest(binding: _SQLiteMemoryDatabaseBinding) -> str:
    payload = {
        "app_home": str(binding.app_home),
        "database_path": str(binding.database_path),
        "device": binding.database_identity.device,
        "inode": binding.database_identity.inode,
    }
    if type(binding) is SQLiteMemoryProviderDatabaseBinding:
        payload["operation_binding_seal"] = binding.operation_binding.seal_digest
    elif type(binding) is SQLiteMemoryActiveGenerationPinDatabaseBinding:
        preflight = binding.preflight_binding
        if type(preflight) is MemoryActiveGenerationPinDatabaseBinding:
            payload["binding_purpose"] = "memory.active_generation_pin.v1"
        elif type(preflight) is MemoryRevectorizationActiveGenerationPinDatabaseBinding:
            payload["binding_purpose"] = "memory.active_generation_pin.revectorization.v1"
        else:
            raise _KnownDatabaseFailure
        payload["preflight_binding_seal"] = binding.preflight_binding.seal_digest
    else:
        raise _KnownDatabaseFailure
    encoded = json.dumps(payload, allow_nan=False, separators=(",", ":"), sort_keys=True)
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _sqlite_binding_mode(
    binding: _SQLiteMemoryDatabaseBinding,
) -> MemoryProviderDatabaseMode:
    if type(binding) is SQLiteMemoryProviderDatabaseBinding:
        return binding.operation_binding.mode
    if type(binding) is SQLiteMemoryActiveGenerationPinDatabaseBinding:
        return MemoryProviderDatabaseMode.READ
    raise _KnownDatabaseFailure


def _sqlite_binding_provider_plugin_id(
    binding: _SQLiteMemoryDatabaseBinding,
) -> str:
    if type(binding) is SQLiteMemoryProviderDatabaseBinding:
        return binding.operation_binding.provider_plugin_id
    if type(binding) is SQLiteMemoryActiveGenerationPinDatabaseBinding:
        preflight = binding.preflight_binding
        if type(preflight) in (
            MemoryActiveGenerationPinDatabaseBinding,
            MemoryRevectorizationActiveGenerationPinDatabaseBinding,
        ):
            return preflight.provider_plugin_id
        raise _KnownDatabaseFailure
    raise _KnownDatabaseFailure


def _sqlite_binding_migrations(
    binding: _SQLiteMemoryDatabaseBinding,
) -> tuple[MemoryProviderDatabaseMigration, ...]:
    if type(binding) is SQLiteMemoryProviderDatabaseBinding:
        return binding.operation_binding.migrations
    if type(binding) is SQLiteMemoryActiveGenerationPinDatabaseBinding:
        preflight = binding.preflight_binding
        if type(preflight) in (
            MemoryActiveGenerationPinDatabaseBinding,
            MemoryRevectorizationActiveGenerationPinDatabaseBinding,
        ):
            return preflight.migrations
        raise _KnownDatabaseFailure
    raise _KnownDatabaseFailure


def _revalidate_active_generation_pin_preflight_binding(
    binding: _MemoryActiveGenerationPinDatabaseBinding,
) -> None:
    if type(binding) is MemoryActiveGenerationPinDatabaseBinding:
        revalidate_memory_active_generation_pin_database_binding(binding)
        return
    if type(binding) is MemoryRevectorizationActiveGenerationPinDatabaseBinding:
        revalidate_memory_revectorization_active_generation_pin_database_binding(binding)
        return
    raise _KnownDatabaseFailure


def _rollback_write_or_raise_unknown(
    connection: sqlite3.Connection,
    fault_hook: MemoryProviderDatabaseFaultHook | None,
) -> None:
    if not connection.in_transaction:
        return
    try:
        _call_fault(fault_hook, MEMORY_PROVIDER_DATABASE_FAULT_BEFORE_ROLLBACK)
        connection.set_progress_handler(None, 0)
        connection.set_authorizer(None)
        connection.execute("ROLLBACK")
    except BaseException as exc:
        if connection.in_transaction:
            raise _DatabaseOutcomeUnknown from exc
    if connection.in_transaction:
        raise _DatabaseOutcomeUnknown
    with suppress(BaseException):
        _call_fault(fault_hook, MEMORY_PROVIDER_DATABASE_FAULT_AFTER_ROLLBACK)


def _rollback_read_best_effort(connection: sqlite3.Connection) -> None:
    with suppress(BaseException):
        connection.set_progress_handler(None, 0)
    with suppress(BaseException):
        connection.set_authorizer(None)
    if connection.in_transaction:
        with suppress(BaseException):
            connection.execute("ROLLBACK")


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


def _call_fault(hook: MemoryProviderDatabaseFaultHook | None, stage: str) -> None:
    if hook is not None:
        hook(stage)


def _interrupt_best_effort(connection: sqlite3.Connection | None) -> None:
    if connection is not None:
        with suppress(BaseException):
            connection.interrupt()


def _is_async_callable(value: Any) -> bool:
    if inspect.iscoroutinefunction(value):
        return True
    return callable(value) and inspect.iscoroutinefunction(type(value).__call__)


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
