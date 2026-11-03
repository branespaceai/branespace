from __future__ import annotations

import sqlite3
from contextlib import nullcontext
from dataclasses import dataclass
from functools import wraps

from branespace.data_layer.sqlite.relevance.queries.journal import (
    SQLiteQueryJournal,
    query_mutation,
)
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.relevance.query_history import invalid_query_history
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationRecord,
    RelevanceQueryOperationState,
    RelevanceQueryOperationValidationError,
)
from branespace.kernel.ports.relevance.relevance_queries import (
    RelevanceQueryOperationConflict as RelevanceQueryOperationConflict,
)
from branespace.kernel.ports.relevance.relevance_queries import (
    RelevanceQueryRouteBusy as RelevanceQueryRouteBusy,
)

_COLUMNS = """
operation_id, operation_nonce, operation_kind, runtime_generation, route_key_digest,
operation_route_digest, source_plugin_id, authority_id, caller_plugin_id,
purpose_id, focus_digest, authority_scope_digest, state, failure_code,
created_at, updated_at, nonce_consumed_at, terminal_at, focus_session_id, availability_proven,
provider_plugin_id
"""


def _journaled(method):
    @wraps(method)
    def mutate(self, **kwargs):
        with query_mutation(self._connection):
            previous = self.get(kwargs["operation_id"])
            record = method(self, **kwargs)
            if record != previous:
                self._journal.append(record, previous)
            return record

    return mutate


@dataclass(frozen=True, slots=True)
class _AvailabilityRevision:
    owner: SQLiteRelevanceQueryOperationStore
    data_version: int
    total_changes: int


class SQLiteRelevanceQueryOperationStore:
    def __init__(self, connection: sqlite3.Connection, *, transactions=None) -> None:
        self._connection = connection
        self._transactions = transactions
        self._journal = SQLiteQueryJournal(connection)

    def capture_availability_revision(self) -> _AvailabilityRevision:
        """Fence local availability reads without retaining the SQLite writer.

        data_version is connection-local and detects other connections' commits,
        including change-back. total_changes additionally detects this
        connection's writes. Neither value is durable identity or authority.
        """
        if self._connection.in_transaction:
            raise RelevanceQueryOperationConflict(
                "Query availability capture requires no active transaction."
            )
        return _AvailabilityRevision(self, self._data_version(), self._connection.total_changes)

    def availability_revision_matches(self, revision: object) -> bool:
        """Check under the settlement owner's BEGIN IMMEDIATE, before any write."""
        if not self._connection.in_transaction:
            raise RelevanceQueryOperationConflict(
                "Query availability comparison requires the settlement transaction."
            )
        return (
            type(revision) is _AvailabilityRevision
            and revision.owner is self
            and revision.data_version == self._data_version()
            and revision.total_changes == self._connection.total_changes
        )

    def _data_version(self) -> int:
        cursor = self._connection.execute("PRAGMA main.data_version")
        try:
            row = cursor.fetchone()
        finally:
            cursor.close()
        if row is None or type(row[0]) is not int:
            raise RelevanceQueryOperationConflict("Query availability revision is unavailable.")
        return row[0]

    @_journaled
    def create(
        self,
        *,
        operation_id: str,
        operation_nonce: str,
        operation_kind: RelevanceQueryOperationKind,
        runtime_generation: str,
        route_key_digest: str,
        operation_route_digest: str,
        source_plugin_id: str,
        authority_id: str,
        caller_plugin_id: str,
        purpose_id: str,
        focus_digest: str,
        now: str,
        focus_session_id: str | None = None,
        provider_plugin_id: str | None = None,
    ) -> RelevanceQueryOperationRecord:
        candidate = RelevanceQueryOperationRecord(
            operation_id=operation_id,
            operation_nonce=operation_nonce,
            operation_kind=operation_kind,
            runtime_generation=runtime_generation,
            route_key_digest=route_key_digest,
            operation_route_digest=operation_route_digest,
            source_plugin_id=source_plugin_id,
            authority_id=authority_id,
            caller_plugin_id=caller_plugin_id,
            purpose_id=purpose_id,
            focus_digest=focus_digest,
            authority_scope_digest=None,
            state=RelevanceQueryOperationState.PREPARED,
            failure_code=None,
            created_at=now,
            updated_at=now,
            nonce_consumed_at=None,
            terminal_at=None,
            focus_session_id=focus_session_id,
            provider_plugin_id=provider_plugin_id,
        )
        try:
            row = self._connection.execute(
                f"""
                INSERT INTO relevance_query_operations ({_COLUMNS})
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 'prepared', NULL,
                        ?, ?, NULL, NULL, ?, 0, ?)
                ON CONFLICT (route_key_digest) WHERE state IN ('prepared', 'in_flight')
                DO NOTHING
                RETURNING {_COLUMNS}
                """,
                (
                    candidate.operation_id,
                    candidate.operation_nonce,
                    candidate.operation_kind.value,
                    candidate.runtime_generation,
                    candidate.route_key_digest,
                    candidate.operation_route_digest,
                    candidate.source_plugin_id,
                    candidate.authority_id,
                    candidate.caller_plugin_id,
                    candidate.purpose_id,
                    candidate.focus_digest,
                    candidate.created_at,
                    candidate.updated_at,
                    candidate.focus_session_id,
                    candidate.provider_plugin_id,
                ),
            ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise RelevanceQueryOperationConflict(
                "relevance query operation could not be created."
            ) from exc
        if row is None:
            raise RelevanceQueryRouteBusy("relevance query route already has an active operation.")
        return _required_record(row)

    def get(self, operation_id: str) -> RelevanceQueryOperationRecord | None:
        with self._snapshot():
            row = self._connection.execute(
                f"SELECT {_COLUMNS} FROM relevance_query_operations WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
            return self._journal.require_projection(
                operation_id, None if row is None else _record(row)
            )

    @_journaled
    def bind_authority_scope(
        self,
        *,
        operation_id: str,
        operation_nonce: str,
        authority_scope_digest: str,
        now: str,
    ) -> RelevanceQueryOperationRecord:
        row = self._connection.execute(
            f"""
            UPDATE relevance_query_operations
            SET authority_scope_digest = ?, updated_at = ?
            WHERE operation_id = ?
              AND operation_nonce = ?
              AND state = 'prepared'
              AND (authority_scope_digest IS NULL OR authority_scope_digest = ?)
            RETURNING {_COLUMNS}
            """,
            (
                authority_scope_digest,
                now,
                operation_id,
                operation_nonce,
                authority_scope_digest,
            ),
        ).fetchone()
        if row is None:
            raise RelevanceQueryOperationConflict(
                "relevance query authority scope lost its operation fence."
            )
        return _required_record(row)

    @_journaled
    def consume_nonce(
        self,
        *,
        operation_id: str,
        operation_nonce: str,
        operation_kind: RelevanceQueryOperationKind,
        authority_scope_digest: str,
        now: str,
    ) -> RelevanceQueryOperationRecord:
        kind = RelevanceQueryOperationKind(operation_kind)
        row = self._connection.execute(
            f"""
            UPDATE relevance_query_operations
            SET state = 'in_flight', nonce_consumed_at = ?, updated_at = ?
            WHERE operation_id = ?
              AND operation_nonce = ?
              AND operation_kind = ?
              AND authority_scope_digest = ?
              AND state = 'prepared'
            RETURNING {_COLUMNS}
            """,
            (
                now,
                now,
                operation_id,
                operation_nonce,
                kind.value,
                authority_scope_digest,
            ),
        ).fetchone()
        if row is None:
            raise RelevanceQueryOperationConflict("relevance query operation nonce is unavailable.")
        return _required_record(row)

    @_journaled
    def terminalize(
        self,
        *,
        operation_id: str,
        expected_state: RelevanceQueryOperationState,
        terminal_state: RelevanceQueryOperationState,
        failure_code: str | None,
        now: str,
        availability_proven: bool = False,
    ) -> RelevanceQueryOperationRecord:
        expected = RelevanceQueryOperationState(expected_state)
        terminal = RelevanceQueryOperationState(terminal_state)
        if type(availability_proven) is not bool or (
            availability_proven and terminal is not RelevanceQueryOperationState.SUCCEEDED
        ):
            raise RelevanceQueryOperationValidationError(
                "availability proof requires a successful query operation."
            )
        if terminal is RelevanceQueryOperationState.SUCCEEDED:
            if expected is not RelevanceQueryOperationState.IN_FLIGHT or failure_code is not None:
                raise RelevanceQueryOperationValidationError(
                    "successful relevance terminalization is invalid."
                )
        elif terminal is RelevanceQueryOperationState.FAILED:
            if expected is not RelevanceQueryOperationState.PREPARED or failure_code is None:
                raise RelevanceQueryOperationValidationError(
                    "failed relevance terminalization is invalid."
                )
        elif terminal in {
            RelevanceQueryOperationState.OUTCOME_UNKNOWN,
            RelevanceQueryOperationState.RESPONSE_REJECTED,
        }:
            if expected is not RelevanceQueryOperationState.IN_FLIGHT or failure_code is None:
                raise RelevanceQueryOperationValidationError(
                    "dispatched unsuccessful relevance terminalization is invalid."
                )
        else:
            raise RelevanceQueryOperationValidationError("terminal_state must be terminal.")
        row = self._connection.execute(
            f"""
            UPDATE relevance_query_operations
            SET state = ?, failure_code = ?, terminal_at = ?, updated_at = ?,
                availability_proven = ?
            WHERE operation_id = ? AND state = ?
              AND ((? != 'response_rejected' AND ? = 0) OR operation_kind = 'query')
            RETURNING {_COLUMNS}
            """,
            (
                terminal.value,
                failure_code,
                now,
                now,
                int(availability_proven),
                operation_id,
                expected.value,
                terminal.value,
                int(availability_proven),
            ),
        ).fetchone()
        if row is None:
            replay = self.get(operation_id)
            if replay is not None and (
                replay.state is terminal
                and replay.failure_code == failure_code
                and replay.availability_proven is availability_proven
            ):
                return replay
            raise RelevanceQueryOperationConflict(
                "relevance query terminalization lost its operation fence."
            )
        return _required_record(row)

    def recover_prior_runtime(
        self,
        *,
        runtime_generation: str,
        now: str,
    ) -> tuple[int, int]:
        # Recovery only records the absence of the prior process. It never
        # retries an invocation and never calls a provider.
        prepared, unknown = 0, 0
        with query_mutation(self._connection):
            while records := self.list_prior_runtime_pending(runtime_generation=runtime_generation):
                for record in records:
                    before_dispatch = record.state is RelevanceQueryOperationState.PREPARED
                    self.terminalize(
                        operation_id=record.operation_id,
                        expected_state=record.state,
                        terminal_state=RelevanceQueryOperationState.FAILED
                        if before_dispatch
                        else RelevanceQueryOperationState.OUTCOME_UNKNOWN,
                        failure_code="relevance.runtime_restarted",
                        now=now,
                    )
                    prepared += int(before_dispatch)
                    unknown += int(not before_dispatch)
        return prepared, unknown

    def list_prior_runtime_pending(
        self, *, runtime_generation: str, limit: int = 100
    ) -> tuple[RelevanceQueryOperationRecord, ...]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise RelevanceQueryOperationValidationError("recovery batch limit is invalid.")
        with self._snapshot():
            identities = self._journal.pending_ids(
                runtime_generation=runtime_generation, limit=limit
            )
            if any(type(identity) is not str for identity in identities):
                invalid_query_history()
            records = tuple(self.get(identity) for identity in identities)
            if any(record is None for record in records):
                invalid_query_history()
            return records

    def _snapshot(self):
        return (
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions)
        )


def _required_record(row: sqlite3.Row | None) -> RelevanceQueryOperationRecord:
    if row is None:
        raise RelevanceQueryOperationConflict("relevance query operation record is unavailable.")
    return _record(row)


def _record(row: sqlite3.Row) -> RelevanceQueryOperationRecord:
    return RelevanceQueryOperationRecord(
        operation_id=row["operation_id"],
        operation_nonce=row["operation_nonce"],
        operation_kind=RelevanceQueryOperationKind(row["operation_kind"]),
        runtime_generation=row["runtime_generation"],
        route_key_digest=row["route_key_digest"],
        operation_route_digest=row["operation_route_digest"],
        source_plugin_id=row["source_plugin_id"],
        authority_id=row["authority_id"],
        caller_plugin_id=row["caller_plugin_id"],
        purpose_id=row["purpose_id"],
        focus_digest=row["focus_digest"],
        authority_scope_digest=row["authority_scope_digest"],
        state=RelevanceQueryOperationState(row["state"]),
        failure_code=row["failure_code"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        nonce_consumed_at=row["nonce_consumed_at"],
        terminal_at=row["terminal_at"],
        focus_session_id=row["focus_session_id"],
        availability_proven=_availability_proven(row["availability_proven"]),
        provider_plugin_id=row["provider_plugin_id"],
    )


def _availability_proven(value: object) -> bool:
    if type(value) is not int or value not in (0, 1):
        raise RelevanceQueryOperationValidationError("availability proof projection is invalid.")
    return bool(value)


__all__ = (
    "RelevanceQueryOperationConflict",
    "RelevanceQueryRouteBusy",
    "SQLiteRelevanceQueryOperationStore",
)
