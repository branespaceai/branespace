"""Shared transitions for native sequential Run challenge stores."""

from __future__ import annotations

from branespace.data_layer.common.sequential.challenge_records import (
    require_timestamp,
    revalidate_challenge,
)
from branespace.data_layer.common.transactions.phase import repository_write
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
from branespace.kernel.ports.substrate.transactions import TransactionScope

_ACTIVE_STATES = frozenset(
    {SequentialRunSupervisedChallengeState.PREPARED, SequentialRunSupervisedChallengeState.APPROVED}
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


def expire_selected_runs(store, rows, *, now, now_value) -> None:
    if len(rows) > SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES:
        raise SequentialRunChallengePersistenceError(
            "active initial Run challenge cardinality exceeds its limit."
        )
    for row in rows:
        current = store.get(row["challenge_id"])
        if current is None or now_value < require_timestamp(
            "expires_at", current.payload["expires_at"]
        ):
            raise SequentialRunChallengePersistenceError(
                "stale initial Run challenge selection is inconsistent."
            )
        store._replace(
            expected=current,
            replacement=_expire_challenge(current, transitioned_at=now),
        )


def expire_selected_direct(direct, direct_rows, *, scope, now) -> None:
    if len(direct_rows) > SEQUENTIAL_RUN_MAX_ACTIVE_CHALLENGES:
        raise SequentialRunChallengePersistenceError(
            "active direct challenge cardinality exceeds its limit."
        )
    for row in direct_rows:
        try:
            direct.access_challenge(scope=scope, challenge_id=row["challenge_id"], now=now)
        except Exception as exc:
            raise SequentialRunChallengePersistenceError(
                "stale direct challenge cannot expire safely."
            ) from exc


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


def prepare(
    self,
    *,
    scope: TransactionScope,
    challenge: SequentialRunDurableSupervisedChallenge,
    now: str,
) -> SequentialRunChallengePreparationResult:
    self._require_write_scope(scope)
    exact = revalidate_challenge(challenge)
    if exact.state is not SequentialRunSupervisedChallengeState.PREPARED:
        raise SequentialRunChallengePersistenceError(
            "only a prepared initial Run challenge can be inserted."
        )
    now_value = require_timestamp("now", now)
    if (
        not require_timestamp("issued_at", exact.payload["issued_at"])
        <= now_value
        < require_timestamp("expires_at", exact.payload["expires_at"])
    ):
        raise SequentialRunChallengePersistenceError(
            "new initial Run challenge is not active at preparation."
        )

    with repository_write(
        self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
    ):
        return self._prepare_current(scope=scope, exact=exact, now=now, now_value=now_value)


def _require_write_scope(self, scope: TransactionScope) -> None:
    self._transactions.require_active_for_connection(scope, connection=self._connection)


def access(
    self, *, scope: TransactionScope, challenge_id: str, now: str
) -> SequentialRunDurableSupervisedChallenge | None:
    self._require_write_scope(scope)
    now_value = require_timestamp("now", now)
    current = self.get(challenge_id)
    if current is None or current.state not in _ACTIVE_STATES:
        return current
    if now_value < require_timestamp("expires_at", current.payload["expires_at"]):
        return current
    try:
        expired = _expire_challenge(current, transitioned_at=now)
    except SequentialRunChallengeValidationError as exc:
        raise SequentialRunChallengePersistenceError(
            "active initial Run challenge cannot expire safely."
        ) from exc
    with repository_write(
        self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
    ):
        return self._replace(expected=current, replacement=expired)


def compare_and_set(
    self,
    *,
    scope: TransactionScope,
    expected: SequentialRunDurableSupervisedChallenge,
    replacement: SequentialRunDurableSupervisedChallenge,
) -> SequentialRunDurableSupervisedChallenge:
    self._require_write_scope(scope)
    exact_expected = revalidate_challenge(expected)
    exact_replacement = revalidate_challenge(replacement)
    self._require_exact_transition(exact_expected, exact_replacement)
    with repository_write(
        self, scope, history_unchanged=True, prompt_unchanged=("catalog", "authorization")
    ):
        return self._replace(expected=exact_expected, replacement=exact_replacement)


def require_exact_transition(
    expected: SequentialRunDurableSupervisedChallenge,
    replacement: SequentialRunDurableSupervisedChallenge,
    mutable_columns: tuple[str, ...],
    states: type[SequentialRunSupervisedChallengeState],
) -> None:
    error = challenge_transition_error(
        expected,
        replacement,
        mutable_columns=mutable_columns,
        states=states,
    )
    if error is not None:
        raise SequentialRunChallengePersistenceError(error)
    if require_timestamp(
        "replacement.state_changed_at", replacement.payload["state_changed_at"]
    ) < require_timestamp("expected.state_changed_at", expected.payload["state_changed_at"]):
        raise SequentialRunChallengePersistenceError(
            "initial Run challenge transition time regressed."
        )
