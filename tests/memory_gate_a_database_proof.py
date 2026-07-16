"""Test-only own-plugin SQLite membrane for the closed Memory Gate A proof.

The selected provider fixture runs as trusted same-process Python. Revocation,
name-mangled callbacks, SQLite authorizers, and resource budgets constrain the proof
protocol; they are not containment against deliberate Python reflection. File identity
checks likewise assume no adversarial concurrent filesystem mutation.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import stat
import time
from collections.abc import Callable, Iterable
from contextlib import closing, suppress
from dataclasses import dataclass
from pathlib import Path
from threading import RLock, get_ident
from types import MappingProxyType
from typing import Any, Literal, Protocol

from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
)
from branespace.data_layer.sqlite.database.manager import (
    database_path as core_database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.plugins.migrations import (
    PLUGIN_MIGRATION_TABLE,
    AppliedPluginMigration,
    applied_plugin_migrations,
    plugin_database_path,
)
from branespace.data_layer.sqlite.plugins.store import SQLitePluginLifecycleStore
from branespace.kernel.domain.plugins import (
    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.services.plugins.activation import (
    activation_statuses_from_events,
    manifest_contract_digest,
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


@dataclass(frozen=True, slots=True)
class MemoryGateAProviderHandlerReference:
    provider_plugin_id: str
    provider_id: str
    artifact_digest: str
    handler_selector: str
    contract_digest: str
    operation_binding_digest: str

    def __post_init__(self) -> None:
        for field_name in ("provider_plugin_id", "provider_id", "handler_selector"):
            _required_text(field_name, getattr(self, field_name))
        for field_name in ("artifact_digest", "contract_digest", "operation_binding_digest"):
            _required_sha256(field_name, getattr(self, field_name))


@dataclass(frozen=True, slots=True)
class MemoryGateAMigrationEvidence:
    migration_path: str
    name: str
    checksum: str

    def __post_init__(self) -> None:
        for field_name in ("migration_path", "name"):
            _required_text(field_name, getattr(self, field_name))
        if (
            type(self.checksum) is not str
            or len(self.checksum) != 64
            or any(character not in _HEX_DIGITS for character in self.checksum)
        ):
            raise ValueError("checksum must be 64 lowercase hexadecimal characters.")


@dataclass(frozen=True, slots=True)
class MemoryGateADatabaseFileIdentity:
    device: int
    inode: int

    def __post_init__(self) -> None:
        if type(self.device) is not int or self.device < 0:
            raise ValueError("device must be a non-negative integer.")
        if type(self.inode) is not int or self.inode < 1:
            raise ValueError("inode must be a positive integer.")


@dataclass(frozen=True, slots=True)
class SealedMemoryGateADatabaseBinding:
    app_home: Path
    provider: MemoryGateAProviderHandlerReference
    plugin_version: str
    manifest_path: Path
    manifest_digest: str
    store_id: str
    generation: str
    database_path: Path
    database_identity: MemoryGateADatabaseFileIdentity
    migrations: tuple[MemoryGateAMigrationEvidence, ...]
    seal_digest: str

    def __post_init__(self) -> None:
        if not isinstance(self.app_home, Path) or not self.app_home.is_absolute():
            raise ValueError("app_home must be an absolute Path.")
        if type(self.provider) is not MemoryGateAProviderHandlerReference:
            raise TypeError("provider must be a MemoryGateAProviderHandlerReference.")
        for field_name in (
            "plugin_version",
            "store_id",
            "generation",
        ):
            _required_text(field_name, getattr(self, field_name))
        _required_sha256("manifest_digest", self.manifest_digest)
        _required_sha256("seal_digest", self.seal_digest)
        if not isinstance(self.manifest_path, Path) or not self.manifest_path.is_absolute():
            raise ValueError("manifest_path must be an absolute Path.")
        if not isinstance(self.database_path, Path) or not self.database_path.is_absolute():
            raise ValueError("database_path must be an absolute Path.")
        if type(self.database_identity) is not MemoryGateADatabaseFileIdentity:
            raise TypeError("database_identity must be a MemoryGateADatabaseFileIdentity.")
        if type(self.migrations) is not tuple or not self.migrations:
            raise ValueError("migrations must be a non-empty tuple.")
        if not all(type(item) is MemoryGateAMigrationEvidence for item in self.migrations):
            raise TypeError("migrations must contain MemoryGateAMigrationEvidence values.")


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


def seal_existing_memory_gate_a_database(
    *,
    app_home: Path,
    provider: MemoryGateAProviderHandlerReference,
    plugin_version: str,
    manifest_path: Path,
    manifest_digest: str,
    store_id: str,
    generation: str,
    expected_migrations: Iterable[MemoryGateAMigrationEvidence],
) -> SealedMemoryGateADatabaseBinding:
    """Verify and seal an already activated and migrated private database."""

    if type(provider) is not MemoryGateAProviderHandlerReference:
        raise TypeError("provider must be a MemoryGateAProviderHandlerReference.")
    try:
        normalized_home = app_home.expanduser().resolve(strict=True)
    except (AttributeError, OSError, RuntimeError) as exc:
        raise ValueError("app_home must already exist.") from exc
    normalized_plugin_version = _required_text("plugin_version", plugin_version)
    normalized_manifest_path = _normalize_existing_manifest_path(manifest_path)
    normalized_manifest_digest = _required_sha256("manifest_digest", manifest_digest)
    normalized_store = _required_text("store_id", store_id)
    normalized_generation = _required_text("generation", generation)
    migration_snapshot = tuple(expected_migrations)
    if not migration_snapshot or not all(
        type(item) is MemoryGateAMigrationEvidence for item in migration_snapshot
    ):
        raise TypeError(
            "expected_migrations must contain at least one MemoryGateAMigrationEvidence."
        )

    database_file = plugin_database_path(
        normalized_home,
        plugin_id=provider.provider_plugin_id,
    )
    try:
        database_file = database_file.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("private database must already exist.") from exc
    identity = _read_database_file_identity(database_file)
    unsealed = SealedMemoryGateADatabaseBinding(
        app_home=normalized_home,
        provider=provider,
        plugin_version=normalized_plugin_version,
        manifest_path=normalized_manifest_path,
        manifest_digest=normalized_manifest_digest,
        store_id=normalized_store,
        generation=normalized_generation,
        database_path=database_file,
        database_identity=identity,
        migrations=migration_snapshot,
        seal_digest="sha256:" + ("0" * 64),
    )
    binding = SealedMemoryGateADatabaseBinding(
        **{
            field_name: getattr(unsealed, field_name)
            for field_name in unsealed.__dataclass_fields__
            if field_name != "seal_digest"
        },
        seal_digest=_database_binding_digest(unsealed),
    )
    _revalidate_binding_shape(binding)
    connection = _open_existing_database(binding, mode=MEMORY_GATE_A_READ_MODE)
    connection.close()
    return binding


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


def invoke_memory_gate_a_provider(
    *,
    binding: SealedMemoryGateADatabaseBinding,
    mode: MemoryGateADatabaseMode,
    handler: Callable[[Any, MemoryGateAOwnDatabaseContext], Any],
    request: Any,
    delivery_key: str | None = None,
    payload_digest: str | None = None,
    fault_hook: MemoryGateADatabaseFaultHook | None = None,
    cancelled: Callable[[], bool] | None = None,
    revalidate: Callable[[], None] | None = None,
) -> MemoryGateAProviderInvocationResult:
    """Invoke the already-selected provider and validate its exact acknowledgement."""

    if type(binding) is not SealedMemoryGateADatabaseBinding:
        raise TypeError("binding must be an exact SealedMemoryGateADatabaseBinding.")
    if mode not in {MEMORY_GATE_A_READ_MODE, MEMORY_GATE_A_WRITE_MODE}:
        raise ValueError("mode is invalid.")
    if not callable(handler):
        raise TypeError("handler must be callable.")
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
    try:
        controller = _MemoryGateADatabaseController(
            binding=binding,
            mode=mode,
            delivery_key=delivery_key,
            payload_digest=payload_digest,
            fault_hook=fault_hook,
            cancelled=cancelled,
            revalidate=revalidate,
        )
    except _KnownDatabaseFailure:
        return MemoryGateAProviderInvocationResult(
            invocation_state="failed",
            acknowledgement=None,
            database=MemoryGateADatabaseInvocationSnapshot(
                mode=mode,
                state="failed",
                poisoned=True,
                evidence=None,
            ),
        )
    provider_context = MemoryGateAOwnDatabaseContext(controller.with_own_database)
    acknowledgement: Any | None = None
    try:
        controller._require_not_cancelled()
        controller._require_revalidated()
        raw_acknowledgement = handler(request, provider_context)
        acknowledgement = _snapshot_inert(raw_acknowledgement)
    except BaseException:
        acknowledgement = None
    finally:
        provider_context._revoke()
    snapshot = controller.freeze_and_revoke()

    if snapshot.state == "outcome_unknown":
        return MemoryGateAProviderInvocationResult(
            invocation_state="outcome_unknown",
            acknowledgement=None,
            database=snapshot,
        )
    if not validate_memory_gate_a_provider_acknowledgement(
        snapshot=snapshot,
        acknowledgement=acknowledgement,
    ):
        return MemoryGateAProviderInvocationResult(
            invocation_state="failed",
            acknowledgement=None,
            database=snapshot,
        )
    return MemoryGateAProviderInvocationResult(
        invocation_state="completed",
        acknowledgement=dict(acknowledgement),
        database=snapshot,
    )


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


def _open_existing_database(
    binding: SealedMemoryGateADatabaseBinding,
    *,
    mode: MemoryGateADatabaseMode,
) -> sqlite3.Connection:
    _revalidate_binding_shape(binding)
    _revalidate_database_path(binding, allow_rollback_journal=False)
    sqlite_mode = "ro" if mode == MEMORY_GATE_A_READ_MODE else "rw"
    try:
        connection = sqlite3.connect(
            f"{binding.database_path.as_uri()}?mode={sqlite_mode}",
            uri=True,
            isolation_level=None,
            timeout=_DATABASE_BUSY_TIMEOUT_MS / 1000,
            cached_statements=0,
        )
    except BaseException as exc:
        raise _KnownDatabaseFailure from exc
    try:
        connection.row_factory = sqlite3.Row
        connection.execute(f"PRAGMA busy_timeout = {_DATABASE_BUSY_TIMEOUT_MS}")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA trusted_schema = OFF")
        if mode == MEMORY_GATE_A_READ_MODE:
            connection.execute("PRAGMA query_only = ON")
        _configure_connection_limits(connection)
        disable_extension = getattr(connection, "enable_load_extension", None)
        if disable_extension is not None:
            disable_extension(False)
        _revalidate_open_database(
            connection,
            binding=binding,
            allow_rollback_journal=False,
        )
        if _pragma_integer(connection, "foreign_keys") != 1:
            raise _KnownDatabaseFailure
        if mode == MEMORY_GATE_A_READ_MODE and _pragma_integer(connection, "query_only") != 1:
            raise _KnownDatabaseFailure
        return connection
    except BaseException as exc:
        connection.close()
        raise _KnownDatabaseFailure from exc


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


def _revalidate_open_database(
    connection: sqlite3.Connection,
    *,
    binding: SealedMemoryGateADatabaseBinding,
    allow_rollback_journal: bool,
) -> None:
    _revalidate_binding_shape(binding)
    _revalidate_database_path(binding, allow_rollback_journal=allow_rollback_journal)
    database_list = connection.execute("PRAGMA database_list").fetchall()
    main_databases = [row for row in database_list if row[1] == "main"]
    if len(main_databases) != 1 or any(
        row[1] != "main" and (row[1] != "temp" or row[2] != "") for row in database_list
    ):
        raise _KnownDatabaseFailure
    _sequence, database_name, database_path_value = main_databases[0]
    if database_name != "main" or type(database_path_value) is not str:
        raise _KnownDatabaseFailure
    if Path(database_path_value).resolve(strict=True) != binding.database_path:
        raise _KnownDatabaseFailure
    journal_mode = connection.execute("PRAGMA journal_mode").fetchone()
    if journal_mode is None or str(journal_mode[0]).casefold() != "delete":
        raise _KnownDatabaseFailure
    integrity = tuple(tuple(row) for row in connection.execute("PRAGMA integrity_check"))
    if integrity != (("ok",),):
        raise _KnownDatabaseFailure
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise _KnownDatabaseFailure
    _validate_migration_ledger(
        applied_plugin_migrations(connection),
        binding=binding,
    )


def _validate_migration_ledger(
    applied: tuple[AppliedPluginMigration, ...],
    *,
    binding: SealedMemoryGateADatabaseBinding,
) -> None:
    if len(applied) != len(binding.migrations):
        raise _KnownDatabaseFailure
    for sequence, (actual, expected) in enumerate(
        zip(applied, binding.migrations, strict=True),
        start=1,
    ):
        if (
            actual.sequence != sequence
            or actual.migration_path != expected.migration_path
            or actual.name != expected.name
            or actual.checksum != expected.checksum
            or actual.plugin_id != binding.provider.provider_plugin_id
            or actual.plugin_version != binding.plugin_version
            or actual.manifest_digest != binding.manifest_digest
            or type(actual.applied_at) is not str
            or not actual.applied_at
        ):
            raise _KnownDatabaseFailure


def _revalidate_binding_shape(binding: SealedMemoryGateADatabaseBinding) -> None:
    if type(binding) is not SealedMemoryGateADatabaseBinding:
        raise _KnownDatabaseFailure
    if _database_binding_digest(binding) != binding.seal_digest:
        raise _KnownDatabaseFailure
    derived_path = plugin_database_path(
        binding.app_home,
        plugin_id=binding.provider.provider_plugin_id,
    )
    try:
        resolved_path = derived_path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise _KnownDatabaseFailure from exc
    if resolved_path != binding.database_path or derived_path != resolved_path:
        raise _KnownDatabaseFailure
    _revalidate_activation(binding)


def _revalidate_activation(binding: SealedMemoryGateADatabaseBinding) -> None:
    core_path = core_database_path(binding.app_home)
    try:
        with closing(connect_readonly_database(core_path)) as connection:
            lifecycle = SQLitePluginLifecycleStore(connection).get(
                binding.provider.provider_plugin_id
            )
            events = SQLiteEventStore(connection)
            activation_events = events.list_events_by_type(
                event_types=(
                    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    PLUGIN_ACTIVATION_FAILED_EVENT_TYPE,
                )
            )
            statuses = activation_statuses_from_events(activation_events)
            status = statuses.get(binding.provider.provider_plugin_id)
            status_event = None if status is None else events.get_event(status.event_id)
            manifest_digest = _current_manifest_digest(binding.manifest_path)
    except BaseException as exc:
        raise _KnownDatabaseFailure from exc
    if (
        lifecycle is None
        or lifecycle.plugin_id != binding.provider.provider_plugin_id
        or lifecycle.version != binding.plugin_version
        or lifecycle.state is not PluginLifecycleState.ENABLED
        or lifecycle.manifest_path != str(binding.manifest_path)
        or manifest_digest != binding.manifest_digest
        or status is None
        or not status.activated
        or status.version != binding.plugin_version
        or status.manifest_path != str(binding.manifest_path)
        or status.manifest_digest != binding.manifest_digest
        or status.runtime_artifact_revision is not None
        or status_event is None
        or status_event.event_type != PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
        or status_event.source != PLUGIN_EVENT_SOURCE
        or status_event.actor_id is not None
        or dict(status_event.payload)
        != {
            "manifest_digest": binding.manifest_digest,
            "manifest_path": lifecycle.manifest_path,
            "name": lifecycle.name,
            "plugin_id": binding.provider.provider_plugin_id,
            "version": binding.plugin_version,
        }
    ):
        raise _KnownDatabaseFailure


def _normalize_existing_manifest_path(value: Path) -> Path:
    if not isinstance(value, Path) or not value.is_absolute():
        raise ValueError("manifest_path must be an absolute Path.")
    try:
        metadata = value.lstat()
        resolved = value.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("manifest_path must be an existing regular file.") from exc
    if (
        resolved != value
        or stat.S_ISLNK(metadata.st_mode)
        or not stat.S_ISREG(metadata.st_mode)
        or metadata.st_nlink != 1
    ):
        raise ValueError("manifest_path must be one canonical regular file.")
    return value


def _current_manifest_digest(manifest_path_value: Path) -> str:
    try:
        manifest_path = manifest_path_value
        metadata = manifest_path.lstat()
        if (
            not manifest_path.is_absolute()
            or stat.S_ISLNK(metadata.st_mode)
            or not stat.S_ISREG(metadata.st_mode)
            or metadata.st_nlink != 1
            or manifest_path.resolve(strict=True) != manifest_path
            or metadata.st_size < 1
            or metadata.st_size > 1_048_576
        ):
            raise _KnownDatabaseFailure
        raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if type(raw_manifest) is not dict:
            raise _KnownDatabaseFailure
        return manifest_contract_digest(PluginManifest.from_mapping(raw_manifest))
    except _KnownDatabaseFailure:
        raise
    except BaseException as exc:
        raise _KnownDatabaseFailure from exc


def _manifest_path_digest(manifest_path: Path) -> str:
    return "sha256:" + hashlib.sha256(str(manifest_path).encode("utf-8")).hexdigest()


def _database_binding_digest(binding: SealedMemoryGateADatabaseBinding) -> str:
    payload = {
        "app_home": str(binding.app_home),
        "provider": {
            field_name: getattr(binding.provider, field_name)
            for field_name in binding.provider.__dataclass_fields__
        },
        "plugin_version": binding.plugin_version,
        "manifest_path": str(binding.manifest_path),
        "manifest_digest": binding.manifest_digest,
        "store_id": binding.store_id,
        "generation": binding.generation,
        "database_path": str(binding.database_path),
        "database_identity": {
            "device": binding.database_identity.device,
            "inode": binding.database_identity.inode,
        },
        "migrations": [
            {field_name: getattr(item, field_name) for field_name in item.__dataclass_fields__}
            for item in binding.migrations
        ],
    }
    encoded = json.dumps(payload, allow_nan=False, separators=(",", ":"), sort_keys=True)
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _revalidate_database_path(
    binding: SealedMemoryGateADatabaseBinding,
    *,
    allow_rollback_journal: bool,
) -> None:
    database_file = binding.database_path
    try:
        file_stat = database_file.lstat()
    except OSError as exc:
        raise _KnownDatabaseFailure from exc
    if (
        stat.S_ISLNK(file_stat.st_mode)
        or not stat.S_ISREG(file_stat.st_mode)
        or file_stat.st_nlink != 1
        or database_file.resolve(strict=True) != database_file
    ):
        raise _KnownDatabaseFailure
    identity = MemoryGateADatabaseFileIdentity(device=file_stat.st_dev, inode=file_stat.st_ino)
    if identity != binding.database_identity:
        raise _KnownDatabaseFailure
    parent = database_file.parent
    while parent != binding.app_home:
        try:
            parent_stat = parent.lstat()
        except OSError as exc:
            raise _KnownDatabaseFailure from exc
        if stat.S_ISLNK(parent_stat.st_mode) or not stat.S_ISDIR(parent_stat.st_mode):
            raise _KnownDatabaseFailure
        if parent.parent == parent:
            raise _KnownDatabaseFailure
        parent = parent.parent
    if parent != binding.app_home:
        raise _KnownDatabaseFailure
    try:
        home_stat = binding.app_home.lstat()
    except OSError as exc:
        raise _KnownDatabaseFailure from exc
    if stat.S_ISLNK(home_stat.st_mode) or not stat.S_ISDIR(home_stat.st_mode):
        raise _KnownDatabaseFailure
    if Path(f"{database_file}-wal").exists() or Path(f"{database_file}-shm").exists():
        raise _KnownDatabaseFailure
    if not allow_rollback_journal and Path(f"{database_file}-journal").exists():
        raise _KnownDatabaseFailure


def _read_database_file_identity(path: Path) -> MemoryGateADatabaseFileIdentity:
    file_stat = path.lstat()
    if (
        stat.S_ISLNK(file_stat.st_mode)
        or not stat.S_ISREG(file_stat.st_mode)
        or file_stat.st_nlink != 1
    ):
        raise ValueError("fixture database must be one regular, unlinked file.")
    return MemoryGateADatabaseFileIdentity(device=file_stat.st_dev, inode=file_stat.st_ino)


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
