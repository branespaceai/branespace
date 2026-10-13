"""Native direct-challenge expiry/replacement for the shared consent ceremony.

This participant does not admit a direct computer effect or reconstruct its
transient plan. Full direct execution remains with its own application owner.
"""

from pyodbc import Error

from branespace.data_layer.sqlserver.computer.quarantine import SQLServerComputerQuarantineReader
from branespace.data_layer.sqlserver.computer.records import (
    SQLServerComputerAdmissionReader,
    _challenge_from_row,
)
from branespace.data_layer.sqlserver.database.mutations import mutate_returning
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    expire_computer_supervised_challenge,
    invalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerSupervisedChallengeState,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerExecutionCompareAndSetError,
    ComputerExecutionPersistenceError,
)


class SQLServerDirectChallengeParticipant(SQLServerComputerAdmissionReader):
    def __init__(self, connection, *, transactions):
        super().__init__(connection)
        self._transactions = transactions

    def list_quarantining_physical_resource_lock_ids(self):
        return SQLServerComputerQuarantineReader(
            self._connection, self._transactions
        ).list_quarantining_physical_resource_lock_ids()

    def access_challenge(self, *, scope, challenge_id, now):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        current = self.get_challenge(challenge_id)
        if (
            current is None
            or current.state
            not in {
                ComputerSupervisedChallengeState.PREPARED,
                ComputerSupervisedChallengeState.APPROVED,
            }
            or now < current.expires_at
        ):
            return current
        replacement = expire_computer_supervised_challenge(current, transitioned_at=now)
        return self.compare_and_set_challenge(
            scope=scope, expected=current, replacement=replacement
        )

    def compare_and_set_challenge(self, *, scope, expected, replacement):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if replacement.state is ComputerSupervisedChallengeState.EXPIRED:
            derived = expire_computer_supervised_challenge(
                expected, transitioned_at=replacement.state_changed_at
            )
        elif replacement.state is ComputerSupervisedChallengeState.INVALIDATED:
            derived = invalidate_computer_supervised_challenge(
                expected,
                transitioned_at=replacement.state_changed_at,
                invalidation_code=replacement.invalidation_code,
            )
        else:
            raise ComputerExecutionPersistenceError(
                "Direct challenge coordination cannot grant authority."
            )
        if derived != replacement:
            raise ComputerExecutionPersistenceError("Direct challenge replacement is not exact.")
        if self.get_challenge(expected.challenge_id) != expected:
            raise ComputerExecutionCompareAndSetError("Direct challenge is no longer current.")
        try:
            row = mutate_returning(
                self._connection,
                self._transactions,
                (
                    "UPDATE computer_supervised_challenges SET state=%(1)s, "
                    "state_changed_at=%(2)s, invalidation_code=%(3)s WHERE challenge_id=%(4)s "
                    "AND state=%(5)s AND state_changed_at=%(6)s"
                ),
                (
                    replacement.state.value,
                    replacement.state_changed_at,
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
                    "physical_resource_lock_id, binding_digest, policy_digest, "
                    "limits_digest, plan_commitment, fingerprint, request_schema_id, "
                    "warning_id, issued_at, expires_at, state_changed_at, approved_at, "
                    "consumed_at, authority_id, operation_id, invalidation_code FROM "
                    "computer_supervised_challenges WHERE challenge_id=%(4)s"
                ),
                select_bindings=("4",),
            )
        except Error:
            raise ComputerExecutionPersistenceError(
                "Direct challenge replacement failed."
            ) from None
        if row is None:
            raise ComputerExecutionCompareAndSetError("Direct challenge is no longer current.")
        result = _challenge_from_row(row)
        if result != replacement:
            raise ComputerExecutionPersistenceError("Direct challenge readback differs.")
        return result
