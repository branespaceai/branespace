from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import RFC_4122, UUID

from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.extensions.runtime.store import (
    SQLiteRuntimeStore,
    encode_runtime_payload,
)
from branespace.data_layer.sqlite.serialization.json_codec import (
    JsonCodecError,
    decode_json,
    encode_canonical_json,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_DELEGATION_SCHEMA_ID,
    SEQUENTIAL_RUN_DELEGATION_SCHEMA_VERSION,
    SequentialRunDelegation,
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
    SequentialRunDelegationValidationError,
    validate_sequential_run_delegation_payload,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    MoveState,
    Run,
    RunState,
    RuntimeValidationError,
    require_non_empty,
)
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationCompareAndSetError,
    SequentialRunDelegationPersistenceError,
    SequentialRunMovePrefixSummary,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

_COLUMNS = (
    "schema_id",
    "schema_version",
    "delegation_id",
    "challenge_id",
    "invocation_id",
    "job_id",
    "run_id",
    "delegation_scope_json",
    "delegation_scope_digest",
    "state",
    "revision",
    "allowance_reserved",
    "next_allowance_ordinal",
    "active_operation_id",
    "state_changed_at",
    "terminal_at",
    "terminal_reason",
)
_COLUMNS_SQL = ",\n                ".join(_COLUMNS)


class SQLiteSequentialRunDelegationStore:
    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        transactions: SQLiteUnitOfWork | None = None,
    ) -> None:
        self._connection = connection
        self._transactions = transactions

    def create(
        self,
        *,
        scope: TransactionScope,
        delegation: SequentialRunDelegation,
    ) -> SequentialRunDelegation:
        self._require_write_scope(scope)
        exact = _revalidate_delegation(delegation)
        if (
            exact.state is not SequentialRunDelegationState.ACTIVE
            or exact.revision != 1
            or exact.allowance_reserved != 0
            or exact.next_allowance_ordinal != 1
            or exact.active_operation_id is not None
            or exact.terminal_at is not None
            or exact.terminal_reason is not None
            or exact.state_changed_at != exact.scope.consumed_at
        ):
            raise SequentialRunDelegationPersistenceError(
                "new delegation must be the exact active initial record."
            )
        values = _record_values(exact)
        try:
            row = self._connection.execute(
                f"""
                INSERT INTO agent_run_sequential_delegations ({_COLUMNS_SQL})
                VALUES ({", ".join("?" for _ in _COLUMNS)})
                RETURNING {_COLUMNS_SQL}
                """,
                values,
            ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise SequentialRunDelegationPersistenceError(
                "sequential Run delegation could not be persisted exactly."
            ) from exc
        persisted = _record_from_required_row(row)
        if persisted != exact:
            raise SequentialRunDelegationPersistenceError(
                "sequential Run delegation readback did not match the write."
            )
        return persisted

    def get(self, delegation_id: str) -> SequentialRunDelegation | None:
        exact_id = _require_uuid("delegation_id", delegation_id)
        try:
            row = self._connection.execute(
                f"""
                SELECT {_COLUMNS_SQL}
                FROM agent_run_sequential_delegations
                WHERE delegation_id = ?
                """,
                (exact_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise SequentialRunDelegationPersistenceError(
                "sequential Run delegation could not be read."
            ) from exc
        return None if row is None else _record_from_row(row)

    def get_move_prefix(self, run_id: str) -> SequentialRunMovePrefixSummary | None:
        exact_id = _require_uuid("run_id", run_id)
        try:
            row = self._connection.execute(
                """
                SELECT delegation_id, run_id, move_count, last_move_id, last_move_state
                FROM agent_run_sequential_move_prefixes
                WHERE run_id = ?
                """,
                (exact_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise SequentialRunDelegationPersistenceError(
                "sequential Move prefix could not be read."
            ) from exc
        if row is None:
            return None
        try:
            state = None if row["last_move_state"] is None else MoveState(row["last_move_state"])
            return SequentialRunMovePrefixSummary(
                delegation_id=row["delegation_id"],
                run_id=row["run_id"],
                move_count=row["move_count"],
                last_move_id=row["last_move_id"],
                last_move_state=state,
            )
        except (TypeError, ValueError) as exc:
            raise SequentialRunDelegationPersistenceError(
                "durable sequential Move prefix is invalid."
            ) from exc

    def compare_and_set(
        self,
        *,
        scope: TransactionScope,
        expected_revision: int,
        expected_state: SequentialRunDelegationState,
        replacement: SequentialRunDelegation,
    ) -> SequentialRunDelegation:
        self._require_write_scope(scope)
        if type(expected_revision) is not int or expected_revision < 1:
            raise SequentialRunDelegationPersistenceError(
                "expected delegation revision must be positive."
            )
        if not isinstance(expected_state, SequentialRunDelegationState):
            raise SequentialRunDelegationPersistenceError("expected delegation state is invalid.")
        exact = _revalidate_delegation(replacement)
        current = self.get(exact.delegation_id)
        if (
            current is None
            or current.revision != expected_revision
            or current.state is not expected_state
        ):
            raise SequentialRunDelegationCompareAndSetError(
                "sequential Run delegation compare-and-set lost."
            )
        _require_exact_replacement(current=current, replacement=exact)
        try:
            row = self._connection.execute(
                """
                UPDATE agent_run_sequential_delegations
                SET state = ?,
                    revision = ?,
                    allowance_reserved = ?,
                    next_allowance_ordinal = ?,
                    active_operation_id = ?,
                    state_changed_at = ?,
                    terminal_at = ?,
                    terminal_reason = ?
                WHERE delegation_id = ?
                  AND revision = ?
                  AND state = ?
                RETURNING
                    schema_id, schema_version, delegation_id, challenge_id,
                    invocation_id, job_id, run_id, delegation_scope_json,
                    delegation_scope_digest, state, revision, allowance_reserved,
                    next_allowance_ordinal, active_operation_id, state_changed_at,
                    terminal_at, terminal_reason
                """,
                (
                    exact.state.value,
                    exact.revision,
                    exact.allowance_reserved,
                    exact.next_allowance_ordinal,
                    exact.active_operation_id,
                    exact.state_changed_at,
                    exact.terminal_at,
                    None if exact.terminal_reason is None else exact.terminal_reason.value,
                    exact.delegation_id,
                    expected_revision,
                    expected_state.value,
                ),
            ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise SequentialRunDelegationPersistenceError(
                "sequential Run delegation replacement was rejected."
            ) from exc
        if row is None:
            raise SequentialRunDelegationCompareAndSetError(
                "sequential Run delegation compare-and-set lost."
            )
        persisted = _record_from_required_row(row)
        if persisted != exact:
            raise SequentialRunDelegationPersistenceError(
                "sequential Run delegation replacement readback did not match."
            )
        return persisted

    def _require_write_scope(self, scope: TransactionScope) -> None:
        if self._transactions is None:
            raise SequentialRunDelegationPersistenceError(
                "delegation store is not configured for writes."
            )
        self._transactions.require_active_for_connection(
            scope,
            connection=self._connection,
        )


class SQLiteSequentialInitializationRuntimeStore(SQLiteRuntimeStore):
    """Runtime adapter pinning preallocated Job/Run ids for one initialization."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        job_id: str,
        run_id: str,
    ) -> None:
        super().__init__(connection)
        self._pinned_job_id = _require_uuid("job_id", job_id)
        self._pinned_run_id = _require_uuid("run_id", run_id)
        self._job_created = False
        self._run_created = False

    def create_job(self, *, job_type: str, payload: Mapping[str, Any]) -> Job:
        if self._job_created:
            raise RuntimeValidationError("pinned runtime Job id was already consumed.")
        normalized_job_type = require_non_empty("job_type", job_type)
        payload_json = encode_runtime_payload(payload)
        self._connection.execute(
            """
            INSERT INTO jobs (id, job_type, state, payload_json)
            VALUES (?, ?, ?, ?)
            """,
            (
                self._pinned_job_id,
                normalized_job_type,
                JobState.QUEUED.value,
                payload_json,
            ),
        )
        self._job_created = True
        return self._job_by_id(self._pinned_job_id)

    def create_run(self, *, job_id: str) -> Run:
        if self._run_created:
            raise RuntimeValidationError("pinned runtime Run id was already consumed.")
        normalized_job_id = require_non_empty("job_id", job_id)
        if normalized_job_id != self._pinned_job_id:
            raise RuntimeValidationError("pinned runtime Run has the wrong Job id.")
        try:
            self._connection.execute(
                """
                INSERT INTO runs (id, job_id, state)
                VALUES (?, ?, ?)
                """,
                (self._pinned_run_id, normalized_job_id, RunState.QUEUED.value),
            )
        except sqlite3.IntegrityError as exc:
            raise RuntimeValidationError(f"job not found: {normalized_job_id}.") from exc
        self._run_created = True
        return self._run_by_id(self._pinned_run_id)


def read_sequential_run_delegation(
    path: Path,
    *,
    delegation_id: str,
) -> SequentialRunDelegation | None:
    """Read one delegation through a fresh read-only SQLite connection."""

    try:
        connection = connect_readonly_database(path)
        try:
            return SQLiteSequentialRunDelegationStore(connection).get(delegation_id)
        finally:
            connection.close()
    except (OSError, sqlite3.Error) as exc:
        raise SequentialRunDelegationPersistenceError(
            "sequential Run delegation could not be read."
        ) from exc


def _record_values(record: SequentialRunDelegation) -> tuple[object, ...]:
    try:
        scope_json = encode_canonical_json(dict(record.scope.payload))
    except JsonCodecError as exc:
        raise SequentialRunDelegationPersistenceError(
            "delegation scope could not be encoded canonically."
        ) from exc
    return (
        SEQUENTIAL_RUN_DELEGATION_SCHEMA_ID,
        SEQUENTIAL_RUN_DELEGATION_SCHEMA_VERSION,
        record.delegation_id,
        record.scope.challenge_id,
        record.scope.invocation_id,
        record.scope.job_id,
        record.scope.run_id,
        scope_json,
        record.delegation_scope_digest,
        record.state.value,
        record.revision,
        record.allowance_reserved,
        record.next_allowance_ordinal,
        record.active_operation_id,
        record.state_changed_at,
        record.terminal_at,
        None if record.terminal_reason is None else record.terminal_reason.value,
    )


def _record_from_required_row(row: sqlite3.Row | None) -> SequentialRunDelegation:
    if row is None:
        raise SequentialRunDelegationPersistenceError(
            "delegation write returned no durable record."
        )
    return _record_from_row(row)


def _record_from_row(row: sqlite3.Row) -> SequentialRunDelegation:
    try:
        scope = decode_json(row["delegation_scope_json"])
        payload = {
            "schema_id": row["schema_id"],
            "schema_version": row["schema_version"],
            "scope": scope,
            "delegation_scope_digest": row["delegation_scope_digest"],
            "state": row["state"],
            "revision": row["revision"],
            "allowance_reserved": row["allowance_reserved"],
            "next_allowance_ordinal": row["next_allowance_ordinal"],
            "active_operation_id": row["active_operation_id"],
            "state_changed_at": row["state_changed_at"],
            "terminal_at": row["terminal_at"],
            "terminal_reason": row["terminal_reason"],
        }
        return SequentialRunDelegation.from_payload(payload)
    except (
        JsonCodecError,
        SequentialRunDelegationValidationError,
        IndexError,
        KeyError,
        TypeError,
        ValueError,
    ) as exc:
        raise SequentialRunDelegationPersistenceError(
            "durable sequential Run delegation is invalid."
        ) from exc


def _revalidate_delegation(value: object) -> SequentialRunDelegation:
    if type(value) is not SequentialRunDelegation:
        raise SequentialRunDelegationPersistenceError(
            "sequential Run delegation is not an exact domain value."
        )
    try:
        validate_sequential_run_delegation_payload(value.to_payload())
    except SequentialRunDelegationValidationError as exc:
        raise SequentialRunDelegationPersistenceError(
            "sequential Run delegation is not exact."
        ) from exc
    return value


def _require_exact_replacement(
    *,
    current: SequentialRunDelegation,
    replacement: SequentialRunDelegation,
) -> None:
    if (
        replacement.scope != current.scope
        or replacement.delegation_scope_digest != current.delegation_scope_digest
        or replacement.revision != current.revision + 1
        or replacement.state_changed_at < current.state_changed_at
    ):
        raise SequentialRunDelegationPersistenceError(
            "delegation replacement does not preserve exact CAS lineage."
        )
    if current.state in {
        SequentialRunDelegationState.CLOSED,
        SequentialRunDelegationState.QUARANTINED,
    }:
        raise SequentialRunDelegationPersistenceError("terminal delegation cannot be replaced.")
    if replacement.state is SequentialRunDelegationState.REVOKED:
        if current.state is SequentialRunDelegationState.REVOKED:
            if (
                current.active_operation_id is None
                or replacement.active_operation_id is not None
                or replacement.allowance_reserved != current.allowance_reserved
                or replacement.next_allowance_ordinal != current.next_allowance_ordinal
                or replacement.terminal_at != current.terminal_at
                or replacement.terminal_reason is not current.terminal_reason
            ):
                raise SequentialRunDelegationPersistenceError(
                    "revoked delegation replacement is not an exact active-operation clearance."
                )
        elif current.state not in {
            SequentialRunDelegationState.ACTIVE,
            SequentialRunDelegationState.EXHAUSTED,
            SequentialRunDelegationState.EXPIRED,
        }:
            raise SequentialRunDelegationPersistenceError(
                "delegation revocation source is invalid."
            )
    if replacement.state is SequentialRunDelegationState.CLOSED and (
        (
            replacement.terminal_reason is SequentialRunDelegationTerminalReason.RUN_CANCELLED
            and current.state is not SequentialRunDelegationState.REVOKED
        )
        or (
            replacement.terminal_reason
            in {
                SequentialRunDelegationTerminalReason.RUN_COMPLETED,
                SequentialRunDelegationTerminalReason.RUN_FAILED,
            }
            and current.state
            not in {
                SequentialRunDelegationState.ACTIVE,
                SequentialRunDelegationState.EXHAUSTED,
                SequentialRunDelegationState.EXPIRED,
            }
        )
    ):
        raise SequentialRunDelegationPersistenceError("delegation closure source is invalid.")


def _require_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise SequentialRunDelegationPersistenceError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise SequentialRunDelegationPersistenceError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        ) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise SequentialRunDelegationPersistenceError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    return value
