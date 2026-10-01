"""SQLite custody for operation-scoped Memory provider database transactions.

This adapter is a hygiene membrane for trusted same-process provider code, not a
Python sandbox.  The host retains the database path, connection, authorizer, and
transaction lifecycle; a provider receives only a short-lived SQL facade.
"""

from __future__ import annotations

import inspect
import math
import sqlite3
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from threading import RLock, get_ident
from typing import Any, Protocol

from branespace.data_layer.sqlite.extensions.plugins.migrations import plugin_database_path
from branespace.data_layer.sqlite.extensions.plugins.provider_database_access import (
    _PROGRESS_HANDLER_OPCODE_INTERVAL,
    _database_unavailable,
    _DatabaseAccessMode,
    _DatabaseTransactionAccess,
    _KnownDatabaseFailure,
    _MaintenanceDatabaseFacade,
    _pragma_integer,
    _ReadDatabaseFacade,
    _WriteDatabaseFacade,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database_access import (
    MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON as MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database_access import (
    MemoryProviderDatabaseUnavailable as MemoryProviderDatabaseUnavailable,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database_bindings import (
    SQLiteMemoryActiveGenerationPinDatabaseBinding,
    SQLiteMemoryProviderDatabaseBinding,
    _connect_existing_database,
    _MemoryActiveGenerationPinDatabaseBinding,
    _normalize_existing_home,
    _open_unmanaged_existing_database,
    _read_database_file_identity,
    _revalidate_active_generation_pin_preflight_binding,
    _revalidate_open_database,
    _revalidate_sqlite_binding,
    _sqlite_binding_digest,
    _sqlite_binding_mode,
    _SQLiteMemoryDatabaseBinding,
)
from branespace.kernel.domain.memory.memory_operations import (
    MemoryProviderDatabaseBinding,
    MemoryProviderDatabaseMode,
    revalidate_memory_provider_database_binding,
)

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

_DEFAULT_DEADLINE_SECONDS = 5.0
_MAX_DATABASE_GROWTH_BYTES = 8 * 1_048_576
_MAX_MAINTENANCE_DATABASE_GROWTH_BYTES = 64 * 1_048_576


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
        _revalidate_sqlite_binding(
            sealed, allow_rollback_journal=binding.mode is MemoryProviderDatabaseMode.READ
        )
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
        _revalidate_sqlite_binding(sealed, allow_rollback_journal=True)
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
            _revalidate_sqlite_binding(
                binding,
                allow_rollback_journal=_sqlite_binding_mode(binding)
                is MemoryProviderDatabaseMode.READ,
            )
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

        access = _DatabaseTransactionAccess(
            connection=connection,
            context=context,
            mode=_DatabaseAccessMode(context.mode.value),
        )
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
            allow_rollback_journal=True,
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
                allow_rollback_journal=True,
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
    allow_rollback_journal = (
        mode is MemoryProviderDatabaseMode.READ and context.mode is MemoryProviderDatabaseMode.READ
    )
    _revalidate_sqlite_binding(context._binding, allow_rollback_journal=allow_rollback_journal)
    connection = _connect_existing_database(context._binding.database_path, mode=mode)
    try:
        context._register_connection(connection)
        connection.set_progress_handler(context._progress, _PROGRESS_HANDLER_OPCODE_INTERVAL)
        _revalidate_open_database(
            connection,
            binding=context._binding,
            mode=mode,
            allow_rollback_journal=allow_rollback_journal,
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


def _close_managed_connection(
    context: SQLiteMemoryProviderDatabaseController,
    connection: sqlite3.Connection,
) -> None:
    connection.set_progress_handler(None, 0)
    connection.set_authorizer(None)
    connection.close()
    context._unregister_connection(connection)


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
