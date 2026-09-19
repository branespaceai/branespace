from __future__ import annotations

import hmac
from typing import Any

from branespace.data_layer.sqlite.governance.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
)
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionOperationInspection,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    computer_execution_http_idempotency_request_digest,
    revalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    ComputerExecutionOperationState,
    ComputerSupervisedChallengeState,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
    revalidate_computer_execution_binding,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    revalidate_computer_execution_direct_policy,
    revalidate_computer_execution_limits,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
)
from branespace.kernel.domain.substrate.events import Event

from .dtos import (
    ComputerExecutionDuplicateClassification,
    ComputerExecutionDuplicateClassificationResult,
    ComputerExecutionHttpIdempotency,
    ComputerExecutionPersistenceUnavailableError,
    ComputerExecutionQuarantineHint,
    ComputerExecutionT1Confirmation,
    ComputerExecutionT1PersistenceResult,
    ComputerExecutionT1PersistenceState,
    ComputerExecutionT1WriteReceipt,
    ComputerExecutionT2Confirmation,
    ComputerExecutionT2WriteReceipt,
)

__all__ = (
    "confirm_t1_readback",
    "confirm_t2_readback",
    "hint_from_confirmation",
    "hint_from_receipt",
    "hint_from_t2_receipt",
    "project_t1_duplicate_result",
    "read_completed_idempotency",
    "read_receipt_idempotency",
    "require_duplicate_links",
    "require_http_idempotency",
    "validate_t1_inputs",
)


def validate_t1_inputs(
    *,
    approved_challenge: ComputerSupervisedChallenge,
    binding: ComputerExecutionBinding,
    policy: ComputerExecutionDirectPolicy,
    limits: ComputerExecutionLimits,
    http_idempotency: ComputerExecutionHttpIdempotency | None,
) -> tuple[
    ComputerSupervisedChallenge,
    ComputerExecutionBinding,
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    ComputerExecutionHttpIdempotency | None,
]:
    challenge = revalidate_computer_supervised_challenge(approved_challenge)
    if challenge.state is not ComputerSupervisedChallengeState.APPROVED:
        raise ValueError("T1 requires an approved challenge.")
    exact_binding = revalidate_computer_execution_binding(binding)
    exact_policy = revalidate_computer_execution_direct_policy(policy)
    exact_limits = revalidate_computer_execution_limits(
        limits,
        platform_family=exact_binding.platform_family,
    )
    if challenge.command_origin == "local.http":
        if type(http_idempotency) is not ComputerExecutionHttpIdempotency:
            raise ValueError("HTTP T1 requires exact idempotency.")
        require_http_idempotency(
            challenge=challenge,
            idempotency=http_idempotency,
        )
        exact_http = http_idempotency
    elif challenge.command_origin == "local.cli":
        if http_idempotency is not None:
            raise ValueError("CLI T1 cannot use HTTP idempotency.")
        exact_http = None
    else:
        raise ValueError("T1 command origin is unsupported.")
    return challenge, exact_binding, exact_policy, exact_limits, exact_http


def require_http_idempotency(
    *,
    challenge: ComputerSupervisedChallenge,
    idempotency: ComputerExecutionHttpIdempotency,
) -> None:
    if type(idempotency) is not ComputerExecutionHttpIdempotency:
        raise TypeError("HTTP idempotency input is invalid.")
    scope = idempotency.scope
    if (
        challenge.command_origin != "local.http"
        or scope.command_name != COMPUTER_EXECUTION_COMMAND_NAME
        or scope.command_origin != "local.http"
        or scope.authority_scope != challenge.authority_scope
        or scope.profile_namespace != COMPUTER_EXECUTION_DIRECT_PROFILE_ID
        or scope.caller_plugin_id is not None
        or scope.capability_name is not None
        or scope.requested_provider_id is not None
    ):
        raise ValueError("HTTP idempotency scope is not exact.")
    expected_digest = computer_execution_http_idempotency_request_digest(
        binding_digest=challenge.binding_digest,
        challenge_id=challenge.challenge_id,
        plan_commitment=challenge.plan_commitment,
        request_schema_id=challenge.request_schema_id,
        authority_scope=challenge.authority_scope,
    )
    if not hmac.compare_digest(idempotency.request_digest, expected_digest):
        raise ValueError("HTTP idempotency digest is not exact.")


def require_duplicate_links(
    *,
    challenge: ComputerSupervisedChallenge,
    record: CommandIdempotencyRecord,
    inspection: ComputerExecutionOperationInspection,
    events: SQLiteEventStore,
) -> None:
    operation = inspection.operation
    if (
        record.state is CommandIdempotencyRecordState.FAILED
        or record.invocation_id != operation.operation_id
        or record.selected_provider_id is not None
        or operation.challenge_id != challenge.challenge_id
        or operation.command_name != challenge.command_name
        or operation.command_origin != challenge.command_origin
        or operation.authority_scope != challenge.authority_scope
        or operation.binding_digest != challenge.binding_digest
        or operation.policy_digest != challenge.policy_digest
        or operation.limits_digest != challenge.limits_digest
        or operation.plan_commitment != challenge.plan_commitment
        or operation.request_schema_id != challenge.request_schema_id
        or operation.http_idempotency_request_digest != record.request_digest
    ):
        raise ValueError("duplicate evidence is inconsistent.")
    if record.state is CommandIdempotencyRecordState.IN_PROGRESS:
        if (
            operation.state is not ComputerExecutionOperationState.INTENT_RECORDED
            or inspection.terminal_present
            or record.trace_event_id is not None
            or record.trace_event_sequence is not None
        ):
            raise ValueError("in-progress duplicate evidence is inconsistent.")
        return
    if (
        record.state is not CommandIdempotencyRecordState.COMPLETED
        or operation.state is not ComputerExecutionOperationState.TERMINAL_RECORDED
        or not inspection.terminal_present
        or operation.terminal_event_id != record.trace_event_id
    ):
        raise ValueError("completed duplicate evidence is inconsistent.")
    terminal_event = events.get_event(operation.terminal_event_id)
    if terminal_event is None or terminal_event.sequence != record.trace_event_sequence:
        raise ValueError("completed duplicate trace is inconsistent.")


def project_t1_duplicate_result(
    classification: ComputerExecutionDuplicateClassificationResult,
) -> ComputerExecutionT1PersistenceResult:
    state_by_classification = {
        ComputerExecutionDuplicateClassification.IN_PROGRESS: (
            ComputerExecutionT1PersistenceState.DUPLICATE_IN_PROGRESS
        ),
        ComputerExecutionDuplicateClassification.COMPLETED: (
            ComputerExecutionT1PersistenceState.DUPLICATE_COMPLETED
        ),
        ComputerExecutionDuplicateClassification.CONFLICT: (
            ComputerExecutionT1PersistenceState.IDEMPOTENCY_CONFLICT
        ),
    }
    state = state_by_classification.get(classification.classification)
    if state is None or classification.record is None:
        raise ComputerExecutionPersistenceUnavailableError from None
    return ComputerExecutionT1PersistenceResult(
        state=state,
        receipt=None,
        idempotency_record=classification.record,
    )


def read_receipt_idempotency(
    *,
    connection: Any,
    receipt: ComputerExecutionT1WriteReceipt,
) -> CommandIdempotencyRecord | None:
    expected = receipt.idempotency_reservation
    if expected is None:
        return None
    return SQLiteCommandIdempotencyRegistry(connection).get(
        scope=expected.scope,
        idempotency_key=expected.idempotency_key,
    )


def read_completed_idempotency(
    *,
    connection: Any,
    receipt: ComputerExecutionT2WriteReceipt,
) -> CommandIdempotencyRecord | None:
    expected = receipt.completed_idempotency
    if expected is None:
        return None
    return SQLiteCommandIdempotencyRegistry(connection).get(
        scope=expected.scope,
        idempotency_key=expected.idempotency_key,
    )


def hint_from_receipt(
    receipt: object,
) -> ComputerExecutionQuarantineHint | None:
    if type(receipt) is not ComputerExecutionT1WriteReceipt:
        return None
    return ComputerExecutionQuarantineHint(
        operation_id=receipt.operation.operation_id,
        physical_resource_lock_id=receipt.operation.physical_resource_lock_id,
    )


def hint_from_confirmation(
    confirmation: object,
) -> ComputerExecutionQuarantineHint | None:
    if type(confirmation) is not ComputerExecutionT1Confirmation:
        return None
    return hint_from_receipt(confirmation.receipt)


def hint_from_t2_receipt(
    receipt: object,
) -> ComputerExecutionQuarantineHint | None:
    if type(receipt) is not ComputerExecutionT2WriteReceipt:
        return None
    return hint_from_confirmation(receipt.t1)


def confirm_t1_readback(
    *,
    receipt: ComputerExecutionT1WriteReceipt,
    challenge: ComputerSupervisedChallenge | None,
    authority: ComputerSupervisedAuthority | None,
    inspection: ComputerExecutionOperationInspection | None,
    intent_event: Event | None,
    idempotency_record: CommandIdempotencyRecord | None,
    physical_reservation: tuple[str, str, str, str] | None,
) -> ComputerExecutionT1Confirmation:
    if (
        challenge != receipt.challenge
        or authority != receipt.authority
        or intent_event != receipt.intent_event
        or receipt.intent_event.payload != receipt.intent_fact.payload
        or type(inspection) is not ComputerExecutionOperationInspection
        or inspection.operation != receipt.operation
        or inspection.authority != receipt.authority
        or inspection.binding != receipt.intent_fact.binding
        or inspection.policy != receipt.intent_fact.policy
        or inspection.limits != receipt.intent_fact.limits
        or inspection.terminal_present
        or inspection.quarantine is None
        or idempotency_record != receipt.idempotency_reservation
        or physical_reservation != _operation_reservation_identity(receipt.operation)
    ):
        raise ValueError("T1 fresh readback did not match.")
    return ComputerExecutionT1Confirmation(
        receipt=receipt,
        inspection=inspection,
    )


def confirm_t2_readback(
    *,
    receipt: ComputerExecutionT2WriteReceipt,
    inspection: ComputerExecutionOperationInspection | None,
    terminal_event: Event | None,
    completed_idempotency: CommandIdempotencyRecord | None,
    physical_reservation: tuple[str, str, str, str] | None,
) -> ComputerExecutionT2Confirmation:
    if (
        type(inspection) is not ComputerExecutionOperationInspection
        or inspection.operation != receipt.operation
        or inspection.authority != receipt.t1.receipt.authority
        or inspection.binding != receipt.t1.receipt.intent_fact.binding
        or inspection.policy != receipt.t1.receipt.intent_fact.policy
        or inspection.limits != receipt.t1.receipt.intent_fact.limits
        or not inspection.terminal_present
        or inspection.quarantine is not None
        or terminal_event != receipt.terminal_event
        or receipt.terminal_event.payload != receipt.terminal_fact.payload
        or completed_idempotency != receipt.completed_idempotency
        or physical_reservation == _operation_reservation_identity(receipt.t1.receipt.operation)
    ):
        raise ValueError("T2 fresh readback did not match.")
    return ComputerExecutionT2Confirmation(
        receipt=receipt,
        inspection=inspection,
    )


def _operation_reservation_identity(
    operation: ComputerExecutionOperationRecord,
) -> tuple[str, str, str, str]:
    if type(operation) is not ComputerExecutionOperationRecord:
        raise TypeError("computer operation reservation identity is invalid.")
    return (
        operation.physical_resource_lock_id,
        operation.schema_id,
        operation.operation_id,
        operation.created_at,
    )
