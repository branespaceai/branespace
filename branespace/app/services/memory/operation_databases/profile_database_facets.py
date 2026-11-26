from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from threading import Condition, RLock
from typing import Any, NoReturn, Self

from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryObserveParticipant,
    _CertifiedUnpinnedMemoryRecallParticipant,
    _MaterializedMemoryObserveParticipant,
    _MaterializedMemoryRecallParticipant,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
    _MemoryProfileProviderDatabaseActivationAttempt,
    _MemoryProfileProviderDatabaseTransactionAttempt,
    _PreparedMemoryProfileProviderDatabaseAdmission,
)
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _MemoryObserveProfileLaneExecutionCustody,
    _MemoryRecallProfileLaneExecutionCustody,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _PreparedMemoryObserveProfileCoordination,
    _PreparedMemoryRecallProfileCoordination,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
)

__all__: tuple[str, ...] = ()

_MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON = (
    "Memory profile operation database facet unavailable."
)

_RecallLane = _MaterializedMemoryRecallParticipant | _CertifiedUnpinnedMemoryRecallParticipant
_ObserveLane = _MaterializedMemoryObserveParticipant | _CertifiedUnpinnedMemoryObserveParticipant
_ProfileLane = _RecallLane | _ObserveLane
_ProfileParticipant = PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant
_ProfileOwner = _PreparedMemoryRecallProfileCoordination | _PreparedMemoryObserveProfileCoordination
_ProfileLaneCustody = (
    _MemoryRecallProfileLaneExecutionCustody | _MemoryObserveProfileLaneExecutionCustody
)


class _MemoryProfileOperationDatabaseFacetUnavailable(RuntimeError):
    """Fixed host-only failure for the profile Memory-to-database bridge."""


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _PreparedMemoryProfileOperationDatabaseFacet:
    """One exact lane and its capsule-registered opaque database token."""

    _prepared_owner: _ProfileOwner = field(repr=False)
    _lane_custody: _ProfileLaneCustody = field(repr=False)
    _admitted_lane: _ProfileLane = field(repr=False)
    _participant: _ProfileParticipant = field(repr=False)
    _database_admission: _PreparedMemoryProfileProviderDatabaseAdmission = field(repr=False)

    def __post_init__(self) -> None:
        _validate_prepared_profile_database_facet_structure(self)

    def __repr__(self) -> str:
        return "<prepared Memory profile operation database facet>"

    def __copy__(self) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON)


class _MemoryProfileOperationDatabaseContext:
    """Non-cloneable provider behavior backed only by lane custody."""

    __slots__ = ("__invoke",)

    def __init__(self, invoke: Callable[[Callable[[Any], Any]], Any]) -> None:
        self.__invoke = invoke

    def with_transaction(self, work: Callable[[Any], Any]) -> Any:
        return self.__invoke(work)

    def _revoke(self) -> None:
        self.__invoke = _revoked_database_work

    def __copy__(self) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory profile operation database context>"


class _MemoryProfileOperationDatabaseFacetOperation:
    """Host-owned behavior lifetime subordinate to one claimed profile lane."""

    __slots__ = (
        "_activated",
        "_closed",
        "_corpus_binding",
        "_close_condition",
        "_closing",
        "_entered",
        "_entering",
        "_lock",
        "_prepared",
        "_provider_context",
        "_release_owned",
        "_snapshot",
        "_terminal_claim",
    )

    def __init__(
        self, prepared: _PreparedMemoryProfileOperationDatabaseFacet, *, corpus_binding
    ) -> None:
        self._activated = False
        self._closed = False
        snapshot = prepared._prepared_owner._participant_snapshot(prepared._participant)
        corpus_binding.require_participant(
            prepared._participant if snapshot is None else snapshot._materialize()
        )
        self._corpus_binding = corpus_binding
        self._closing = False
        self._entered = False
        self._entering = False
        self._lock = RLock()
        self._close_condition = Condition(self._lock)
        self._prepared = prepared
        self._provider_context: _MemoryProfileOperationDatabaseContext | None = None
        self._release_owned = False
        self._snapshot: MemoryProviderDatabaseOperationSnapshot | None = None
        self._terminal_claim: _MemoryProfileProviderDatabaseActivationAttempt | None = None

    @property
    def provider_context(self) -> _MemoryProfileOperationDatabaseContext:
        with self._lock:
            context = self._provider_context
            if (
                not self._entered
                or self._entering
                or self._closing
                or self._closed
                or context is None
            ):
                raise _database_facet_unavailable() from None
            return context

    @property
    def snapshot(self) -> MemoryProviderDatabaseOperationSnapshot | None:
        with self._lock:
            return _validate_operation_snapshot(self._snapshot, required=False)

    def __enter__(self) -> Self:
        with self._close_condition:
            if self._entered or self._entering or self._closing or self._closed:
                raise _database_facet_unavailable() from None
            self._entered = True
            self._entering = True

        activated = False
        terminal_claim: _MemoryProfileProviderDatabaseActivationAttempt | None = None
        context: _MemoryProfileOperationDatabaseContext | None = None
        try:
            custody = self._prepared._lane_custody
            terminal_claim = custody._activate_profile_provider_database_and_retain_terminal_claim_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=self._prepared._prepared_owner,
                admitted_lane=self._prepared._admitted_lane,
                admission=self._prepared._database_admission,
                corpus_binding=self._corpus_binding,
            )
            activated = True
            _revalidate_active_profile_database(self._prepared)

            def invoke(work: Callable[[Any], Any]) -> Any:
                if context is None:
                    raise _database_facet_unavailable() from None
                return self._invoke_transaction(context=context, work=work)

            context = _MemoryProfileOperationDatabaseContext(invoke)
            with self._close_condition:
                if (
                    not self._entering
                    or self._closing
                    or self._closed
                    or type(terminal_claim) is not _MemoryProfileProviderDatabaseActivationAttempt
                ):
                    raise ValueError
                self._activated = True
                self._terminal_claim = terminal_claim
                self._provider_context = context
                self._entering = False
                self._close_condition.notify_all()
        except Exception:
            _revoke_context_no_raise(context)
            if activated:
                _close_profile_database_no_raise(
                    self._prepared,
                    interrupt=True,
                    terminal_claim=terminal_claim,
                )
            with self._close_condition:
                self._activated = False
                self._closed = True
                self._closing = False
                self._entering = False
                self._close_condition.notify_all()
            raise _database_facet_unavailable() from None
        except BaseException:
            _revoke_context_no_raise(context)
            if activated:
                _close_profile_database_no_raise(
                    self._prepared,
                    interrupt=True,
                    terminal_claim=terminal_claim,
                )
            with self._close_condition:
                self._activated = False
                self._closed = True
                self._closing = False
                self._entering = False
                self._close_condition.notify_all()
            raise
        return self

    def freeze_and_revoke(self) -> MemoryProviderDatabaseOperationSnapshot | None:
        return self._close(interrupt=False)

    def interrupt_and_revoke(self) -> MemoryProviderDatabaseOperationSnapshot | None:
        return self._close(interrupt=True)

    def _close(
        self,
        *,
        interrupt: bool,
    ) -> MemoryProviderDatabaseOperationSnapshot | None:
        with self._close_condition:
            while self._entering or self._closing:
                self._close_condition.wait()
            if self._closed:
                if self._release_owned:
                    return None
                return _validate_operation_snapshot(self._snapshot, required=self._activated)
            self._closing = True
            activated = self._activated
            context = self._provider_context
            terminal_claim = self._terminal_claim

        _revoke_context_no_raise(context)
        if not activated:
            with self._close_condition:
                self._closed = True
                self._closing = False
                self._close_condition.notify_all()
            return None
        try:
            if type(terminal_claim) is not _MemoryProfileProviderDatabaseActivationAttempt:
                raise _database_facet_unavailable() from None
            snapshot = (
                self._prepared._lane_custody._close_profile_provider_database_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=self._prepared._prepared_owner,
                    admitted_lane=self._prepared._admitted_lane,
                    admission=self._prepared._database_admission,
                    interrupt=interrupt,
                    terminal_claim=terminal_claim,
                )
            )
            if snapshot is None:
                with self._close_condition:
                    self._release_owned = True
                    self._finish_release_owned_locked()
                return None
            _validate_operation_snapshot(snapshot, required=True)
        except Exception:
            with self._close_condition:
                if self._release_owned:
                    self._finish_release_owned_locked()
                    return None
                self._closing = False
                self._close_condition.notify_all()
            raise _database_facet_unavailable() from None
        except BaseException:
            with self._close_condition:
                if self._release_owned:
                    self._finish_release_owned_locked()
                else:
                    self._closing = False
                    self._close_condition.notify_all()
            raise
        finally:
            _revoke_context_no_raise(context)
        with self._close_condition:
            self._snapshot = snapshot
            self._release_owned = False
            self._closed = True
            self._closing = False
            self._close_condition.notify_all()
            return _validate_operation_snapshot(self._snapshot, required=True)

    def _invoke_transaction(
        self,
        *,
        context: _MemoryProfileOperationDatabaseContext,
        work: Callable[[Any], Any],
    ) -> Any:
        reservation_started = False
        lane_custody = self._prepared._lane_custody
        try:
            with self._lock:
                if (
                    not self._entered
                    or self._entering
                    or not self._activated
                    or self._closing
                    or self._closed
                    or context is not self._provider_context
                ):
                    raise _database_facet_unavailable() from None
                reservation_started = True
                transaction_attempt = (
                    lane_custody._reserve_profile_provider_database_transaction_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=self._prepared._prepared_owner,
                        admitted_lane=self._prepared._admitted_lane,
                        admission=self._prepared._database_admission,
                    )
                )
                if (
                    type(transaction_attempt)
                    is not _MemoryProfileProviderDatabaseTransactionAttempt
                ):
                    raise _database_facet_unavailable() from None
            result = lane_custody._with_reserved_profile_provider_database_transaction_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=self._prepared._prepared_owner,
                admitted_lane=self._prepared._admitted_lane,
                admission=self._prepared._database_admission,
                transaction_attempt=transaction_attempt,
                work=work,
            )
        except Exception:
            if reservation_started:
                self._cleanup_failed_transaction_no_raise()
            raise _database_facet_unavailable() from None
        except BaseException:
            if reservation_started:
                self._cleanup_failed_transaction_no_raise()
            raise
        return result

    def _cleanup_failed_transaction_no_raise(self) -> None:
        try:
            lane_custody = self._prepared._lane_custody
            release_owned = (
                lane_custody._profile_provider_database_failure_is_release_owned_for_claimed_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=self._prepared._prepared_owner,
                    admitted_lane=self._prepared._admitted_lane,
                    admission=self._prepared._database_admission,
                )
            )
            if type(release_owned) is not bool:
                raise _database_facet_unavailable()
            if release_owned:
                self._terminalize_release_owned()
                return
        except BaseException:
            pass
        self._interrupt_no_raise()

    def _terminalize_release_owned(self) -> None:
        with self._close_condition:
            if self._closed:
                if self._release_owned:
                    return
                _validate_operation_snapshot(self._snapshot, required=self._activated)
                return
            if self._entering:
                raise _database_facet_unavailable()
            context = self._provider_context
            self._release_owned = True
            if not self._closing:
                self._finish_release_owned_locked()
        _revoke_context_no_raise(context)

    def _finish_release_owned_locked(self) -> None:
        self._provider_context = None
        self._terminal_claim = None
        self._snapshot = None
        self._closed = True
        self._closing = False
        self._close_condition.notify_all()

    def _interrupt_no_raise(self) -> None:
        with suppress(BaseException):
            self.interrupt_and_revoke()

    def __exit__(
        self,
        _exc_type: object,
        exc_value: object,
        _traceback: object,
    ) -> None:
        if exc_value is not None:
            with suppress(BaseException):
                self.freeze_and_revoke()
            return
        self.freeze_and_revoke()

    def __repr__(self) -> str:
        return "<Memory profile operation database facet operation>"

    def __copy__(self) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON)


def _prepare_memory_recall_profile_database_facet(
    *,
    prepared_owner: _PreparedMemoryRecallProfileCoordination,
    lane_custody: _MemoryRecallProfileLaneExecutionCustody,
    admitted_lane: _RecallLane,
) -> _PreparedMemoryProfileOperationDatabaseFacet:
    """Prepare one opaque private-database token for a claimed Recall lane."""

    return _prepare_memory_profile_database_facet(
        prepared_owner=prepared_owner,
        lane_custody=lane_custody,
        admitted_lane=admitted_lane,
        owner_type=_PreparedMemoryRecallProfileCoordination,
        custody_type=_MemoryRecallProfileLaneExecutionCustody,
        lane_types=(
            _MaterializedMemoryRecallParticipant,
            _CertifiedUnpinnedMemoryRecallParticipant,
        ),
        participant_type=PreparedMemoryRecallParticipant,
    )


def _prepare_memory_observe_profile_database_facet(
    *,
    prepared_owner: _PreparedMemoryObserveProfileCoordination,
    lane_custody: _MemoryObserveProfileLaneExecutionCustody,
    admitted_lane: _ObserveLane,
) -> _PreparedMemoryProfileOperationDatabaseFacet:
    """Prepare one opaque private-database token for a claimed Observe lane."""

    return _prepare_memory_profile_database_facet(
        prepared_owner=prepared_owner,
        lane_custody=lane_custody,
        admitted_lane=admitted_lane,
        owner_type=_PreparedMemoryObserveProfileCoordination,
        custody_type=_MemoryObserveProfileLaneExecutionCustody,
        lane_types=(
            _MaterializedMemoryObserveParticipant,
            _CertifiedUnpinnedMemoryObserveParticipant,
        ),
        participant_type=PreparedMemoryObserveParticipant,
    )


def _require_profile_database_context(operation, context, participant):
    """Bind a frontend to the exact corpus owner that admits its transactions."""
    if (
        type(operation) is not _MemoryProfileOperationDatabaseFacetOperation
        or context is not operation.provider_context
    ):
        raise _database_facet_unavailable()
    operation._corpus_binding.require_participant(participant)


def _open_memory_profile_operation_database_facet(
    prepared: _PreparedMemoryProfileOperationDatabaseFacet,
    *,
    corpus_binding,
) -> _MemoryProfileOperationDatabaseFacetOperation:
    """Create an unentered behavior lifetime around one opaque token."""

    try:
        _validate_prepared_profile_database_facet_structure(prepared)
        return _MemoryProfileOperationDatabaseFacetOperation(
            prepared, corpus_binding=corpus_binding
        )
    except Exception:
        raise _database_facet_unavailable() from None


def _prepare_memory_profile_database_facet(
    *,
    prepared_owner: _ProfileOwner,
    lane_custody: _ProfileLaneCustody,
    admitted_lane: _ProfileLane,
    owner_type: type[_PreparedMemoryRecallProfileCoordination]
    | type[_PreparedMemoryObserveProfileCoordination],
    custody_type: type[_MemoryRecallProfileLaneExecutionCustody]
    | type[_MemoryObserveProfileLaneExecutionCustody],
    lane_types: tuple[type[Any], ...],
    participant_type: type[PreparedMemoryRecallParticipant]
    | type[PreparedMemoryObserveParticipant],
) -> _PreparedMemoryProfileOperationDatabaseFacet:
    try:
        if (
            type(prepared_owner) is not owner_type
            or type(lane_custody) is not custody_type
            or type(admitted_lane) not in lane_types
            or type(admitted_lane.participant) is not participant_type
        ):
            raise ValueError
        database_admission = lane_custody._prepare_profile_provider_database_for_claimed_effect(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=prepared_owner,
            admitted_lane=admitted_lane,
        )
        return _PreparedMemoryProfileOperationDatabaseFacet(
            _prepared_owner=prepared_owner,
            _lane_custody=lane_custody,
            _admitted_lane=admitted_lane,
            _participant=admitted_lane.participant,
            _database_admission=database_admission,
        )
    except _MemoryProfileOperationDatabaseFacetUnavailable:
        raise
    except Exception:
        raise _database_facet_unavailable() from None
    except BaseException:
        raise


def _validate_prepared_profile_database_facet_structure(
    prepared: _PreparedMemoryProfileOperationDatabaseFacet,
) -> None:
    if type(prepared) is not _PreparedMemoryProfileOperationDatabaseFacet:
        raise ValueError
    owner = prepared._prepared_owner
    custody = prepared._lane_custody
    lane = prepared._admitted_lane
    participant = prepared._participant
    if type(owner) is _PreparedMemoryRecallProfileCoordination:
        expected_custody_type = _MemoryRecallProfileLaneExecutionCustody
        expected_lane_types = (
            _MaterializedMemoryRecallParticipant,
            _CertifiedUnpinnedMemoryRecallParticipant,
        )
        expected_participant_type = PreparedMemoryRecallParticipant
    elif type(owner) is _PreparedMemoryObserveProfileCoordination:
        expected_custody_type = _MemoryObserveProfileLaneExecutionCustody
        expected_lane_types = (
            _MaterializedMemoryObserveParticipant,
            _CertifiedUnpinnedMemoryObserveParticipant,
        )
        expected_participant_type = PreparedMemoryObserveParticipant
    else:
        raise ValueError
    if (
        type(custody) is not expected_custody_type
        or type(lane) not in expected_lane_types
        or type(participant) is not expected_participant_type
        or lane.participant is not participant
        or type(prepared._database_admission) is not _PreparedMemoryProfileProviderDatabaseAdmission
    ):
        raise ValueError


def _revalidate_active_profile_database(
    prepared: _PreparedMemoryProfileOperationDatabaseFacet,
) -> None:
    _validate_prepared_profile_database_facet_structure(prepared)
    custody = prepared._lane_custody
    custody._revalidate_active_profile_provider_database_for_claimed_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=prepared._prepared_owner,
        admitted_lane=prepared._admitted_lane,
        admission=prepared._database_admission,
    )


def _close_profile_database_no_raise(
    prepared: _PreparedMemoryProfileOperationDatabaseFacet,
    *,
    interrupt: bool,
    terminal_claim: _MemoryProfileProviderDatabaseActivationAttempt | None,
) -> None:
    with suppress(BaseException):
        prepared._lane_custody._close_profile_provider_database_for_claimed_effect(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=prepared._prepared_owner,
            admitted_lane=prepared._admitted_lane,
            admission=prepared._database_admission,
            interrupt=interrupt,
            terminal_claim=terminal_claim,
        )


def _validate_operation_snapshot(
    snapshot: MemoryProviderDatabaseOperationSnapshot | None,
    *,
    required: bool,
) -> MemoryProviderDatabaseOperationSnapshot | None:
    if snapshot is None:
        if required:
            raise _database_facet_unavailable() from None
        return None
    if type(snapshot) is not MemoryProviderDatabaseOperationSnapshot:
        raise _database_facet_unavailable() from None
    try:
        snapshot.__post_init__()
    except Exception:
        raise _database_facet_unavailable() from None
    return snapshot


def _revoke_context_no_raise(
    context: _MemoryProfileOperationDatabaseContext | None,
) -> None:
    if context is not None:
        with suppress(BaseException):
            context._revoke()


def _revoked_database_work(_work: Callable[[Any], Any]) -> Any:
    raise _database_facet_unavailable() from None


def _database_facet_unavailable() -> _MemoryProfileOperationDatabaseFacetUnavailable:
    return _MemoryProfileOperationDatabaseFacetUnavailable(
        _MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON
    )
