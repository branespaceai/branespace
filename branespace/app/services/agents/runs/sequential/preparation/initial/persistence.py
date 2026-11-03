"""Private application persistence for ADR-123 initial Run consent."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from branespace.app.runtime.storage.selection import (
    close_selected_storage,
    report_storage_cleanup_failure,
    select_core_storage,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID,
    SequentialRunApprovalDecision,
    SequentialRunApprovalDecisionValue,
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    approve_sequential_run_challenge_without_effect_delegation,
    decide_sequential_run_challenge_cli,
    decide_sequential_run_challenge_verified_web,
    invalidate_sequential_run_challenge,
    revalidate_sequential_run_supervised_challenge,
    validate_sequential_run_challenge_prepare_result,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    function_tool_challenge_schema,
)
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePreparationResult,
    SequentialRunChallengePreparationState,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
)


class SequentialRunInitialChallengePersistenceUnavailableError(RuntimeError):
    """The requested challenge operation was proven not to commit."""


class SequentialRunInitialChallengePersistenceOutcomeUnknownError(RuntimeError):
    """A challenge write or its strict readback may have committed."""


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunCliChallengeDecisionReceipt:
    """Strictly read-backed proof of whether this exact CLI CAS won."""

    challenge: SequentialRunSupervisedChallenge
    applied: bool

    def __post_init__(self) -> None:
        if (
            type(self.challenge) is not SequentialRunSupervisedChallenge
            or type(self.applied) is not bool
        ):
            raise TypeError("CLI challenge decision receipt is invalid.")

    def __repr__(self) -> str:
        return (
            "<SequentialRunCliChallengeDecisionReceipt "
            f"state={self.challenge.state.value} applied={self.applied}>"
        )


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunWebChallengeDecisionReceipt:
    """Strictly read-backed proof of whether this exact verified-Web CAS won."""

    challenge: SequentialRunSupervisedChallenge
    applied: bool

    def __post_init__(self) -> None:
        if (
            type(self.challenge) is not SequentialRunSupervisedChallenge
            or type(self.applied) is not bool
        ):
            raise TypeError("Web challenge decision receipt is invalid.")

    def __repr__(self) -> str:
        return (
            "<SequentialRunWebChallengeDecisionReceipt "
            f"state={self.challenge.state.value} applied={self.applied}>"
        )


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunImplicitChallengeDecisionReceipt:
    """Read-backed proof that effect authority was not delegated by outer approval."""

    challenge: SequentialRunSupervisedChallenge
    applied: bool

    def __post_init__(self) -> None:
        if (
            type(self.challenge) is not SequentialRunSupervisedChallenge
            or type(self.applied) is not bool
        ):
            raise TypeError("implicit challenge decision receipt is invalid.")

    def __repr__(self) -> str:
        return (
            "<SequentialRunImplicitChallengeDecisionReceipt "
            f"state={self.challenge.state.value} applied={self.applied}>"
        )


def prepare_durable_sequential_run_challenge(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider | None = None,
    expected_history: CoreHistoryAdmission | None = None,
    challenge: SequentialRunSupervisedChallenge,
    now: str,
) -> SequentialRunChallengePreparationResult:
    """Persist one content-free prepared challenge and strictly read it back."""

    if storage_provider is None:
        return _run_owned_challenge_operation(
            prepare_durable_sequential_run_challenge,
            app_home=app_home,
            expected_history=expected_history,
            challenge=challenge,
            now=now,
        )

    committed = False
    try:
        home = _app_home(app_home)
        provider = storage_provider
        _require_canonical_timestamp(now)
        exact = revalidate_sequential_run_supervised_challenge(challenge)
        if exact.state is not SequentialRunSupervisedChallengeState.PREPARED:
            raise ValueError("challenge preparation requires prepared state.")
        with provider.session() as session:
            store = session.sequential_challenges
            with runtime_currentness_transaction(session) as scope:
                if expected_history is not None:
                    session.history.require_current(expected_history, scope=scope)
                result = store.prepare(
                    scope=scope,
                    challenge=exact,
                    now=_transaction_utc_timestamp(session, scope),
                )
                session.require_participants(scope)
            committed = True
    except TransactionOutcomeUnknownError:
        raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None
    except Exception:
        if committed:
            raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None
        raise SequentialRunInitialChallengePersistenceUnavailableError from None

    try:
        readback = read_durable_sequential_run_challenge(
            app_home=home,
            storage_provider=provider,
            expected_history=expected_history,
            challenge_id=exact.challenge_id,
        )
        if result.state is SequentialRunChallengePreparationState.PREPARED:
            if result.challenge != exact or readback != exact:
                raise ValueError("prepared challenge readback is inexact.")
            return SequentialRunChallengePreparationResult(
                state=result.state,
                challenge=readback,
            )
        if result.challenge is not None or readback is not None:
            raise ValueError("refused challenge unexpectedly became durable.")
        return result
    except Exception:
        raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None


def read_durable_sequential_run_challenge(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider | None = None,
    expected_history: CoreHistoryAdmission | None = None,
    challenge_id: str,
) -> SequentialRunSupervisedChallenge | None:
    """Read and revalidate one content-free challenge from a fresh connection."""

    if storage_provider is None:
        return _run_owned_challenge_operation(
            read_durable_sequential_run_challenge,
            readonly=True,
            app_home=app_home,
            expected_history=expected_history,
            challenge_id=challenge_id,
        )

    try:
        _app_home(app_home)
        provider = storage_provider
        with provider.session(readonly=True) as session, session.read_snapshot():
            if expected_history is not None:
                session.history.require_current(expected_history)
            challenge = session.sequential_challenges.get(challenge_id)
        if challenge is not None:
            revalidate_sequential_run_supervised_challenge(challenge)
        return challenge
    except Exception:
        raise SequentialRunInitialChallengePersistenceUnavailableError from None


def access_durable_sequential_run_challenge(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider | None = None,
    expected_history: CoreHistoryAdmission | None = None,
    challenge_id: str,
    now: str,
) -> SequentialRunSupervisedChallenge | None:
    """Apply exact expiry-on-access and strictly confirm the resulting row."""

    if storage_provider is None:
        return _run_owned_challenge_operation(
            access_durable_sequential_run_challenge,
            app_home=app_home,
            expected_history=expected_history,
            challenge_id=challenge_id,
            now=now,
        )

    committed = False
    try:
        home = _app_home(app_home)
        provider = storage_provider
        _require_canonical_timestamp(now)
        with provider.session() as session:
            store = session.sequential_challenges
            with runtime_currentness_transaction(session) as scope:
                if expected_history is not None:
                    session.history.require_current(expected_history, scope=scope)
                accessed = store.access(
                    scope=scope,
                    challenge_id=challenge_id,
                    now=_transaction_utc_timestamp(session, scope),
                )
                session.require_participants(scope)
            committed = True
    except TransactionOutcomeUnknownError:
        raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None
    except Exception:
        if committed:
            raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None
        raise SequentialRunInitialChallengePersistenceUnavailableError from None

    try:
        readback = read_durable_sequential_run_challenge(
            app_home=home,
            storage_provider=provider,
            expected_history=expected_history,
            challenge_id=challenge_id,
        )
        if readback != accessed:
            raise ValueError("challenge access readback is inexact.")
        return readback
    except Exception:
        raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None


def apply_cli_sequential_run_challenge_decision(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider | None = None,
    expected_history: CoreHistoryAdmission | None = None,
    expected: SequentialRunSupervisedChallenge,
    prepare_result: SequentialRunPrepareResult,
    approval_phrase: str | None,
    transitioned_at: str,
) -> SequentialRunSupervisedChallenge:
    """Apply one verified CLI phrase result with CAS and strict readback."""

    return apply_cli_sequential_run_challenge_decision_with_receipt(
        app_home=app_home,
        storage_provider=storage_provider,
        expected_history=expected_history,
        expected=expected,
        prepare_result=prepare_result,
        approval_phrase=approval_phrase,
        transitioned_at=transitioned_at,
    ).challenge


def apply_cli_sequential_run_challenge_decision_with_receipt(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider | None = None,
    expected_history: CoreHistoryAdmission | None = None,
    expected: SequentialRunSupervisedChallenge,
    prepare_result: SequentialRunPrepareResult,
    approval_phrase: str | None,
    transitioned_at: str,
) -> SequentialRunCliChallengeDecisionReceipt:
    """Apply one CLI decision and prove whether this caller won the CAS."""

    if storage_provider is None:
        return _run_owned_challenge_operation(
            apply_cli_sequential_run_challenge_decision_with_receipt,
            app_home=app_home,
            expected_history=expected_history,
            expected=expected,
            prepare_result=prepare_result,
            approval_phrase=approval_phrase,
            transitioned_at=transitioned_at,
        )

    committed = False
    try:
        home = _app_home(app_home)
        provider = storage_provider
        _require_canonical_timestamp(transitioned_at)
        exact = revalidate_sequential_run_supervised_challenge(expected)
        if exact.state is not SequentialRunSupervisedChallengeState.PREPARED:
            raise ValueError("CLI decision requires prepared state.")
        validate_sequential_run_challenge_prepare_result(
            exact,
            prepare_result=prepare_result,
        )
        decision = SequentialRunApprovalDecision(
            schema_id=function_tool_challenge_schema(
                "approval_decision",
                function_tools=prepare_result.plan.payload,
                legacy=SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID,
            ),
            challenge_packet=prepare_result.challenge_packet,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
        )
        with provider.session() as session:
            store = session.sequential_challenges
            with runtime_currentness_transaction(session) as scope:
                if expected_history is not None:
                    session.history.require_current(expected_history, scope=scope)
                transaction_now = _transaction_utc_timestamp(session, scope)
                accessed = store.access(
                    scope=scope,
                    challenge_id=exact.challenge_id,
                    now=transaction_now,
                )
                if accessed is None:
                    raise ValueError("initial Run challenge disappeared.")
                if accessed == exact:
                    replacement = decide_sequential_run_challenge_cli(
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
                        raise ValueError("CLI challenge decision write is inexact.")
                    applied = True
                else:
                    written = accessed
                    applied = False
                session.require_participants(scope)
            committed = True
    except TransactionOutcomeUnknownError:
        raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None
    except Exception:
        if committed:
            raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None
        raise SequentialRunInitialChallengePersistenceUnavailableError from None

    try:
        readback = read_durable_sequential_run_challenge(
            app_home=home,
            storage_provider=provider,
            expected_history=expected_history,
            challenge_id=exact.challenge_id,
        )
        if readback != written:
            raise ValueError("CLI challenge decision readback is inexact.")
        return SequentialRunCliChallengeDecisionReceipt(
            challenge=written,
            applied=applied,
        )
    except Exception:
        raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None


def apply_verified_web_sequential_run_challenge_decision_with_receipt(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider | None = None,
    expected_history: CoreHistoryAdmission | None = None,
    expected: SequentialRunSupervisedChallenge,
    prepare_result: SequentialRunPrepareResult,
    decision: SequentialRunApprovalDecisionValue,
    transitioned_at: str,
) -> SequentialRunWebChallengeDecisionReceipt:
    """Apply only the nonce-consuming CAS after exact Web proof verification."""

    if storage_provider is None:
        return _run_owned_challenge_operation(
            apply_verified_web_sequential_run_challenge_decision_with_receipt,
            app_home=app_home,
            expected_history=expected_history,
            expected=expected,
            prepare_result=prepare_result,
            decision=decision,
            transitioned_at=transitioned_at,
        )

    committed = False
    try:
        home = _app_home(app_home)
        provider = storage_provider
        _require_canonical_timestamp(transitioned_at)
        exact = revalidate_sequential_run_supervised_challenge(expected)
        if exact.state is not SequentialRunSupervisedChallengeState.PREPARED:
            raise ValueError("Web decision requires prepared state.")
        validate_sequential_run_challenge_prepare_result(
            exact,
            prepare_result=prepare_result,
        )
        if type(decision) is not SequentialRunApprovalDecisionValue:
            raise ValueError("Web decision is inexact.")
        with provider.session() as session:
            store = session.sequential_challenges
            with runtime_currentness_transaction(session) as scope:
                if expected_history is not None:
                    session.history.require_current(expected_history, scope=scope)
                transaction_now = _transaction_utc_timestamp(session, scope)
                accessed = store.access(
                    scope=scope,
                    challenge_id=exact.challenge_id,
                    now=transaction_now,
                )
                if accessed is None:
                    raise ValueError("initial Run challenge disappeared.")
                if accessed == exact:
                    replacement = decide_sequential_run_challenge_verified_web(
                        exact,
                        prepare_result=prepare_result,
                        decision=decision,
                        transitioned_at=transaction_now,
                    )
                    written = store.compare_and_set(
                        scope=scope,
                        expected=exact,
                        replacement=replacement,
                    )
                    if written != replacement:
                        raise ValueError("Web challenge decision write is inexact.")
                    applied = True
                else:
                    written = accessed
                    applied = False
                session.require_participants(scope)
            committed = True
    except TransactionOutcomeUnknownError:
        raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None
    except Exception:
        if committed:
            raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None
        raise SequentialRunInitialChallengePersistenceUnavailableError from None

    try:
        readback = read_durable_sequential_run_challenge(
            app_home=home,
            storage_provider=provider,
            expected_history=expected_history,
            challenge_id=exact.challenge_id,
        )
        if readback != written:
            raise ValueError("Web challenge decision readback is inexact.")
        return SequentialRunWebChallengeDecisionReceipt(
            challenge=written,
            applied=applied,
        )
    except Exception:
        raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None


def apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider | None = None,
    expected_history: CoreHistoryAdmission | None = None,
    expected: SequentialRunSupervisedChallenge,
    prepare_result: SequentialRunPrepareResult,
    authority_revalidator: Callable[[object], None] | None = None,
    storage_authority_revalidator: Callable[[ConversationStorageSession, TransactionScope], None]
    | None = None,
    _remote_turn=None,
) -> SequentialRunImplicitChallengeDecisionReceipt:
    """CAS outer approval while a caller revalidates its durable selection."""

    if storage_provider is None:
        return _run_owned_challenge_operation(
            apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt,
            app_home=app_home,
            expected_history=expected_history,
            expected=expected,
            prepare_result=prepare_result,
            authority_revalidator=authority_revalidator,
            storage_authority_revalidator=storage_authority_revalidator,
            _remote_turn=_remote_turn,
        )

    committed = False
    try:
        home = _app_home(app_home)
        provider = storage_provider
        exact = revalidate_sequential_run_supervised_challenge(expected)
        if exact.state is not SequentialRunSupervisedChallengeState.PREPARED:
            raise ValueError("implicit decision requires prepared state.")
        validate_sequential_run_challenge_prepare_result(
            exact,
            prepare_result=prepare_result,
        )
        if authority_revalidator is not None or not callable(storage_authority_revalidator):
            raise TypeError("implicit challenge authority revalidator is unavailable.")
        from branespace.app.services.governance.remote_channels.run import _RemoteTurnAuthority
        from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_states import (
            approve_remote_run_challenge_without_effect_delegation,
        )

        remote = exact.payload["command_origin"] == "remote.channel"
        if remote:
            if (
                storage_authority_revalidator is None
                or type(_remote_turn) is not _RemoteTurnAuthority
                or _remote_turn.context != exact.payload.get("remote_channel")
                or _remote_turn.home != home
            ):
                raise ValueError("remote initial authority is unavailable.")
        elif _remote_turn is not None:
            raise ValueError("local initial authority cannot be remote.")
        with provider.session() as session:
            store = session.sequential_challenges
            with runtime_currentness_transaction(session) as scope:
                if expected_history is not None:
                    session.history.require_current(expected_history, scope=scope)
                if remote:
                    _remote_turn.require_in_session(session)
                storage_authority_revalidator(session, scope)
                transaction_now = _transaction_utc_timestamp(session, scope)
                accessed = store.access(
                    scope=scope,
                    challenge_id=exact.challenge_id,
                    now=transaction_now,
                )
                if accessed is None:
                    raise ValueError("initial Run challenge disappeared.")
                if accessed == exact:
                    approve = (
                        approve_remote_run_challenge_without_effect_delegation
                        if remote
                        else approve_sequential_run_challenge_without_effect_delegation
                    )
                    replacement = approve(
                        exact,
                        prepare_result=prepare_result,
                        transitioned_at=transaction_now,
                    )
                    written = store.compare_and_set(
                        scope=scope,
                        expected=exact,
                        replacement=replacement,
                    )
                    if written != replacement:
                        raise ValueError("implicit challenge decision write is inexact.")
                    applied = True
                else:
                    written = accessed
                    applied = False
                session.require_participants(scope)
            committed = True
    except TransactionOutcomeUnknownError:
        raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None
    except Exception:
        if committed:
            raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None
        raise SequentialRunInitialChallengePersistenceUnavailableError from None

    try:
        readback = read_durable_sequential_run_challenge(
            app_home=home,
            storage_provider=provider,
            expected_history=expected_history,
            challenge_id=exact.challenge_id,
        )
        if readback != written:
            raise ValueError("implicit challenge decision readback is inexact.")
        return SequentialRunImplicitChallengeDecisionReceipt(
            challenge=written,
            applied=applied,
        )
    except Exception:
        raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None


def invalidate_durable_sequential_run_challenge(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider | None = None,
    expected_history: CoreHistoryAdmission | None = None,
    expected: SequentialRunSupervisedChallenge,
    invalidation_code: SequentialRunSupervisedChallengeInvalidationCode,
    transitioned_at: str,
) -> SequentialRunSupervisedChallenge:
    """CAS one proven pre-lifecycle drift code and strictly read it back."""

    if storage_provider is None:
        return _run_owned_challenge_operation(
            invalidate_durable_sequential_run_challenge,
            app_home=app_home,
            expected_history=expected_history,
            expected=expected,
            invalidation_code=invalidation_code,
            transitioned_at=transitioned_at,
        )

    committed = False
    try:
        home = _app_home(app_home)
        provider = storage_provider
        exact = revalidate_sequential_run_supervised_challenge(expected)
        if exact.state not in {
            SequentialRunSupervisedChallengeState.PREPARED,
            SequentialRunSupervisedChallengeState.APPROVED,
        }:
            raise ValueError("challenge invalidation requires active state.")
        if type(invalidation_code) is not SequentialRunSupervisedChallengeInvalidationCode:
            raise ValueError("challenge invalidation code is inexact.")
        replacement = invalidate_sequential_run_challenge(
            exact,
            invalidation_code=invalidation_code,
            transitioned_at=transitioned_at,
        )
        with provider.session() as session:
            store = session.sequential_challenges
            with runtime_currentness_transaction(session) as scope:
                if expected_history is not None:
                    session.history.require_current(expected_history, scope=scope)
                current = store.get(exact.challenge_id)
                if current == exact:
                    written = store.compare_and_set(
                        scope=scope,
                        expected=exact,
                        replacement=replacement,
                    )
                elif current is None:
                    raise ValueError("initial Run challenge disappeared.")
                else:
                    written = current
                session.require_participants(scope)
            committed = True
    except TransactionOutcomeUnknownError:
        raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None
    except Exception:
        if committed:
            raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None
        raise SequentialRunInitialChallengePersistenceUnavailableError from None

    try:
        readback = read_durable_sequential_run_challenge(
            app_home=home,
            storage_provider=provider,
            expected_history=expected_history,
            challenge_id=exact.challenge_id,
        )
        if readback != written:
            raise ValueError("challenge invalidation readback is inexact.")
        return written
    except Exception:
        raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None


def _run_owned_challenge_operation(operation, *, app_home, readonly=False, **arguments):
    """Own the entire challenge transaction and its strict confirmation readback.

    Each write caller returns only a settled, exactly read-backed challenge
    result. Cleanup cannot turn that proof into a request to replay the write.
    This helper is private to those closed challenge operations.
    """
    try:
        selected = select_core_storage(_app_home(app_home))
    except Exception:
        raise SequentialRunInitialChallengePersistenceUnavailableError from None
    try:
        result = operation(
            app_home=app_home,
            storage_provider=selected.conversation_storage(),
            **arguments,
        )
    except BaseException as error:
        close_selected_storage(selected, error=error)
        raise
    try:
        selected.close()
    except Exception:
        if readonly:
            raise SequentialRunInitialChallengePersistenceUnavailableError from None
        report_storage_cleanup_failure()
    return result


def _transaction_utc_timestamp(session: ConversationStorageSession, scope: TransactionScope) -> str:
    return session.transaction_utc_timestamp(scope)


def _app_home(value: object) -> Path:
    if not isinstance(value, Path):
        raise TypeError("app_home must be a path.")
    return resolve_home(value)


def _require_canonical_timestamp(value: object) -> None:
    if type(value) is not str:
        raise ValueError("challenge transition time is invalid.")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise ValueError("challenge transition time is invalid.") from None
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise ValueError("challenge transition time is invalid.")


__all__ = (
    "SequentialRunCliChallengeDecisionReceipt",
    "SequentialRunInitialChallengePersistenceOutcomeUnknownError",
    "SequentialRunInitialChallengePersistenceUnavailableError",
    "SequentialRunImplicitChallengeDecisionReceipt",
    "SequentialRunWebChallengeDecisionReceipt",
    "access_durable_sequential_run_challenge",
    "apply_cli_sequential_run_challenge_decision",
    "apply_cli_sequential_run_challenge_decision_with_receipt",
    "apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt",
    "apply_verified_web_sequential_run_challenge_decision_with_receipt",
    "invalidate_durable_sequential_run_challenge",
    "prepare_durable_sequential_run_challenge",
    "read_durable_sequential_run_challenge",
)
