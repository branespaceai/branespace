"""SQLServer direct-supervised admission and canonical terminal persistence."""

from __future__ import annotations

from pyodbc import Connection, Error

from branespace.data_layer.common.agent_custody.computer.direct_readback import (
    DirectComputerReadbackStore,
)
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
    prepare_direct_challenge,
)
from branespace.data_layer.common.sequential.challenge_transitions import (
    _invalidate_replaced_challenge,
)
from branespace.data_layer.sqlserver.computer.direct_evidence import SQLServerDirectComputerEvidence
from branespace.data_layer.sqlserver.database.mutations import mutate_returning
from branespace.data_layer.sqlserver.database.snapshots import authority_snapshot
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.sequential.challenges import (
    SQLServerSequentialRunChallengeStore,
)
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
)
from branespace.kernel.ports.computer.computer_executions import (
    ComputerChallengePreparationResult,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

_COMMON_RESERVATION_TABLE = "computer_execution_physical_resource_reservations"


class SQLServerComputerExecutionStore(DirectComputerReadbackStore):
    _driver_error = Error
    _marker = "%({})s"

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

    @staticmethod
    def _reservation_identity(operation):
        return _operation_reservation_identity(operation)

    def _snapshot(self):
        return authority_snapshot(self._connection, self._transactions)

    def _row(self, statement, parameters):
        return native_row(self._connection, statement, parameters)

    def _mutate(self, statement, parameters, **readback):
        return mutate_returning(
            self._connection, self._transactions, statement, parameters, **readback
        )
