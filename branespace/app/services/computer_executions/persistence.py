from __future__ import annotations

import hmac
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Never

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    validate_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.computer_execution_facts import (
    COMPUTER_EXECUTION_EVENT_SOURCE,
    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
    ComputerExecutionIntentFact,
    ComputerExecutionTerminalFact,
    build_computer_execution_intent_fact,
    build_computer_execution_terminal_fact,
)
from branespace.kernel.domain.computer_execution_supervision import (
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    ComputerExecutionOperationInspection,
    ComputerExecutionOperationRecord,
    ComputerExecutionOperationState,
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
    approve_computer_supervised_challenge,
    computer_execution_http_idempotency_request_digest,
    consume_computer_supervised_challenge,
    create_intent_computer_execution_operation,
    invalidate_computer_supervised_challenge,
    revalidate_computer_supervised_challenge,
    seal_computer_supervised_authority,
    terminalize_computer_execution_operation,
)
from branespace.kernel.domain.computer_resource_bindings import (
    ComputerExecutionBinding,
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    revalidate_computer_execution_binding,
    revalidate_computer_execution_direct_policy,
    revalidate_computer_execution_limits,
)
from branespace.kernel.domain.computer_resources import ComputerExecutionResponse
from branespace.kernel.domain.events import Event
from branespace.kernel.ports.computer_executions import (
    ComputerChallengePreparationResult,
    ComputerChallengePreparationState,
    ComputerExecutionCompareAndSetError,
)
from branespace.kernel.ports.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
)

PERSISTENCE_UNAVAILABLE_REASON = "computer execution persistence is unavailable."
PERSISTENCE_OUTCOME_UNKNOWN_REASON = "computer execution persistence outcome is unknown."

_DRIFT_INVALIDATION_CODES = frozenset(
    {
        ComputerSupervisedChallengeInvalidationCode.GENERATION_CHANGED,
        ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED,
        ComputerSupervisedChallengeInvalidationCode.POLICY_CHANGED,
        ComputerSupervisedChallengeInvalidationCode.LIMITS_CHANGED,
    }
)


class ComputerExecutionPersistenceUnavailableError(RuntimeError):
    """A fixed, non-echoing persistence rejection with a proven safe rollback."""

    def __init__(self) -> None:
        super().__init__(PERSISTENCE_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<ComputerExecutionPersistenceUnavailableError>"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionQuarantineHint:
    operation_id: str
    physical_resource_lock_id: str

    def __repr__(self) -> str:
        return "<Computer execution quarantine hint>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


class ComputerExecutionPersistenceOutcomeUnknownError(RuntimeError):
    """A commit, rollback, or fresh-readback result that cannot be trusted."""

    __slots__ = ("quarantine_hint",)

    def __init__(
        self,
        *,
        quarantine_hint: ComputerExecutionQuarantineHint | None,
    ) -> None:
        if (
            quarantine_hint is not None
            and type(quarantine_hint) is not ComputerExecutionQuarantineHint
        ):
            raise TypeError("quarantine_hint is invalid.")
        self.quarantine_hint = quarantine_hint
        super().__init__(PERSISTENCE_OUTCOME_UNKNOWN_REASON)

    def __repr__(self) -> str:
        return "<ComputerExecutionPersistenceOutcomeUnknownError>"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerChallengePreparationReceipt:
    challenge: ComputerSupervisedChallenge

    def __post_init__(self) -> None:
        exact = revalidate_computer_supervised_challenge(self.challenge)
        if exact.state is not ComputerSupervisedChallengeState.PREPARED:
            raise TypeError("challenge preparation receipt is invalid.")

    def __repr__(self) -> str:
        return "<Computer challenge preparation receipt>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer challenge persistence capsules are process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerChallengePreparationPersistenceResult:
    state: ComputerChallengePreparationState
    receipt: ComputerChallengePreparationReceipt | None

    def __post_init__(self) -> None:
        if type(self.state) is not ComputerChallengePreparationState:
            raise TypeError("challenge preparation persistence state is invalid.")
        if self.state is ComputerChallengePreparationState.PREPARED:
            if type(self.receipt) is not ComputerChallengePreparationReceipt:
                raise TypeError("prepared challenge state requires one receipt.")
        elif self.receipt is not None:
            raise TypeError("non-prepared challenge state cannot carry a receipt.")

    def __repr__(self) -> str:
        return f"<Computer challenge preparation persistence state={self.state.value!r}>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer challenge persistence capsules are process-local.")


class ComputerChallengePresenterDecisionState(StrEnum):
    APPROVED = "approved"
    PRESENTER_DENIED = "presenter_denied"
    EXPIRED = "expired"
    MISSING = "missing"
    NOT_PREPARED = "not_prepared"
    CAS_LOST = "cas_lost"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerChallengePresenterDecisionReceipt:
    challenge: ComputerSupervisedChallenge

    def __post_init__(self) -> None:
        exact = revalidate_computer_supervised_challenge(self.challenge)
        if exact.state is ComputerSupervisedChallengeState.APPROVED:
            return
        if exact.state is ComputerSupervisedChallengeState.EXPIRED:
            return
        if (
            exact.state is ComputerSupervisedChallengeState.INVALIDATED
            and exact.invalidation_code
            is ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED
        ):
            return
        raise TypeError("computer challenge presenter-decision receipt is invalid.")

    def __repr__(self) -> str:
        return "<Computer challenge presenter-decision receipt>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer challenge persistence capsules are process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerChallengePresenterDecisionResult:
    state: ComputerChallengePresenterDecisionState
    receipt: ComputerChallengePresenterDecisionReceipt | None

    def __post_init__(self) -> None:
        if type(self.state) is not ComputerChallengePresenterDecisionState:
            raise TypeError("computer challenge presenter-decision state is invalid.")
        receipt_states = {
            ComputerChallengePresenterDecisionState.APPROVED: (
                ComputerSupervisedChallengeState.APPROVED,
                None,
            ),
            ComputerChallengePresenterDecisionState.PRESENTER_DENIED: (
                ComputerSupervisedChallengeState.INVALIDATED,
                ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
            ),
            ComputerChallengePresenterDecisionState.EXPIRED: (
                ComputerSupervisedChallengeState.EXPIRED,
                ComputerSupervisedChallengeInvalidationCode.EXPIRED,
            ),
        }
        expected = receipt_states.get(self.state)
        if expected is None:
            if self.receipt is not None:
                raise TypeError("unapplied presenter-decision state cannot carry a receipt.")
            return
        if type(self.receipt) is not ComputerChallengePresenterDecisionReceipt:
            raise TypeError("applied presenter-decision state requires one receipt.")
        if (
            self.receipt.challenge.state is not expected[0]
            or self.receipt.challenge.invalidation_code is not expected[1]
        ):
            raise TypeError("presenter-decision receipt does not match its persistence state.")

    def __repr__(self) -> str:
        return f"<Computer challenge presenter-decision state={self.state.value!r}>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer challenge persistence capsules are process-local.")


class ComputerExecutionDuplicateClassification(StrEnum):
    ABSENT = "absent"
    CONFLICT = "conflict"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionHttpIdempotency:
    scope: CommandIdempotencyScope
    idempotency_key: str
    request_digest: str
    now: str
    expires_at: str

    def __post_init__(self) -> None:
        if type(self.scope) is not CommandIdempotencyScope:
            raise TypeError("HTTP idempotency scope is invalid.")
        for field_name in (
            "command_name",
            "command_origin",
            "authority_scope",
        ):
            if type(getattr(self.scope, field_name)) is not str:
                raise TypeError("HTTP idempotency scope is invalid.")
        for field_name in (
            "profile_namespace",
            "caller_plugin_id",
            "capability_name",
            "requested_provider_id",
        ):
            value = getattr(self.scope, field_name)
            if value is not None and type(value) is not str:
                raise TypeError("HTTP idempotency scope is invalid.")
        for field_name in ("idempotency_key", "request_digest", "now", "expires_at"):
            if type(getattr(self, field_name)) is not str:
                raise TypeError("HTTP idempotency input is invalid.")
        scope = CommandIdempotencyScope(
            command_name=self.scope.command_name,
            command_origin=self.scope.command_origin,
            authority_scope=self.scope.authority_scope,
            profile_namespace=self.scope.profile_namespace,
            caller_plugin_id=self.scope.caller_plugin_id,
            capability_name=self.scope.capability_name,
            requested_provider_id=self.scope.requested_provider_id,
        )
        idempotency_key = validate_idempotency_key(self.idempotency_key)
        request_digest = validate_digest(self.request_digest)
        now, now_value = _canonical_timestamp("now", self.now)
        expires_at, expires_at_value = _canonical_timestamp(
            "expires_at",
            self.expires_at,
        )
        if expires_at_value <= now_value:
            raise ValueError("HTTP idempotency expiry must be later than now.")
        object.__setattr__(self, "scope", scope)
        object.__setattr__(self, "idempotency_key", idempotency_key)
        object.__setattr__(self, "request_digest", request_digest)
        object.__setattr__(self, "now", now)
        object.__setattr__(self, "expires_at", expires_at)

    def __repr__(self) -> str:
        return "<Computer execution HTTP idempotency input redacted>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionDuplicateClassificationResult:
    classification: ComputerExecutionDuplicateClassification
    record: CommandIdempotencyRecord | None
    inspection: ComputerExecutionOperationInspection | None

    def __post_init__(self) -> None:
        if type(self.classification) is not ComputerExecutionDuplicateClassification:
            raise TypeError("duplicate classification is invalid.")
        if self.classification is ComputerExecutionDuplicateClassification.ABSENT:
            if self.record is not None or self.inspection is not None:
                raise TypeError("an absent classification cannot carry durable evidence.")
        elif self.classification is ComputerExecutionDuplicateClassification.CONFLICT:
            if type(self.record) is not CommandIdempotencyRecord or self.inspection is not None:
                raise TypeError("a conflict requires only its existing idempotency record.")
        elif (
            type(self.record) is not CommandIdempotencyRecord
            or type(self.inspection) is not ComputerExecutionOperationInspection
        ):
            raise TypeError("a duplicate requires exact durable operation evidence.")

    def __repr__(self) -> str:
        return f"<Computer execution duplicate classification state={self.classification.value!r}>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


class ComputerExecutionT1PersistenceState(StrEnum):
    WRITTEN = "written"
    EXPIRED = "expired"
    DUPLICATE_IN_PROGRESS = "duplicate_in_progress"
    DUPLICATE_COMPLETED = "duplicate_completed"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionT1WriteReceipt:
    challenge: ComputerSupervisedChallenge
    authority: ComputerSupervisedAuthority
    intent_fact: ComputerExecutionIntentFact
    intent_event: Event
    operation: ComputerExecutionOperationRecord
    idempotency_reservation: CommandIdempotencyRecord | None

    def __repr__(self) -> str:
        return "<Computer execution T1 write receipt>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionT1PersistenceResult:
    state: ComputerExecutionT1PersistenceState
    receipt: ComputerExecutionT1WriteReceipt | None
    idempotency_record: CommandIdempotencyRecord | None

    def __post_init__(self) -> None:
        if type(self.state) is not ComputerExecutionT1PersistenceState:
            raise TypeError("T1 persistence state is invalid.")
        if self.state is ComputerExecutionT1PersistenceState.WRITTEN:
            if type(self.receipt) is not ComputerExecutionT1WriteReceipt:
                raise TypeError("written T1 state requires one write receipt.")
            if self.idempotency_record is not None:
                raise TypeError("written T1 state cannot carry duplicate evidence.")
        elif self.state is ComputerExecutionT1PersistenceState.EXPIRED:
            if self.receipt is not None or self.idempotency_record is not None:
                raise TypeError("expired T1 state cannot carry write or duplicate evidence.")
        elif (
            self.receipt is not None
            or type(self.idempotency_record) is not CommandIdempotencyRecord
        ):
            raise TypeError("non-written T1 state requires existing idempotency evidence.")

    def __repr__(self) -> str:
        return f"<Computer execution T1 persistence state={self.state.value!r}>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionT1Confirmation:
    receipt: ComputerExecutionT1WriteReceipt
    inspection: ComputerExecutionOperationInspection

    def __repr__(self) -> str:
        return "<Computer execution T1 confirmation>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionT2WriteReceipt:
    t1: ComputerExecutionT1Confirmation
    terminal_fact: ComputerExecutionTerminalFact
    terminal_event: Event
    operation: ComputerExecutionOperationRecord
    completed_idempotency: CommandIdempotencyRecord | None

    def __repr__(self) -> str:
        return "<Computer execution T2 write receipt>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionT2Confirmation:
    receipt: ComputerExecutionT2WriteReceipt
    inspection: ComputerExecutionOperationInspection

    def __repr__(self) -> str:
        return "<Computer execution T2 confirmation>"

    def __reduce_ex__(self, protocol: int) -> Never:
        del protocol
        raise TypeError("computer execution persistence capsules are process-local.")


class _IdempotencyNotReserved(RuntimeError):
    pass


class _ChallengeExpiredDuringT1(RuntimeError):
    pass


class _ChallengeNotApprovedDuringT1(RuntimeError):
    pass


def prepare_durable_challenge(
    *,
    app_home: Path,
    challenge: ComputerSupervisedChallenge,
    now: str,
) -> ComputerChallengePreparationPersistenceResult:
    """Persist and freshly confirm one metadata-only prepared challenge."""

    transaction_committed = False
    rollback_scope: TransactionScope | None = None
    try:
        home = _app_home(app_home)
        exact = revalidate_computer_supervised_challenge(challenge)
        if exact.state is not ComputerSupervisedChallengeState.PREPARED:
            raise ValueError("challenge preparation requires a prepared challenge.")
        exact_now, _ = _canonical_timestamp("now", now)
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteComputerExecutionStore(connection, transactions=transactions)
            try:
                with transactions.transaction() as scope:
                    rollback_scope = scope
                    transactions.require_active_for_connection(
                        scope,
                        connection=connection,
                    )
                    prepared = store.prepare_challenge(
                        scope=scope,
                        challenge=exact,
                        now=exact_now,
                    )
                    if type(prepared) is not ComputerChallengePreparationResult:
                        raise TypeError("challenge preparation result is invalid.")
                    if prepared.state is ComputerChallengePreparationState.PREPARED:
                        if prepared.challenge != exact:
                            raise ValueError("prepared challenge transaction result did not match.")
                    elif prepared.challenge is not None:
                        raise ValueError("non-prepared challenge transaction result was not empty.")
                    transactions.require_active_for_connection(
                        scope,
                        connection=connection,
                    )
                transaction_committed = True
            except TransactionOutcomeUnknownError:
                raise ComputerExecutionPersistenceOutcomeUnknownError(
                    quarantine_hint=None,
                ) from None
            except Exception:
                try:
                    transactions.require_rolled_back(rollback_scope)
                except Exception:
                    raise ComputerExecutionPersistenceOutcomeUnknownError(
                        quarantine_hint=None,
                    ) from None
                raise ComputerExecutionPersistenceUnavailableError from None
    except (
        ComputerExecutionPersistenceOutcomeUnknownError,
        ComputerExecutionPersistenceUnavailableError,
    ):
        raise
    except TransactionOutcomeUnknownError:
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=None,
        ) from None
    except Exception:
        if transaction_committed:
            raise ComputerExecutionPersistenceOutcomeUnknownError(
                quarantine_hint=None,
            ) from None
        raise ComputerExecutionPersistenceUnavailableError from None

    try:
        readback = read_durable_challenge(
            app_home=home,
            challenge_id=exact.challenge_id,
        )
        if prepared.state is ComputerChallengePreparationState.PREPARED:
            if readback != exact:
                raise ValueError("prepared challenge fresh readback did not match.")
            receipt = ComputerChallengePreparationReceipt(challenge=readback)
        else:
            if readback is not None:
                raise ValueError("denied challenge preparation unexpectedly became durable.")
            receipt = None
        return ComputerChallengePreparationPersistenceResult(
            state=prepared.state,
            receipt=receipt,
        )
    except Exception:
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=None,
        ) from None


def apply_presenter_decision(
    *,
    app_home: Path,
    expected: ComputerSupervisedChallenge,
    presenter_approved: bool,
    transitioned_at: str,
) -> ComputerChallengePresenterDecisionResult:
    """Apply one already-authenticated local presenter decision."""

    transaction_committed = False
    rollback_scope: TransactionScope | None = None
    exact_confirmation_required = True
    try:
        home = _app_home(app_home)
        exact = revalidate_computer_supervised_challenge(expected)
        if exact.state is not ComputerSupervisedChallengeState.PREPARED:
            raise ValueError("presenter decision requires a prepared challenge.")
        if type(presenter_approved) is not bool:
            raise TypeError("presenter_approved must be an exact Boolean.")
        exact_transitioned_at, _ = _canonical_timestamp(
            "transitioned_at",
            transitioned_at,
        )
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteComputerExecutionStore(connection, transactions=transactions)
            try:
                with transactions.transaction() as scope:
                    rollback_scope = scope
                    transactions.require_active_for_connection(
                        scope,
                        connection=connection,
                    )
                    accessed = store.access_challenge(
                        scope=scope,
                        challenge_id=exact.challenge_id,
                        now=exact_transitioned_at,
                    )
                    if accessed is None:
                        decision_state = ComputerChallengePresenterDecisionState.MISSING
                        confirmation = None
                    elif accessed.state is ComputerSupervisedChallengeState.EXPIRED:
                        decision_state = ComputerChallengePresenterDecisionState.EXPIRED
                        confirmation = accessed
                    elif accessed.state is not ComputerSupervisedChallengeState.PREPARED:
                        decision_state = ComputerChallengePresenterDecisionState.NOT_PREPARED
                        confirmation = accessed
                    elif accessed != exact:
                        decision_state = ComputerChallengePresenterDecisionState.CAS_LOST
                        confirmation = accessed
                    else:
                        if presenter_approved:
                            replacement = approve_computer_supervised_challenge(
                                exact,
                                transitioned_at=exact_transitioned_at,
                            )
                            decision_state = ComputerChallengePresenterDecisionState.APPROVED
                        else:
                            replacement = invalidate_computer_supervised_challenge(
                                exact,
                                transitioned_at=exact_transitioned_at,
                                invalidation_code=(
                                    ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED
                                ),
                            )
                            decision_state = (
                                ComputerChallengePresenterDecisionState.PRESENTER_DENIED
                            )
                        confirmation = store.compare_and_set_challenge(
                            scope=scope,
                            expected=exact,
                            replacement=replacement,
                        )
                        if confirmation != replacement:
                            raise ValueError("presenter-decision transaction result did not match.")
                    transactions.require_active_for_connection(
                        scope,
                        connection=connection,
                    )
                transaction_committed = True
            except ComputerExecutionCompareAndSetError:
                try:
                    transactions.require_rolled_back(rollback_scope)
                except Exception:
                    raise ComputerExecutionPersistenceOutcomeUnknownError(
                        quarantine_hint=None,
                    ) from None
                decision_state = ComputerChallengePresenterDecisionState.CAS_LOST
                confirmation = None
                exact_confirmation_required = False
            except TransactionOutcomeUnknownError:
                raise ComputerExecutionPersistenceOutcomeUnknownError(
                    quarantine_hint=None,
                ) from None
            except Exception:
                try:
                    transactions.require_rolled_back(rollback_scope)
                except Exception:
                    raise ComputerExecutionPersistenceOutcomeUnknownError(
                        quarantine_hint=None,
                    ) from None
                raise ComputerExecutionPersistenceUnavailableError from None
    except (
        ComputerExecutionPersistenceOutcomeUnknownError,
        ComputerExecutionPersistenceUnavailableError,
    ):
        raise
    except TransactionOutcomeUnknownError:
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=None,
        ) from None
    except Exception:
        if transaction_committed:
            raise ComputerExecutionPersistenceOutcomeUnknownError(
                quarantine_hint=None,
            ) from None
        raise ComputerExecutionPersistenceUnavailableError from None

    try:
        readback = read_durable_challenge(
            app_home=home,
            challenge_id=exact.challenge_id,
        )
        if exact_confirmation_required and readback != confirmation:
            raise ValueError("presenter-decision fresh readback did not match.")
        if decision_state is ComputerChallengePresenterDecisionState.CAS_LOST and readback is None:
            raise ValueError("presenter-decision CAS loss lacked durable state.")
        if decision_state in {
            ComputerChallengePresenterDecisionState.APPROVED,
            ComputerChallengePresenterDecisionState.PRESENTER_DENIED,
            ComputerChallengePresenterDecisionState.EXPIRED,
        }:
            if readback is None:
                raise ValueError("presenter-decision confirmation is missing.")
            receipt = ComputerChallengePresenterDecisionReceipt(challenge=readback)
        else:
            receipt = None
        return ComputerChallengePresenterDecisionResult(
            state=decision_state,
            receipt=receipt,
        )
    except Exception:
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=None,
        ) from None


def read_durable_challenge(
    *,
    app_home: Path,
    challenge_id: str,
) -> ComputerSupervisedChallenge | None:
    try:
        home = _app_home(app_home)
        with closing(connect_existing_database(database_path(home))) as connection:
            challenge = SQLiteComputerExecutionStore(
                connection,
                transactions=SQLiteUnitOfWork(connection),
            ).get_challenge(challenge_id)
        if challenge is not None:
            revalidate_computer_supervised_challenge(challenge)
        return challenge
    except Exception:
        raise ComputerExecutionPersistenceUnavailableError from None


def access_durable_challenge(
    *,
    app_home: Path,
    challenge_id: str,
    now: str,
) -> ComputerSupervisedChallenge | None:
    write_committed = False
    try:
        home = _app_home(app_home)
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteComputerExecutionStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                transactions.require_active_for_connection(scope, connection=connection)
                accessed = store.access_challenge(
                    scope=scope,
                    challenge_id=challenge_id,
                    now=now,
                )
                transactions.require_active_for_connection(scope, connection=connection)
            write_committed = True
    except TransactionOutcomeUnknownError:
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=None,
        ) from None
    except Exception:
        if write_committed:
            raise ComputerExecutionPersistenceOutcomeUnknownError(
                quarantine_hint=None,
            ) from None
        raise ComputerExecutionPersistenceUnavailableError from None
    try:
        readback = read_durable_challenge(app_home=home, challenge_id=challenge_id)
        if readback != accessed:
            raise ValueError("challenge fresh readback did not match.")
    except Exception:
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=None,
        ) from None
    return readback


def invalidate_approved_challenge(
    *,
    app_home: Path,
    expected: ComputerSupervisedChallenge,
    transitioned_at: str,
    invalidation_code: ComputerSupervisedChallengeInvalidationCode,
) -> ComputerSupervisedChallenge:
    write_committed = False
    try:
        home = _app_home(app_home)
        exact = revalidate_computer_supervised_challenge(expected)
        if (
            exact.state is not ComputerSupervisedChallengeState.APPROVED
            or invalidation_code not in _DRIFT_INVALIDATION_CODES
        ):
            raise ValueError("approved challenge invalidation is not admitted.")
        replacement = invalidate_computer_supervised_challenge(
            exact,
            transitioned_at=transitioned_at,
            invalidation_code=invalidation_code,
        )
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteComputerExecutionStore(connection, transactions=transactions)
            with transactions.transaction() as scope:
                transactions.require_active_for_connection(scope, connection=connection)
                written = store.compare_and_set_challenge(
                    scope=scope,
                    expected=exact,
                    replacement=replacement,
                )
                transactions.require_active_for_connection(scope, connection=connection)
            write_committed = True
    except TransactionOutcomeUnknownError:
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=None,
        ) from None
    except Exception:
        if write_committed:
            raise ComputerExecutionPersistenceOutcomeUnknownError(
                quarantine_hint=None,
            ) from None
        raise ComputerExecutionPersistenceUnavailableError from None
    try:
        readback = read_durable_challenge(
            app_home=home,
            challenge_id=written.challenge_id,
        )
        if readback != written:
            raise ValueError("challenge fresh readback did not match.")
    except Exception:
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=None,
        ) from None
    return written


def classify_http_duplicate(
    *,
    app_home: Path,
    challenge: ComputerSupervisedChallenge,
    idempotency: ComputerExecutionHttpIdempotency,
) -> ComputerExecutionDuplicateClassificationResult:
    try:
        home = _app_home(app_home)
        exact_challenge = revalidate_computer_supervised_challenge(challenge)
        _require_http_idempotency(
            challenge=exact_challenge,
            idempotency=idempotency,
        )
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            registry = SQLiteCommandIdempotencyRegistry(connection)
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=transactions,
            )
            events = SQLiteEventStore(connection)
            with transactions.transaction() as scope:
                transactions.require_active_for_connection(scope, connection=connection)
                record = registry.get(
                    scope=idempotency.scope,
                    idempotency_key=idempotency.idempotency_key,
                )
                if record is None or record.expires_at <= idempotency.now:
                    result = ComputerExecutionDuplicateClassificationResult(
                        classification=ComputerExecutionDuplicateClassification.ABSENT,
                        record=None,
                        inspection=None,
                    )
                elif not hmac.compare_digest(
                    record.request_digest,
                    idempotency.request_digest,
                ):
                    result = ComputerExecutionDuplicateClassificationResult(
                        classification=ComputerExecutionDuplicateClassification.CONFLICT,
                        record=record,
                        inspection=None,
                    )
                else:
                    if record.invocation_id is None:
                        raise ValueError("matching idempotency lacks its operation link.")
                    inspection = store.inspect_operation(record.invocation_id)
                    if inspection is None:
                        raise ValueError("matching idempotency lacks its operation.")
                    _require_duplicate_links(
                        challenge=exact_challenge,
                        record=record,
                        inspection=inspection,
                        events=events,
                    )
                    classification = (
                        ComputerExecutionDuplicateClassification.IN_PROGRESS
                        if record.state is CommandIdempotencyRecordState.IN_PROGRESS
                        else ComputerExecutionDuplicateClassification.COMPLETED
                    )
                    result = ComputerExecutionDuplicateClassificationResult(
                        classification=classification,
                        record=record,
                        inspection=inspection,
                    )
                transactions.require_active_for_connection(scope, connection=connection)
            return result
    except ComputerExecutionPersistenceUnavailableError:
        raise
    except Exception:
        raise ComputerExecutionPersistenceUnavailableError from None


def persist_t1(
    *,
    app_home: Path,
    approved_challenge: ComputerSupervisedChallenge,
    authority_id: str,
    operation_id: str,
    binding: ComputerExecutionBinding,
    policy: ComputerExecutionDirectPolicy,
    limits: ComputerExecutionLimits,
    recorded_at: str,
    http_idempotency: ComputerExecutionHttpIdempotency | None,
) -> ComputerExecutionT1PersistenceResult:
    hint: ComputerExecutionQuarantineHint | None = None
    scope_for_rollback: TransactionScope | None = None
    transactions: SQLiteUnitOfWork | None = None
    duplicate_requires_classification = False
    expired_during_t1 = False
    write_committed = False
    try:
        (
            home,
            challenge,
            exact_binding,
            exact_policy,
            exact_limits,
            exact_http,
        ) = _t1_values(
            app_home=app_home,
            approved_challenge=approved_challenge,
            binding=binding,
            policy=policy,
            limits=limits,
            http_idempotency=http_idempotency,
        )
        if exact_http is not None and exact_http.now != recorded_at:
            raise ValueError("HTTP idempotency time must match T1 time.")
        hint = ComputerExecutionQuarantineHint(
            operation_id=operation_id,
            physical_resource_lock_id=exact_binding.physical_resource_lock_id,
        )
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteComputerExecutionStore(connection, transactions=transactions)
            events = SQLiteEventStore(connection)
            registry = SQLiteCommandIdempotencyRegistry(connection)
            try:
                with transactions.transaction() as scope:
                    scope_for_rollback = scope
                    transactions.require_active_for_connection(scope, connection=connection)
                    reservation: CommandIdempotencyRecord | None = None
                    if exact_http is not None:
                        reservation_result = registry.reserve(
                            scope=exact_http.scope,
                            idempotency_key=exact_http.idempotency_key,
                            request_digest=exact_http.request_digest,
                            selected_provider_id=None,
                            invocation_id=operation_id,
                            now=exact_http.now,
                            expires_at=exact_http.expires_at,
                        )
                        if (
                            reservation_result.state
                            is not CommandIdempotencyReservationState.RESERVED
                        ):
                            raise _IdempotencyNotReserved
                        reservation = reservation_result.record
                    transactions.require_active_for_connection(scope, connection=connection)
                    accessed = store.access_challenge(
                        scope=scope,
                        challenge_id=challenge.challenge_id,
                        now=recorded_at,
                    )
                    if (
                        accessed is not None
                        and accessed.state is ComputerSupervisedChallengeState.EXPIRED
                    ):
                        raise _ChallengeExpiredDuringT1
                    if (
                        accessed is None
                        or accessed != challenge
                        or accessed.state is not ComputerSupervisedChallengeState.APPROVED
                    ):
                        raise _ChallengeNotApprovedDuringT1
                    consumed = consume_computer_supervised_challenge(
                        accessed,
                        transitioned_at=recorded_at,
                        authority_id=authority_id,
                        operation_id=operation_id,
                    )
                    authority = seal_computer_supervised_authority(consumed)
                    intent_fact = build_computer_execution_intent_fact(
                        challenge=consumed,
                        authority=authority,
                        binding=exact_binding,
                        policy=exact_policy,
                        limits=exact_limits,
                        http_idempotency_request_digest=(
                            None if exact_http is None else exact_http.request_digest
                        ),
                        recorded_at=recorded_at,
                    )
                    store.compare_and_set_challenge(
                        scope=scope,
                        expected=accessed,
                        replacement=consumed,
                    )
                    persisted_authority = store.create_authority(
                        scope=scope,
                        authority=authority,
                    )
                    transactions.require_active_for_connection(scope, connection=connection)
                    intent_event = events.append(
                        event_type=COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
                        actor_id=intent_fact.actor_id,
                        source=COMPUTER_EXECUTION_EVENT_SOURCE,
                        payload=intent_fact.payload,
                    )
                    operation = create_intent_computer_execution_operation(
                        challenge=consumed,
                        authority=persisted_authority,
                        intent_event_id=intent_event.id,
                        http_idempotency_request_digest=(
                            None if exact_http is None else exact_http.request_digest
                        ),
                        recorded_at=recorded_at,
                    )
                    persisted_operation = store.create_intent_operation(
                        scope=scope,
                        operation=operation,
                    )
                    receipt = ComputerExecutionT1WriteReceipt(
                        challenge=consumed,
                        authority=persisted_authority,
                        intent_fact=intent_fact,
                        intent_event=intent_event,
                        operation=persisted_operation,
                        idempotency_reservation=reservation,
                    )
                    result = ComputerExecutionT1PersistenceResult(
                        state=ComputerExecutionT1PersistenceState.WRITTEN,
                        receipt=receipt,
                        idempotency_record=None,
                    )
                    transactions.require_active_for_connection(scope, connection=connection)
                write_committed = True
            except _IdempotencyNotReserved:
                try:
                    transactions.require_rolled_back(scope_for_rollback)
                except Exception:
                    raise ComputerExecutionPersistenceOutcomeUnknownError(
                        quarantine_hint=hint,
                    ) from None
                duplicate_requires_classification = True
            except _ChallengeExpiredDuringT1:
                try:
                    transactions.require_rolled_back(scope_for_rollback)
                except Exception:
                    raise ComputerExecutionPersistenceOutcomeUnknownError(
                        quarantine_hint=hint,
                    ) from None
                expired_during_t1 = True
            except _ChallengeNotApprovedDuringT1:
                try:
                    transactions.require_rolled_back(scope_for_rollback)
                except Exception:
                    raise ComputerExecutionPersistenceOutcomeUnknownError(
                        quarantine_hint=hint,
                    ) from None
                raise ComputerExecutionPersistenceUnavailableError from None
        if duplicate_requires_classification:
            if exact_http is None:
                raise ComputerExecutionPersistenceUnavailableError from None
            classification = classify_http_duplicate(
                app_home=home,
                challenge=challenge,
                idempotency=exact_http,
            )
            return _t1_duplicate_result(classification)
        if expired_during_t1:
            expired = access_durable_challenge(
                app_home=home,
                challenge_id=challenge.challenge_id,
                now=recorded_at,
            )
            if expired is None or expired.state is not ComputerSupervisedChallengeState.EXPIRED:
                raise ComputerExecutionPersistenceUnavailableError from None
            return ComputerExecutionT1PersistenceResult(
                state=ComputerExecutionT1PersistenceState.EXPIRED,
                receipt=None,
                idempotency_record=None,
            )
        return result
    except ComputerExecutionPersistenceOutcomeUnknownError:
        raise
    except TransactionOutcomeUnknownError:
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=hint,
        ) from None
    except Exception:
        if write_committed:
            raise ComputerExecutionPersistenceOutcomeUnknownError(
                quarantine_hint=hint,
            ) from None
        raise ComputerExecutionPersistenceUnavailableError from None


def confirm_t1(
    *,
    app_home: Path,
    receipt: ComputerExecutionT1WriteReceipt,
) -> ComputerExecutionT1Confirmation:
    hint = _hint_from_receipt(receipt)
    try:
        home = _app_home(app_home)
        if type(receipt) is not ComputerExecutionT1WriteReceipt:
            raise TypeError("T1 receipt is invalid.")
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=transactions,
            )
            with transactions.transaction() as scope:
                transactions.require_active_for_connection(scope, connection=connection)
                challenge = store.get_challenge(receipt.challenge.challenge_id)
                authority = store.get_authority(receipt.authority.authority_id)
                inspection = store.inspect_operation(receipt.operation.operation_id)
                intent_event = SQLiteEventStore(connection).get_event(receipt.intent_event.id)
                idempotency_record = _read_receipt_idempotency(
                    connection=connection,
                    receipt=receipt,
                )
                transactions.require_active_for_connection(scope, connection=connection)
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
        ):
            raise ValueError("T1 fresh readback did not match.")
        return ComputerExecutionT1Confirmation(
            receipt=receipt,
            inspection=inspection,
        )
    except Exception:
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=hint,
        ) from None


def persist_t2(
    *,
    app_home: Path,
    t1: ComputerExecutionT1Confirmation,
    response: ComputerExecutionResponse,
    recorded_at: str,
) -> ComputerExecutionT2WriteReceipt:
    hint = _hint_from_confirmation(t1)
    terminal_fact: ComputerExecutionTerminalFact | None = None
    try:
        if type(t1) is not ComputerExecutionT1Confirmation:
            raise TypeError("T1 confirmation is invalid.")
        home = _app_home(app_home)
        try:
            terminal_fact = build_computer_execution_terminal_fact(
                intent=t1.receipt.intent_fact,
                intent_event_id=t1.receipt.intent_event.id,
                response=response,
                recorded_at=recorded_at,
            )
        finally:
            response = None  # type: ignore[assignment]
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteComputerExecutionStore(connection, transactions=transactions)
            events = SQLiteEventStore(connection)
            registry = SQLiteCommandIdempotencyRegistry(connection)
            with transactions.transaction() as scope:
                transactions.require_active_for_connection(scope, connection=connection)
                terminal_event = events.append(
                    event_type=COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
                    actor_id=t1.receipt.operation.actor_id,
                    source=COMPUTER_EXECUTION_EVENT_SOURCE,
                    payload=terminal_fact.payload,
                )
                terminal_operation = terminalize_computer_execution_operation(
                    t1.receipt.operation,
                    terminal_event_id=terminal_event.id,
                    provider_outcome=terminal_fact.provider_outcome,
                    recorded_at=recorded_at,
                )
                persisted_operation = store.terminalize_operation(
                    scope=scope,
                    expected=t1.receipt.operation,
                    replacement=terminal_operation,
                )
                completed_idempotency = _complete_idempotency(
                    registry=registry,
                    receipt=t1.receipt,
                    terminal_event=terminal_event,
                    now=recorded_at,
                )
                receipt = ComputerExecutionT2WriteReceipt(
                    t1=t1,
                    terminal_fact=terminal_fact,
                    terminal_event=terminal_event,
                    operation=persisted_operation,
                    completed_idempotency=completed_idempotency,
                )
                transactions.require_active_for_connection(scope, connection=connection)
        return receipt
    except TransactionOutcomeUnknownError:
        terminal_fact = None
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=hint,
        ) from None
    except Exception:
        terminal_fact = None
        if hint is None:
            raise ComputerExecutionPersistenceUnavailableError from None
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=hint,
        ) from None


def confirm_t2(
    *,
    app_home: Path,
    receipt: ComputerExecutionT2WriteReceipt,
) -> ComputerExecutionT2Confirmation:
    hint = _hint_from_t2_receipt(receipt)
    try:
        home = _app_home(app_home)
        if type(receipt) is not ComputerExecutionT2WriteReceipt:
            raise TypeError("T2 receipt is invalid.")
        with closing(connect_existing_database(database_path(home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            store = SQLiteComputerExecutionStore(
                connection,
                transactions=transactions,
            )
            with transactions.transaction() as scope:
                transactions.require_active_for_connection(scope, connection=connection)
                inspection = store.inspect_operation(receipt.operation.operation_id)
                terminal_event = SQLiteEventStore(connection).get_event(receipt.terminal_event.id)
                completed_idempotency = _read_completed_idempotency(
                    connection=connection,
                    receipt=receipt,
                )
                transactions.require_active_for_connection(scope, connection=connection)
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
        ):
            raise ValueError("T2 fresh readback did not match.")
        return ComputerExecutionT2Confirmation(
            receipt=receipt,
            inspection=inspection,
        )
    except Exception:
        raise ComputerExecutionPersistenceOutcomeUnknownError(
            quarantine_hint=hint,
        ) from None


def _t1_values(
    *,
    app_home: Path,
    approved_challenge: ComputerSupervisedChallenge,
    binding: ComputerExecutionBinding,
    policy: ComputerExecutionDirectPolicy,
    limits: ComputerExecutionLimits,
    http_idempotency: ComputerExecutionHttpIdempotency | None,
) -> tuple[
    Path,
    ComputerSupervisedChallenge,
    ComputerExecutionBinding,
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
    ComputerExecutionHttpIdempotency | None,
]:
    home = _app_home(app_home)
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
        _require_http_idempotency(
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
    return (
        home,
        challenge,
        exact_binding,
        exact_policy,
        exact_limits,
        exact_http,
    )


def _require_http_idempotency(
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


def _require_duplicate_links(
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


def _t1_duplicate_result(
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


def _complete_idempotency(
    *,
    registry: SQLiteCommandIdempotencyRegistry,
    receipt: ComputerExecutionT1WriteReceipt,
    terminal_event: Event,
    now: str,
) -> CommandIdempotencyRecord | None:
    expected = receipt.idempotency_reservation
    if expected is None:
        return None
    return registry.complete(
        expected_reservation=expected,
        scope=expected.scope,
        idempotency_key=expected.idempotency_key,
        selected_provider_id=None,
        invocation_id=receipt.operation.operation_id,
        trace_event_id=terminal_event.id,
        trace_event_sequence=terminal_event.sequence,
        now=now,
    )


def _read_receipt_idempotency(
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


def _read_completed_idempotency(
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


def _hint_from_receipt(
    receipt: object,
) -> ComputerExecutionQuarantineHint | None:
    if type(receipt) is not ComputerExecutionT1WriteReceipt:
        return None
    return ComputerExecutionQuarantineHint(
        operation_id=receipt.operation.operation_id,
        physical_resource_lock_id=receipt.operation.physical_resource_lock_id,
    )


def _hint_from_confirmation(
    confirmation: object,
) -> ComputerExecutionQuarantineHint | None:
    if type(confirmation) is not ComputerExecutionT1Confirmation:
        return None
    return _hint_from_receipt(confirmation.receipt)


def _hint_from_t2_receipt(
    receipt: object,
) -> ComputerExecutionQuarantineHint | None:
    if type(receipt) is not ComputerExecutionT2WriteReceipt:
        return None
    return _hint_from_confirmation(receipt.t1)


def _canonical_timestamp(field_name: str, value: str) -> tuple[str, datetime]:
    if type(value) is not str:
        raise TypeError(f"{field_name} must be a canonical UTC timestamp.")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise ValueError(f"{field_name} must be a canonical UTC timestamp.") from None
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise ValueError(f"{field_name} must be a canonical UTC timestamp.")
    return value, parsed


def _app_home(value: object) -> Path:
    if not isinstance(value, Path):
        raise TypeError("app_home must be a path.")
    return resolve_home(value)
