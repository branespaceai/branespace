"""Shared admission and inspection steps on each native direct computer store."""

from __future__ import annotations

from collections.abc import Mapping

from branespace.data_layer.common.agent_custody.computer.execution_records import (
    _require_sha256,
    _require_timestamp,
    _require_uuid,
    _revalidate_authority,
    _revalidate_challenge,
    _revalidate_operation,
    _timestamp_value,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
    create_intent_computer_execution_operation,
    terminalize_computer_execution_operation,
)
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerExecutionOperationInspection,
    computer_resource_quarantine_for_operation,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    approve_computer_supervised_challenge,
    consume_computer_supervised_challenge,
    expire_computer_supervised_challenge,
    invalidate_computer_supervised_challenge,
    seal_computer_supervised_authority,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
    COMPUTER_EXECUTION_OPERATION_RECORD_SCHEMA_ID,
    ComputerExecutionOperationState,
    ComputerExecutionSupervisionValidationError,
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
)
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePersistenceError,
)
from branespace.kernel.ports.computer.computer_executions import (
    COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES,
    ComputerChallengePreparationResult,
    ComputerChallengePreparationState,
    ComputerExecutionCompareAndSetError,
    ComputerExecutionPersistenceError,
    ComputerExecutionResourceLockedError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope

_COMMON_RESERVATION_SCHEMA_IDS = frozenset(
    {
        COMPUTER_EXECUTION_OPERATION_RECORD_SCHEMA_ID,
        "computer.execute.operation_record.run_delegated.v1",
    }
)


def _operation_reservation_identity(
    operation: ComputerExecutionOperationRecord,
) -> tuple[str, str, str, str]:
    exact = _revalidate_operation(operation)
    return (exact.physical_resource_lock_id, exact.schema_id, exact.operation_id, exact.created_at)


def _require_exact_challenge_transition(
    expected: ComputerSupervisedChallenge, replacement: ComputerSupervisedChallenge
) -> None:
    try:
        if replacement.state is ComputerSupervisedChallengeState.APPROVED:
            derived = approve_computer_supervised_challenge(
                expected, transitioned_at=replacement.state_changed_at
            )
        elif replacement.state is ComputerSupervisedChallengeState.CONSUMED:
            if replacement.authority_id is None or replacement.operation_id is None:
                raise ComputerExecutionPersistenceError(
                    "consumed challenge lacks authority and operation identities."
                )
            derived = consume_computer_supervised_challenge(
                expected,
                transitioned_at=replacement.state_changed_at,
                authority_id=replacement.authority_id,
                operation_id=replacement.operation_id,
            )
        elif replacement.state is ComputerSupervisedChallengeState.EXPIRED:
            derived = expire_computer_supervised_challenge(
                expected, transitioned_at=replacement.state_changed_at
            )
        elif replacement.state is ComputerSupervisedChallengeState.INVALIDATED:
            if replacement.invalidation_code is None:
                raise ComputerExecutionPersistenceError(
                    "invalidated challenge lacks an invalidation code."
                )
            derived = invalidate_computer_supervised_challenge(
                expected,
                transitioned_at=replacement.state_changed_at,
                invalidation_code=replacement.invalidation_code,
            )
        else:
            raise ComputerExecutionPersistenceError(
                "challenge replacement is not an admitted transition."
            )
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "challenge replacement is not an admitted transition."
        ) from exc
    if derived != replacement:
        raise ComputerExecutionPersistenceError(
            "challenge replacement is not the exact next state."
        )


def prepare_direct_challenge(
    store,
    *,
    scope: TransactionScope,
    challenge: ComputerSupervisedChallenge,
    now: str,
    invalidate_sequential,
) -> ComputerChallengePreparationResult:
    store._require_write_scope(scope)
    exact = _revalidate_challenge(challenge)
    now_value = _require_timestamp("now", now)
    if exact.state is not ComputerSupervisedChallengeState.PREPARED or not _timestamp_value(
        exact.issued_at
    ) <= now_value < _timestamp_value(exact.expires_at):
        raise ComputerExecutionPersistenceError("New challenge is not prepared and active.")
    try:
        store._sequential._active_count()
        store._sequential._expire_stale_challenges(scope=scope, now=now, now_value=now_value)
        if store._evidence_reader().physical_resource_is_quarantined_for_preparation(
            exact.physical_resource_lock_id
        ):
            return ComputerChallengePreparationResult(
                state=ComputerChallengePreparationState.RESOURCE_QUARANTINED, challenge=None
            )
        identity = store._sequential.active_identity_for_tuple(
            authority_scope=exact.authority_scope,
            physical_resource_lock_id=exact.physical_resource_lock_id,
        )
        if identity is not None:
            profile, identity_id = identity
            current = (
                store.get_challenge(identity_id)
                if profile == "direct"
                else store._sequential.get(identity_id)
            )
            if current is None:
                raise ComputerExecutionPersistenceError("Active challenge identity is unavailable.")
            if current.state.value == "approved":
                return ComputerChallengePreparationResult(
                    state=ComputerChallengePreparationState.APPROVED_EXISTS, challenge=None
                )
            if profile == "direct":
                replacement = invalidate_computer_supervised_challenge(
                    current,
                    transitioned_at=now,
                    invalidation_code=ComputerSupervisedChallengeInvalidationCode.REPLACED,
                )
                store.compare_and_set_challenge(
                    scope=scope, expected=current, replacement=replacement
                )
            else:
                replacement = invalidate_sequential(current, transitioned_at=now)
                store._sequential.compare_and_set(
                    scope=scope, expected=current, replacement=replacement
                )
        if store._sequential._active_count() >= COMPUTER_EXECUTION_MAX_ACTIVE_CHALLENGES:
            return ComputerChallengePreparationResult(
                state=ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED, challenge=None
            )
    except SequentialRunChallengePersistenceError:
        raise ComputerExecutionPersistenceError("Shared challenge state is unavailable.") from None
    return ComputerChallengePreparationResult(
        state=ComputerChallengePreparationState.PREPARED,
        challenge=store._insert_challenge(exact),
    )


def access_challenge(
    self, *, scope: TransactionScope, challenge_id: str, now: str
) -> ComputerSupervisedChallenge | None:
    self._require_write_scope(scope)
    exact_now = _require_timestamp("now", now)
    current = self.get_challenge(challenge_id)
    if current is None or current.state not in {
        ComputerSupervisedChallengeState.PREPARED,
        ComputerSupervisedChallengeState.APPROVED,
    }:
        return current
    if exact_now < _timestamp_value(current.expires_at):
        return current
    try:
        expired = expire_computer_supervised_challenge(current, transitioned_at=now)
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "active challenge cannot be expired safely."
        ) from exc
    return self._replace_challenge(expected=current, replacement=expired)


def challenge_update_values(
    expected: ComputerSupervisedChallenge,
    replacement: ComputerSupervisedChallenge,
) -> tuple[object, ...]:
    return (
        replacement.state.value,
        replacement.state_changed_at,
        replacement.approved_at,
        replacement.consumed_at,
        replacement.authority_id,
        replacement.operation_id,
        None if replacement.invalidation_code is None else replacement.invalidation_code.value,
        expected.challenge_id,
        expected.state.value,
        expected.state_changed_at,
    )


def compare_and_set_direct_challenge(
    store,
    *,
    scope: TransactionScope,
    expected: ComputerSupervisedChallenge,
    replacement: ComputerSupervisedChallenge,
    validate_transition=_require_exact_challenge_transition,
) -> ComputerSupervisedChallenge:
    store._require_write_scope(scope)
    exact_expected = _revalidate_challenge(expected)
    exact_replacement = _revalidate_challenge(replacement)
    validate_transition(exact_expected, exact_replacement)
    return store._replace_challenge(expected=exact_expected, replacement=exact_replacement)


def validate_new_authority(
    store, *, scope: TransactionScope, authority: ComputerSupervisedAuthority
) -> ComputerSupervisedAuthority:
    store._require_write_scope(scope)
    exact = _revalidate_authority(authority)
    challenge = store.get_challenge(exact.challenge_id)
    if challenge is None:
        raise ComputerExecutionPersistenceError(
            "supervised authority does not match its consumed challenge."
        )
    try:
        expected = seal_computer_supervised_authority(challenge)
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "supervised authority does not match its consumed challenge."
        ) from exc
    if expected != exact:
        raise ComputerExecutionPersistenceError(
            "supervised authority does not match its consumed challenge."
        )
    return exact


def validate_new_intent_operation(
    store, *, scope: TransactionScope, operation: ComputerExecutionOperationRecord
) -> ComputerExecutionOperationRecord:
    store._require_write_scope(scope)
    exact = _revalidate_operation(operation)
    if exact.state is not ComputerExecutionOperationState.INTENT_RECORDED:
        raise ComputerExecutionPersistenceError(
            "only an intent-recorded operation can be persisted as new."
        )
    challenge = store.get_challenge(exact.challenge_id)
    authority = store.get_authority(exact.authority_id)
    if challenge is None or authority is None:
        raise ComputerExecutionPersistenceError(
            "intent operation lacks its consumed admission records."
        )
    try:
        expected = create_intent_computer_execution_operation(
            challenge=challenge,
            authority=authority,
            intent_event_id=exact.intent_event_id,
            http_idempotency_request_digest=exact.http_idempotency_request_digest,
            recorded_at=exact.created_at,
        )
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "intent operation does not match its admission records."
        ) from exc
    if expected != exact:
        raise ComputerExecutionPersistenceError(
            "intent operation does not match its admission records."
        )
    evidence = store._evidence_reader()
    evidence.validated_intent_fact(operation=exact, challenge=challenge, authority=authority)
    locked = evidence.quarantining_operation_for_physical_resource_lock(
        exact.physical_resource_lock_id, excluded_intent_event_id=exact.intent_event_id
    )
    if (
        locked is not None
        or evidence.run_delegated_physical_resource_is_quarantined(exact.physical_resource_lock_id)
        or evidence.physical_resource_has_operational_reservation(
            exact.physical_resource_lock_id, excluded_operation_id=exact.operation_id
        )
    ):
        raise ComputerExecutionResourceLockedError(
            "physical computer resource already has an unresolved intent."
        )
    return exact


def validate_terminal_operation_transition(
    store,
    *,
    scope: TransactionScope,
    expected: ComputerExecutionOperationRecord,
    replacement: ComputerExecutionOperationRecord,
) -> tuple[ComputerExecutionOperationRecord, ComputerExecutionOperationRecord]:
    store._require_write_scope(scope)
    exact_expected = _revalidate_operation(expected)
    exact_replacement = _revalidate_operation(replacement)
    if exact_replacement.terminal_event_id is None:
        raise ComputerExecutionPersistenceError("terminal operation requires a terminal event.")
    try:
        derived = terminalize_computer_execution_operation(
            exact_expected,
            terminal_event_id=exact_replacement.terminal_event_id,
            provider_outcome=exact_replacement.provider_outcome,
            recorded_at=exact_replacement.updated_at,
        )
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "terminal operation is not an admitted transition."
        ) from exc
    if derived != exact_replacement:
        raise ComputerExecutionPersistenceError("terminal operation is not the exact next state.")
    current = store.get_operation(exact_expected.operation_id)
    if current != exact_expected:
        raise ComputerExecutionCompareAndSetError(
            "computer execution operation is no longer current."
        )
    challenge = store.get_challenge(exact_expected.challenge_id)
    authority = store.get_authority(exact_expected.authority_id)
    if challenge is None or authority is None:
        raise ComputerExecutionPersistenceError(
            "terminal operation lacks its durable admission records."
        )
    evidence = store._evidence_reader()
    intent = evidence.validated_intent_fact(
        operation=exact_expected, challenge=challenge, authority=authority
    )
    evidence.validate_terminal_fact(operation=exact_replacement, intent=intent)
    reservation = store.get_physical_resource_reservation(exact_expected.physical_resource_lock_id)
    if reservation != _operation_reservation_identity(exact_expected):
        raise ComputerExecutionPersistenceError(
            "direct computer operation lacks its exact physical reservation."
        )
    return exact_expected, exact_replacement


def terminal_update_values(
    expected: ComputerExecutionOperationRecord,
    replacement: ComputerExecutionOperationRecord,
) -> tuple[object, ...]:
    return (
        replacement.state.value,
        replacement.terminal_event_id,
        replacement.provider_outcome,
        replacement.updated_at,
        expected.operation_id,
        expected.state.value,
        expected.updated_at,
    )


def require_terminal_release(
    store,
    released: Mapping[str, object] | None,
    expected: ComputerExecutionOperationRecord,
    replacement: ComputerExecutionOperationRecord,
) -> None:
    if released is None or released["operation_id"] != expected.operation_id:
        raise ComputerExecutionPersistenceError("Exact physical reservation was not released.")
    if (
        store.get_physical_resource_reservation(expected.physical_resource_lock_id) is not None
        or store.get_operation(replacement.operation_id) != replacement
    ):
        raise ComputerExecutionPersistenceError(
            "direct computer T2 reservation release readback did not match."
        )


def parse_physical_resource_reservation_row(
    row: Mapping[str, object] | None,
) -> tuple[str, str, str, str] | None:
    if row is None:
        return None
    try:
        lock_id = _require_sha256(
            "reservation physical_resource_lock_id", row["physical_resource_lock_id"]
        )
        operation_schema_id = row["operation_schema_id"]
        if operation_schema_id not in _COMMON_RESERVATION_SCHEMA_IDS:
            raise ComputerExecutionPersistenceError(
                "common computer physical reservation schema is invalid."
            )
        operation_id = _require_uuid("reservation operation_id", row["operation_id"])
        reserved_at = row["reserved_at"]
        _require_timestamp("reservation reserved_at", reserved_at)
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise ComputerExecutionPersistenceError(
            "common computer physical reservation is invalid."
        ) from exc
    return (lock_id, operation_schema_id, operation_id, reserved_at)


def inspect_direct_operation(
    store, operation_id: str
) -> ComputerExecutionOperationInspection | None:
    operation = store.get_operation(operation_id)
    if operation is None:
        return None
    challenge = store.get_challenge(operation.challenge_id)
    authority = store.get_authority(operation.authority_id)
    if challenge is None or authority is None:
        raise ComputerExecutionPersistenceError(
            "computer execution operation lacks its durable admission records."
        )
    evidence = store._evidence_reader()
    intent = evidence.validated_intent_fact(
        operation=operation, challenge=challenge, authority=authority
    )
    terminal_present = operation.state is ComputerExecutionOperationState.TERMINAL_RECORDED
    if terminal_present:
        evidence.validate_terminal_fact(operation=operation, intent=intent)
        quarantine = None
    else:
        if evidence.canonical_terminal_evidence_for_operation(operation=operation, intent=intent):
            raise ComputerExecutionPersistenceError(
                "intent operation has conflicting canonical terminal evidence."
            )
        try:
            quarantine = computer_resource_quarantine_for_operation(operation)
        except ComputerExecutionSupervisionValidationError as exc:
            raise ComputerExecutionPersistenceError(
                "computer execution quarantine cannot be reconstructed exactly."
            ) from exc
    try:
        return ComputerExecutionOperationInspection(
            schema_id=COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
            operation=operation,
            authority=authority,
            binding=intent.binding,
            policy=intent.policy,
            limits=intent.limits,
            quarantine=quarantine,
            terminal_present=terminal_present,
        )
    except ComputerExecutionSupervisionValidationError as exc:
        raise ComputerExecutionPersistenceError(
            "computer execution inspection provenance is inconsistent."
        ) from exc
