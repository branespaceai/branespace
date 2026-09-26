"""Private application persistence for ADR-123 initial Run consent."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.runs.sequential.preparation.session.challenge_initialization import (
    _transaction_utc_timestamp,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agents.challenges import (
    SQLiteSequentialRunChallengeStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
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
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    function_tool_challenge_schema,
)
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePreparationResult,
    SequentialRunChallengePreparationState,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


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
    challenge: SequentialRunSupervisedChallenge,
    now: str,
) -> SequentialRunChallengePreparationResult:
    """Persist one content-free prepared challenge and strictly read it back."""

    committed = False
    try:
        home = _app_home(app_home)
        _require_canonical_timestamp(now)
        exact = revalidate_sequential_run_supervised_challenge(challenge)
        if exact.state is not SequentialRunSupervisedChallengeState.PREPARED:
            raise ValueError("challenge preparation requires prepared state.")
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteSequentialRunChallengeStore(
                connection,
                transactions=transactions,
            )
            with runtime_currentness_transaction(transactions) as scope:
                result = store.prepare(
                    scope=scope,
                    challenge=exact,
                    now=_transaction_utc_timestamp(connection),
                )
                transactions.require_active_for_connection(
                    scope,
                    connection=connection,
                )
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
    challenge_id: str,
) -> SequentialRunSupervisedChallenge | None:
    """Read and revalidate one content-free challenge from a fresh connection."""

    try:
        home = _app_home(app_home)
        with closing(connect_existing_database(database_path(home))) as connection:
            challenge = SQLiteSequentialRunChallengeStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            ).get(challenge_id)
        if challenge is not None:
            revalidate_sequential_run_supervised_challenge(challenge)
        return challenge
    except Exception:
        raise SequentialRunInitialChallengePersistenceUnavailableError from None


def access_durable_sequential_run_challenge(
    *,
    app_home: Path,
    challenge_id: str,
    now: str,
) -> SequentialRunSupervisedChallenge | None:
    """Apply exact expiry-on-access and strictly confirm the resulting row."""

    committed = False
    try:
        home = _app_home(app_home)
        _require_canonical_timestamp(now)
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteSequentialRunChallengeStore(
                connection,
                transactions=transactions,
            )
            with runtime_currentness_transaction(transactions) as scope:
                accessed = store.access(
                    scope=scope,
                    challenge_id=challenge_id,
                    now=_transaction_utc_timestamp(connection),
                )
                transactions.require_active_for_connection(
                    scope,
                    connection=connection,
                )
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
    expected: SequentialRunSupervisedChallenge,
    prepare_result: SequentialRunPrepareResult,
    approval_phrase: str | None,
    transitioned_at: str,
) -> SequentialRunSupervisedChallenge:
    """Apply one verified CLI phrase result with CAS and strict readback."""

    return apply_cli_sequential_run_challenge_decision_with_receipt(
        app_home=app_home,
        expected=expected,
        prepare_result=prepare_result,
        approval_phrase=approval_phrase,
        transitioned_at=transitioned_at,
    ).challenge


def apply_cli_sequential_run_challenge_decision_with_receipt(
    *,
    app_home: Path,
    expected: SequentialRunSupervisedChallenge,
    prepare_result: SequentialRunPrepareResult,
    approval_phrase: str | None,
    transitioned_at: str,
) -> SequentialRunCliChallengeDecisionReceipt:
    """Apply one CLI decision and prove whether this caller won the CAS."""

    committed = False
    try:
        home = _app_home(app_home)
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
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteSequentialRunChallengeStore(
                connection,
                transactions=transactions,
            )
            with runtime_currentness_transaction(transactions) as scope:
                transaction_now = _transaction_utc_timestamp(connection)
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
                transactions.require_active_for_connection(
                    scope,
                    connection=connection,
                )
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
    expected: SequentialRunSupervisedChallenge,
    prepare_result: SequentialRunPrepareResult,
    decision: SequentialRunApprovalDecisionValue,
    transitioned_at: str,
) -> SequentialRunWebChallengeDecisionReceipt:
    """Apply only the nonce-consuming CAS after exact Web proof verification."""

    committed = False
    try:
        home = _app_home(app_home)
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
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteSequentialRunChallengeStore(
                connection,
                transactions=transactions,
            )
            with runtime_currentness_transaction(transactions) as scope:
                transaction_now = _transaction_utc_timestamp(connection)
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
                transactions.require_active_for_connection(
                    scope,
                    connection=connection,
                )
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
    expected: SequentialRunSupervisedChallenge,
    prepare_result: SequentialRunPrepareResult,
    authority_revalidator: Callable[[object], None],
    _remote_turn=None,
) -> SequentialRunImplicitChallengeDecisionReceipt:
    """CAS outer approval while a caller revalidates its durable selection."""

    committed = False
    try:
        home = _app_home(app_home)
        exact = revalidate_sequential_run_supervised_challenge(expected)
        if exact.state is not SequentialRunSupervisedChallengeState.PREPARED:
            raise ValueError("implicit decision requires prepared state.")
        validate_sequential_run_challenge_prepare_result(
            exact,
            prepare_result=prepare_result,
        )
        if not callable(authority_revalidator):
            raise TypeError("implicit challenge authority revalidator is unavailable.")
        from branespace.app.services.governance.remote_channels.run import _RemoteTurnAuthority
        from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_states import (
            approve_remote_run_challenge_without_effect_delegation,
        )

        remote = exact.payload["command_origin"] == "remote.channel"
        if remote:
            if (
                type(_remote_turn) is not _RemoteTurnAuthority
                or _remote_turn.context != exact.payload.get("remote_channel")
                or _remote_turn.home != home
            ):
                raise ValueError("remote initial authority is unavailable.")
        elif _remote_turn is not None:
            raise ValueError("local initial authority cannot be remote.")
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteSequentialRunChallengeStore(
                connection,
                transactions=transactions,
            )
            with runtime_currentness_transaction(transactions) as scope:
                if remote:
                    _remote_turn.require_in_connection(connection)
                authority_revalidator(connection)
                transaction_now = _transaction_utc_timestamp(connection)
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
                transactions.require_active_for_connection(scope, connection=connection)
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
    expected: SequentialRunSupervisedChallenge,
    invalidation_code: SequentialRunSupervisedChallengeInvalidationCode,
    transitioned_at: str,
) -> SequentialRunSupervisedChallenge:
    """CAS one proven pre-lifecycle drift code and strictly read it back."""

    committed = False
    try:
        home = _app_home(app_home)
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
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteSequentialRunChallengeStore(
                connection,
                transactions=transactions,
            )
            with runtime_currentness_transaction(transactions) as scope:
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
                transactions.require_active_for_connection(
                    scope,
                    connection=connection,
                )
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
            challenge_id=exact.challenge_id,
        )
        if readback != written:
            raise ValueError("challenge invalidation readback is inexact.")
        return written
    except Exception:
        raise SequentialRunInitialChallengePersistenceOutcomeUnknownError from None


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
