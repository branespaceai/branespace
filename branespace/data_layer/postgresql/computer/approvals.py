"""Native pre-execution approval and consumption in the selected writer transaction."""

from contextlib import contextmanager

from psycopg import Error

from branespace.data_layer.common.agent_custody.computer import approval_rules
from branespace.data_layer.common.agent_custody.computer.approval_rules import (
    _APPROVAL_MUTABLE as _MUTABLE,
)
from branespace.data_layer.common.agent_custody.computer.approval_rules import (
    approval_values,
    finish_approval_cas,
    prepare_new_approval,
    require_approval_cas_current,
    require_live_delegation,
    unavailable,
)
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.postgresql.computer.terminal_reads import (
    _APPROVAL_COLUMNS,
    _APPROVAL_FIELDS,
    PostgreSQLSequentialComputerApprovalReader,
    _approval,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_TABLE = "agent_run_sequential_computer_operation_approvals"
_COLUMNS = (*_APPROVAL_FIELDS, "remote_channel_json", "presenter_decision_proof_digest")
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

    _participants = approval_rules._participants

    @contextmanager
    def _snapshot(self):
        try:
            self._participants()
            with super()._snapshot():
                self._history.require_current(self._expected_history)
                yield
        except TransactionScopeError:
            unavailable()

    _writer = approval_rules._writer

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
        exact = prepare_new_approval(self, scope=scope, approval=approval)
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

    access_by_id = approval_rules.access_by_id
    compare_and_set = approval_rules.compare_and_set
    consume_in_current_transaction = approval_rules.consume_in_current_transaction
    invalidate_for_cancellation_in_current_transaction = (
        approval_rules.invalidate_for_cancellation_in_current_transaction
    )

    def _cas(self, expected, replacement, *, scope):
        require_approval_cas_current(self, expected)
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
        return finish_approval_cas(self, replacement, row)

    def _readback(self, expected, row):
        if row is None or _approval(row) != expected:
            unavailable()
        return self._fresh(expected)

    def _fresh(self, expected):
        if self.get_by_id(expected.approval_id) != expected:
            unavailable()
        return expected


def _values(record):
    return approval_values(record, _APPROVAL_FIELDS)
