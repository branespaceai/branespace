from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import RFC_4122, UUID

from branespace.data_layer.sqlite.events.store import event_from_row
from branespace.data_layer.sqlite.serialization.json_codec import (
    JsonCodecError,
    encode_canonical_json,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.computer_execution_facts import (
    COMPUTER_EXECUTION_EVENT_SOURCE,
    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
    ComputerExecutionFactValidationError,
    ComputerExecutionIntentFact,
    ComputerExecutionTerminalFact,
    parse_computer_execution_intent_fact,
    parse_computer_execution_terminal_fact,
    validate_computer_execution_intent_operation,
    validate_computer_execution_terminal_operation,
)
from branespace.kernel.domain.computer_execution_supervision import (
    COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
    ComputerExecutionOperationInspection,
    ComputerExecutionOperationRecord,
    ComputerExecutionOperationState,
    ComputerExecutionSupervisionValidationError,
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
    approve_computer_supervised_challenge,
    computer_resource_quarantine_for_operation,
    consume_computer_supervised_challenge,
    create_intent_computer_execution_operation,
    expire_computer_supervised_challenge,
    invalidate_computer_supervised_challenge,
    parse_computer_execution_operation_record,
    parse_computer_supervised_authority,
    parse_computer_supervised_challenge,
    revalidate_computer_execution_operation_record,
    revalidate_computer_supervised_authority,
    revalidate_computer_supervised_challenge,
    seal_computer_supervised_authority,
    terminalize_computer_execution_operation,
)
from branespace.kernel.domain.events import Event, EventValidationError
from branespace.kernel.ports.computer_executions import (
    COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES,
    ComputerChallengePreparationResult,
    ComputerChallengePreparationState,
    ComputerExecutionCompareAndSetError,
    ComputerExecutionPersistenceError,
    ComputerExecutionResourceLockedError,
)
from branespace.kernel.ports.transactions import TransactionScope

_CANONICAL_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)
_EVENT_EVIDENCE_PAGE_SIZE = 256

_CHALLENGE_COLUMNS = (
    "schema_id",
    "challenge_id",
    "profile_id",
    "state",
    "actor_id",
    "command_name",
    "command_origin",
    "authority_scope",
    "presenter_id",
    "approval_method",
    "host_generation_id",
    "resource_reference",
    "physical_resource_lock_id",
    "binding_digest",
    "policy_digest",
    "limits_digest",
    "plan_commitment",
    "fingerprint",
    "request_schema_id",
    "warning_id",
    "issued_at",
    "expires_at",
    "state_changed_at",
    "approved_at",
    "consumed_at",
    "authority_id",
    "operation_id",
    "invalidation_code",
)
_AUTHORITY_COLUMNS = (
    "schema_id",
    "authority_id",
    "authority_form",
    "actor_id",
    "command_origin",
    "authority_scope",
    "presenter_id",
    "approval_method",
    "challenge_id",
    "operation_id",
    "host_generation_id",
    "binding_digest",
    "policy_digest",
    "limits_digest",
    "plan_commitment",
    "approved_at",
    "consumed_at",
    "expires_at",
    "authority_digest",
)
_OPERATION_COLUMNS = (
    "schema_id",
    "operation_id",
    "profile_id",
    "state",
    "actor_id",
    "command_name",
    "command_origin",
    "authority_scope",
    "challenge_id",
    "authority_id",
    "authority_digest",
    "binding_digest",
    "policy_digest",
    "limits_digest",
    "plan_commitment",
    "physical_resource_lock_id",
    "request_schema_id",
    "warning_id",
    "http_idempotency_request_digest",
    "intent_event_id",
    "terminal_event_id",
    "provider_outcome",
    "created_at",
    "updated_at",
)
_EVENT_COLUMNS_SQL = "sequence, id, event_type, actor_id, source, payload_json, created_at"

_CHALLENGE_COLUMNS_SQL = ",\n                ".join(_CHALLENGE_COLUMNS)
_AUTHORITY_COLUMNS_SQL = ",\n                ".join(_AUTHORITY_COLUMNS)
_OPERATION_COLUMNS_SQL = ",\n                ".join(_OPERATION_COLUMNS)


class SQLiteComputerExecutionStore:
    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        transactions: SQLiteUnitOfWork,
    ) -> None:
        self._connection = connection
        self._transactions = transactions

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

        self._expire_stale_active_challenges(now=now, now_value=now_value)
        if self._physical_resource_is_quarantined_for_preparation(exact.physical_resource_lock_id):
            return ComputerChallengePreparationResult(
                state=ComputerChallengePreparationState.RESOURCE_QUARANTINED,
                challenge=None,
            )
        existing = self._active_challenge_for_tuple(
            authority_scope=exact.authority_scope,
            physical_resource_lock_id=exact.physical_resource_lock_id,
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

        active_count = self._active_challenge_count()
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
        self._validated_intent_fact(
            operation=exact,
            challenge=challenge,
            authority=authority,
        )
        locked = self._quarantining_operation_for_physical_resource_lock(
            exact.physical_resource_lock_id,
            excluded_intent_event_id=exact.intent_event_id,
        )
        if locked is not None:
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
            locked = self._quarantining_operation_for_physical_resource_lock(
                exact.physical_resource_lock_id,
                excluded_intent_event_id=exact.intent_event_id,
            )
            if locked is not None:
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
        return persisted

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
        intent = self._validated_intent_fact(
            operation=exact_expected,
            challenge=challenge,
            authority=authority,
        )
        self._validate_terminal_fact(
            operation=exact_replacement,
            intent=intent,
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
        intent = self._validated_intent_fact(
            operation=operation,
            challenge=challenge,
            authority=authority,
        )
        terminal_present = operation.state is ComputerExecutionOperationState.TERMINAL_RECORDED
        if terminal_present:
            self._validate_terminal_fact(operation=operation, intent=intent)
            quarantine = None
        else:
            if self._canonical_terminal_evidence_for_operation(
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

        self._raise_for_orphan_operation_projection()
        quarantining: list[ComputerExecutionOperationRecord] = []
        for event, fact in self._canonical_intent_evidence():
            operation = self._operation_projection_for_intent(event)
            if operation is None:
                raise ComputerExecutionPersistenceError(
                    "canonical computer execution intent lacks its operation projection."
                )
            if self._operation_is_quarantining(
                operation,
                intent=fact,
                intent_event_id=event.id,
            ):
                quarantining.append(operation)
        return tuple(quarantining)

    def list_quarantining_physical_resource_lock_ids(self) -> tuple[str, ...]:
        """Enumerate authoritative locks in first canonical intent-event order."""

        self._raise_for_orphan_operation_projection()
        locks: list[str] = []
        seen: set[str] = set()
        for event, fact in self._canonical_intent_evidence():
            operation: ComputerExecutionOperationRecord | None
            try:
                operation = self._operation_projection_for_intent(event)
            except ComputerExecutionPersistenceError:
                operation = None
            if operation is not None and not self._operation_is_quarantining(
                operation,
                intent=fact,
                intent_event_id=event.id,
            ):
                continue
            lock_id = fact.physical_resource_lock_id
            if lock_id not in seen:
                seen.add(lock_id)
                locks.append(lock_id)
        return tuple(locks)

    def get_unresolved_operation_by_physical_resource_lock(
        self,
        physical_resource_lock_id: str,
    ) -> ComputerExecutionOperationRecord | None:
        exact_lock = _require_sha256(
            "physical_resource_lock_id",
            physical_resource_lock_id,
        )
        return self._quarantining_operation_for_physical_resource_lock(
            exact_lock,
            excluded_intent_event_id=None,
        )

    def _physical_resource_is_quarantined_for_preparation(
        self,
        physical_resource_lock_id: str,
    ) -> bool:
        """Derive admission quarantine from canonical intent evidence.

        The operation projection's partial index can locate ordinary unresolved
        rows, but its absence cannot clear a resource whose canonical projection
        was moved, corrupted, or lost.
        """

        self._raise_for_orphan_operation_projection()
        for event in self._canonical_events_in_fixed_pages(
            event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
        ):
            fact = self._intent_fact_from_event(event)
            if fact.physical_resource_lock_id != physical_resource_lock_id:
                continue
            try:
                operation = self._operation_projection_for_intent(event)
            except ComputerExecutionPersistenceError:
                return True
            if operation is None or self._operation_is_quarantining(
                operation,
                intent=fact,
                intent_event_id=event.id,
            ):
                return True
        return False

    def _quarantining_operation_for_physical_resource_lock(
        self,
        physical_resource_lock_id: str,
        *,
        excluded_intent_event_id: str | None,
    ) -> ComputerExecutionOperationRecord | None:
        self._raise_for_orphan_operation_projection()
        quarantining: list[ComputerExecutionOperationRecord] = []
        for event in self._canonical_events_in_fixed_pages(
            event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
        ):
            if event.id == excluded_intent_event_id:
                continue
            fact = self._intent_fact_from_event(event)
            if fact.physical_resource_lock_id != physical_resource_lock_id:
                continue
            operation_row = self._connection.execute(
                f"""
                SELECT {_OPERATION_COLUMNS_SQL}
                FROM computer_execution_operations
                WHERE intent_event_id = ?
                """,
                (event.id,),
            ).fetchone()
            if operation_row is None:
                raise ComputerExecutionPersistenceError(
                    "canonical computer execution intent lacks its operation projection."
                )
            operation = _operation_from_row(operation_row)
            try:
                validate_computer_execution_intent_operation(
                    fact,
                    operation=operation,
                    intent_event_id=event.id,
                )
            except ComputerExecutionFactValidationError:
                quarantining.append(operation)
            else:
                if (
                    operation.state is ComputerExecutionOperationState.INTENT_RECORDED
                    or not self._terminal_projection_is_proven(
                        operation,
                        intent=fact,
                    )
                ):
                    quarantining.append(operation)
            if len(quarantining) > 1:
                break
        if len(quarantining) > 1:
            raise ComputerExecutionPersistenceError(
                "physical computer resource has ambiguous quarantining operations."
            )
        return None if not quarantining else quarantining[0]

    def _canonical_intent_evidence(
        self,
    ) -> tuple[tuple[Event, ComputerExecutionIntentFact], ...]:
        evidence: list[tuple[Event, ComputerExecutionIntentFact]] = []
        for event in self._canonical_events_in_fixed_pages(
            event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
        ):
            evidence.append((event, self._intent_fact_from_event(event)))
        return tuple(evidence)

    def _canonical_events_in_fixed_pages(
        self,
        *,
        event_type: str,
    ) -> Iterator[Event]:
        """Read exhaustive canonical evidence through fixed-size SQL pages."""

        after_sequence = 0
        while True:
            rows = self._connection.execute(
                f"""
                SELECT {_EVENT_COLUMNS_SQL}
                FROM events
                WHERE event_type = ?
                    AND source = ?
                    AND sequence > ?
                ORDER BY sequence
                LIMIT ?
                """,
                (
                    event_type,
                    COMPUTER_EXECUTION_EVENT_SOURCE,
                    after_sequence,
                    _EVENT_EVIDENCE_PAGE_SIZE,
                ),
            ).fetchall()
            if not rows:
                return
            for row in rows:
                event = _canonical_event_from_row(
                    row,
                    expected_event_id=None,
                    expected_type=event_type,
                    expected_actor_id=None,
                )
                if event.sequence <= after_sequence:
                    raise ComputerExecutionPersistenceError(
                        "computer execution canonical event order is invalid."
                    )
                after_sequence = event.sequence
                yield event

    def _operation_projection_for_intent(
        self,
        event: Event,
    ) -> ComputerExecutionOperationRecord | None:
        row = self._connection.execute(
            f"""
            SELECT {_OPERATION_COLUMNS_SQL}
            FROM computer_execution_operations
            WHERE intent_event_id = ?
            """,
            (event.id,),
        ).fetchone()
        return None if row is None else _operation_from_row(row)

    def _operation_is_quarantining(
        self,
        operation: ComputerExecutionOperationRecord,
        *,
        intent: ComputerExecutionIntentFact,
        intent_event_id: str,
    ) -> bool:
        try:
            validate_computer_execution_intent_operation(
                intent,
                operation=operation,
                intent_event_id=intent_event_id,
            )
        except ComputerExecutionFactValidationError:
            return True
        return (
            operation.state is ComputerExecutionOperationState.INTENT_RECORDED
            or not self._terminal_projection_is_proven(
                operation,
                intent=intent,
            )
        )

    def _raise_for_orphan_operation_projection(self) -> None:
        row = self._connection.execute(
            """
            SELECT operation_id
            FROM computer_execution_operations AS operation
            WHERE NOT EXISTS (
                SELECT 1
                FROM events AS event
                WHERE event.id = operation.intent_event_id
                    AND event.event_type = ?
                    AND event.source = ?
            )
            LIMIT 1
            """,
            (
                COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
                COMPUTER_EXECUTION_EVENT_SOURCE,
            ),
        ).fetchone()
        if row is not None:
            raise ComputerExecutionPersistenceError(
                "computer execution operation lacks canonical intent evidence."
            )

    def _require_write_scope(self, scope: TransactionScope) -> None:
        self._transactions.require_active_for_connection(
            scope,
            connection=self._connection,
        )

    def _validated_intent_fact(
        self,
        *,
        operation: ComputerExecutionOperationRecord,
        challenge: ComputerSupervisedChallenge,
        authority: ComputerSupervisedAuthority,
    ) -> ComputerExecutionIntentFact:
        event = self._required_event(
            operation.intent_event_id,
            expected_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
            expected_actor_id=operation.actor_id,
        )
        try:
            fact = parse_computer_execution_intent_fact(
                event.payload,
                challenge=challenge,
                authority=authority,
            )
            validate_computer_execution_intent_operation(
                fact,
                operation=operation,
                intent_event_id=event.id,
            )
        except ComputerExecutionFactValidationError as exc:
            raise ComputerExecutionPersistenceError(
                "intent operation lacks its exact canonical fact."
            ) from exc
        matches = tuple(
            (candidate_event, candidate_fact)
            for candidate_event, candidate_fact in self._canonical_intent_evidence()
            if candidate_fact.operation_id == operation.operation_id
        )
        if len(matches) != 1 or matches[0][0].id != event.id or matches[0][1] != fact:
            raise ComputerExecutionPersistenceError(
                "computer execution operation has ambiguous canonical intent evidence."
            )
        return fact

    def _intent_fact_from_event(
        self,
        event: Event,
    ) -> ComputerExecutionIntentFact:
        intent_event_id = _require_uuid("intent_event_id", event.id)
        challenge_id = _require_uuid(
            "intent challenge_id",
            event.payload.get("challenge_id"),
        )
        authority_id = _require_uuid(
            "intent authority_id",
            event.payload.get("authority_id"),
        )
        challenge = self.get_challenge(challenge_id)
        authority = self.get_authority(authority_id)
        if challenge is None or authority is None:
            raise ComputerExecutionPersistenceError(
                "canonical computer execution intent lacks its admission records."
            )
        try:
            fact = parse_computer_execution_intent_fact(
                event.payload,
                challenge=challenge,
                authority=authority,
            )
        except ComputerExecutionFactValidationError as exc:
            raise ComputerExecutionPersistenceError(
                "canonical computer execution intent is invalid."
            ) from exc
        if event.actor_id != fact.actor_id or intent_event_id != event.id:
            raise ComputerExecutionPersistenceError(
                "canonical computer execution intent identity is invalid."
            )
        return fact

    def _validate_terminal_fact(
        self,
        *,
        operation: ComputerExecutionOperationRecord,
        intent: ComputerExecutionIntentFact,
    ) -> None:
        if operation.terminal_event_id is None:
            raise ComputerExecutionPersistenceError(
                "terminal operation lacks its canonical event identity."
            )
        intent_event = self._required_event(
            operation.intent_event_id,
            expected_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
            expected_actor_id=operation.actor_id,
        )
        evidence = self._canonical_terminal_evidence_for_operation(
            operation=operation,
            intent=intent,
        )
        if len(evidence) != 1 or evidence[0][0].id != operation.terminal_event_id:
            raise ComputerExecutionPersistenceError(
                "terminal operation has ambiguous canonical terminal evidence."
            )
        event, fact = evidence[0]
        if event.sequence <= intent_event.sequence:
            raise ComputerExecutionPersistenceError(
                "terminal event does not follow its canonical intent event."
            )
        try:
            validate_computer_execution_terminal_operation(
                fact,
                intent=intent,
                intent_event_id=operation.intent_event_id,
                operation=operation,
                terminal_event_id=event.id,
            )
        except ComputerExecutionFactValidationError as exc:
            raise ComputerExecutionPersistenceError(
                "terminal operation lacks its exact canonical fact."
            ) from exc

    def _canonical_terminal_evidence_for_operation(
        self,
        *,
        operation: ComputerExecutionOperationRecord,
        intent: ComputerExecutionIntentFact,
    ) -> tuple[tuple[Event, ComputerExecutionTerminalFact], ...]:
        evidence: list[tuple[Event, ComputerExecutionTerminalFact]] = []
        for event in self._canonical_events_in_fixed_pages(
            event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
        ):
            try:
                candidate_operation_id = _require_uuid(
                    "terminal operation_id",
                    event.payload.get("operation_id"),
                )
            except ComputerExecutionPersistenceError as exc:
                message = (
                    "terminal operation lacks its exact canonical fact."
                    if event.id == operation.terminal_event_id
                    else "canonical computer execution terminal is invalid."
                )
                raise ComputerExecutionPersistenceError(message) from exc
            if candidate_operation_id != operation.operation_id:
                continue
            if event.actor_id != operation.actor_id:
                raise ComputerExecutionPersistenceError(
                    "terminal operation lacks its exact canonical fact."
                )
            try:
                fact = parse_computer_execution_terminal_fact(
                    event.payload,
                    intent=intent,
                    intent_event_id=operation.intent_event_id,
                )
            except ComputerExecutionFactValidationError as exc:
                message = (
                    "terminal operation lacks its exact canonical fact."
                    if event.id == operation.terminal_event_id
                    else "canonical computer execution terminal is invalid."
                )
                raise ComputerExecutionPersistenceError(message) from exc
            evidence.append((event, fact))
        return tuple(evidence)

    def _terminal_projection_is_proven(
        self,
        operation: ComputerExecutionOperationRecord,
        *,
        intent: ComputerExecutionIntentFact,
    ) -> bool:
        try:
            self._validate_terminal_fact(operation=operation, intent=intent)
        except ComputerExecutionPersistenceError:
            return False
        return True

    def _required_event(
        self,
        event_id: str,
        *,
        expected_type: str,
        expected_actor_id: str,
    ) -> Event:
        row = self._connection.execute(
            f"""
            SELECT {_EVENT_COLUMNS_SQL}
            FROM events
            WHERE id = ?
            """,
            (event_id,),
        ).fetchone()
        if row is None:
            raise ComputerExecutionPersistenceError(
                "computer execution projection lacks its canonical event."
            )
        return _canonical_event_from_row(
            row,
            expected_event_id=event_id,
            expected_type=expected_type,
            expected_actor_id=expected_actor_id,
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

    def _active_challenge_count(self) -> int:
        row = self._connection.execute(
            """
            SELECT COUNT(*) AS active_count
            FROM computer_supervised_challenges
            WHERE state IN ('prepared', 'approved')
            """
        ).fetchone()
        if row is None or type(row["active_count"]) is not int:
            raise ComputerExecutionPersistenceError("active challenge cardinality is unavailable.")
        count = row["active_count"]
        if count < 0 or count > COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES:
            raise ComputerExecutionPersistenceError(
                "active challenge cardinality exceeds the durable limit."
            )
        return count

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


def _canonical_event_from_row(
    row: sqlite3.Row,
    *,
    expected_event_id: str | None,
    expected_type: str,
    expected_actor_id: str | None,
) -> Event:
    try:
        event = event_from_row(row)
        canonical_payload = encode_canonical_json(dict(event.payload))
    except (EventValidationError, JsonCodecError, IndexError, KeyError) as exc:
        raise ComputerExecutionPersistenceError(
            "computer execution canonical event is invalid."
        ) from exc
    if (
        (expected_event_id is not None and event.id != expected_event_id)
        or event.event_type != expected_type
        or event.source != COMPUTER_EXECUTION_EVENT_SOURCE
        or (expected_actor_id is not None and event.actor_id != expected_actor_id)
        or row["payload_json"] != canonical_payload
    ):
        raise ComputerExecutionPersistenceError(
            "computer execution canonical event identity is invalid."
        )
    return event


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


def _challenge_from_required_row(row: sqlite3.Row | None) -> ComputerSupervisedChallenge:
    if row is None:
        raise ComputerExecutionPersistenceError(
            "supervised challenge write returned no durable record."
        )
    return _challenge_from_row(row)


def _challenge_from_row(row: sqlite3.Row) -> ComputerSupervisedChallenge:
    try:
        return parse_computer_supervised_challenge(
            {column: row[column] for column in _CHALLENGE_COLUMNS}
        )
    except (ComputerExecutionSupervisionValidationError, IndexError, KeyError) as exc:
        raise ComputerExecutionPersistenceError("durable supervised challenge is invalid.") from exc


def _authority_from_required_row(row: sqlite3.Row | None) -> ComputerSupervisedAuthority:
    if row is None:
        raise ComputerExecutionPersistenceError(
            "supervised authority write returned no durable record."
        )
    return _authority_from_row(row)


def _authority_from_row(row: sqlite3.Row) -> ComputerSupervisedAuthority:
    try:
        return parse_computer_supervised_authority(
            {column: row[column] for column in _AUTHORITY_COLUMNS}
        )
    except (ComputerExecutionSupervisionValidationError, IndexError, KeyError) as exc:
        raise ComputerExecutionPersistenceError("durable supervised authority is invalid.") from exc


def _operation_from_required_row(row: sqlite3.Row | None) -> ComputerExecutionOperationRecord:
    if row is None:
        raise ComputerExecutionPersistenceError(
            "computer execution operation write returned no durable record."
        )
    return _operation_from_row(row)


def _operation_from_row(row: sqlite3.Row) -> ComputerExecutionOperationRecord:
    try:
        return parse_computer_execution_operation_record(
            {column: row[column] for column in _OPERATION_COLUMNS}
        )
    except (ComputerExecutionSupervisionValidationError, IndexError, KeyError) as exc:
        raise ComputerExecutionPersistenceError(
            "durable computer execution operation is invalid."
        ) from exc


def _payload_values(payload: dict[str, object], columns: tuple[str, ...]) -> tuple[object, ...]:
    return tuple(payload[column] for column in columns)


def _placeholders(columns: tuple[str, ...]) -> str:
    return ", ".join("?" for _ in columns)


def _revalidate_challenge(value: object) -> ComputerSupervisedChallenge:
    try:
        return revalidate_computer_supervised_challenge(value)
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "supervised challenge is not an exact durable value."
        ) from exc


def _revalidate_authority(value: object) -> ComputerSupervisedAuthority:
    try:
        return revalidate_computer_supervised_authority(value)
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "supervised authority is not an exact durable value."
        ) from exc


def _revalidate_operation(value: object) -> ComputerExecutionOperationRecord:
    try:
        return revalidate_computer_execution_operation_record(value)
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "computer execution operation is not an exact durable value."
        ) from exc


def _require_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError) as exc:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical UUID.") from exc
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical UUID.")
    return value


def _require_sha256(field_name: str, value: object) -> str:
    if type(value) is not str or _SHA256_PATTERN.fullmatch(value) is None:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical SHA-256 digest.")
    return value


def _require_timestamp(field_name: str, value: object) -> datetime:
    if type(value) is not str:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical UTC timestamp.")
    try:
        parsed = datetime.strptime(value, _CANONICAL_TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError as exc:
        raise ComputerExecutionPersistenceError(
            f"{field_name} must be a canonical UTC timestamp."
        ) from exc
    if parsed.strftime(_CANONICAL_TIMESTAMP_FORMAT) != value:
        raise ComputerExecutionPersistenceError(f"{field_name} must be a canonical UTC timestamp.")
    return parsed


def _timestamp_value(value: str) -> datetime:
    return _require_timestamp("timestamp", value)
