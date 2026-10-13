"""SQLServer direct-supervised admission and canonical terminal persistence."""

from __future__ import annotations

from pyodbc import Connection, Error

from branespace.data_layer.sqlserver.computer.direct_evidence import SQLServerDirectComputerEvidence
from branespace.data_layer.sqlserver.computer.records import (
    _AUTHORITY_COLUMNS,
    _CHALLENGE_COLUMNS,
    _OPERATION_COLUMNS,
    _authority_from_required_row,
    _authority_from_row,
    _challenge_from_required_row,
    _challenge_from_row,
    _operation_from_required_row,
    _operation_from_row,
    _payload_values,
    _require_sha256,
    _require_timestamp,
    _require_uuid,
    _revalidate_authority,
    _revalidate_challenge,
    _revalidate_operation,
    _timestamp_value,
)
from branespace.data_layer.sqlserver.database.mutations import mutate_returning
from branespace.data_layer.sqlserver.database.snapshots import authority_snapshot
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.sequential.challenges import (
    SQLServerSequentialRunChallengeStore,
    _invalidate_replaced_challenge,
)
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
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
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePersistenceError,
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

_COMMON_RESERVATION_TABLE = "computer_execution_physical_resource_reservations"
_COMMON_RESERVATION_SCHEMA_IDS = frozenset(
    {
        COMPUTER_EXECUTION_OPERATION_RECORD_SCHEMA_ID,
        "computer.execute.operation_record.run_delegated.v1",
    }
)


class SQLServerComputerExecutionStore:
    def __init__(self, connection: Connection, *, transactions: SQLServerUnitOfWork) -> None:
        self._connection = connection
        self._transactions = transactions
        self._sequential = SQLServerSequentialRunChallengeStore(
            connection, transactions=transactions
        )

    def _evidence_reader(self) -> SQLServerDirectComputerEvidence:
        return SQLServerDirectComputerEvidence(self._connection, self._transactions)

    def prepare_challenge(
        self, *, scope: TransactionScope, challenge: ComputerSupervisedChallenge, now: str
    ) -> ComputerChallengePreparationResult:
        self._require_write_scope(scope)
        exact = _revalidate_challenge(challenge)
        now_value = _require_timestamp("now", now)
        if exact.state is not ComputerSupervisedChallengeState.PREPARED or not _timestamp_value(
            exact.issued_at
        ) <= now_value < _timestamp_value(exact.expires_at):
            raise ComputerExecutionPersistenceError("New challenge is not prepared and active.")
        try:
            self._sequential._active_count()
            self._sequential._expire_stale_challenges(scope=scope, now=now, now_value=now_value)
            if self._evidence_reader().physical_resource_is_quarantined_for_preparation(
                exact.physical_resource_lock_id
            ):
                return ComputerChallengePreparationResult(
                    state=ComputerChallengePreparationState.RESOURCE_QUARANTINED, challenge=None
                )
            identity = self._sequential.active_identity_for_tuple(
                authority_scope=exact.authority_scope,
                physical_resource_lock_id=exact.physical_resource_lock_id,
            )
            if identity is not None:
                profile, identity_id = identity
                current = (
                    self.get_challenge(identity_id)
                    if profile == "direct"
                    else self._sequential.get(identity_id)
                )
                if current is None:
                    raise ComputerExecutionPersistenceError(
                        "Active challenge identity is unavailable."
                    )
                if current.state.value == "approved":
                    return ComputerChallengePreparationResult(
                        state=ComputerChallengePreparationState.APPROVED_EXISTS, challenge=None
                    )
                if profile == "direct":
                    replacement = invalidate_computer_supervised_challenge(
                        current,
                        transitioned_at=now,
                        invalidation_code=ComputerSupervisedChallengeInvalidationCode.REPLACED,
                    )
                    self.compare_and_set_challenge(
                        scope=scope, expected=current, replacement=replacement
                    )
                else:
                    replacement = _invalidate_replaced_challenge(current, transitioned_at=now)
                    self._sequential.compare_and_set(
                        scope=scope, expected=current, replacement=replacement
                    )
            if self._sequential._active_count() >= COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES:
                return ComputerChallengePreparationResult(
                    state=ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED, challenge=None
                )
        except SequentialRunChallengePersistenceError:
            raise ComputerExecutionPersistenceError(
                "Shared challenge state is unavailable."
            ) from None
        return ComputerChallengePreparationResult(
            state=ComputerChallengePreparationState.PREPARED,
            challenge=self._insert_challenge(exact),
        )

    def get_challenge(self, challenge_id: str) -> ComputerSupervisedChallenge | None:
        exact_id = _require_uuid("challenge_id", challenge_id)
        row = native_row(
            self._connection,
            (
                "SELECT schema_id, challenge_id, profile_id, state, actor_id, command_name, "
                "command_origin, authority_scope, presenter_id, approval_method, "
                "host_generation_id, resource_reference, physical_resource_lock_id, "
                "binding_digest, policy_digest, limits_digest, plan_commitment, fingerprint, "
                "request_schema_id, warning_id, issued_at, expires_at, state_changed_at, "
                "approved_at, consumed_at, authority_id, operation_id, invalidation_code FROM "
                "computer_supervised_challenges WHERE challenge_id = %(1)s"
            ),
            (exact_id,),
        )
        return None if row is None else _challenge_from_row(row)

    def access_challenge(
        self, *, scope: TransactionScope, challenge_id: str, now: str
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
        return self._replace_challenge(expected=exact_expected, replacement=exact_replacement)

    def create_authority(
        self, *, scope: TransactionScope, authority: ComputerSupervisedAuthority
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
            row = mutate_returning(
                self._connection,
                self._transactions,
                (
                    "INSERT INTO computer_supervised_authorities ( schema_id, authority_id, "
                    "authority_form, actor_id, command_origin, authority_scope, presenter_id, "
                    "approval_method, challenge_id, operation_id, host_generation_id, "
                    "binding_digest, policy_digest, limits_digest, plan_commitment, "
                    "approved_at, consumed_at, expires_at, authority_digest ) VALUES (%(1)s, "
                    "%(2)s, %(3)s, %(4)s, %(5)s, %(6)s, %(7)s, %(8)s, %(9)s, %(10)s, %(11)s, "
                    "%(12)s, %(13)s, %(14)s, %(15)s, %(16)s, %(17)s, %(18)s, %(19)s)"
                ),
                _payload_values(payload, _AUTHORITY_COLUMNS),
                select=(
                    "SELECT schema_id, authority_id, authority_form, actor_id, "
                    "command_origin, authority_scope, presenter_id, approval_method, "
                    "challenge_id, operation_id, host_generation_id, binding_digest, "
                    "policy_digest, limits_digest, plan_commitment, approved_at, "
                    "consumed_at, expires_at, authority_digest FROM "
                    "computer_supervised_authorities WHERE authority_id=%(2)s"
                ),
                select_bindings=("2",),
                deleting=False,
            )
        except Error:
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
        row = native_row(
            self._connection,
            (
                "SELECT schema_id, authority_id, authority_form, actor_id, command_origin, "
                "authority_scope, presenter_id, approval_method, challenge_id, operation_id, "
                "host_generation_id, binding_digest, policy_digest, limits_digest, "
                "plan_commitment, approved_at, consumed_at, expires_at, authority_digest FROM "
                "computer_supervised_authorities WHERE authority_id = %(1)s"
            ),
            (exact_id,),
        )
        return None if row is None else _authority_from_row(row)

    def create_intent_operation(
        self, *, scope: TransactionScope, operation: ComputerExecutionOperationRecord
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
        evidence.validated_intent_fact(operation=exact, challenge=challenge, authority=authority)
        locked = evidence.quarantining_operation_for_physical_resource_lock(
            exact.physical_resource_lock_id, excluded_intent_event_id=exact.intent_event_id
        )
        if (
            locked is not None
            or evidence.run_delegated_physical_resource_is_quarantined(
                exact.physical_resource_lock_id
            )
            or evidence.physical_resource_has_operational_reservation(
                exact.physical_resource_lock_id, excluded_operation_id=exact.operation_id
            )
        ):
            raise ComputerExecutionResourceLockedError(
                "physical computer resource already has an unresolved intent."
            )
        payload = exact.to_payload()
        try:
            row = mutate_returning(
                self._connection,
                self._transactions,
                (
                    "INSERT INTO computer_execution_operations ( schema_id, operation_id, "
                    "profile_id, state, actor_id, command_name, command_origin, "
                    "authority_scope, challenge_id, authority_id, authority_digest, "
                    "binding_digest, policy_digest, limits_digest, plan_commitment, "
                    "physical_resource_lock_id, request_schema_id, warning_id, "
                    "http_idempotency_request_digest, intent_event_id, terminal_event_id, "
                    "provider_outcome, created_at, updated_at ) VALUES (%(1)s, %(2)s, %(3)s, "
                    "%(4)s, %(5)s, %(6)s, %(7)s, %(8)s, %(9)s, %(10)s, %(11)s, %(12)s, %(13)s, "
                    "%(14)s, %(15)s, %(16)s, %(17)s, %(18)s, %(19)s, %(20)s, %(21)s, %(22)s, "
                    "%(23)s, %(24)s)"
                ),
                _payload_values(payload, _OPERATION_COLUMNS),
                select=(
                    "SELECT schema_id, operation_id, profile_id, state, actor_id, "
                    "command_name, command_origin, authority_scope, challenge_id, "
                    "authority_id, authority_digest, binding_digest, policy_digest, "
                    "limits_digest, plan_commitment, physical_resource_lock_id, "
                    "request_schema_id, warning_id, http_idempotency_request_digest, "
                    "intent_event_id, terminal_event_id, provider_outcome, created_at, "
                    "updated_at FROM computer_execution_operations WHERE operation_id=%(2)s"
                ),
                select_bindings=("2",),
                deleting=False,
            )
            reserved = mutate_returning(
                self._connection,
                self._transactions,
                (
                    "INSERT INTO computer_execution_physical_resource_reservations "
                    "(physical_resource_lock_id, operation_schema_id, operation_id, "
                    "reserved_at) VALUES (%(1)s, %(2)s, %(3)s, %(4)s)"
                ),
                _operation_reservation_identity(exact),
                select=(
                    "SELECT physical_resource_lock_id, operation_schema_id, operation_id, "
                    "reserved_at FROM computer_execution_physical_resource_reservations "
                    "WHERE physical_resource_lock_id=%(1)s"
                ),
                select_bindings=("1",),
                deleting=False,
            )
        except Error:
            raise ComputerExecutionPersistenceError(
                "Intent reservation could not be persisted."
            ) from None
        if reserved is None or tuple(reserved.values()) != _operation_reservation_identity(exact):
            raise ComputerExecutionPersistenceError("Intent reservation readback differs.")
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
            operation=exact_expected, challenge=challenge, authority=authority
        )
        evidence.validate_terminal_fact(operation=exact_replacement, intent=intent)
        reservation = self.get_physical_resource_reservation(
            exact_expected.physical_resource_lock_id
        )
        if reservation != _operation_reservation_identity(exact_expected):
            raise ComputerExecutionPersistenceError(
                "direct computer operation lacks its exact physical reservation."
            )
        row = mutate_returning(
            self._connection,
            self._transactions,
            (
                "UPDATE computer_execution_operations SET state = %(1)s, terminal_event_id = "
                "%(2)s, provider_outcome = %(3)s, updated_at = %(4)s WHERE operation_id = "
                "%(5)s AND state = %(6)s AND updated_at = %(7)s"
            ),
            (
                exact_replacement.state.value,
                exact_replacement.terminal_event_id,
                exact_replacement.provider_outcome,
                exact_replacement.updated_at,
                exact_expected.operation_id,
                exact_expected.state.value,
                exact_expected.updated_at,
            ),
            select=(
                "SELECT schema_id, operation_id, profile_id, state, actor_id, "
                "command_name, command_origin, authority_scope, challenge_id, "
                "authority_id, authority_digest, binding_digest, policy_digest, "
                "limits_digest, plan_commitment, physical_resource_lock_id, "
                "request_schema_id, warning_id, http_idempotency_request_digest, "
                "intent_event_id, terminal_event_id, provider_outcome, created_at, "
                "updated_at FROM computer_execution_operations WHERE operation_id=%(5)s"
            ),
            select_bindings=("5",),
            deleting=False,
        )
        if row is None:
            raise ComputerExecutionCompareAndSetError(
                "computer execution operation is no longer current."
            )
        persisted = _operation_from_row(row)
        if persisted != exact_replacement:
            raise ComputerExecutionPersistenceError(
                "terminal operation readback did not match the write."
            )
        released = mutate_returning(
            self._connection,
            self._transactions,
            (
                "DELETE FROM computer_execution_physical_resource_reservations WHERE "
                "physical_resource_lock_id=%(1)s AND operation_schema_id=%(2)s AND "
                "operation_id=%(3)s AND reserved_at=%(4)s"
            ),
            _operation_reservation_identity(exact_expected),
            select=(
                "SELECT operation_id FROM computer_execution_physical_resource_reservations"
                " WHERE physical_resource_lock_id=%(1)s"
            ),
            select_bindings=("1",),
            deleting=True,
        )
        if released is None or released["operation_id"] != exact_expected.operation_id:
            raise ComputerExecutionPersistenceError("Exact physical reservation was not released.")
        if (
            self.get_physical_resource_reservation(exact_expected.physical_resource_lock_id)
            is not None
            or self.get_operation(exact_replacement.operation_id) != exact_replacement
        ):
            raise ComputerExecutionPersistenceError(
                "direct computer T2 reservation release readback did not match."
            )
        return persisted

    def get_operation(self, operation_id: str) -> ComputerExecutionOperationRecord | None:
        exact_id = _require_uuid("operation_id", operation_id)
        row = native_row(
            self._connection,
            (
                "SELECT schema_id, operation_id, profile_id, state, actor_id, command_name, "
                "command_origin, authority_scope, challenge_id, authority_id, "
                "authority_digest, binding_digest, policy_digest, limits_digest, "
                "plan_commitment, physical_resource_lock_id, request_schema_id, warning_id, "
                "http_idempotency_request_digest, intent_event_id, terminal_event_id, "
                "provider_outcome, created_at, updated_at FROM computer_execution_operations "
                "WHERE operation_id = %(1)s"
            ),
            (exact_id,),
        )
        return None if row is None else _operation_from_row(row)

    def get_physical_resource_reservation(
        self, physical_resource_lock_id: str
    ) -> tuple[str, str, str, str] | None:
        """Read one exact owner from the common cross-profile reservation table."""
        exact_lock_id = _require_sha256("physical_resource_lock_id", physical_resource_lock_id)
        try:
            row = native_row(
                self._connection,
                (
                    "SELECT physical_resource_lock_id, operation_schema_id, operation_id, "
                    "reserved_at FROM computer_execution_physical_resource_reservations WHERE "
                    "physical_resource_lock_id = %(1)s"
                ),
                (exact_lock_id,),
            )
        except Error as exc:
            raise ComputerExecutionPersistenceError(
                "common computer physical reservation could not be read."
            ) from exc
        if row is None:
            return None
        try:
            lock_id = _require_sha256(
                "reservation physical_resource_lock_id", row["physical_resource_lock_id"]
            )
            operation_schema_id = row["operation_schema_id"]
            if operation_schema_id not in _COMMON_RESERVATION_SCHEMA_IDS:
                raise ComputerExecutionPersistenceError(
                    "common computer physical reservation schema is invalid."
                )
            operation_id = _require_uuid("reservation operation_id", row["operation_id"])
            reserved_at = row["reserved_at"]
            _require_timestamp("reservation reserved_at", reserved_at)
        except (IndexError, KeyError, TypeError, ValueError) as exc:
            raise ComputerExecutionPersistenceError(
                "common computer physical reservation is invalid."
            ) from exc
        return (lock_id, operation_schema_id, operation_id, reserved_at)

    def inspect_operation(self, operation_id: str) -> ComputerExecutionOperationInspection | None:
        with authority_snapshot(self._connection, self._transactions):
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
                operation=operation, challenge=challenge, authority=authority
            )
            terminal_present = operation.state is ComputerExecutionOperationState.TERMINAL_RECORDED
            if terminal_present:
                evidence.validate_terminal_fact(operation=operation, intent=intent)
                quarantine = None
            else:
                if evidence.canonical_terminal_evidence_for_operation(
                    operation=operation, intent=intent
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

    def list_quarantining_operations(self) -> tuple[ComputerExecutionOperationRecord, ...]:
        """Enumerate diagnostic projections in canonical intent-event order."""
        with authority_snapshot(self._connection, self._transactions):
            return self._evidence_reader().list_quarantining_operations()

    def list_quarantining_physical_resource_lock_ids(self) -> tuple[str, ...]:
        """Enumerate authoritative locks in first canonical intent-event order."""
        return self._evidence_reader().list_quarantining_physical_resource_lock_ids()

    def list_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
        self, *, operation: SequentialRunComputerOperationRecord
    ) -> tuple[str, ...]:
        return self._evidence_reader().list_quarantining_physical_resource_lock_ids_excluding_exact_run_operation(
            operation=operation
        )

    def get_unresolved_operation_by_physical_resource_lock(
        self, physical_resource_lock_id: str
    ) -> ComputerExecutionOperationRecord | None:
        with authority_snapshot(self._connection, self._transactions):
            exact_lock = _require_sha256("physical_resource_lock_id", physical_resource_lock_id)
            return self._evidence_reader().quarantining_operation_for_physical_resource_lock(
                exact_lock, excluded_intent_event_id=None
            )

    def _require_write_scope(self, scope: TransactionScope) -> None:
        self._transactions.require_active_for_connection(scope, connection=self._connection)

    def _insert_challenge(
        self, challenge: ComputerSupervisedChallenge
    ) -> ComputerSupervisedChallenge:
        payload = challenge.to_payload()
        try:
            row = mutate_returning(
                self._connection,
                self._transactions,
                (
                    "INSERT INTO computer_supervised_challenges ( schema_id, challenge_id, "
                    "profile_id, state, actor_id, command_name, command_origin, "
                    "authority_scope, presenter_id, approval_method, host_generation_id, "
                    "resource_reference, physical_resource_lock_id, binding_digest, "
                    "policy_digest, limits_digest, plan_commitment, fingerprint, "
                    "request_schema_id, warning_id, issued_at, expires_at, state_changed_at, "
                    "approved_at, consumed_at, authority_id, operation_id, invalidation_code ) "
                    "VALUES (%(1)s, %(2)s, %(3)s, %(4)s, %(5)s, %(6)s, %(7)s, %(8)s, %(9)s, "
                    "%(10)s, %(11)s, %(12)s, %(13)s, %(14)s, %(15)s, %(16)s, %(17)s, %(18)s, "
                    "%(19)s, %(20)s, %(21)s, %(22)s, %(23)s, %(24)s, %(25)s, %(26)s, %(27)s, "
                    "%(28)s)"
                ),
                _payload_values(payload, _CHALLENGE_COLUMNS),
                select=(
                    "SELECT schema_id, challenge_id, profile_id, state, actor_id, "
                    "command_name, command_origin, authority_scope, presenter_id, "
                    "approval_method, host_generation_id, resource_reference, "
                    "physical_resource_lock_id, binding_digest, policy_digest, "
                    "limits_digest, plan_commitment, fingerprint, request_schema_id, "
                    "warning_id, issued_at, expires_at, state_changed_at, approved_at, "
                    "consumed_at, authority_id, operation_id, invalidation_code FROM "
                    "computer_supervised_challenges WHERE challenge_id=%(2)s"
                ),
                select_bindings=("2",),
                deleting=False,
            )
        except Error:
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
        self, *, expected: ComputerSupervisedChallenge, replacement: ComputerSupervisedChallenge
    ) -> ComputerSupervisedChallenge:
        current = self.get_challenge(expected.challenge_id)
        if current != expected:
            raise ComputerExecutionCompareAndSetError("supervised challenge is no longer current.")
        row = mutate_returning(
            self._connection,
            self._transactions,
            (
                "UPDATE computer_supervised_challenges SET state = %(1)s, state_changed_at = "
                "%(2)s, approved_at = %(3)s, consumed_at = %(4)s, authority_id = %(5)s, "
                "operation_id = %(6)s, invalidation_code = %(7)s WHERE challenge_id = %(8)s "
                "AND state = %(9)s AND state_changed_at = %(10)s"
            ),
            (
                replacement.state.value,
                replacement.state_changed_at,
                replacement.approved_at,
                replacement.consumed_at,
                replacement.authority_id,
                replacement.operation_id,
                None
                if replacement.invalidation_code is None
                else replacement.invalidation_code.value,
                expected.challenge_id,
                expected.state.value,
                expected.state_changed_at,
            ),
            select=(
                "SELECT schema_id, challenge_id, profile_id, state, actor_id, "
                "command_name, command_origin, authority_scope, presenter_id, "
                "approval_method, host_generation_id, resource_reference, "
                "physical_resource_lock_id, binding_digest, policy_digest, limits_digest, "
                "plan_commitment, fingerprint, request_schema_id, warning_id, issued_at, "
                "expires_at, state_changed_at, approved_at, consumed_at, authority_id, "
                "operation_id, invalidation_code FROM computer_supervised_challenges WHERE "
                "challenge_id=%(8)s"
            ),
            select_bindings=("8",),
            deleting=False,
        )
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
    return (exact.physical_resource_lock_id, exact.schema_id, exact.operation_id, exact.created_at)


def _require_exact_challenge_transition(
    expected: ComputerSupervisedChallenge, replacement: ComputerSupervisedChallenge
) -> None:
    try:
        if replacement.state is ComputerSupervisedChallengeState.APPROVED:
            derived = approve_computer_supervised_challenge(
                expected, transitioned_at=replacement.state_changed_at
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
                expected, transitioned_at=replacement.state_changed_at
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
