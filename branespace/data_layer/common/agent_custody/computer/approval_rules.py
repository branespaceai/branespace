"""Native approval predicates derived from the existing closed domain transitions."""

from datetime import UTC, datetime

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalValidationError,
    approve_sequential_computer_operation_approval,
    consume_sequential_computer_operation_approval,
    deny_sequential_computer_operation_approval,
    expire_sequential_computer_operation_approval,
    invalidate_sequential_computer_operation_approval,
    validate_sequential_computer_operation_approval_payload,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalInvalidationCode as Code,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalState as State,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.ports.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalActiveError,
    SequentialComputerOperationApprovalCompareAndSetError,
    SequentialComputerOperationApprovalPersistenceError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_APPROVAL_MUTABLE = (
    "state",
    "state_changed_at",
    "approved_at",
    "consumed_at",
    "invalidation_code",
    "presenter_decision_proof_digest",
)


def unavailable():
    raise SequentialComputerOperationApprovalPersistenceError(
        "Computer operation approval is unavailable."
    )


def timestamp(value):
    if type(value) is not str:
        unavailable()
    try:
        result = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        unavailable()
    if result.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        unavailable()
    return result


def revalidate(value):
    if type(value) is not SequentialComputerOperationApproval:
        unavailable()
    try:
        exact = SequentialComputerOperationApproval.from_payload(
            validate_sequential_computer_operation_approval_payload(value.payload)
        )
    except SequentialComputerOperationApprovalValidationError:
        unavailable()
    if exact != value:
        unavailable()
    return exact


def require_transition(expected, replacement):
    try:
        arguments = dict(transitioned_at=replacement.payload["state_changed_at"])
        if replacement.state is State.APPROVED or (
            replacement.state is State.INVALIDATED
            and replacement.invalidation_code is Code.PRESENTER_DENIED
        ):
            transition = (
                approve_sequential_computer_operation_approval
                if replacement.state is State.APPROVED
                else deny_sequential_computer_operation_approval
            )
            derived = transition(
                expected,
                approval_id=expected.approval_id,
                approval_plan_commitment=expected.payload["approval_plan_commitment"],
                presenter_nonce=expected.payload["presenter_nonce"],
                _remote_proof=replacement.payload.get("presenter_decision_proof_digest"),
                **arguments,
            )
        elif replacement.state is State.EXPIRED:
            derived = expire_sequential_computer_operation_approval(expected, **arguments)
        elif replacement.state is State.INVALIDATED and replacement.invalidation_code is not None:
            derived = invalidate_sequential_computer_operation_approval(
                expected, invalidation_code=replacement.invalidation_code, **arguments
            )
        else:
            unavailable()
    except SequentialComputerOperationApprovalValidationError:
        unavailable()
    if derived != replacement:
        unavailable()


def require_live_delegation(approval, delegation, *, observed_at):
    if delegation is None:
        unavailable()
    value, authority = approval.payload, delegation.scope.payload
    if (
        delegation.state is not SequentialRunDelegationState.ACTIVE
        or delegation.active_operation_id is not None
        or delegation.allowance_reserved >= delegation.scope.allowance_total
        or any(
            value[key] != authority[key]
            for key in ("invocation_id", "job_id", "run_id", "delegation_id")
        )
        or value.get("remote_channel") != authority.get("remote_channel")
        or value["expected_delegation_revision"] != delegation.revision
        or value["prospective_allowance_ordinal"] != delegation.next_allowance_ordinal
        or value["predicate_ordinal"] > authority["predicate_count"]
        or not timestamp(delegation.state_changed_at)
        <= timestamp(value["issued_at"])
        <= timestamp(observed_at)
        < timestamp(authority["expires_at"])
        or timestamp(value["expires_at"]) > timestamp(authority["expires_at"])
    ):
        unavailable()


def approval_values(record, fields):
    context = record.payload.get("remote_channel")
    return (
        *(record.payload[column] for column in fields),
        None if context is None else canonical_json_bytes(context).decode("utf-8"),
        record.payload.get("presenter_decision_proof_digest"),
    )


def _participants(self):
    for participant in (self._delegations, self._quarantine, self._history):
        if (
            participant._connection is not self._connection
            or participant._transactions is not self._transactions
        ):
            raise TransactionScopeError("Computer approval participant belongs to another session.")


def _writer(self, scope):
    self._transactions.require_active_for_connection(scope, connection=self._connection)
    self._participants()
    self._history.require_current(self._expected_history, scope=scope)


def prepare_new_approval(store, *, scope, approval):
    store._writer(scope)
    exact = revalidate(approval)
    if exact.state is not State.PREPARED:
        unavailable()
    delegation = store._live(exact, observed_at=exact.payload["issued_at"])
    if (
        delegation.scope.payload["physical_resource_lock_id"]
        in store._quarantine.list_quarantining_physical_resource_lock_ids()
    ):
        unavailable()
    if store.get_nonterminal_for_run(exact.payload["run_id"]) is not None:
        raise SequentialComputerOperationApprovalActiveError(
            "Run already has a pending computer approval."
        )
    return exact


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


def require_approval_cas_current(store, expected):
    if store.get_by_id(expected.approval_id) != expected:
        raise SequentialComputerOperationApprovalCompareAndSetError(
            "Computer approval has changed."
        )


def finish_approval_cas(store, replacement, row):
    if row is None:
        raise SequentialComputerOperationApprovalCompareAndSetError(
            "Computer approval compare-and-set lost."
        )
    return store._readback(replacement, row)
