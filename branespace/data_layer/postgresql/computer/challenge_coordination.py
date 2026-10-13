"""Native direct-challenge expiry/replacement for the shared consent ceremony.

This participant does not admit a direct computer effect or reconstruct its
transient plan. Full direct execution remains with its own application owner.
"""

from psycopg import Error

from branespace.data_layer.postgresql.computer.quarantine import PostgreSQLComputerQuarantineReader
from branespace.data_layer.postgresql.computer.records import (
    _CHALLENGE_COLUMNS_SQL,
    PostgreSQLComputerAdmissionReader,
    _challenge_from_row,
)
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


class PostgreSQLDirectChallengeParticipant(PostgreSQLComputerAdmissionReader):
    def __init__(self, connection, *, transactions):
        super().__init__(connection)
        self._transactions = transactions

    def list_quarantining_physical_resource_lock_ids(self):
        return PostgreSQLComputerQuarantineReader(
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
        # This coordination lane may only expire or replace a prepared ceremony.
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
            row = self._connection.execute(
                "UPDATE computer_supervised_challenges SET state=%s, state_changed_at=%s, invalidation_code=%s "
                "WHERE challenge_id=%s AND state=%s AND state_changed_at=%s RETURNING "
                + _CHALLENGE_COLUMNS_SQL,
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
            ).fetchone()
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
