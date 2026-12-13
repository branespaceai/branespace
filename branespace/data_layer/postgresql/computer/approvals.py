"""Native pre-execution approval and consumption in the selected writer transaction."""

from contextlib import contextmanager

from psycopg import Error

from branespace.data_layer.common.agent_custody.computer.approval_rules import (
    require_live_delegation,
    require_transition,
    revalidate,
    timestamp,
    unavailable,
)
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.postgresql.computer.terminal_reads import (
    _APPROVAL_COLUMNS,
    _APPROVAL_FIELDS,
    PostgreSQLSequentialComputerApprovalReader,
    _approval,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalInvalidationCode as Code,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalState as State,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalValidationError,
    consume_sequential_computer_operation_approval,
    expire_sequential_computer_operation_approval,
    invalidate_sequential_computer_operation_approval,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.ports.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalActiveError,
    SequentialComputerOperationApprovalCompareAndSetError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_TABLE = "agent_run_sequential_computer_operation_approvals"
_COLUMNS = (*_APPROVAL_FIELDS, "remote_channel_json", "presenter_decision_proof_digest")
_MUTABLE = (
    "state",
    "state_changed_at",
    "approved_at",
    "consumed_at",
    "invalidation_code",
    "presenter_decision_proof_digest",
)
_EXPECTED_WHERE = " AND ".join(
    "approval_id=%s" if column == "approval_id" else f"{column} IS NOT DISTINCT FROM %s"
    for column in _COLUMNS
)


class PostgreSQLSequentialComputerApprovalStore(PostgreSQLSequentialComputerApprovalReader):
    def __init__(
        self, connection, transactions, *, delegations, quarantine, history, expected_history=None
    ):
        super().__init__(connection, transactions)
        self._delegations, self._quarantine = delegations, quarantine
        self._history, self._expected_history = history, expected_history

    def _participants(self):
        for participant in (self._delegations, self._quarantine, self._history):
            if (
                participant._connection is not self._connection
                or participant._transactions is not self._transactions
            ):
                raise TransactionScopeError(
                    "Computer approval participant belongs to another session."
                )

    @contextmanager
    def _snapshot(self):
        try:
            self._participants()
            with super()._snapshot():
                self._history.require_current(self._expected_history)
                yield
        except TransactionScopeError:
            unavailable()

    def _writer(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self._participants()
        self._history.require_current(self._expected_history, scope=scope)

    def _live(self, approval, *, observed_at):
        delegation = self._delegations.get(approval.payload["delegation_id"])
        require_live_delegation(approval, delegation, observed_at=observed_at)
        if (
            self._connection.execute(
                "SELECT 1 FROM jobs j JOIN runs r ON r.job_id=j.id WHERE j.id=%s AND r.id=%s "
                "AND j.job_type='agent.run.v1' AND j.state='running' AND r.state='running'",
                (approval.payload["job_id"], approval.payload["run_id"]),
            ).fetchone()
            is None
        ):
            unavailable()
        return delegation

    def create_prepared(self, *, scope, approval):
        self._writer(scope)
        exact = revalidate(approval)
        if exact.state is not State.PREPARED:
            unavailable()
        delegation = self._live(exact, observed_at=exact.payload["issued_at"])
        if (
            delegation.scope.payload["physical_resource_lock_id"]
            in self._quarantine.list_quarantining_physical_resource_lock_ids()
        ):
            unavailable()
        if self.get_nonterminal_for_run(exact.payload["run_id"]) is not None:
            raise SequentialComputerOperationApprovalActiveError(
                "Run already has a pending computer approval."
            )
        try:
            with repository_write(self, scope):
                row = self._connection.execute(
                    f"INSERT INTO {_TABLE} ({_APPROVAL_COLUMNS}) "
                    f"VALUES ({', '.join('%s' for _ in _COLUMNS)}) RETURNING {_APPROVAL_COLUMNS}",
                    _values(exact),
                ).fetchone()
        except Error:
            unavailable()
        return self._readback(exact, row)

    def access_by_id(self, *, scope, approval_id, observed_at):
        self._writer(scope)
        observed = timestamp(observed_at)
        current = self.get_by_id(approval_id)
        if current is None:
            return None
        if observed < timestamp(current.payload["state_changed_at"]):
            unavailable()
        if current.state in {State.PREPARED, State.APPROVED} and observed >= timestamp(
            current.payload["expires_at"]
        ):
            try:
                expired = expire_sequential_computer_operation_approval(
                    current, transitioned_at=observed_at
                )
            except SequentialComputerOperationApprovalValidationError:
                unavailable()
            return self._cas(current, expired, scope=scope)
        return self._fresh(current)

    def compare_and_set(self, *, scope, expected, replacement):
        self._writer(scope)
        before, after = revalidate(expected), revalidate(replacement)
        if after.state is State.CONSUMED or after.invalidation_code is Code.RUN_CANCELLED:
            unavailable()
        require_transition(before, after)
        if after.state is State.APPROVED:
            self._live(after, observed_at=after.payload["state_changed_at"])
        return self._cas(before, after, scope=scope)

    def consume_in_current_transaction(self, *, scope, expected, transitioned_at):
        self._writer(scope)
        before = revalidate(expected)
        try:
            after = consume_sequential_computer_operation_approval(
                before, transitioned_at=transitioned_at
            )
        except SequentialComputerOperationApprovalValidationError:
            unavailable()
        self._live(after, observed_at=transitioned_at)
        return self._cas(before, after, scope=scope)

    def invalidate_for_cancellation_in_current_transaction(self, *, scope, run_id, transitioned_at):
        self._writer(scope)
        current = self.get_nonterminal_for_run(run_id)
        if current is None:
            return None
        delegation = self._delegations.get(current.payload["delegation_id"])
        if (
            delegation is None
            or delegation.revision != current.payload["expected_delegation_revision"]
            or delegation.state.value not in {"active", "exhausted", "expired"}
            or delegation.active_operation_id is not None
        ):
            unavailable()
        try:
            after = invalidate_sequential_computer_operation_approval(
                current, invalidation_code=Code.RUN_CANCELLED, transitioned_at=transitioned_at
            )
        except SequentialComputerOperationApprovalValidationError:
            unavailable()
        return self._cas(current, after, scope=scope)

    def _cas(self, expected, replacement, *, scope):
        if self.get_by_id(expected.approval_id) != expected:
            raise SequentialComputerOperationApprovalCompareAndSetError(
                "Computer approval has changed."
            )
        try:
            with repository_write(self, scope):
                row = self._connection.execute(
                    f"UPDATE {_TABLE} SET {', '.join(column + '=%s' for column in _MUTABLE)} "
                    f"WHERE {_EXPECTED_WHERE} "
                    f"RETURNING {_APPROVAL_COLUMNS}",
                    (*(replacement.payload.get(column) for column in _MUTABLE), *_values(expected)),
                ).fetchone()
        except Error:
            unavailable()
        if row is None:
            raise SequentialComputerOperationApprovalCompareAndSetError(
                "Computer approval compare-and-set lost."
            )
        return self._readback(replacement, row)

    def _readback(self, expected, row):
        if row is None or _approval(row) != expected:
            unavailable()
        return self._fresh(expected)

    def _fresh(self, expected):
        if self.get_by_id(expected.approval_id) != expected:
            unavailable()
        return expected


def _values(record):
    context = record.payload.get("remote_channel")
    return (
        *(record.payload[column] for column in _APPROVAL_FIELDS),
        None if context is None else canonical_json_bytes(context).decode("utf-8"),
        record.payload.get("presenter_decision_proof_digest"),
    )
