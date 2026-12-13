"""Native pre-execution approval and consumption in the selected writer transaction."""

from contextlib import contextmanager

from pyodbc import Error

from branespace.data_layer.common.agent_custody.computer.approval_rules import (
    require_live_delegation,
    require_transition,
    revalidate,
    timestamp,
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


class SQLServerSequentialComputerApprovalStore(SQLServerSequentialComputerApprovalReader):
    def __init__(
        self, connection, transactions, *, delegations, quarantine, history, expected_history=None
    ):
        super().__init__(connection, transactions)
        self._delegations, self._quarantine = (delegations, quarantine)
        self._history, self._expected_history = (history, expected_history)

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
        before, after = (revalidate(expected), revalidate(replacement))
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
            or (delegation.active_operation_id is not None)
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
