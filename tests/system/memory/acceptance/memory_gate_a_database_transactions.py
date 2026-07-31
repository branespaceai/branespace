"""Transactional membrane for the test-only Memory Gate A database proof."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from threading import RLock, get_ident
from types import MappingProxyType
from typing import Any, Literal

from tests.system.memory.acceptance.memory_gate_a_database_bindings import (
    MemoryGateADatabaseFileIdentity,
    SealedMemoryGateADatabaseBinding,
    _manifest_path_digest,
    _open_existing_database,
    _revalidate_binding_shape,
    _revalidate_database_path,
    _revalidate_open_database,
)
from tests.system.memory.acceptance.memory_gate_a_database_validation import (
    _MAPPING_PROXY_TYPE,
    _MAX_DATABASE_GROWTH_BYTES,
    _MAX_ELAPSED_SECONDS,
    _MAX_PARAMETER_BYTES,
    _MAX_PROGRESS_HANDLER_CALLS,
    _MAX_RESULT_BYTES,
    _MAX_RESULT_CELLS,
    _MAX_SQL_BYTES,
    _MAX_STATEMENTS,
    _MAX_TOTAL_CHANGES,
    _PROGRESS_HANDLER_OPCODE_INTERVAL,
    _TERMINAL_STATES,
    MEMORY_GATE_A_FAULT_AFTER_BEGIN,
    MEMORY_GATE_A_FAULT_AFTER_COMMIT,
    MEMORY_GATE_A_FAULT_AFTER_OPEN,
    MEMORY_GATE_A_FAULT_AFTER_READ_END,
    MEMORY_GATE_A_FAULT_AFTER_ROLLBACK,
    MEMORY_GATE_A_FAULT_AFTER_WORK,
    MEMORY_GATE_A_FAULT_BEFORE_COMMIT,
    MEMORY_GATE_A_FAULT_BEFORE_READ_END,
    MEMORY_GATE_A_FAULT_BEFORE_ROLLBACK,
    MEMORY_GATE_A_READ_MODE,
    MEMORY_GATE_A_WRITE_MODE,
    MemoryGateADatabaseFaultHook,
    MemoryGateADatabaseMode,
    _call_fault,
    _database_unavailable,
    _DatabaseOutcomeUnknown,
    _first_sql_keyword,
    _KnownDatabaseFailure,
    _pragma_integer,
    _provider_table_name_allowed,
    _required_text,
    _revoked_database_work,
    _revoked_execute,
    _revoked_fetch_one,
    _snapshot_inert,
    _snapshot_sqlite_scalar,
    _validate_one_statement,
    _validate_parameters,
)


@dataclass(frozen=True, slots=True)
class MemoryGateADatabaseKnownEvidence:
    provider_plugin_id: str
    provider_id: str
    artifact_digest: str
    handler_selector: str
    contract_digest: str
    operation_binding_digest: str
    manifest_path_digest: str
    store_id: str
    generation: str
    database_identity: MemoryGateADatabaseFileIdentity
    delivery_key: str | None = None
    payload_digest: str | None = None


@dataclass(frozen=True, slots=True)
class MemoryGateADatabaseInvocationSnapshot:
    mode: MemoryGateADatabaseMode
    state: str
    poisoned: bool
    evidence: MemoryGateADatabaseKnownEvidence | None

    def __post_init__(self) -> None:
        if self.mode not in {MEMORY_GATE_A_READ_MODE, MEMORY_GATE_A_WRITE_MODE}:
            raise ValueError("mode is invalid.")
        if self.state not in {"unused", *_TERMINAL_STATES}:
            raise ValueError("state is invalid.")
        if type(self.poisoned) is not bool:
            raise TypeError("poisoned must be a bool.")


@dataclass(frozen=True, slots=True)
class MemoryGateAProviderInvocationResult:
    invocation_state: Literal["completed", "failed", "outcome_unknown"]
    acknowledgement: Any | None
    database: MemoryGateADatabaseInvocationSnapshot


@dataclass(frozen=True, slots=True)
class _StatementObservation:
    row: tuple[Any, ...] | None
    read_tables: frozenset[str]
    statement_ordinal: int
    parameters: tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class _TransactionStatistics:
    observations: tuple[_StatementObservation, ...]
    execute_ordinals: tuple[int, ...]
    total_changes: int


class _MemoryGateADatabaseController:
    """Host-only controller for one selected provider database invocation."""

    __slots__ = (
        "_active",
        "_binding",
        "_cancelled",
        "_delivery_key",
        "_evidence",
        "_fault_hook",
        "_frozen_snapshot",
        "_in_flight",
        "_lock",
        "_mode",
        "_owner_thread_id",
        "_payload_digest",
        "_poisoned",
        "_revalidate",
        "_state",
    )

    def __init__(
        self,
        *,
        binding: SealedMemoryGateADatabaseBinding,
        mode: MemoryGateADatabaseMode,
        delivery_key: str | None = None,
        payload_digest: str | None = None,
        fault_hook: MemoryGateADatabaseFaultHook | None = None,
        cancelled: Callable[[], bool] | None = None,
        revalidate: Callable[[], None] | None = None,
    ) -> None:
        _revalidate_binding_shape(binding)
        _revalidate_database_path(binding, allow_rollback_journal=False)
        if mode not in {MEMORY_GATE_A_READ_MODE, MEMORY_GATE_A_WRITE_MODE}:
            raise ValueError("mode is invalid.")
        if mode == MEMORY_GATE_A_READ_MODE:
            if delivery_key is not None or payload_digest is not None:
                raise ValueError("read mode must not receive delivery evidence.")
        else:
            _required_text("delivery_key", delivery_key)
            _required_text("payload_digest", payload_digest)
        if fault_hook is not None and not callable(fault_hook):
            raise TypeError("fault_hook must be callable.")
        if cancelled is not None and not callable(cancelled):
            raise TypeError("cancelled must be callable.")
        if revalidate is not None and not callable(revalidate):
            raise TypeError("revalidate must be callable.")

        self._active = True
        self._binding = binding
        self._cancelled = cancelled
        self._delivery_key = delivery_key
        self._evidence: MemoryGateADatabaseKnownEvidence | None = None
        self._fault_hook = fault_hook
        self._frozen_snapshot: MemoryGateADatabaseInvocationSnapshot | None = None
        self._in_flight = False
        self._lock = RLock()
        self._mode = mode
        self._owner_thread_id = get_ident()
        self._payload_digest = payload_digest
        self._poisoned = False
        self._revalidate = revalidate
        self._state = "unused"

    def with_own_database(self, work: Callable[[Any], Any]) -> Any:
        """Run exactly one same-thread callback in one host-owned transaction."""

        with self._lock:
            if (
                not self._active
                or self._state != "unused"
                or self._in_flight
                or get_ident() != self._owner_thread_id
            ):
                self._poison_locked()
                raise _database_unavailable()
            if not callable(work):
                self._poison_locked()
                raise _database_unavailable()
            self._state = "in_flight"
            self._in_flight = True

        try:
            result, terminal_state = _run_database_work(self, work)
        except _DatabaseOutcomeUnknown:
            with self._lock:
                self._in_flight = False
                self._poisoned = True
                self._state = "outcome_unknown"
                self._evidence = None
            raise _database_unavailable() from None
        except BaseException:
            with self._lock:
                self._in_flight = False
                if self._state != "outcome_unknown":
                    self._state = "failed"
                self._evidence = None
            raise _database_unavailable() from None

        with self._lock:
            self._in_flight = False
            prior_state = self._state
            self._state = terminal_state
            self._evidence = self._known_evidence()
            if not self._active or self._poisoned or prior_state != "in_flight":
                raise _database_unavailable()
            return dict(result)

    def freeze_and_revoke(self) -> MemoryGateADatabaseInvocationSnapshot:
        with self._lock:
            if self._frozen_snapshot is None:
                self._active = False
                if self._in_flight or self._state == "in_flight":
                    self._poison_locked()
                    self._in_flight = False
                self._frozen_snapshot = MemoryGateADatabaseInvocationSnapshot(
                    mode=self._mode,
                    state=self._state,
                    poisoned=self._poisoned,
                    evidence=self._evidence,
                )
            return self._frozen_snapshot

    def _known_evidence(self) -> MemoryGateADatabaseKnownEvidence:
        provider = self._binding.provider
        return MemoryGateADatabaseKnownEvidence(
            provider_plugin_id=provider.provider_plugin_id,
            provider_id=provider.provider_id,
            artifact_digest=provider.artifact_digest,
            handler_selector=provider.handler_selector,
            contract_digest=provider.contract_digest,
            operation_binding_digest=provider.operation_binding_digest,
            manifest_path_digest=_manifest_path_digest(self._binding.manifest_path),
            store_id=self._binding.store_id,
            generation=self._binding.generation,
            database_identity=self._binding.database_identity,
            delivery_key=self._delivery_key,
            payload_digest=self._payload_digest,
        )

    def _require_active_in_flight(self) -> None:
        with self._lock:
            if (
                not self._active
                or self._poisoned
                or not self._in_flight
                or self._state != "in_flight"
                or get_ident() != self._owner_thread_id
            ):
                self._poison_locked()
                raise _KnownDatabaseFailure

    def _require_not_cancelled(self) -> None:
        cancelled = self._cancelled
        if cancelled is None:
            return
        try:
            cancellation_requested = cancelled()
        except BaseException as exc:
            self._poison()
            raise _KnownDatabaseFailure from exc
        if type(cancellation_requested) is not bool or cancellation_requested:
            self._poison()
            raise _KnownDatabaseFailure

    def _require_revalidated(self) -> None:
        revalidate = self._revalidate
        if revalidate is None:
            return
        try:
            result = revalidate()
        except BaseException as exc:
            self._poison()
            raise _KnownDatabaseFailure from exc
        if result is not None:
            self._poison()
            raise _KnownDatabaseFailure

    def _poison(self) -> None:
        with self._lock:
            self._poison_locked()

    def _poison_locked(self) -> None:
        self._poisoned = True
        if self._state not in {
            "known_read",
            "known_committed",
            "known_replay",
            "outcome_unknown",
        }:
            self._state = "failed"
            self._evidence = None


class MemoryGateAOwnDatabaseContext:
    """Provider-facing one-use callback surface with no direct binding authority."""

    __slots__ = ("__invoke",)

    def __init__(self, invoke: Callable[[Callable[[Any], Any]], Any]) -> None:
        self.__invoke = invoke

    def with_own_database(self, work: Callable[[Any], Any]) -> Any:
        return self.__invoke(work)

    def _revoke(self) -> None:
        self.__invoke = _revoked_database_work

    def __repr__(self) -> str:
        return "<revocable memory-proof own-database context>"


def validate_memory_gate_a_provider_acknowledgement(
    *,
    snapshot: MemoryGateADatabaseInvocationSnapshot,
    acknowledgement: Any,
) -> bool:
    """Match a closed provider acknowledgement to host-tracked transaction truth."""

    if type(snapshot) is not MemoryGateADatabaseInvocationSnapshot:
        return False
    if type(acknowledgement) is not _MAPPING_PROXY_TYPE:
        return False
    evidence = snapshot.evidence
    if evidence is None or snapshot.poisoned:
        return False
    if snapshot.state == "known_read":
        expected = {
            "state": "ready",
            "store_id": evidence.store_id,
            "generation": evidence.generation,
        }
    elif snapshot.state in {"known_committed", "known_replay"}:
        expected = {
            "state": ("committed" if snapshot.state == "known_committed" else "already_committed"),
            "delivery_key": evidence.delivery_key,
            "payload_digest": evidence.payload_digest,
            "store_id": evidence.store_id,
            "generation": evidence.generation,
        }
    else:
        return False
    return dict(acknowledgement) == expected


class _ReadOwnDatabaseFacade:
    __slots__ = ("__active", "__fetch_one", "__poison")

    def __init__(
        self,
        *,
        fetch_one: Callable[[str, tuple[Any, ...]], tuple[Any, ...] | None],
        poison: Callable[[], None],
    ) -> None:
        self.__active = True
        self.__fetch_one = fetch_one
        self.__poison = poison

    def fetch_one(self, sql: str, parameters: tuple[Any, ...] = ()) -> tuple[Any, ...] | None:
        try:
            if not self.__active:
                raise _KnownDatabaseFailure
            return self.__fetch_one(sql, parameters)
        except BaseException:
            self.__poison()
            raise _database_unavailable() from None

    def _revoke(self) -> None:
        self.__active = False
        self.__fetch_one = _revoked_fetch_one

    def __repr__(self) -> str:
        return "<revocable memory-proof own-database read facade>"


class _WriteOwnDatabaseFacade(_ReadOwnDatabaseFacade):
    __slots__ = ("__execute",)

    def __init__(
        self,
        *,
        fetch_one: Callable[[str, tuple[Any, ...]], tuple[Any, ...] | None],
        execute: Callable[[str, tuple[Any, ...]], Any],
        poison: Callable[[], None],
    ) -> None:
        super().__init__(fetch_one=fetch_one, poison=poison)
        self.__execute = execute

    def execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> Any:
        try:
            return self.__execute(sql, parameters)
        except BaseException:
            self._ReadOwnDatabaseFacade__poison()
            raise _database_unavailable() from None

    def _revoke(self) -> None:
        super()._revoke()
        self.__execute = _revoked_execute

    def __repr__(self) -> str:
        return "<revocable memory-proof own-database write facade>"


class _DatabaseTransactionAccess:
    __slots__ = (
        "_connection",
        "_context",
        "_current_operation",
        "_current_read_tables",
        "_deadline",
        "_execute_ordinals",
        "_mode",
        "_observations",
        "_parameter_bytes",
        "_progress_calls",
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
        context: _MemoryGateADatabaseController,
        mode: MemoryGateADatabaseMode,
    ) -> None:
        self._connection = connection
        self._context = context
        self._current_operation: str | None = None
        self._current_read_tables: set[str] = set()
        self._deadline = time.monotonic() + _MAX_ELAPSED_SECONDS
        self._execute_ordinals: list[int] = []
        self._mode = mode
        self._observations: list[_StatementObservation] = []
        self._parameter_bytes = 0
        self._progress_calls = 0
        self._result_bytes = 0
        self._result_cells = 0
        self._sql_bytes = 0
        self._start_total_changes = connection.total_changes
        self._statement_count = 0

    def fetch_one(self, sql: str, parameters: tuple[Any, ...]) -> tuple[Any, ...] | None:
        statement_started = False
        cursor: sqlite3.Cursor | None = None
        try:
            self._begin_statement("fetch", sql, parameters, expected_keyword="SELECT")
            statement_started = True
            cursor = self._connection.execute(sql, parameters)
            rows = cursor.fetchmany(2)
            if len(rows) > 1:
                raise _KnownDatabaseFailure
            row = None if not rows else self._snapshot_row(rows[0])
            self._observations.append(
                _StatementObservation(
                    row=row,
                    read_tables=frozenset(self._current_read_tables),
                    statement_ordinal=self._statement_count,
                    parameters=tuple(parameters),
                )
            )
            return row
        except BaseException as exc:
            self._context._poison()
            if isinstance(exc, _KnownDatabaseFailure):
                raise
            raise _KnownDatabaseFailure from exc
        finally:
            if cursor is not None:
                with suppress(sqlite3.Error):
                    cursor.close()
            if statement_started:
                self._end_statement()

    def execute(self, sql: str, parameters: tuple[Any, ...]) -> Any:
        if self._mode != MEMORY_GATE_A_WRITE_MODE:
            self._context._poison()
            raise _KnownDatabaseFailure
        keyword = _first_sql_keyword(sql)
        if keyword not in {"DELETE", "INSERT", "UPDATE"}:
            self._context._poison()
            raise _KnownDatabaseFailure
        statement_started = False
        cursor: sqlite3.Cursor | None = None
        try:
            self._begin_statement("execute", sql, parameters, expected_keyword=keyword)
            statement_started = True
            before_changes = self._connection.total_changes
            cursor = self._connection.execute(sql, parameters)
            if cursor.description is not None or type(cursor.rowcount) is not int:
                raise _KnownDatabaseFailure
            changes = self._connection.total_changes - before_changes
            total_changes = self._connection.total_changes - self._start_total_changes
            if (
                cursor.rowcount < 0
                or cursor.rowcount > _MAX_TOTAL_CHANGES
                or changes < 0
                or changes > _MAX_TOTAL_CHANGES
                or total_changes > _MAX_TOTAL_CHANGES
            ):
                raise _KnownDatabaseFailure
            self._execute_ordinals.append(self._statement_count)
            return MappingProxyType(
                {
                    "row_count": cursor.rowcount,
                    "total_changes": total_changes,
                }
            )
        except BaseException as exc:
            self._context._poison()
            if isinstance(exc, _KnownDatabaseFailure):
                raise
            raise _KnownDatabaseFailure from exc
        finally:
            if cursor is not None:
                with suppress(sqlite3.Error):
                    cursor.close()
            if statement_started:
                self._end_statement()

    def authorizer(
        self,
        action_code: int,
        arg1: str | None,
        _arg2: str | None,
        database_name: str | None,
        source_name: str | None,
    ) -> int:
        try:
            operation = self._current_operation
            if operation not in {"fetch", "execute"} or source_name is not None:
                return sqlite3.SQLITE_DENY
            if action_code == sqlite3.SQLITE_SELECT:
                return sqlite3.SQLITE_OK
            if action_code == sqlite3.SQLITE_READ:
                if database_name != "main" or not _provider_table_name_allowed(arg1):
                    return sqlite3.SQLITE_DENY
                self._current_read_tables.add(arg1 or "")
                return sqlite3.SQLITE_OK
            if (
                operation == "execute"
                and self._mode == MEMORY_GATE_A_WRITE_MODE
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
        self._progress_calls += 1
        if self._progress_calls > _MAX_PROGRESS_HANDLER_CALLS:
            self._context._poison()
            return 1
        if time.monotonic() > self._deadline:
            self._context._poison()
            return 1
        cancelled = self._context._cancelled
        if cancelled is not None:
            try:
                cancellation_requested = cancelled()
                if type(cancellation_requested) is not bool or cancellation_requested:
                    self._context._poison()
                    return 1
            except BaseException:
                self._context._poison()
                return 1
        try:
            self._context._require_active_in_flight()
        except _KnownDatabaseFailure:
            return 1
        return 0

    def statistics(self) -> _TransactionStatistics:
        self.require_live()
        total_changes = self._connection.total_changes - self._start_total_changes
        if total_changes < 0 or total_changes > _MAX_TOTAL_CHANGES:
            raise _KnownDatabaseFailure
        return _TransactionStatistics(
            observations=tuple(self._observations),
            execute_ordinals=tuple(self._execute_ordinals),
            total_changes=total_changes,
        )

    def require_live(self) -> None:
        self._context._require_active_in_flight()
        self._context._require_not_cancelled()
        self._context._require_revalidated()
        if time.monotonic() > self._deadline:
            self._context._poison()
            raise _KnownDatabaseFailure

    def _begin_statement(
        self,
        operation: str,
        sql: str,
        parameters: tuple[Any, ...],
        *,
        expected_keyword: str,
    ) -> None:
        try:
            self.require_live()
            if self._current_operation is not None:
                raise _KnownDatabaseFailure
            statement_bytes = _validate_one_statement(sql, expected_keyword=expected_keyword)
            parameter_bytes = _validate_parameters(parameters)
            self._statement_count += 1
            self._sql_bytes += statement_bytes
            self._parameter_bytes += parameter_bytes
            if (
                self._statement_count > _MAX_STATEMENTS
                or self._sql_bytes > _MAX_SQL_BYTES
                or self._parameter_bytes > _MAX_PARAMETER_BYTES
                or time.monotonic() > self._deadline
            ):
                raise _KnownDatabaseFailure
            self._current_operation = operation
            self._current_read_tables.clear()
        except BaseException:
            self._context._poison()
            raise

    def _end_statement(self) -> None:
        self._current_operation = None
        self._current_read_tables.clear()

    def _snapshot_row(self, row: tuple[Any, ...]) -> tuple[Any, ...]:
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


def _run_database_work(
    context: _MemoryGateADatabaseController,
    work: Callable[[Any], Any],
) -> tuple[Any, str]:
    binding = context._binding
    connection: sqlite3.Connection | None = None
    transaction_started = False
    facade: _ReadOwnDatabaseFacade | _WriteOwnDatabaseFacade | None = None
    access: _DatabaseTransactionAccess | None = None
    initial_pages = 0
    page_size = 0

    try:
        connection = _open_existing_database(binding, mode=context._mode)
        _call_fault(context._fault_hook, MEMORY_GATE_A_FAULT_AFTER_OPEN)
        initial_pages = _pragma_integer(connection, "page_count")
        page_size = _pragma_integer(connection, "page_size")
        connection.execute(
            "BEGIN" if context._mode == MEMORY_GATE_A_READ_MODE else "BEGIN IMMEDIATE"
        )
        transaction_started = True
        _call_fault(context._fault_hook, MEMORY_GATE_A_FAULT_AFTER_BEGIN)

        access = _DatabaseTransactionAccess(
            connection=connection,
            context=context,
            mode=context._mode,
        )
        connection.set_authorizer(access.authorizer)
        connection.set_progress_handler(
            access.progress,
            _PROGRESS_HANDLER_OPCODE_INTERVAL,
        )
        facade = (
            _ReadOwnDatabaseFacade(
                fetch_one=access.fetch_one,
                poison=context._poison,
            )
            if context._mode == MEMORY_GATE_A_READ_MODE
            else _WriteOwnDatabaseFacade(
                fetch_one=access.fetch_one,
                execute=access.execute,
                poison=context._poison,
            )
        )
        try:
            raw_result = work(facade)
        finally:
            facade._revoke()
        result = _snapshot_inert(raw_result)
        _call_fault(context._fault_hook, MEMORY_GATE_A_FAULT_AFTER_WORK)
        statistics = access.statistics()
        context._require_active_in_flight()
        terminal_state = _validate_work_result(context, result, statistics)

        connection.set_authorizer(None)
        facade = None
        _revalidate_open_database(
            connection,
            binding=binding,
            allow_rollback_journal=context._mode == MEMORY_GATE_A_WRITE_MODE,
        )
        access.require_live()
        final_pages = _pragma_integer(connection, "page_count")
        if (final_pages - initial_pages) * page_size > _MAX_DATABASE_GROWTH_BYTES:
            raise _KnownDatabaseFailure
        access.require_live()

        if context._mode == MEMORY_GATE_A_READ_MODE:
            _call_fault(context._fault_hook, MEMORY_GATE_A_FAULT_BEFORE_READ_END)
            connection.execute("ROLLBACK")
            transaction_started = False
            if connection.in_transaction:
                raise _KnownDatabaseFailure
            _call_fault(context._fault_hook, MEMORY_GATE_A_FAULT_AFTER_READ_END)
            _revalidate_open_database(
                connection,
                binding=binding,
                allow_rollback_journal=False,
            )
            access.require_live()
        else:
            access.require_live()
            _call_fault(context._fault_hook, MEMORY_GATE_A_FAULT_BEFORE_COMMIT)
            access.require_live()
            try:
                connection.execute("COMMIT")
            except BaseException as exc:
                raise _DatabaseOutcomeUnknown from exc
            transaction_started = False
            if connection.in_transaction:
                raise _DatabaseOutcomeUnknown
            try:
                _call_fault(context._fault_hook, MEMORY_GATE_A_FAULT_AFTER_COMMIT)
                _revalidate_open_database(
                    connection,
                    binding=binding,
                    allow_rollback_journal=False,
                )
                access.require_live()
            except BaseException as exc:
                raise _DatabaseOutcomeUnknown from exc

        connection.set_progress_handler(None, 0)
        access = None

        try:
            connection.close()
        except BaseException as exc:
            if context._mode == MEMORY_GATE_A_WRITE_MODE:
                raise _DatabaseOutcomeUnknown from exc
            raise _KnownDatabaseFailure from exc
        connection = None
        return result, terminal_state
    except _DatabaseOutcomeUnknown:
        raise
    except BaseException as exc:
        if connection is not None and transaction_started:
            if context._mode == MEMORY_GATE_A_WRITE_MODE:
                _rollback_write_or_raise_unknown(connection, context._fault_hook)
            else:
                _rollback_read_best_effort(connection)
        raise _KnownDatabaseFailure from exc
    finally:
        if facade is not None:
            facade._revoke()
        if connection is not None:
            with suppress(BaseException):
                connection.set_progress_handler(None, 0)
            with suppress(BaseException):
                connection.set_authorizer(None)
            with suppress(BaseException):
                connection.close()


def _validate_work_result(
    context: _MemoryGateADatabaseController,
    result: Any,
    statistics: _TransactionStatistics,
) -> str:
    if type(result) is not _MAPPING_PROXY_TYPE:
        raise _KnownDatabaseFailure
    observations = statistics.observations
    expected_inventory = (
        context._binding.store_id,
        context._binding.generation,
        "ready",
    )
    inventory_observation = observations[0] if observations else None
    if (
        inventory_observation is None
        or inventory_observation.statement_ordinal != 1
        or inventory_observation.parameters
        != (context._binding.store_id, context._binding.generation)
        or inventory_observation.row != expected_inventory
        or not inventory_observation.read_tables
    ):
        raise _KnownDatabaseFailure

    if context._mode == MEMORY_GATE_A_READ_MODE:
        if len(observations) != 1 or statistics.execute_ordinals or statistics.total_changes != 0:
            raise _KnownDatabaseFailure
        expected = {
            "state": "ready",
            "store_id": context._binding.store_id,
            "generation": context._binding.generation,
        }
        if dict(result) != expected:
            raise _KnownDatabaseFailure
        return "known_read"

    expected_common = {
        "delivery_key": context._delivery_key,
        "payload_digest": context._payload_digest,
        "store_id": context._binding.store_id,
        "generation": context._binding.generation,
    }
    if (
        len(observations) < 2
        or observations[1].statement_ordinal != 2
        or observations[1].parameters != (context._delivery_key,)
        or not observations[1].read_tables
    ):
        raise _KnownDatabaseFailure
    replay_observation = observations[1]
    result_dict = dict(result)
    if result_dict == {"state": "committed", **expected_common}:
        if (
            replay_observation.row is not None
            or not statistics.execute_ordinals
            or min(statistics.execute_ordinals) <= replay_observation.statement_ordinal
            or statistics.total_changes < 1
        ):
            raise _KnownDatabaseFailure
        return "known_committed"
    if result_dict == {"state": "already_committed", **expected_common}:
        replay_row = replay_observation.row
        if (
            replay_row is None
            or len(replay_row) < 3
            or replay_row[:3]
            != (
                context._payload_digest,
                context._binding.store_id,
                context._binding.generation,
            )
            or statistics.total_changes != 0
        ):
            raise _KnownDatabaseFailure
        return "known_replay"
    raise _KnownDatabaseFailure


def _rollback_write_or_raise_unknown(
    connection: sqlite3.Connection,
    fault_hook: MemoryGateADatabaseFaultHook | None,
) -> None:
    if not connection.in_transaction:
        return
    try:
        _call_fault(fault_hook, MEMORY_GATE_A_FAULT_BEFORE_ROLLBACK)
        connection.set_progress_handler(None, 0)
        connection.set_authorizer(None)
        connection.execute("ROLLBACK")
    except BaseException as exc:
        if connection.in_transaction:
            raise _DatabaseOutcomeUnknown from exc
    if connection.in_transaction:
        raise _DatabaseOutcomeUnknown
    _call_fault(fault_hook, MEMORY_GATE_A_FAULT_AFTER_ROLLBACK)


def _rollback_read_best_effort(connection: sqlite3.Connection) -> None:
    with suppress(BaseException):
        connection.set_progress_handler(None, 0)
    with suppress(BaseException):
        connection.set_authorizer(None)
    if connection.in_transaction:
        with suppress(BaseException):
            connection.execute("ROLLBACK")
