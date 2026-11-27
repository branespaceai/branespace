from __future__ import annotations

import sqlite3
from datetime import datetime

from branespace.data_layer.common.agent_custody.graph_sets.observations import (
    read_canonical_inventory,
)
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.common.transactions.observations import graph_reader_implementations
from branespace.data_layer.sqlite.computer_executions.challenge_coordination import (
    SQLiteSupervisedChallengeCoordinationError,
    active_sequential_challenge_for_tuple,
    expire_stale_sequential_challenges,
    mixed_active_challenge_count,
    replace_prepared_sequential_challenge,
)
from branespace.data_layer.sqlite.computer_executions.evidence import (
    _SQLiteComputerExecutionEvidence,
)
from branespace.data_layer.sqlite.computer_executions.records import (
    _AUTHORITY_COLUMNS,
    _AUTHORITY_COLUMNS_SQL,
    _CHALLENGE_COLUMNS,
    _CHALLENGE_COLUMNS_SQL,
    _OPERATION_COLUMNS,
    _OPERATION_COLUMNS_SQL,
    _authority_from_required_row,
    _authority_from_row,
    _challenge_from_required_row,
    _challenge_from_row,
    _operation_from_required_row,
    _operation_from_row,
    _payload_values,
    _placeholders,
    _require_sha256,
    _require_timestamp,
    _require_uuid,
    _revalidate_authority,
    _revalidate_challenge,
    _revalidate_operation,
    _timestamp_value,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerOperationRecord,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
    create_intent_computer_execution_operation,
    terminalize_computer_execution_operation,
)
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionOperationInspection,
    computer_resource_quarantine_for_operation,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    approve_computer_supervised_challenge,
    consume_computer_supervised_challenge,
    expire_computer_supervised_challenge,
    invalidate_computer_supervised_challenge,
    seal_computer_supervised_authority,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
    COMPUTER_EXECUTION_OPERATION_RECORD_SCHEMA_ID,
    ComputerExecutionOperationState,
    ComputerExecutionSupervisionValidationError,
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
)
from branespace.kernel.ports.computer.computer_executions import (
    COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES,
    ComputerChallengePreparationResult,
    ComputerChallengePreparationState,
    ComputerExecutionCompareAndSetError,
    ComputerExecutionPersistenceError,
    ComputerExecutionResourceLockedError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

from . import evidence, evidence_rows, records, shared_quarantine_evidence

_EVENT_EVIDENCE_PAGE_SIZE = 256
_COMMON_RESERVATION_TABLE = "computer_execution_physical_resource_reservations"
_COMMON_RESERVATION_SCHEMA_IDS = frozenset(
    {
        COMPUTER_EXECUTION_OPERATION_RECORD_SCHEMA_ID,
        "computer.execute.operation_record.run_delegated.v1",
    }
)


class SQLiteComputerExecutionStore:
    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        transactions: SQLiteUnitOfWork,
    ) -> None:
        self._connection = connection
        self._transactions = transactions

    def _evidence_reader(self) -> _SQLiteComputerExecutionEvidence:
        return _SQLiteComputerExecutionEvidence(
            self._connection,
            admission_records=self,
            page_size=_EVENT_EVIDENCE_PAGE_SIZE,
        )

    def prepare_challenge(
        self,
        *,
        scope: TransactionScope,
        challenge: ComputerSupervisedChallenge,
        now: str,
    ) -> ComputerChallengePreparationResult:
        self._require_write_scope(scope)
        exact = _revalidate_challenge(challenge)
        if exact.state is not ComputerSupervisedChallengeState.PREPARED:
            raise ComputerExecutionPersistenceError(
                "only a prepared challenge can be persisted as new."
            )
        now_value = _require_timestamp("now", now)
        if not _timestamp_value(exact.issued_at) <= now_value < _timestamp_value(exact.expires_at):
            raise ComputerExecutionPersistenceError(
                "new challenge is not active at the preparation instant."
            )

        try:
            mixed_active_challenge_count(
                self._connection,
                max_active_challenges=COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES,
            )
        except SQLiteSupervisedChallengeCoordinationError as exc:
            raise ComputerExecutionPersistenceError(
                "active challenge cardinality cannot be proven across profiles."
            ) from exc

        self._expire_stale_active_challenges(now=now, now_value=now_value)
        try:
            expire_stale_sequential_challenges(
                self._connection,
                now=now,
                max_active_challenges=COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES,
            )
        except SQLiteSupervisedChallengeCoordinationError as exc:
            raise ComputerExecutionPersistenceError(
                "stale sequential challenges cannot be expired safely."
            ) from exc
        evidence = self._evidence_reader()
        if evidence.physical_resource_is_quarantined_for_preparation(
            exact.physical_resource_lock_id
        ):
            return ComputerChallengePreparationResult(
                state=ComputerChallengePreparationState.RESOURCE_QUARANTINED,
                challenge=None,
            )
        existing = self._active_challenge_for_tuple(
            authority_scope=exact.authority_scope,
            physical_resource_lock_id=exact.physical_resource_lock_id,
        )
        try:
            sequential_existing = active_sequential_challenge_for_tuple(
                self._connection,
                authority_scope=exact.authority_scope,
                physical_resource_lock_id=exact.physical_resource_lock_id,
            )
        except SQLiteSupervisedChallengeCoordinationError as exc:
            raise ComputerExecutionPersistenceError(
                "active challenge tuple cannot be proven across profiles."
            ) from exc
        if existing is not None and sequential_existing is not None:
            raise ComputerExecutionPersistenceError(
                "active challenge tuple is ambiguous across profiles."
            )
        if sequential_existing is not None and sequential_existing.state.value == "approved":
            return ComputerChallengePreparationResult(
                state=ComputerChallengePreparationState.APPROVED_EXISTS,
                challenge=None,
            )
        if existing is not None:
            if existing.state is ComputerSupervisedChallengeState.APPROVED:
                return ComputerChallengePreparationResult(
                    state=ComputerChallengePreparationState.APPROVED_EXISTS,
                    challenge=None,
                )
            try:
                replaced = invalidate_computer_supervised_challenge(
                    existing,
                    transitioned_at=now,
                    invalidation_code=ComputerSupervisedChallengeInvalidationCode.REPLACED,
                )
            except ComputerExecutionSupervisionValidationError as exc:
                raise ComputerExecutionPersistenceError(
                    "existing prepared challenge cannot be replaced safely."
                ) from exc
            self._replace_challenge(expected=existing, replacement=replaced)
        if sequential_existing is not None:
            try:
                replace_prepared_sequential_challenge(
                    self._connection,
                    challenge=sequential_existing,
                    transitioned_at=now,
                )
            except SQLiteSupervisedChallengeCoordinationError as exc:
                raise ComputerExecutionPersistenceError(
                    "existing prepared sequential challenge cannot be replaced safely."
                ) from exc

        try:
            active_count = mixed_active_challenge_count(
                self._connection,
                max_active_challenges=COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES,
            )
        except SQLiteSupervisedChallengeCoordinationError as exc:
            raise ComputerExecutionPersistenceError(
                "active challenge cardinality cannot be proven across profiles."
            ) from exc
        if active_count >= COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES:
            return ComputerChallengePreparationResult(
                state=ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED,
                challenge=None,
            )

        persisted = self._insert_challenge(exact)
        return ComputerChallengePreparationResult(
            state=ComputerChallengePreparationState.PREPARED,
            challenge=persisted,
        )

    def get_challenge(self, challenge_id: str) -> ComputerSupervisedChallenge | None:
        exact_id = _require_uuid("challenge_id", challenge_id)
        row = self._connection.execute(
            f"""
            SELECT {_CHALLENGE_COLUMNS_SQL}
            FROM computer_supervised_challenges
            WHERE challenge_id = ?
            """,
            (exact_id,),
        ).fetchone()
        return None if row is None else _challenge_from_row(row)

    def access_challenge(
        self,
        *,
        scope: TransactionScope,
        challenge_id: str,
        now: str,
    ) -> ComputerSupervisedChallenge | None:
        self._require_write_scope(scope)
        exact_now = _require_timestamp("now", now)
        current = self.get_challenge(challenge_id)
        if current is None or current.state not in {
            ComputerSupervisedChallengeState.PREPARED,
            ComputerSupervisedChallengeState.APPROVED,
        }:
            return current
        if exact_now < _timestamp_value(current.expires_at):
            return current
        try:
            expired = expire_computer_supervised_challenge(current, transitioned_at=now)
        except ComputerExecutionSupervisionValidationError as exc:
            raise ComputerExecutionPersistenceError(
                "active challenge cannot be expired safely."
            ) from exc
        return self._replace_challenge(expected=current, replacement=expired)

    def compare_and_set_challenge(
        self,
        *,
        scope: TransactionScope,
        expected: ComputerSupervisedChallenge,
        replacement: ComputerSupervisedChallenge,
    ) -> ComputerSupervisedChallenge:
        self._require_write_scope(scope)
        exact_expected = _revalidate_challenge(expected)
        exact_replacement = _revalidate_challenge(replacement)
        _require_exact_challenge_transition(exact_expected, exact_replacement)
        return self._replace_challenge(
            expected=exact_expected,
            replacement=exact_replacement,
        )

    def create_authority(
        self,
        *,
        scope: TransactionScope,
        authority: ComputerSupervisedAuthority,
    ) -> ComputerSupervisedAuthority:
        self._require_write_scope(scope)
        exact = _revalidate_authority(authority)
        challenge = self.get_challenge(exact.challenge_id)
        if challenge is None:
            raise ComputerExecutionPersistenceError(
                "supervised authority does not match its consumed challenge."
            )
        try:
            expected = seal_computer_supervised_authority(challenge)
        except ComputerExecutionSupervisionValidationError as exc:
            raise ComputerExecutionPersistenceError(
                "supervised authority does not match its consumed challenge."
            ) from exc
        if expected != exact:
            raise ComputerExecutionPersistenceError(
                "supervised authority does not match its consumed challenge."
            )
        payload = exact.to_payload()
        try:
            row = self._connection.execute(
                f"""
                INSERT INTO computer_supervised_authorities (
                    {_AUTHORITY_COLUMNS_SQL}
                )
                VALUES ({_placeholders(_AUTHORITY_COLUMNS)})
                RETURNING {_AUTHORITY_COLUMNS_SQL}
                """,
                _payload_values(payload, _AUTHORITY_COLUMNS),
            ).fetchone()
        except sqlite3.IntegrityError:
            raise ComputerExecutionPersistenceError(
                "supervised authority could not be persisted exactly."
            ) from None
        persisted = _authority_from_required_row(row)
        if persisted != exact:
            raise ComputerExecutionPersistenceError(
                "supervised authority readback did not match the write."
            )
        return persisted

    def get_authority(self, authority_id: str) -> ComputerSupervisedAuthority | None:
        exact_id = _require_uuid("authority_id", authority_id)
        row = self._connection.execute(
            f"""
            SELECT {_AUTHORITY_COLUMNS_SQL}
            FROM computer_supervised_authorities
            WHERE authority_id = ?
            """,
            (exact_id,),
        ).fetchone()
        return None if row is None else _authority_from_row(row)

    def create_intent_operation(
        self,
        *,
        scope: TransactionScope,
        operation: ComputerExecutionOperationRecord,
    ) -> ComputerExecutionOperationRecord:
        self._require_write_scope(scope)
        exact = _revalidate_operation(operation)
        if exact.state is not ComputerExecutionOperationState.INTENT_RECORDED:
            raise ComputerExecutionPersistenceError(
                "only an intent-recorded operation can be persisted as new."
            )
        challenge = self.get_challenge(exact.challenge_id)
        authority = self.get_authority(exact.authority_id)
        if challenge is None or authority is None:
            raise ComputerExecutionPersistenceError(
                "intent operation lacks its consumed admission records."
            )
        try:
            expected = create_intent_computer_execution_operation(
                challenge=challenge,
                authority=authority,
                intent_event_id=exact.intent_event_id,
                http_idempotency_request_digest=exact.http_idempotency_request_digest,
                recorded_at=exact.created_at,
            )
        except ComputerExecutionSupervisionValidationError as exc:
            raise ComputerExecutionPersistenceError(
                "intent operation does not match its admission records."
            ) from exc
        if expected != exact:
            raise ComputerExecutionPersistenceError(
                "intent operation does not match its admission records."
            )
        evidence = self._evidence_reader()
        evidence.validated_intent_fact(
            operation=exact,
            challenge=challenge,
            authority=authority,
        )
        locked = evidence.quarantining_operation_for_physical_resource_lock(
            exact.physical_resource_lock_id,
            excluded_intent_event_id=exact.intent_event_id,
        )
        if (
            locked is not None
            or evidence.run_delegated_physical_resource_is_quarantined(
                exact.physical_resource_lock_id
            )
            or evidence.physical_resource_has_operational_reservation(
                exact.physical_resource_lock_id,
                excluded_operation_id=exact.operation_id,
            )
        ):
            raise ComputerExecutionResourceLockedError(
                "physical computer resource already has an unresolved intent."
            )

        payload = exact.to_payload()
        try:
            row = self._connection.execute(
                f"""
                INSERT INTO computer_execution_operations (
                    {_OPERATION_COLUMNS_SQL}
                )
                VALUES ({_placeholders(_OPERATION_COLUMNS)})
                RETURNING {_OPERATION_COLUMNS_SQL}
                """,
                _payload_values(payload, _OPERATION_COLUMNS),
            ).fetchone()
        except sqlite3.IntegrityError:
            locked = evidence.quarantining_operation_for_physical_resource_lock(
                exact.physical_resource_lock_id,
                excluded_intent_event_id=exact.intent_event_id,
            )
            if (
                locked is not None
                or evidence.run_delegated_physical_resource_is_quarantined(
                    exact.physical_resource_lock_id
                )
                or evidence.physical_resource_has_operational_reservation(
                    exact.physical_resource_lock_id,
                    excluded_operation_id=exact.operation_id,
                )
            ):
                raise ComputerExecutionResourceLockedError(
                    "physical computer resource already has an unresolved intent."
                ) from None
            raise ComputerExecutionPersistenceError(
                "intent operation could not be persisted exactly."
            ) from None
        persisted = _operation_from_required_row(row)
        if persisted != exact:
            raise ComputerExecutionPersistenceError(
                "intent operation readback did not match the write."
            )
        readback = self.get_operation(exact.operation_id)
        reservation = self.get_physical_resource_reservation(exact.physical_resource_lock_id)
        if readback != exact or reservation != _operation_reservation_identity(exact):
            raise ComputerExecutionPersistenceError(
                "direct computer T1 reservation readback did not match."
            )
        return readback

    def terminalize_operation(
        self,
        *,
        scope: TransactionScope,
        expected: ComputerExecutionOperationRecord,
        replacement: ComputerExecutionOperationRecord,
    ) -> ComputerExecutionOperationRecord:
        self._require_write_scope(scope)
        exact_expected = _revalidate_operation(expected)
        exact_replacement = _revalidate_operation(replacement)
        if exact_replacement.terminal_event_id is None:
            raise ComputerExecutionPersistenceError("terminal operation requires a terminal event.")
        try:
            derived = terminalize_computer_execution_operation(
                exact_expected,
                terminal_event_id=exact_replacement.terminal_event_id,
                provider_outcome=exact_replacement.provider_outcome,
                recorded_at=exact_replacement.updated_at,
            )
        except ComputerExecutionSupervisionValidationError as exc:
            raise ComputerExecutionPersistenceError(
                "terminal operation is not an admitted transition."
            ) from exc
        if derived != exact_replacement:
            raise ComputerExecutionPersistenceError(
                "terminal operation is not the exact next state."
            )
        current = self.get_operation(exact_expected.operation_id)
        if current != exact_expected:
            raise ComputerExecutionCompareAndSetError(
                "computer execution operation is no longer current."
            )
        challenge = self.get_challenge(exact_expected.challenge_id)
        authority = self.get_authority(exact_expected.authority_id)
        if challenge is None or authority is None:
            raise ComputerExecutionPersistenceError(
                "terminal operation lacks its durable admission records."
            )
        evidence = self._evidence_reader()
        intent = evidence.validated_intent_fact(
            operation=exact_expected,
            challenge=challenge,
            authority=authority,
        )
        evidence.validate_terminal_fact(
            operation=exact_replacement,
            intent=intent,
        )
        reservation = self.get_physical_resource_reservation(
            exact_expected.physical_resource_lock_id
        )
        if reservation != _operation_reservation_identity(exact_expected):
            raise ComputerExecutionPersistenceError(
                "direct computer operation lacks its exact physical reservation."
            )
        row = self._connection.execute(
            f"""
            UPDATE computer_execution_operations
            SET state = ?,
                terminal_event_id = ?,
                provider_outcome = ?,
                updated_at = ?
            WHERE operation_id = ?
                AND state = ?
                AND updated_at = ?
            RETURNING {_OPERATION_COLUMNS_SQL}
            """,
            (
                exact_replacement.state.value,
                exact_replacement.terminal_event_id,
                exact_replacement.provider_outcome,
                exact_replacement.updated_at,
                exact_expected.operation_id,
                exact_expected.state.value,
                exact_expected.updated_at,
            ),
        ).fetchone()
        if row is None:
            raise ComputerExecutionCompareAndSetError(
                "computer execution operation is no longer current."
            )
        persisted = _operation_from_row(row)
        if persisted != exact_replacement:
            raise ComputerExecutionPersistenceError(
                "terminal operation readback did not match the write."
            )
        if (
            self.get_physical_resource_reservation(exact_expected.physical_resource_lock_id)
            is not None
            or self.get_operation(exact_replacement.operation_id) != exact_replacement
        ):
            raise ComputerExecutionPersistenceError(
                "direct computer T2 reservation release readback did not match."
            )
        return persisted

    def get_operation(
        self,
        operation_id: str,
    ) -> ComputerExecutionOperationRecord | None:
        exact_id = _require_uuid("operation_id", operation_id)
        row = self._connection.execute(
            f"""
            SELECT {_OPERATION_COLUMNS_SQL}
            FROM computer_execution_operations
            WHERE operation_id = ?
            """,
            (exact_id,),
        ).fetchone()
        return None if row is None else _operation_from_row(row)

    def get_physical_resource_reservation(
        self,
        physical_resource_lock_id: str,
    ) -> tuple[str, str, str, str] | None:
        """Read one exact owner from the common cross-profile reservation table."""

        exact_lock_id = _require_sha256(
            "physical_resource_lock_id",
            physical_resource_lock_id,
        )
        try:
            row = self._connection.execute(
                f"""
                SELECT physical_resource_lock_id, operation_schema_id,
                       operation_id, reserved_at
                FROM {_COMMON_RESERVATION_TABLE}
                WHERE physical_resource_lock_id = ?
                """,
                (exact_lock_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise ComputerExecutionPersistenceError(
                "common computer physical reservation could not be read."
            ) from exc
        if row is None:
            return None
        try:
            lock_id = _require_sha256(
                "reservation physical_resource_lock_id",
                row["physical_resource_lock_id"],
            )
            operation_schema_id = row["operation_schema_id"]
            if operation_schema_id not in _COMMON_RESERVATION_SCHEMA_IDS:
                raise ComputerExecutionPersistenceError(
                    "common computer physical reservation schema is invalid."
                )
            operation_id = _require_uuid(
                "reservation operation_id",
                row["operation_id"],
            )
            reserved_at = row["reserved_at"]
            _require_timestamp("reservation reserved_at", reserved_at)
        except (IndexError, KeyError, TypeError, ValueError) as exc:
            raise ComputerExecutionPersistenceError(
                "common computer physical reservation is invalid."
            ) from exc
        return (lock_id, operation_schema_id, operation_id, reserved_at)

    def inspect_operation(
        self,
        operation_id: str,
    ) -> ComputerExecutionOperationInspection | None:
        operation = self.get_operation(operation_id)
        if operation is None:
            return None
        challenge = self.get_challenge(operation.challenge_id)
        authority = self.get_authority(operation.authority_id)
        if challenge is None or authority is None:
            raise ComputerExecutionPersistenceError(
                "computer execution operation lacks its durable admission records."
            )
        evidence = self._evidence_reader()
        intent = evidence.validated_intent_fact(
            operation=operation,
            challenge=challenge,
            authority=authority,
        )
        terminal_present = operation.state is ComputerExecutionOperationState.TERMINAL_RECORDED
        if terminal_present:
            evidence.validate_terminal_fact(operation=operation, intent=intent)
            quarantine = None
        else:
            if evidence.canonical_terminal_evidence_for_operation(
                operation=operation,
                intent=intent,
            ):
                raise ComputerExecutionPersistenceError(
                    "intent operation has conflicting canonical terminal evidence."
                )
            try:
                quarantine = computer_resource_quarantine_for_operation(operation)
            except ComputerExecutionSupervisionValidationError as exc:
                raise ComputerExecutionPersistenceError(
                    "computer execution quarantine cannot be reconstructed exactly."
                ) from exc
        try:
            return ComputerExecutionOperationInspection(
                schema_id=COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
                operation=operation,
                authority=authority,
                binding=intent.binding,
                policy=intent.policy,
                limits=intent.limits,
                quarantine=quarantine,
                terminal_present=terminal_present,
            )
        except ComputerExecutionSupervisionValidationError as exc:
            raise ComputerExecutionPersistenceError(
                "computer execution inspection provenance is inconsistent."
            ) from exc

    def list_quarantining_operations(
        self,
    ) -> tuple[ComputerExecutionOperationRecord, ...]:
        """Enumerate diagnostic projections in canonical intent-event order."""

        return self._evidence_reader().list_quarantining_operations()

    def list_quarantining_physical_resource_lock_ids(self) -> tuple[str, ...]:
        """Enumerate authoritative locks in first canonical intent-event order."""

        return read_canonical_inventory(
            self,
            ("computer_quarantine", _EVENT_EVIDENCE_PAGE_SIZE),
            lambda: self._evidence_reader().list_quarantining_physical_resource_lock_ids(),
            dialect="sqlite",
            participant="computer_quarantine",
            implementations=_QUARANTINE_READERS,
            dependencies=_QUARANTINE_PROGRAM,
        )

    def list_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
        self, *, operation: SequentialRunComputerOperationRecord
    ) -> tuple[str, ...]:
        return self._evidence_reader().list_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
            operation=operation
        )

    def get_unresolved_operation_by_physical_resource_lock(
        self,
        physical_resource_lock_id: str,
    ) -> ComputerExecutionOperationRecord | None:
        exact_lock = _require_sha256(
            "physical_resource_lock_id",
            physical_resource_lock_id,
        )
        return self._evidence_reader().quarantining_operation_for_physical_resource_lock(
            exact_lock,
            excluded_intent_event_id=None,
        )

    def _require_write_scope(self, scope: TransactionScope) -> None:
        self._transactions.require_active_for_connection(
            scope,
            connection=self._connection,
        )

    def _expire_stale_active_challenges(
        self,
        *,
        now: str,
        now_value: datetime,
    ) -> None:
        rows = self._connection.execute(
            f"""
            SELECT {_CHALLENGE_COLUMNS_SQL}
            FROM computer_supervised_challenges
            WHERE state IN ('prepared', 'approved')
                AND expires_at <= ?
            ORDER BY expires_at, challenge_id
            LIMIT ?
            """,
            (now, COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES + 1),
        ).fetchall()
        if len(rows) > COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES:
            raise ComputerExecutionPersistenceError(
                "active challenge cardinality exceeds the durable limit."
            )
        for row in rows:
            current = _challenge_from_row(row)
            if now_value < _timestamp_value(current.expires_at):
                raise ComputerExecutionPersistenceError(
                    "stale challenge selection is temporally inconsistent."
                )
            try:
                expired = expire_computer_supervised_challenge(
                    current,
                    transitioned_at=now,
                )
            except ComputerExecutionSupervisionValidationError as exc:
                raise ComputerExecutionPersistenceError(
                    "stale active challenge cannot be expired safely."
                ) from exc
            self._replace_challenge(expected=current, replacement=expired)

    def _active_challenge_for_tuple(
        self,
        *,
        authority_scope: str,
        physical_resource_lock_id: str,
    ) -> ComputerSupervisedChallenge | None:
        rows = self._connection.execute(
            f"""
            SELECT {_CHALLENGE_COLUMNS_SQL}
            FROM computer_supervised_challenges
            WHERE authority_scope = ?
                AND physical_resource_lock_id = ?
                AND state IN ('prepared', 'approved')
            LIMIT 2
            """,
            (authority_scope, physical_resource_lock_id),
        ).fetchall()
        if len(rows) > 1:
            raise ComputerExecutionPersistenceError("active challenge tuple is ambiguous.")
        return None if not rows else _challenge_from_row(rows[0])

    def _insert_challenge(
        self,
        challenge: ComputerSupervisedChallenge,
    ) -> ComputerSupervisedChallenge:
        payload = challenge.to_payload()
        try:
            row = self._connection.execute(
                f"""
                INSERT INTO computer_supervised_challenges (
                    {_CHALLENGE_COLUMNS_SQL}
                )
                VALUES ({_placeholders(_CHALLENGE_COLUMNS)})
                RETURNING {_CHALLENGE_COLUMNS_SQL}
                """,
                _payload_values(payload, _CHALLENGE_COLUMNS),
            ).fetchone()
        except sqlite3.IntegrityError:
            raise ComputerExecutionPersistenceError(
                "prepared challenge could not be persisted exactly."
            ) from None
        persisted = _challenge_from_required_row(row)
        if persisted != challenge:
            raise ComputerExecutionPersistenceError(
                "prepared challenge readback did not match the write."
            )
        return persisted

    def _replace_challenge(
        self,
        *,
        expected: ComputerSupervisedChallenge,
        replacement: ComputerSupervisedChallenge,
    ) -> ComputerSupervisedChallenge:
        current = self.get_challenge(expected.challenge_id)
        if current != expected:
            raise ComputerExecutionCompareAndSetError("supervised challenge is no longer current.")
        row = self._connection.execute(
            f"""
            UPDATE computer_supervised_challenges
            SET state = ?,
                state_changed_at = ?,
                approved_at = ?,
                consumed_at = ?,
                authority_id = ?,
                operation_id = ?,
                invalidation_code = ?
            WHERE challenge_id = ?
                AND state = ?
                AND state_changed_at = ?
            RETURNING {_CHALLENGE_COLUMNS_SQL}
            """,
            (
                replacement.state.value,
                replacement.state_changed_at,
                replacement.approved_at,
                replacement.consumed_at,
                replacement.authority_id,
                replacement.operation_id,
                (
                    None
                    if replacement.invalidation_code is None
                    else replacement.invalidation_code.value
                ),
                expected.challenge_id,
                expected.state.value,
                expected.state_changed_at,
            ),
        ).fetchone()
        if row is None:
            raise ComputerExecutionCompareAndSetError("supervised challenge is no longer current.")
        persisted = _challenge_from_row(row)
        if persisted != replacement:
            raise ComputerExecutionPersistenceError(
                "supervised challenge readback did not match the transition."
            )
        return persisted


def _operation_reservation_identity(
    operation: ComputerExecutionOperationRecord,
) -> tuple[str, str, str, str]:
    exact = _revalidate_operation(operation)
    return (
        exact.physical_resource_lock_id,
        exact.schema_id,
        exact.operation_id,
        exact.created_at,
    )


def _require_exact_challenge_transition(
    expected: ComputerSupervisedChallenge,
    replacement: ComputerSupervisedChallenge,
) -> None:
    try:
        if replacement.state is ComputerSupervisedChallengeState.APPROVED:
            derived = approve_computer_supervised_challenge(
                expected,
                transitioned_at=replacement.state_changed_at,
            )
        elif replacement.state is ComputerSupervisedChallengeState.CONSUMED:
            if replacement.authority_id is None or replacement.operation_id is None:
                raise ComputerExecutionPersistenceError(
                    "consumed challenge lacks authority and operation identities."
                )
            derived = consume_computer_supervised_challenge(
                expected,
                transitioned_at=replacement.state_changed_at,
                authority_id=replacement.authority_id,
                operation_id=replacement.operation_id,
            )
        elif replacement.state is ComputerSupervisedChallengeState.EXPIRED:
            derived = expire_computer_supervised_challenge(
                expected,
                transitioned_at=replacement.state_changed_at,
            )
        elif replacement.state is ComputerSupervisedChallengeState.INVALIDATED:
            if replacement.invalidation_code is None:
                raise ComputerExecutionPersistenceError(
                    "invalidated challenge lacks an invalidation code."
                )
            derived = invalidate_computer_supervised_challenge(
                expected,
                transitioned_at=replacement.state_changed_at,
                invalidation_code=replacement.invalidation_code,
            )
        else:
            raise ComputerExecutionPersistenceError(
                "challenge replacement is not an admitted transition."
            )
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "challenge replacement is not an admitted transition."
        ) from exc
    if derived != replacement:
        raise ComputerExecutionPersistenceError(
            "challenge replacement is not the exact next state."
        )


_QUARANTINE_READERS = graph_reader_implementations(SQLiteComputerExecutionStore)
_QUARANTINE_PROGRAM = tuple(
    binding
    for namespace in (
        globals(),
        vars(evidence),
        vars(evidence_rows),
        vars(records),
        vars(shared_quarantine_evidence),
    )
    for binding in capture_command_implementations(namespace)
)
