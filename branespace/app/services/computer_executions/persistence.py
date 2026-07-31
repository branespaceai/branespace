from __future__ import annotations

import hmac
from contextlib import closing
from pathlib import Path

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
from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    COMPUTER_EXECUTION_EVENT_SOURCE,
    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
    ComputerExecutionTerminalFact,
)
from branespace.kernel.domain.computer.executions.execution_intent_facts import (
    build_computer_execution_intent_fact,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    create_intent_computer_execution_operation,
    terminalize_computer_execution_operation,
)
from branespace.kernel.domain.computer.executions.execution_terminal_facts import (
    build_computer_execution_terminal_fact,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
    approve_computer_supervised_challenge,
    consume_computer_supervised_challenge,
    invalidate_computer_supervised_challenge,
    revalidate_computer_supervised_challenge,
    seal_computer_supervised_authority,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionResponse,
)
from branespace.kernel.domain.computer.resources.execution_bindings import (
    ComputerExecutionBinding,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionDirectPolicy,
    ComputerExecutionLimits,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.computer_executions import (
    ComputerChallengePreparationResult,
    ComputerChallengePreparationState,
    ComputerExecutionCompareAndSetError,
)
from branespace.kernel.ports.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
)

from .persistence_dtos import (
    PERSISTENCE_OUTCOME_UNKNOWN_REASON as PERSISTENCE_OUTCOME_UNKNOWN_REASON,
)
from .persistence_dtos import (
    PERSISTENCE_UNAVAILABLE_REASON as PERSISTENCE_UNAVAILABLE_REASON,
)
from .persistence_dtos import (
    ComputerChallengePreparationPersistenceResult,
    ComputerChallengePreparationReceipt,
    ComputerChallengePresenterDecisionReceipt,
    ComputerChallengePresenterDecisionResult,
    ComputerChallengePresenterDecisionState,
    ComputerExecutionDuplicateClassification,
    ComputerExecutionDuplicateClassificationResult,
    ComputerExecutionHttpIdempotency,
    ComputerExecutionPersistenceOutcomeUnknownError,
    ComputerExecutionPersistenceUnavailableError,
    ComputerExecutionQuarantineHint,
    ComputerExecutionT1Confirmation,
    ComputerExecutionT1PersistenceResult,
    ComputerExecutionT1PersistenceState,
    ComputerExecutionT1WriteReceipt,
    ComputerExecutionT2Confirmation,
    ComputerExecutionT2WriteReceipt,
    _canonical_timestamp,
)
from .persistence_proofs import (
    confirm_t1_readback,
    confirm_t2_readback,
    hint_from_confirmation,
    hint_from_receipt,
    hint_from_t2_receipt,
    project_t1_duplicate_result,
    read_completed_idempotency,
    read_receipt_idempotency,
    require_duplicate_links,
    require_http_idempotency,
    validate_t1_inputs,
)

_DRIFT_INVALIDATION_CODES = frozenset(
    {
        ComputerSupervisedChallengeInvalidationCode.GENERATION_CHANGED,
        ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED,
        ComputerSupervisedChallengeInvalidationCode.POLICY_CHANGED,
        ComputerSupervisedChallengeInvalidationCode.LIMITS_CHANGED,
    }
)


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
        require_http_idempotency(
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
                    require_duplicate_links(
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
            return project_t1_duplicate_result(classification)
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
    hint = hint_from_receipt(receipt)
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
                idempotency_record = read_receipt_idempotency(
                    connection=connection,
                    receipt=receipt,
                )
                transactions.require_active_for_connection(scope, connection=connection)
        return confirm_t1_readback(
            receipt=receipt,
            challenge=challenge,
            authority=authority,
            inspection=inspection,
            intent_event=intent_event,
            idempotency_record=idempotency_record,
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
    hint = hint_from_confirmation(t1)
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
    hint = hint_from_t2_receipt(receipt)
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
                completed_idempotency = read_completed_idempotency(
                    connection=connection,
                    receipt=receipt,
                )
                transactions.require_active_for_connection(scope, connection=connection)
        return confirm_t2_readback(
            receipt=receipt,
            inspection=inspection,
            terminal_event=terminal_event,
            completed_idempotency=completed_idempotency,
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
    (
        challenge,
        exact_binding,
        exact_policy,
        exact_limits,
        exact_http,
    ) = validate_t1_inputs(
        approved_challenge=approved_challenge,
        binding=binding,
        policy=policy,
        limits=limits,
        http_idempotency=http_idempotency,
    )
    return home, challenge, exact_binding, exact_policy, exact_limits, exact_http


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


def _app_home(value: object) -> Path:
    if not isinstance(value, Path):
        raise TypeError("app_home must be a path.")
    return resolve_home(value)
