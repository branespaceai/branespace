from __future__ import annotations

from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionDirectResult,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionPrepareResult,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
    ComputerExecutionDirectResultState,
    ComputerExecutionDuplicateState,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionResponse,
)
from branespace.kernel.ports.computer.computer_executions import ComputerChallengePreparationState

from ..persistence.dtos import (
    ComputerChallengePreparationPersistenceResult,
    ComputerChallengePreparationReceipt,
    ComputerExecutionDuplicateClassification,
    ComputerExecutionDuplicateClassificationResult,
    ComputerExecutionT1PersistenceResult,
    ComputerExecutionT1PersistenceState,
)
from .dtos import (
    PrepareSupervisedComputerCommandResult,
    PrepareSupervisedComputerCommandState,
)

_INVALID_COMMAND_REASON = "invalid_command"
_CHALLENGE_NOT_FOUND_REASON = "challenge_not_found"
_CHALLENGE_EXPIRED_REASON = "challenge_expired"
_CHALLENGE_NOT_APPROVED_REASON = "challenge_not_approved"
_DUPLICATE_IN_PROGRESS_REASON = "duplicate_in_progress"
_DUPLICATE_COMPLETED_REASON = "duplicate_completed"
_IDEMPOTENCY_CONFLICT_REASON = "idempotency_conflict"
_RESOURCE_BUSY_REASON = "resource_busy"
_RESOURCE_QUARANTINED_REASON = "resource_quarantined"
_PERSISTENCE_UNAVAILABLE_REASON = "persistence_unavailable"
_RUNTIME_UNAVAILABLE_REASON = "runtime_unavailable"
_OUTCOME_UNKNOWN_REASON = "outcome_unknown"
_RELEASE_UNAVAILABLE_REASON = "release_unavailable"

_PREPARATION_STATE_MAP = {
    ComputerChallengePreparationState.RESOURCE_QUARANTINED: (
        PrepareSupervisedComputerCommandState.RESOURCE_QUARANTINED
    ),
    ComputerChallengePreparationState.APPROVED_EXISTS: (
        PrepareSupervisedComputerCommandState.APPROVED_EXISTS
    ),
    ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED: (
        PrepareSupervisedComputerCommandState.ACTIVE_LIMIT_REACHED
    ),
}


def _snapshot_provider_response(
    *,
    value: object,
    contract_id: str,
) -> ComputerExecutionResponse:
    if type(value) is not ComputerExecutionResponse or value.contract_id != contract_id:
        raise RuntimeError("computer execution provider response is unavailable.")
    snapshot = ComputerExecutionResponse.from_payload(
        value.payload,
        contract_id=contract_id,
    )
    if snapshot != value:
        raise RuntimeError("computer execution provider response is unavailable.")
    return snapshot


def _result_from_duplicate_classification(
    *,
    challenge: ComputerSupervisedChallenge,
    classification: ComputerExecutionDuplicateClassificationResult,
) -> ComputerExecutionDirectResult | None:
    if classification.classification is ComputerExecutionDuplicateClassification.ABSENT:
        return None
    if classification.classification is ComputerExecutionDuplicateClassification.CONFLICT:
        return _direct_result(
            state=ComputerExecutionDirectResultState.IDEMPOTENCY_CONFLICT,
            challenge_id=challenge.challenge_id,
            reason_code=_IDEMPOTENCY_CONFLICT_REASON,
        )
    if classification.inspection is None:
        raise RuntimeError("duplicate classification lacks operation evidence.")
    operation_id = classification.inspection.operation.operation_id
    if classification.classification is ComputerExecutionDuplicateClassification.IN_PROGRESS:
        return _direct_result(
            state=ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS,
            challenge_id=challenge.challenge_id,
            operation_id=operation_id,
            reason_code=_DUPLICATE_IN_PROGRESS_REASON,
        )
    if classification.classification is ComputerExecutionDuplicateClassification.COMPLETED:
        return _direct_result(
            state=ComputerExecutionDirectResultState.DUPLICATE_COMPLETED,
            challenge_id=challenge.challenge_id,
            operation_id=operation_id,
            reason_code=_DUPLICATE_COMPLETED_REASON,
        )
    raise RuntimeError("duplicate classification is unsupported.")


def _result_from_challenge_preparation(
    *,
    result: ComputerChallengePreparationPersistenceResult,
    expected_challenge: ComputerSupervisedChallenge,
    prepare_result: ComputerExecutionPrepareResult,
) -> PrepareSupervisedComputerCommandResult:
    if type(result) is not ComputerChallengePreparationPersistenceResult:
        raise RuntimeError("computer challenge preparation result is unavailable.")
    if result.state is ComputerChallengePreparationState.PREPARED:
        if (
            type(result.receipt) is not ComputerChallengePreparationReceipt
            or result.receipt.challenge != expected_challenge
        ):
            raise RuntimeError("computer challenge preparation receipt is unavailable.")
        return _prepare_command_result(
            state=PrepareSupervisedComputerCommandState.PREPARED,
            prepare_result=prepare_result,
        )
    mapped_state = _PREPARATION_STATE_MAP.get(result.state)
    if mapped_state is None or result.receipt is not None:
        raise RuntimeError("computer challenge preparation result is unavailable.")
    return _prepare_command_result(state=mapped_state)


def _result_from_non_written_t1(
    *,
    challenge: ComputerSupervisedChallenge,
    result: ComputerExecutionT1PersistenceResult,
) -> ComputerExecutionDirectResult:
    if result.state is ComputerExecutionT1PersistenceState.EXPIRED:
        return _direct_result(
            state=ComputerExecutionDirectResultState.CHALLENGE_EXPIRED,
            challenge_id=challenge.challenge_id,
            reason_code=_CHALLENGE_EXPIRED_REASON,
        )
    if result.state is ComputerExecutionT1PersistenceState.IDEMPOTENCY_CONFLICT:
        return _direct_result(
            state=ComputerExecutionDirectResultState.IDEMPOTENCY_CONFLICT,
            challenge_id=challenge.challenge_id,
            reason_code=_IDEMPOTENCY_CONFLICT_REASON,
        )
    record = result.idempotency_record
    if record is None or record.invocation_id is None:
        raise RuntimeError("duplicate T1 result lacks its operation link.")
    if result.state is ComputerExecutionT1PersistenceState.DUPLICATE_IN_PROGRESS:
        return _direct_result(
            state=ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS,
            challenge_id=challenge.challenge_id,
            operation_id=record.invocation_id,
            reason_code=_DUPLICATE_IN_PROGRESS_REASON,
        )
    if result.state is ComputerExecutionT1PersistenceState.DUPLICATE_COMPLETED:
        return _direct_result(
            state=ComputerExecutionDirectResultState.DUPLICATE_COMPLETED,
            challenge_id=challenge.challenge_id,
            operation_id=record.invocation_id,
            reason_code=_DUPLICATE_COMPLETED_REASON,
        )
    raise RuntimeError("non-written T1 state is unsupported.")


def _prepare_command_result(
    *,
    state: PrepareSupervisedComputerCommandState,
    prepare_result: ComputerExecutionPrepareResult | None = None,
) -> PrepareSupervisedComputerCommandResult:
    if type(state) is not PrepareSupervisedComputerCommandState:
        raise RuntimeError("computer execution preparation state is unavailable.")
    if state is PrepareSupervisedComputerCommandState.PREPARED:
        if type(prepare_result) is not ComputerExecutionPrepareResult:
            raise RuntimeError("computer execution preparation result is unavailable.")
    elif prepare_result is not None:
        raise RuntimeError("computer execution preparation result is unavailable.")
    return PrepareSupervisedComputerCommandResult(
        state=state,
        prepare_result=prepare_result,
    )


def _direct_result(
    *,
    state: ComputerExecutionDirectResultState,
    challenge_id: str | None = None,
    operation_id: str | None = None,
    reason_code: str | None = None,
    provider_response: ComputerExecutionResponse | None = None,
) -> ComputerExecutionDirectResult:
    duplicate_state = {
        ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS: (
            ComputerExecutionDuplicateState.IN_PROGRESS
        ),
        ComputerExecutionDirectResultState.DUPLICATE_COMPLETED: (
            ComputerExecutionDuplicateState.COMPLETED
        ),
    }.get(state)
    return ComputerExecutionDirectResult(
        schema_id=COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
        state=state,
        challenge_id=challenge_id,
        operation_id=operation_id,
        reason_code=reason_code,
        resource_quarantined=state
        in {
            ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS,
            ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
            ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
        },
        duplicate_state=duplicate_state,
        provider_response=provider_response,
    )
