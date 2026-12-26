"""SQLServer direct-supervised admission and canonical terminal persistence."""

from __future__ import annotations

from pyodbc import Connection, Error

from branespace.data_layer.common.agent_custody.computer import direct_store
from branespace.data_layer.common.agent_custody.computer.direct_store import (
    _COMMON_RESERVATION_SCHEMA_IDS as _COMMON_RESERVATION_SCHEMA_IDS,
)
from branespace.data_layer.common.agent_custody.computer.direct_store import (
    _operation_reservation_identity as _operation_reservation_identity,
)
from branespace.data_layer.common.agent_custody.computer.direct_store import (
    _require_exact_challenge_transition as _require_exact_challenge_transition,
)
from branespace.data_layer.common.agent_custody.computer.direct_store import (
    compare_and_set_direct_challenge,
    inspect_direct_operation,
    parse_physical_resource_reservation_row,
    prepare_direct_challenge,
    validate_new_authority,
    validate_new_intent_operation,
    validate_terminal_operation_transition,
)
from branespace.data_layer.common.sequential.challenge_transitions import (
    _invalidate_replaced_challenge,
)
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
    _require_uuid,
)
from branespace.data_layer.sqlserver.database.mutations import mutate_returning
from branespace.data_layer.sqlserver.database.snapshots import authority_snapshot
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.sequential.challenges import (
    SQLServerSequentialRunChallengeStore,
)
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerOperationRecord,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
)
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionOperationInspection,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerChallengePreparationResult,
    ComputerExecutionCompareAndSetError,
    ComputerExecutionPersistenceError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

_COMMON_RESERVATION_TABLE = "computer_execution_physical_resource_reservations"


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
        return prepare_direct_challenge(
            self,
            scope=scope,
            challenge=challenge,
            now=now,
            invalidate_sequential=_invalidate_replaced_challenge,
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

    access_challenge = direct_store.access_challenge

    def compare_and_set_challenge(
        self,
        *,
        scope: TransactionScope,
        expected: ComputerSupervisedChallenge,
        replacement: ComputerSupervisedChallenge,
    ) -> ComputerSupervisedChallenge:
        return compare_and_set_direct_challenge(
            self,
            scope=scope,
            expected=expected,
            replacement=replacement,
            validate_transition=_require_exact_challenge_transition,
        )

    def create_authority(
        self, *, scope: TransactionScope, authority: ComputerSupervisedAuthority
    ) -> ComputerSupervisedAuthority:
        exact = validate_new_authority(self, scope=scope, authority=authority)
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
        exact = validate_new_intent_operation(self, scope=scope, operation=operation)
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
        exact_expected, exact_replacement = validate_terminal_operation_transition(
            self, scope=scope, expected=expected, replacement=replacement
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
        return parse_physical_resource_reservation_row(row)

    def inspect_operation(self, operation_id: str) -> ComputerExecutionOperationInspection | None:
        with authority_snapshot(self._connection, self._transactions):
            return inspect_direct_operation(self, operation_id)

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
