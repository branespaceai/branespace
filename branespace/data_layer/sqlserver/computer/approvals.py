"""Native pre-execution approval and consumption in the selected writer transaction."""

from contextlib import contextmanager

from pyodbc import Error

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
from branespace.data_layer.sqlserver.computer.terminal_reads import (
    _APPROVAL_FIELDS,
    SQLServerSequentialComputerApprovalReader,
    _approval,
)
from branespace.data_layer.sqlserver.database.mutations import mutate_returning
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_TABLE = "agent_run_sequential_computer_operation_approvals"
_COLUMNS = (*_APPROVAL_FIELDS, "remote_channel_json", "presenter_decision_proof_digest")


class SQLServerSequentialComputerApprovalStore(SQLServerSequentialComputerApprovalReader):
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
                (
                    "SELECT 1 FROM jobs j JOIN runs r ON r.job_id=j.id WHERE j.id=%(1)s "
                    "AND r.id=%(2)s AND (CASE WHEN CONVERT(varbinary(max),j.job_type)=CONVE"
                    "RT(varbinary(max),N'agent.run.v1') THEN 0 WHEN j.job_type IS NULL OR "
                    "'agent.run.v1' IS NULL THEN NULL ELSE 1 END)=0 AND j.state='running' "
                    "AND r.state='running'"
                ),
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
                    (
                        "INSERT INTO agent_run_sequential_computer_operation_approvals (schema_id, "
                        "schema_version, approval_id, invocation_id, job_id, run_id, "
                        "delegation_id, worker_generation_id, callback_ordinal, predicate_ordinal, "
                        "expected_delegation_revision, operation_id, "
                        "prospective_allowance_ordinal, operation_request_commitment, "
                        "approval_plan_commitment, fingerprint, presenter_session_id, "
                        "presenter_nonce, presenter_id, approval_method, state, issued_at, "
                        "expires_at, state_changed_at, approved_at, consumed_at, "
                        "invalidation_code, remote_channel_json, presenter_decision_proof_digest) "
                        "VALUES (%(1)s, %(2)s, %(3)s, %(4)s, %(5)s, %(6)s, %(7)s, %(8)s, %(9)s, "
                        "%(10)s, %(11)s, %(12)s, %(13)s, %(14)s, %(15)s, %(16)s, %(17)s, %(18)s, "
                        "%(19)s, %(20)s, %(21)s, %(22)s, %(23)s, %(24)s, %(25)s, %(26)s, %(27)s, "
                        "%(28)s, %(29)s)"
                    ),
                    _values(exact),
                    select=(
                        "SELECT schema_id, schema_version, approval_id, invocation_id, job_id, "
                        "run_id, delegation_id, worker_generation_id, callback_ordinal, "
                        "predicate_ordinal, expected_delegation_revision, operation_id, "
                        "prospective_allowance_ordinal, operation_request_commitment, "
                        "approval_plan_commitment, fingerprint, presenter_session_id, "
                        "presenter_nonce, presenter_id, approval_method, state, issued_at, "
                        "expires_at, state_changed_at, approved_at, consumed_at, "
                        "invalidation_code, remote_channel_json, "
                        "presenter_decision_proof_digest FROM "
                        "agent_run_sequential_computer_operation_approvals WHERE "
                        "approval_id=%(3)s"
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
                    (
                        "UPDATE agent_run_sequential_computer_operation_approvals SET state=%(1)s, "
                        "state_changed_at=%(2)s, approved_at=%(3)s, consumed_at=%(4)s, "
                        "invalidation_code=%(5)s, presenter_decision_proof_digest=%(6)s WHERE "
                        "(schema_id=%(7)s OR (schema_id IS NULL AND %(7)s IS NULL)) AND "
                        "(schema_version=%(8)s OR (schema_version IS NULL AND %(8)s IS NULL)) AND "
                        "approval_id=%(9)s AND (invocation_id=%(10)s OR (invocation_id IS NULL AND "
                        "%(10)s IS NULL)) AND (job_id=%(11)s OR (job_id IS NULL AND %(11)s IS "
                        "NULL)) AND (run_id=%(12)s OR (run_id IS NULL AND %(12)s IS NULL)) AND "
                        "(delegation_id=%(13)s OR (delegation_id IS NULL AND %(13)s IS NULL)) AND "
                        "(worker_generation_id=%(14)s OR (worker_generation_id IS NULL AND %(14)s "
                        "IS NULL)) AND (callback_ordinal=%(15)s OR (callback_ordinal IS NULL AND "
                        "%(15)s IS NULL)) AND (predicate_ordinal=%(16)s OR (predicate_ordinal IS "
                        "NULL AND %(16)s IS NULL)) AND (expected_delegation_revision=%(17)s OR "
                        "(expected_delegation_revision IS NULL AND %(17)s IS NULL)) AND "
                        "(operation_id=%(18)s OR (operation_id IS NULL AND %(18)s IS NULL)) AND "
                        "(prospective_allowance_ordinal=%(19)s OR (prospective_allowance_ordinal "
                        "IS NULL AND %(19)s IS NULL)) AND (operation_request_commitment=%(20)s OR "
                        "(operation_request_commitment IS NULL AND %(20)s IS NULL)) AND "
                        "(approval_plan_commitment=%(21)s OR (approval_plan_commitment IS NULL AND "
                        "%(21)s IS NULL)) AND (fingerprint=%(22)s OR (fingerprint IS NULL AND "
                        "%(22)s IS NULL)) AND (presenter_session_id=%(23)s OR "
                        "(presenter_session_id IS NULL AND %(23)s IS NULL)) AND "
                        "(presenter_nonce=%(24)s OR (presenter_nonce IS NULL AND %(24)s IS NULL)) "
                        "AND (presenter_id=%(25)s OR (presenter_id IS NULL AND %(25)s IS NULL)) "
                        "AND (approval_method=%(26)s OR (approval_method IS NULL AND %(26)s IS "
                        "NULL)) AND (state=%(27)s OR (state IS NULL AND %(27)s IS NULL)) AND "
                        "(issued_at=%(28)s OR (issued_at IS NULL AND %(28)s IS NULL)) AND "
                        "(expires_at=%(29)s OR (expires_at IS NULL AND %(29)s IS NULL)) AND "
                        "(state_changed_at=%(30)s OR (state_changed_at IS NULL AND %(30)s IS "
                        "NULL)) AND (approved_at=%(31)s OR (approved_at IS NULL AND %(31)s IS "
                        "NULL)) AND (consumed_at=%(32)s OR (consumed_at IS NULL AND %(32)s IS "
                        "NULL)) AND (invalidation_code=%(33)s OR (invalidation_code IS NULL AND "
                        "%(33)s IS NULL)) AND ((CASE WHEN CONVERT(varbinary(max),remote_channel_jso"
                        "n)=CONVERT(varbinary(max),%(34)s) THEN 0 WHEN remote_channel_json IS NULL "
                        "OR %(34)s IS NULL THEN NULL ELSE 1 END)=0 OR (remote_channel_json IS NULL "
                        "AND %(34)s IS NULL)) AND (presenter_decision_proof_digest=%(35)s OR "
                        "(presenter_decision_proof_digest IS NULL AND %(35)s IS NULL))"
                    ),
                    (*(replacement.payload.get(column) for column in _MUTABLE), *_values(expected)),
                    select=(
                        "SELECT schema_id, schema_version, approval_id, invocation_id, job_id, "
                        "run_id, delegation_id, worker_generation_id, callback_ordinal, "
                        "predicate_ordinal, expected_delegation_revision, operation_id, "
                        "prospective_allowance_ordinal, operation_request_commitment, "
                        "approval_plan_commitment, fingerprint, presenter_session_id, "
                        "presenter_nonce, presenter_id, approval_method, state, issued_at, "
                        "expires_at, state_changed_at, approved_at, consumed_at, "
                        "invalidation_code, remote_channel_json, "
                        "presenter_decision_proof_digest FROM "
                        "agent_run_sequential_computer_operation_approvals WHERE "
                        "approval_id=%(9)s"
                    ),
                    select_bindings=("9",),
                    deleting=False,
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
