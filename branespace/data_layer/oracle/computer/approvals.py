"""Native pre-execution approval and consumption in the selected writer transaction."""

from contextlib import contextmanager

from oracledb import Error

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
from branespace.data_layer.oracle.computer.terminal_reads import (
    _APPROVAL_FIELDS,
    OracleSequentialComputerApprovalReader,
    _approval,
)
from branespace.data_layer.oracle.database.mutations import mutate_returning
from branespace.data_layer.oracle.database.statements import row as native_row
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_TABLE = "agent_run_sequential_computer_operation_approvals"
_COLUMNS = (*_APPROVAL_FIELDS, "remote_channel_json", "presenter_decision_proof_digest")


class OracleSequentialComputerApprovalStore(OracleSequentialComputerApprovalReader):
    def __init__(
        self, connection, transactions, *, delegations, quarantine, history, expected_history=None
    ):
        super().__init__(connection, transactions)
        self._delegations, self._quarantine = (delegations, quarantine)
        self._history, self._expected_history = (history, expected_history)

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
            native_row(
                self._connection,
                "SELECT 1 FROM jobs j JOIN runs r ON r.job_id=j.id WHERE j.id=:1 AND r.id=:2 AND "
                "DBMS_LOB.COMPARE(j.job_type, 'agent.run.v1')=0 AND j.state='running' AND r.state='running'",
                (approval.payload["job_id"], approval.payload["run_id"]),
            )
            is None
        ):
            unavailable()
        return delegation

    def create_prepared(self, *, scope, approval):
        exact = prepare_new_approval(self, scope=scope, approval=approval)
        try:
            with repository_write(self, scope):
                row = mutate_returning(
                    self._connection,
                    self._transactions,
                    "INSERT INTO agent_run_sequential_computer_operation_approvals (schema_id, schema_version, "
                    "approval_id, invocation_id, job_id, run_id, delegation_id, worker_generation_id, "
                    "callback_ordinal, predicate_ordinal, expected_delegation_revision, operation_id, "
                    "prospective_allowance_ordinal, operation_request_commitment, approval_plan_commitment, "
                    "fingerprint, presenter_session_id, presenter_nonce, presenter_id, approval_method, state, "
                    "issued_at, expires_at, state_changed_at, approved_at, consumed_at, invalidation_code, "
                    "remote_channel_json, presenter_decision_proof_digest) VALUES (:1, :2, :3, :4, :5, :6, :7, :8, "
                    ":9, :10, :11, :12, :13, :14, :15, :16, :17, :18, :19, :20, :21, :22, :23, :24, :25, :26, :27, "
                    ":28, :29)",
                    _values(exact),
                    select=(
                        "SELECT schema_id, schema_version, approval_id, invocation_id, job_id, run_id, "
                        "delegation_id, worker_generation_id, callback_ordinal, predicate_ordinal, "
                        "expected_delegation_revision, operation_id, prospective_allowance_ordinal, "
                        "operation_request_commitment, approval_plan_commitment, fingerprint, "
                        "presenter_session_id, presenter_nonce, presenter_id, approval_method, state, "
                        "issued_at, expires_at, state_changed_at, approved_at, consumed_at, "
                        "invalidation_code, remote_channel_json, presenter_decision_proof_digest FROM "
                        "agent_run_sequential_computer_operation_approvals WHERE approval_id=:3"
                    ),
                    select_bindings=("3",),
                    deleting=False,
                )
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
                row = mutate_returning(
                    self._connection,
                    self._transactions,
                    "UPDATE agent_run_sequential_computer_operation_approvals SET state=:1, state_changed_at=:2, "
                    "approved_at=:3, consumed_at=:4, invalidation_code=:5, presenter_decision_proof_digest=:6 WHERE"
                    " (schema_id=:7 OR (schema_id IS NULL AND :7 IS NULL)) AND (schema_version=:8 OR "
                    "(schema_version IS NULL AND :8 IS NULL)) AND approval_id=:9 AND (invocation_id=:10 OR "
                    "(invocation_id IS NULL AND :10 IS NULL)) AND (job_id=:11 OR (job_id IS NULL AND :11 IS NULL)) "
                    "AND (run_id=:12 OR (run_id IS NULL AND :12 IS NULL)) AND (delegation_id=:13 OR (delegation_id "
                    "IS NULL AND :13 IS NULL)) AND (worker_generation_id=:14 OR (worker_generation_id IS NULL AND "
                    ":14 IS NULL)) AND (callback_ordinal=:15 OR (callback_ordinal IS NULL AND :15 IS NULL)) AND "
                    "(predicate_ordinal=:16 OR (predicate_ordinal IS NULL AND :16 IS NULL)) AND "
                    "(expected_delegation_revision=:17 OR (expected_delegation_revision IS NULL AND :17 IS NULL)) "
                    "AND (operation_id=:18 OR (operation_id IS NULL AND :18 IS NULL)) AND "
                    "(prospective_allowance_ordinal=:19 OR (prospective_allowance_ordinal IS NULL AND :19 IS NULL))"
                    " AND (operation_request_commitment=:20 OR (operation_request_commitment IS NULL AND :20 IS "
                    "NULL)) AND (approval_plan_commitment=:21 OR (approval_plan_commitment IS NULL AND :21 IS "
                    "NULL)) AND (fingerprint=:22 OR (fingerprint IS NULL AND :22 IS NULL)) AND "
                    "(presenter_session_id=:23 OR (presenter_session_id IS NULL AND :23 IS NULL)) AND "
                    "(presenter_nonce=:24 OR (presenter_nonce IS NULL AND :24 IS NULL)) AND (presenter_id=:25 OR "
                    "(presenter_id IS NULL AND :25 IS NULL)) AND (approval_method=:26 OR (approval_method IS NULL "
                    "AND :26 IS NULL)) AND (state=:27 OR (state IS NULL AND :27 IS NULL)) AND (issued_at=:28 OR "
                    "(issued_at IS NULL AND :28 IS NULL)) AND (expires_at=:29 OR (expires_at IS NULL AND :29 IS "
                    "NULL)) AND (state_changed_at=:30 OR (state_changed_at IS NULL AND :30 IS NULL)) AND "
                    "(approved_at=:31 OR (approved_at IS NULL AND :31 IS NULL)) AND (consumed_at=:32 OR "
                    "(consumed_at IS NULL AND :32 IS NULL)) AND (invalidation_code=:33 OR (invalidation_code IS "
                    "NULL AND :33 IS NULL)) AND (DBMS_LOB.COMPARE(remote_channel_json, :34)=0 OR "
                    "(remote_channel_json IS NULL AND :34 IS NULL)) AND (presenter_decision_proof_digest=:35 OR "
                    "(presenter_decision_proof_digest IS NULL AND :35 IS NULL))",
                    (*(replacement.payload.get(column) for column in _MUTABLE), *_values(expected)),
                    select=(
                        "SELECT schema_id, schema_version, approval_id, invocation_id, job_id, run_id, "
                        "delegation_id, worker_generation_id, callback_ordinal, predicate_ordinal, "
                        "expected_delegation_revision, operation_id, prospective_allowance_ordinal, "
                        "operation_request_commitment, approval_plan_commitment, fingerprint, "
                        "presenter_session_id, presenter_nonce, presenter_id, approval_method, state, "
                        "issued_at, expires_at, state_changed_at, approved_at, consumed_at, "
                        "invalidation_code, remote_channel_json, presenter_decision_proof_digest FROM "
                        "agent_run_sequential_computer_operation_approvals WHERE approval_id=:9"
                    ),
                    select_bindings=("9",),
                    deleting=False,
                    clob_parameters=("34",),
                )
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
