"""Native approval predicates derived from the existing closed domain transitions."""

from datetime import UTC, datetime

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalValidationError,
    approve_sequential_computer_operation_approval,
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
from branespace.kernel.ports.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalPersistenceError,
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
    value, authority = (approval.payload, delegation.scope.payload)
    if (
        delegation.state is not SequentialRunDelegationState.ACTIVE
        or delegation.active_operation_id is not None
        or delegation.allowance_reserved >= delegation.scope.allowance_total
        or any(
            value[key] != authority[key]
            for key in ("invocation_id", "job_id", "run_id", "delegation_id")
        )
        or (value.get("remote_channel") != authority.get("remote_channel"))
        or (value["expected_delegation_revision"] != delegation.revision)
        or (value["prospective_allowance_ordinal"] != delegation.next_allowance_ordinal)
        or (value["predicate_ordinal"] > authority["predicate_count"])
        or (
            not timestamp(delegation.state_changed_at)
            <= timestamp(value["issued_at"])
            <= timestamp(observed_at)
            < timestamp(authority["expires_at"])
        )
        or (timestamp(value["expires_at"]) > timestamp(authority["expires_at"]))
    ):
        unavailable()
