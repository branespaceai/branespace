"""Private application persistence for exact ADR-125 v2 Run consent."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, auto
from pathlib import Path
from typing import cast

from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionApprovalDecision,
    SequentialRunResponseConstructionPrepareResult,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    consume_sequential_run_response_construction_challenge,
    decide_sequential_run_response_construction_challenge_cli,
    decide_sequential_run_response_construction_challenge_verified_web,
    invalidate_sequential_run_response_construction_challenge,
    revalidate_sequential_run_response_construction_supervised_challenge,
    validate_sequential_run_response_construction_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePreparationResult,
    SequentialRunChallengePreparationState,
    SequentialRunChallengeStore,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
)


class SequentialRunResponseConstructionChallengePersistenceUnavailableError(RuntimeError):
    """The requested v2 challenge operation was proven not to commit."""


class SequentialRunResponseConstructionChallengePersistenceOutcomeUnknownError(RuntimeError):
    """A v2 challenge write or its strict readback may have committed."""


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunResponseConstructionCliChallengeDecisionReceipt:
    """Strictly read-backed proof of whether this exact CLI CAS won."""

    challenge: SequentialRunResponseConstructionSupervisedChallenge
    applied: bool

    def __post_init__(self) -> None:
        if (
            type(self.challenge) is not SequentialRunResponseConstructionSupervisedChallenge
            or type(self.applied) is not bool
        ):
            raise TypeError("v2 CLI challenge decision receipt is invalid.")

    def __repr__(self) -> str:
        return (
            "<SequentialRunResponseConstructionCliChallengeDecisionReceipt "
            f"state={self.challenge.state.value} applied={self.applied}>"
        )


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunResponseConstructionWebChallengeDecisionReceipt:
    """Strictly read-backed proof of whether this exact verified-Web CAS won."""

    challenge: SequentialRunResponseConstructionSupervisedChallenge
    applied: bool

    def __post_init__(self) -> None:
        if (
            type(self.challenge) is not SequentialRunResponseConstructionSupervisedChallenge
            or type(self.applied) is not bool
        ):
            raise TypeError("v2 Web challenge decision receipt is invalid.")

    def __repr__(self) -> str:
        return (
            "<SequentialRunResponseConstructionWebChallengeDecisionReceipt "
            f"state={self.challenge.state.value} applied={self.applied}>"
        )


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunResponseConstructionChallengeConsumptionReceipt:
    """Transaction-bound proof of whether this exact consume CAS won."""

    challenge: SequentialRunResponseConstructionSupervisedChallenge
    applied: bool

    def __post_init__(self) -> None:
        if (
            type(self.challenge) is not SequentialRunResponseConstructionSupervisedChallenge
            or type(self.applied) is not bool
        ):
            raise TypeError("v2 challenge consumption receipt is invalid.")

    def __repr__(self) -> str:
        return (
            "<SequentialRunResponseConstructionChallengeConsumptionReceipt "
            f"state={self.challenge.state.value} applied={self.applied}>"
        )


class _AttemptFailure(Enum):
    UNAVAILABLE = auto()
    OUTCOME_UNKNOWN = auto()


def prepare_durable_sequential_run_response_construction_challenge(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    now: str,
) -> SequentialRunChallengePreparationResult:
    """Persist one content-free prepared v2 challenge and read it back."""

    attempt = _prepare_attempt(
        app_home=app_home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        challenge=challenge,
        now=now,
    )
    del app_home, storage_provider, expected_history, challenge, now
    return _resolve_attempt(attempt)


def read_durable_sequential_run_response_construction_challenge(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    challenge_id: str,
) -> SequentialRunResponseConstructionSupervisedChallenge | None:
    """Read and exactly revalidate one v2 challenge from a fresh coherent snapshot."""

    attempt = _read_attempt(
        app_home=app_home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        challenge_id=challenge_id,
    )
    del app_home, storage_provider, expected_history, challenge_id
    return _resolve_attempt(attempt)


def access_durable_sequential_run_response_construction_challenge(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    challenge_id: str,
    now: str,
) -> SequentialRunResponseConstructionSupervisedChallenge | None:
    """Apply v2 expiry-on-access and strictly confirm the resulting row."""

    attempt = _access_attempt(
        app_home=app_home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        challenge_id=challenge_id,
        now=now,
    )
    del app_home, storage_provider, expected_history, challenge_id, now
    return _resolve_attempt(attempt)


def apply_cli_sequential_run_response_construction_challenge_decision_with_receipt(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    expected: SequentialRunResponseConstructionSupervisedChallenge,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    approval_phrase: str | None,
    transitioned_at: str,
) -> SequentialRunResponseConstructionCliChallengeDecisionReceipt:
    """Apply one v2 CLI decision and prove whether this caller won the CAS."""

    attempt = _cli_decision_attempt(
        app_home=app_home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        expected=expected,
        prepare_result=prepare_result,
        approval_phrase=approval_phrase,
        transitioned_at=transitioned_at,
    )
    del (
        app_home,
        storage_provider,
        expected_history,
        expected,
        prepare_result,
        approval_phrase,
        transitioned_at,
    )
    return _resolve_attempt(attempt)


def apply_verified_web_sequential_run_response_construction_challenge_decision_with_receipt(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    expected: SequentialRunResponseConstructionSupervisedChallenge,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    decision: SequentialRunApprovalDecisionValue,
    transitioned_at: str,
) -> SequentialRunResponseConstructionWebChallengeDecisionReceipt:
    """Apply the v2 CAS after exact external Web presenter-proof verification."""

    attempt = _web_decision_attempt(
        app_home=app_home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        expected=expected,
        prepare_result=prepare_result,
        decision=decision,
        transitioned_at=transitioned_at,
    )
    del (
        app_home,
        storage_provider,
        expected_history,
        expected,
        prepare_result,
        decision,
        transitioned_at,
    )
    return _resolve_attempt(attempt)


def invalidate_durable_sequential_run_response_construction_challenge(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    expected: SequentialRunResponseConstructionSupervisedChallenge,
    invalidation_code: SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    transitioned_at: str,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    """CAS one exact v2 pre-lifecycle drift code and strictly read it back."""

    attempt = _invalidation_attempt(
        app_home=app_home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        expected=expected,
        invalidation_code=invalidation_code,
        transitioned_at=transitioned_at,
    )
    del app_home, storage_provider, expected_history, expected, invalidation_code, transitioned_at
    return _resolve_attempt(attempt)


def consume_sequential_run_response_construction_challenge_in_current_transaction_with_receipt(
    *,
    scope: TransactionScope,
    store: SequentialRunChallengeStore,
    expected: SequentialRunResponseConstructionSupervisedChallenge,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    job_id: str,
    run_id: str,
    delegation_id: str,
    transitioned_at: str,
) -> SequentialRunResponseConstructionChallengeConsumptionReceipt:
    """Join exact v2 consumption to its caller-owned lifecycle transaction.

    The caller must finish transaction-time currentness and authority checks,
    create the matching running job, run, and delegation, and supply the same
    authoritative transaction time within this scope. It must roll back every
    lifecycle write when ``applied`` is false, then perform a fresh strict
    challenge readback after a successful commit.
    """

    attempt = _consume_in_current_transaction_attempt(
        scope=scope,
        store=store,
        expected=expected,
        prepare_result=prepare_result,
        job_id=job_id,
        run_id=run_id,
        delegation_id=delegation_id,
        transitioned_at=transitioned_at,
    )
    del (
        scope,
        store,
        expected,
        prepare_result,
        job_id,
        run_id,
        delegation_id,
        transitioned_at,
    )
    return _resolve_attempt(attempt)


def _prepare_attempt(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    now: str,
) -> SequentialRunChallengePreparationResult | _AttemptFailure:
    committed = False
    try:
        home = _app_home(app_home)
        _require_canonical_timestamp(now)
        exact = _v2_challenge(challenge)
        if exact.state is not SequentialRunSupervisedChallengeState.PREPARED:
            raise ValueError("v2 challenge preparation requires prepared state.")
        with storage_provider.session() as storage:
            store = storage.sequential_challenges
            with runtime_currentness_transaction(storage) as scope:
                storage.history.require_current(expected_history, scope=scope)
                result = store.prepare(
                    scope=scope,
                    challenge=exact,
                    now=storage.transaction_utc_timestamp(scope),
                )
                storage.require_participants(scope)
                storage.history.require_current(expected_history, scope=scope)
            committed = True
    except TransactionOutcomeUnknownError:
        return _AttemptFailure.OUTCOME_UNKNOWN
    except Exception:
        return _AttemptFailure.OUTCOME_UNKNOWN if committed else _AttemptFailure.UNAVAILABLE

    readback = _read_attempt(
        app_home=home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        challenge_id=exact.challenge_id,
    )
    if isinstance(readback, _AttemptFailure):
        return _AttemptFailure.OUTCOME_UNKNOWN
    try:
        if result.state is SequentialRunChallengePreparationState.PREPARED:
            if result.challenge != exact or readback != exact:
                raise ValueError("prepared v2 challenge readback is inexact.")
            return SequentialRunChallengePreparationResult(
                state=result.state,
                challenge=readback,
            )
        if result.challenge is not None or readback is not None:
            raise ValueError("refused v2 challenge unexpectedly became durable.")
        return result
    except Exception:
        return _AttemptFailure.OUTCOME_UNKNOWN


def _read_attempt(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    challenge_id: str,
) -> SequentialRunResponseConstructionSupervisedChallenge | None | _AttemptFailure:
    try:
        _app_home(app_home)
        with storage_provider.session(readonly=True) as storage, storage.read_snapshot():
            storage.history.require_current(expected_history)
            candidate = storage.sequential_challenges.get(challenge_id)
            storage.history.require_current(expected_history)
        return None if candidate is None else _v2_challenge(candidate)
    except Exception:
        return _AttemptFailure.UNAVAILABLE


def _access_attempt(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    challenge_id: str,
    now: str,
) -> SequentialRunResponseConstructionSupervisedChallenge | None | _AttemptFailure:
    committed = False
    try:
        home = _app_home(app_home)
        _require_canonical_timestamp(now)
        with storage_provider.session() as storage:
            store = storage.sequential_challenges
            with runtime_currentness_transaction(storage) as scope:
                storage.history.require_current(expected_history, scope=scope)
                current = store.get(challenge_id)
                if current is not None:
                    _v2_challenge(current)
                accessed = store.access(
                    scope=scope,
                    challenge_id=challenge_id,
                    now=storage.transaction_utc_timestamp(scope),
                )
                if accessed is not None:
                    accessed = _v2_challenge(accessed)
                storage.require_participants(scope)
                storage.history.require_current(expected_history, scope=scope)
            committed = True
    except TransactionOutcomeUnknownError:
        return _AttemptFailure.OUTCOME_UNKNOWN
    except Exception:
        return _AttemptFailure.OUTCOME_UNKNOWN if committed else _AttemptFailure.UNAVAILABLE

    readback = _read_attempt(
        app_home=home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        challenge_id=challenge_id,
    )
    if isinstance(readback, _AttemptFailure) or readback != accessed:
        return _AttemptFailure.OUTCOME_UNKNOWN
    return readback


def _cli_decision_attempt(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    expected: SequentialRunResponseConstructionSupervisedChallenge,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    approval_phrase: str | None,
    transitioned_at: str,
) -> SequentialRunResponseConstructionCliChallengeDecisionReceipt | _AttemptFailure:
    committed = False
    try:
        home = _app_home(app_home)
        _require_canonical_timestamp(transitioned_at)
        exact = _prepared_correlated_challenge(expected, prepare_result=prepare_result)
        decision = SequentialRunResponseConstructionApprovalDecision(
            challenge_packet=prepare_result.challenge_packet,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
        )
        with storage_provider.session() as storage:
            store = storage.sequential_challenges
            with runtime_currentness_transaction(storage) as scope:
                storage.history.require_current(expected_history, scope=scope)
                transaction_now = storage.transaction_utc_timestamp(scope)
                current = store.get(exact.challenge_id)
                if current is None:
                    raise ValueError("v2 challenge disappeared.")
                _v2_challenge(current)
                accessed = store.access(
                    scope=scope,
                    challenge_id=exact.challenge_id,
                    now=transaction_now,
                )
                if accessed is None:
                    raise ValueError("v2 challenge disappeared.")
                accessed = _v2_challenge(accessed)
                if accessed == exact:
                    replacement = decide_sequential_run_response_construction_challenge_cli(
                        exact,
                        prepare_result=prepare_result,
                        decision=decision,
                        approval_phrase=approval_phrase,
                        transitioned_at=transaction_now,
                    )
                    written = store.compare_and_set(
                        scope=scope,
                        expected=exact,
                        replacement=replacement,
                    )
                    if written != replacement:
                        raise ValueError("v2 CLI decision write is inexact.")
                    applied = True
                else:
                    written = accessed
                    applied = False
                storage.require_participants(scope)
                storage.history.require_current(expected_history, scope=scope)
            committed = True
    except TransactionOutcomeUnknownError:
        return _AttemptFailure.OUTCOME_UNKNOWN
    except Exception:
        return _AttemptFailure.OUTCOME_UNKNOWN if committed else _AttemptFailure.UNAVAILABLE
    return _strict_cli_receipt(
        home=home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        written=written,
        applied=applied,
    )


def _web_decision_attempt(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    expected: SequentialRunResponseConstructionSupervisedChallenge,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    decision: SequentialRunApprovalDecisionValue,
    transitioned_at: str,
) -> SequentialRunResponseConstructionWebChallengeDecisionReceipt | _AttemptFailure:
    committed = False
    try:
        home = _app_home(app_home)
        _require_canonical_timestamp(transitioned_at)
        exact = _prepared_correlated_challenge(expected, prepare_result=prepare_result)
        if type(decision) is not SequentialRunApprovalDecisionValue:
            raise ValueError("v2 Web decision is inexact.")
        with storage_provider.session() as storage:
            store = storage.sequential_challenges
            with runtime_currentness_transaction(storage) as scope:
                storage.history.require_current(expected_history, scope=scope)
                transaction_now = storage.transaction_utc_timestamp(scope)
                current = store.get(exact.challenge_id)
                if current is None:
                    raise ValueError("v2 challenge disappeared.")
                _v2_challenge(current)
                accessed = store.access(
                    scope=scope,
                    challenge_id=exact.challenge_id,
                    now=transaction_now,
                )
                if accessed is None:
                    raise ValueError("v2 challenge disappeared.")
                accessed = _v2_challenge(accessed)
                if accessed == exact:
                    replacement = (
                        decide_sequential_run_response_construction_challenge_verified_web(
                            exact,
                            prepare_result=prepare_result,
                            decision=decision,
                            transitioned_at=transaction_now,
                        )
                    )
                    written = store.compare_and_set(
                        scope=scope,
                        expected=exact,
                        replacement=replacement,
                    )
                    if written != replacement:
                        raise ValueError("v2 Web decision write is inexact.")
                    applied = True
                else:
                    written = accessed
                    applied = False
                storage.require_participants(scope)
                storage.history.require_current(expected_history, scope=scope)
            committed = True
    except TransactionOutcomeUnknownError:
        return _AttemptFailure.OUTCOME_UNKNOWN
    except Exception:
        return _AttemptFailure.OUTCOME_UNKNOWN if committed else _AttemptFailure.UNAVAILABLE
    return _strict_web_receipt(
        home=home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        written=written,
        applied=applied,
    )


def _invalidation_attempt(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    expected: SequentialRunResponseConstructionSupervisedChallenge,
    invalidation_code: SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    transitioned_at: str,
) -> SequentialRunResponseConstructionSupervisedChallenge | _AttemptFailure:
    committed = False
    try:
        home = _app_home(app_home)
        _require_canonical_timestamp(transitioned_at)
        exact = _v2_challenge(expected)
        if exact.state not in {
            SequentialRunSupervisedChallengeState.PREPARED,
            SequentialRunSupervisedChallengeState.APPROVED,
        }:
            raise ValueError("v2 challenge invalidation requires active state.")
        if (
            type(invalidation_code)
            is not SequentialRunResponseConstructionSupervisedChallengeInvalidationCode
        ):
            raise ValueError("v2 challenge invalidation code is inexact.")
        with storage_provider.session() as storage:
            store = storage.sequential_challenges
            with runtime_currentness_transaction(storage) as scope:
                storage.history.require_current(expected_history, scope=scope)
                transaction_now = storage.transaction_utc_timestamp(scope)
                current = store.get(exact.challenge_id)
                if current is None:
                    raise ValueError("v2 challenge disappeared.")
                _v2_challenge(current)
                accessed = store.access(
                    scope=scope,
                    challenge_id=exact.challenge_id,
                    now=transaction_now,
                )
                if accessed is None:
                    raise ValueError("v2 challenge disappeared.")
                accessed = _v2_challenge(accessed)
                if accessed == exact:
                    replacement = invalidate_sequential_run_response_construction_challenge(
                        exact,
                        invalidation_code=invalidation_code,
                        transitioned_at=transaction_now,
                    )
                    written = store.compare_and_set(
                        scope=scope,
                        expected=exact,
                        replacement=replacement,
                    )
                    if written != replacement:
                        raise ValueError("v2 challenge invalidation write is inexact.")
                else:
                    written = accessed
                storage.require_participants(scope)
                storage.history.require_current(expected_history, scope=scope)
            committed = True
    except TransactionOutcomeUnknownError:
        return _AttemptFailure.OUTCOME_UNKNOWN
    except Exception:
        return _AttemptFailure.OUTCOME_UNKNOWN if committed else _AttemptFailure.UNAVAILABLE
    return _strict_readback_after_write(
        home=home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        written=written,
    )


def _consume_in_current_transaction_attempt(
    *,
    scope: TransactionScope,
    store: SequentialRunChallengeStore,
    expected: SequentialRunResponseConstructionSupervisedChallenge,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    job_id: str,
    run_id: str,
    delegation_id: str,
    transitioned_at: str,
) -> SequentialRunResponseConstructionChallengeConsumptionReceipt | _AttemptFailure:
    try:
        _require_canonical_timestamp(transitioned_at)
        exact = _v2_challenge(expected)
        if exact.state is not SequentialRunSupervisedChallengeState.APPROVED:
            raise ValueError("v2 challenge consumption requires approved state.")
        validate_sequential_run_response_construction_challenge_prepare_result(
            exact,
            prepare_result=prepare_result,
        )
        current = store.get(exact.challenge_id)
        if current is None:
            raise ValueError("v2 challenge disappeared.")
        _v2_challenge(current)
        accessed = store.access(
            scope=scope,
            challenge_id=exact.challenge_id,
            now=transitioned_at,
        )
        if accessed is None:
            raise ValueError("v2 challenge disappeared.")
        accessed = _v2_challenge(accessed)
        if accessed == exact:
            replacement = consume_sequential_run_response_construction_challenge(
                exact,
                prepare_result=prepare_result,
                job_id=job_id,
                run_id=run_id,
                delegation_id=delegation_id,
                transitioned_at=transitioned_at,
            )
            written = store.compare_and_set(
                scope=scope,
                expected=exact,
                replacement=replacement,
            )
            if written != replacement:
                raise ValueError("v2 challenge consumption write is inexact.")
            applied = True
        else:
            written = accessed
            applied = False
        return SequentialRunResponseConstructionChallengeConsumptionReceipt(
            challenge=_v2_challenge(written),
            applied=applied,
        )
    except TransactionOutcomeUnknownError:
        return _AttemptFailure.OUTCOME_UNKNOWN
    except Exception:
        return _AttemptFailure.UNAVAILABLE


def _prepared_correlated_challenge(
    challenge: object,
    *,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    exact = _v2_challenge(challenge)
    if exact.state is not SequentialRunSupervisedChallengeState.PREPARED:
        raise ValueError("v2 challenge decision requires prepared state.")
    validate_sequential_run_response_construction_challenge_prepare_result(
        exact,
        prepare_result=prepare_result,
    )
    return exact


def _strict_cli_receipt(
    *,
    home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    written: object,
    applied: bool,
) -> SequentialRunResponseConstructionCliChallengeDecisionReceipt | _AttemptFailure:
    readback = _strict_readback_after_write(
        home=home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        written=written,
    )
    if isinstance(readback, _AttemptFailure):
        return readback
    try:
        return SequentialRunResponseConstructionCliChallengeDecisionReceipt(
            challenge=readback,
            applied=applied,
        )
    except Exception:
        return _AttemptFailure.OUTCOME_UNKNOWN


def _strict_web_receipt(
    *,
    home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    written: object,
    applied: bool,
) -> SequentialRunResponseConstructionWebChallengeDecisionReceipt | _AttemptFailure:
    readback = _strict_readback_after_write(
        home=home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        written=written,
    )
    if isinstance(readback, _AttemptFailure):
        return readback
    try:
        return SequentialRunResponseConstructionWebChallengeDecisionReceipt(
            challenge=readback,
            applied=applied,
        )
    except Exception:
        return _AttemptFailure.OUTCOME_UNKNOWN


def _strict_readback_after_write(
    *,
    home: Path,
    storage_provider: ConversationStorageProvider,
    expected_history: CoreHistoryAdmission | None,
    written: object,
) -> SequentialRunResponseConstructionSupervisedChallenge | _AttemptFailure:
    try:
        exact = _v2_challenge(written)
    except Exception:
        return _AttemptFailure.OUTCOME_UNKNOWN
    readback = _read_attempt(
        app_home=home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        challenge_id=exact.challenge_id,
    )
    if isinstance(readback, _AttemptFailure) or readback != exact:
        return _AttemptFailure.OUTCOME_UNKNOWN
    return readback


def _v2_challenge(value: object) -> SequentialRunResponseConstructionSupervisedChallenge:
    if type(value) is not SequentialRunResponseConstructionSupervisedChallenge:
        raise TypeError("durable challenge is not exact ADR-125 v2 state.")
    return revalidate_sequential_run_response_construction_supervised_challenge(value)


def _app_home(value: object) -> Path:
    if not isinstance(value, Path):
        raise TypeError("app_home must be a path.")
    return resolve_home(value)


def _require_canonical_timestamp(value: object) -> None:
    if type(value) is not str:
        del value
        raise ValueError("v2 challenge transition time is invalid.")
    parsed = None
    with suppress(ValueError):
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    if parsed is None:
        del value, parsed
        raise ValueError("v2 challenge transition time is invalid.") from None
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        del value, parsed
        raise ValueError("v2 challenge transition time is invalid.")


def _resolve_attempt[T](value: T | _AttemptFailure) -> T:
    if value is _AttemptFailure.UNAVAILABLE:
        raise SequentialRunResponseConstructionChallengePersistenceUnavailableError(
            "response-construction challenge persistence is unavailable."
        )
    if value is _AttemptFailure.OUTCOME_UNKNOWN:
        raise SequentialRunResponseConstructionChallengePersistenceOutcomeUnknownError(
            "response-construction challenge persistence outcome is unknown."
        )
    return cast(T, value)


__all__ = (
    "SequentialRunResponseConstructionChallengeConsumptionReceipt",
    "SequentialRunResponseConstructionChallengePersistenceOutcomeUnknownError",
    "SequentialRunResponseConstructionChallengePersistenceUnavailableError",
    "SequentialRunResponseConstructionCliChallengeDecisionReceipt",
    "SequentialRunResponseConstructionWebChallengeDecisionReceipt",
    "access_durable_sequential_run_response_construction_challenge",
    "apply_cli_sequential_run_response_construction_challenge_decision_with_receipt",
    "apply_verified_web_sequential_run_response_construction_challenge_decision_with_receipt",
    "consume_sequential_run_response_construction_challenge_in_current_transaction_with_receipt",
    "invalidate_durable_sequential_run_response_construction_challenge",
    "prepare_durable_sequential_run_response_construction_challenge",
    "read_durable_sequential_run_response_construction_challenge",
)
