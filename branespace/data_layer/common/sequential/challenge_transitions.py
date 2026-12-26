"""Shared transitions for native sequential Run challenge stores."""

from __future__ import annotations

from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    expire_sequential_run_response_construction_challenge,
    invalidate_sequential_run_response_construction_challenge,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengeValidationError,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    expire_sequential_run_challenge,
    invalidate_sequential_run_challenge,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    invalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerSupervisedChallengeInvalidationCode,
)
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES,
    SequentialRunChallengePersistenceError,
    SequentialRunChallengePreparationResult,
    SequentialRunChallengePreparationState,
    SequentialRunDurableSupervisedChallenge,
)

MUTABLE_COLUMNS = (
    "state",
    "state_changed_at",
    "approved_at",
    "consumed_at",
    "job_id",
    "run_id",
    "delegation_id",
    "invalidation_code",
)


def challenge_transition_error(
    expected: SequentialRunDurableSupervisedChallenge,
    replacement: SequentialRunDurableSupervisedChallenge,
    *,
    mutable_columns: tuple[str, ...],
    states: type[SequentialRunSupervisedChallengeState],
) -> str | None:
    # The adapter supplies the same columns and state enum it uses for its native writes.
    if type(expected) is not type(replacement):
        return "initial Run challenge transition changed contract family."
    immutable_fields = tuple(
        field_name for field_name in expected.payload if field_name not in mutable_columns
    )
    if any(
        expected.payload[field_name] != replacement.payload[field_name]
        for field_name in immutable_fields
    ):
        return "initial Run challenge transition changed immutable fields."
    allowed = {
        states.PREPARED: {states.APPROVED, states.EXPIRED, states.INVALIDATED},
        states.APPROVED: {states.CONSUMED, states.EXPIRED, states.INVALIDATED},
    }
    if replacement.state not in allowed.get(expected.state, set()):
        return "initial Run challenge transition is not admitted."
    return None


def _expire_challenge(
    challenge: SequentialRunDurableSupervisedChallenge, *, transitioned_at: str
) -> SequentialRunDurableSupervisedChallenge:
    if type(challenge) is SequentialRunSupervisedChallenge:
        return expire_sequential_run_challenge(challenge, transitioned_at=transitioned_at)
    if type(challenge) is SequentialRunResponseConstructionSupervisedChallenge:
        return expire_sequential_run_response_construction_challenge(
            challenge, transitioned_at=transitioned_at
        )
    raise SequentialRunChallengePersistenceError("initial Run challenge family is unsupported.")


def _invalidate_replaced_challenge(
    challenge: SequentialRunDurableSupervisedChallenge, *, transitioned_at: str
) -> SequentialRunDurableSupervisedChallenge:
    if type(challenge) is SequentialRunSupervisedChallenge:
        return invalidate_sequential_run_challenge(
            challenge,
            invalidation_code=SequentialRunSupervisedChallengeInvalidationCode.REPLACED,
            transitioned_at=transitioned_at,
        )
    if type(challenge) is SequentialRunResponseConstructionSupervisedChallenge:
        return invalidate_sequential_run_response_construction_challenge(
            challenge,
            invalidation_code=SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.REPLACED,
            transitioned_at=transitioned_at,
        )
    raise SequentialRunChallengePersistenceError("initial Run challenge family is unsupported.")


def prepare_after_expiry(self, direct, scope, exact, now):
    try:
        if (
            exact.payload["physical_resource_lock_id"]
            in direct.list_quarantining_physical_resource_lock_ids()
        ):
            return SequentialRunChallengePreparationResult(
                state=SequentialRunChallengePreparationState.RESOURCE_QUARANTINED,
                challenge=None,
            )
    except Exception as exc:
        raise SequentialRunChallengePersistenceError(
            "computer resource quarantine could not be proven."
        ) from exc
    sequential_existing = self._active_for_tuple(
        authority_scope=exact.payload["authority_scope"],
        physical_resource_lock_id=exact.payload["physical_resource_lock_id"],
    )
    direct_existing = self._active_direct_for_tuple(
        authority_scope=exact.payload["authority_scope"],
        physical_resource_lock_id=exact.payload["physical_resource_lock_id"],
        direct=direct,
    )
    existing_states = tuple(
        candidate.state
        for candidate in (sequential_existing, direct_existing)
        if candidate is not None
    )
    if len(existing_states) > 1:
        raise SequentialRunChallengePersistenceError(
            "active challenge tuple is ambiguous across profiles."
        )
    if existing_states and existing_states[0].value == "approved":
        return SequentialRunChallengePreparationResult(
            state=SequentialRunChallengePreparationState.APPROVED_EXISTS, challenge=None
        )
    if sequential_existing is not None:
        try:
            replacement = _invalidate_replaced_challenge(sequential_existing, transitioned_at=now)
            self._replace(expected=sequential_existing, replacement=replacement)
        except SequentialRunChallengeValidationError as exc:
            raise SequentialRunChallengePersistenceError(
                "prepared initial Run challenge cannot be replaced safely."
            ) from exc
    if direct_existing is not None:
        try:
            direct_replacement = invalidate_computer_supervised_challenge(
                direct_existing,
                transitioned_at=now,
                invalidation_code=ComputerSupervisedChallengeInvalidationCode.REPLACED,
            )
            direct.compare_and_set_challenge(
                scope=scope, expected=direct_existing, replacement=direct_replacement
            )
        except Exception as exc:
            raise SequentialRunChallengePersistenceError(
                "prepared direct challenge cannot be replaced safely."
            ) from exc
    if self._active_count() >= SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES:
        return SequentialRunChallengePreparationResult(
            state=SequentialRunChallengePreparationState.ACTIVE_LIMIT_REACHED, challenge=None
        )
    persisted = self._insert(exact)
    return SequentialRunChallengePreparationResult(
        state=SequentialRunChallengePreparationState.PREPARED, challenge=persisted
    )
