from __future__ import annotations

from contextlib import suppress

from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryObserveParticipantCallerSeal,
    _MemoryRecallParticipantCallerSeal,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _pin_unavailable,
)
from branespace.app.services.memory.operation_contracts.execution_profiles import (
    _resolve_memory_observe_execution_profile,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
)
from branespace.app.services.memory.provider_databases.commands import (
    _MemoryProfileProviderDatabaseOperation,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
)
from branespace.app.services.memory.provider_databases.queries import (
    _PreparedMemoryProfileProviderDatabase,
)

from .admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
    _AdmittedMemoryObserveLane,
    _AdmittedMemoryRecallLane,
    _MemoryProfilePreparedCoordinationOwner,
    _MemoryProfileProviderDatabaseActivationAttempt,
    _MemoryProfileProviderDatabaseCustody,
    _MemoryProfileProviderDatabaseTransactionAttempt,
    _PreparedMemoryProfileProviderDatabaseAdmission,
)
from .binding_resolution import (
    _interrupt_profile_provider_database_operation_no_raise,
    _revoke_admitted_lanes_no_raise,
    _validate_memory_profile_provider_database_snapshot,
)
from .lane_state import _require_memory_profile_database_cleanup_lane_identity


class _MemoryProfileDatabaseCleanupMixin:
    __slots__ = ()

    def _revoke_profile_provider_databases_for_sequential_response_construction_cleanup(
        self,
    ) -> bool:
        """Retry exact selected-v2 database retirement and retain unresolved custody."""

        lock = self._VolatileMemoryProfilePlanCoordinationCapsule__lock
        with lock:
            databases = tuple(
                item
                for item in self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody
                if type(item) is _MemoryProfileProviderDatabaseCustody
            )
        failed = False
        for database in databases:
            with lock:
                operation = database.operation
            if operation is None:
                with lock:
                    database.prepared = None
                continue
            if type(operation) is not _MemoryProfileProviderDatabaseOperation:
                failed = True
                continue
            try:
                snapshot = _validate_memory_profile_provider_database_snapshot(
                    operation.interrupt_and_revoke()
                )
            except BaseException:
                failed = True
            else:
                with lock:
                    if database.operation is not operation:
                        failed = True
                    else:
                        database.prepared = None
                        database.operation = None
                        database.snapshot = snapshot
                        database.transaction_attempt = None
                        database.state = "revoked_closed"
        if failed:
            return False
        with lock:
            if any(database.operation is not None for database in databases):
                return False
            self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody = []
        return True

    def _profile_provider_database_failure_is_release_owned_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: object,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> bool:
        """Return whether exact lane release, rather than the facet, owns cleanup."""

        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self._profile_lane_database_cleanup_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        _require_memory_profile_database_cleanup_lane_identity(
            custody=custody,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
            recall_lane_custody_type=self._memory_recall_profile_lane_execution_custody_type(),
            observe_lane_custody_type=self._memory_observe_profile_lane_execution_custody_type(),
        )
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            database_custody = self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                ordinal
            ]
            if (
                type(database_custody) is not _MemoryProfileProviderDatabaseCustody
                or database_custody.token is not admission
            ):
                raise _pin_unavailable()
            activation_attempt = database_custody.activation_attempt
            prepared = database_custody.prepared
            operation = database_custody.operation
            snapshot = database_custody.snapshot
            transaction_attempt = database_custody.transaction_attempt
            if transaction_attempt is not None and (
                type(transaction_attempt) is not _MemoryProfileProviderDatabaseTransactionAttempt
            ):
                raise _pin_unavailable()
            if self._VolatileMemoryProfilePlanCoordinationCapsule__state == "prepared":
                if database_custody.state in ("active", "closing"):
                    if (
                        type(activation_attempt)
                        is not _MemoryProfileProviderDatabaseActivationAttempt
                        or type(prepared) is not _PreparedMemoryProfileProviderDatabase
                        or type(operation) is not _MemoryProfileProviderDatabaseOperation
                        or snapshot is not None
                    ):
                        raise _pin_unavailable()
                    return False
                if database_custody.state == "closed":
                    if (
                        type(activation_attempt)
                        is not _MemoryProfileProviderDatabaseActivationAttempt
                        or prepared is not None
                        or operation is not None
                        or type(snapshot) is not MemoryProviderDatabaseOperationSnapshot
                    ):
                        raise _pin_unavailable()
                    _validate_memory_profile_provider_database_snapshot(snapshot)
                    return False
                if database_custody.state == "releasing":
                    if type(
                        activation_attempt
                    ) is not _MemoryProfileProviderDatabaseActivationAttempt or not (
                        (
                            type(prepared) is _PreparedMemoryProfileProviderDatabase
                            and type(operation) is _MemoryProfileProviderDatabaseOperation
                            and snapshot is None
                        )
                        or (
                            prepared is None
                            and operation is None
                            and type(snapshot) is MemoryProviderDatabaseOperationSnapshot
                        )
                    ):
                        raise _pin_unavailable()
                    if snapshot is not None:
                        _validate_memory_profile_provider_database_snapshot(snapshot)
                    return True
                if database_custody.state == "spent_pending_transaction":
                    if (
                        activation_attempt is not None
                        or prepared is not None
                        or operation is not None
                        or type(snapshot) is not MemoryProviderDatabaseOperationSnapshot
                        or type(transaction_attempt)
                        is not _MemoryProfileProviderDatabaseTransactionAttempt
                    ):
                        raise _pin_unavailable()
                    _validate_memory_profile_provider_database_snapshot(snapshot)
                    return True
                if database_custody.state == "spent":
                    if any(
                        item is not None
                        for item in (
                            activation_attempt,
                            prepared,
                            operation,
                            snapshot,
                            transaction_attempt,
                        )
                    ):
                        raise _pin_unavailable()
                    return True
                raise _pin_unavailable()
            if self._VolatileMemoryProfilePlanCoordinationCapsule__state in ("revoking", "revoked"):
                if database_custody.state == "revoking":
                    if (
                        type(activation_attempt)
                        is not _MemoryProfileProviderDatabaseActivationAttempt
                        or prepared is not None
                        or type(operation) is not _MemoryProfileProviderDatabaseOperation
                        or snapshot is not None
                        or transaction_attempt is not None
                    ):
                        raise _pin_unavailable()
                    return False
                if database_custody.state == "revoked_closed":
                    if (
                        type(activation_attempt)
                        is not _MemoryProfileProviderDatabaseActivationAttempt
                        or prepared is not None
                        or operation is not None
                        or type(snapshot) is not MemoryProviderDatabaseOperationSnapshot
                        or transaction_attempt is not None
                    ):
                        raise _pin_unavailable()
                    _validate_memory_profile_provider_database_snapshot(snapshot)
                    return False
            raise _pin_unavailable()

    def _close_profile_provider_database_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: object,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        interrupt: bool,
        terminal_claim: _MemoryProfileProviderDatabaseActivationAttempt | None,
    ) -> MemoryProviderDatabaseOperationSnapshot | None:
        if (
            type(interrupt) is not bool
            or _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD
            or (
                terminal_claim is not None
                and type(terminal_claim) is not _MemoryProfileProviderDatabaseActivationAttempt
            )
        ):
            raise _pin_unavailable()
        custody = self._profile_lane_database_cleanup_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        _require_memory_profile_database_cleanup_lane_identity(
            custody=custody,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
            recall_lane_custody_type=self._memory_recall_profile_lane_execution_custody_type(),
            observe_lane_custody_type=self._memory_observe_profile_lane_execution_custody_type(),
        )
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            database_custody = self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                ordinal
            ]
            if (
                type(database_custody) is not _MemoryProfileProviderDatabaseCustody
                or database_custody.token is not admission
            ):
                raise _pin_unavailable()
            capsule_state = self._VolatileMemoryProfilePlanCoordinationCapsule__state
            winning_claim = database_custody.activation_attempt
            current_transaction_attempt = database_custody.transaction_attempt
            if (
                current_transaction_attempt is not None
                and type(current_transaction_attempt)
                is not _MemoryProfileProviderDatabaseTransactionAttempt
            ):
                raise _pin_unavailable()
            if capsule_state == "prepared":
                if database_custody.state == "releasing":
                    if (
                        type(winning_claim) is not _MemoryProfileProviderDatabaseActivationAttempt
                        or (terminal_claim is not None and terminal_claim is not winning_claim)
                        or not (
                            (
                                type(database_custody.prepared)
                                is _PreparedMemoryProfileProviderDatabase
                                and type(database_custody.operation)
                                is _MemoryProfileProviderDatabaseOperation
                                and database_custody.snapshot is None
                            )
                            or (
                                database_custody.prepared is None
                                and database_custody.operation is None
                                and type(database_custody.snapshot)
                                is MemoryProviderDatabaseOperationSnapshot
                            )
                        )
                    ):
                        raise _pin_unavailable()
                    if database_custody.snapshot is not None:
                        _validate_memory_profile_provider_database_snapshot(
                            database_custody.snapshot
                        )
                    return None
                if database_custody.state == "spent_pending_transaction":
                    if (
                        winning_claim is not None
                        or database_custody.prepared is not None
                        or database_custody.operation is not None
                        or type(database_custody.snapshot)
                        is not MemoryProviderDatabaseOperationSnapshot
                        or type(current_transaction_attempt)
                        is not _MemoryProfileProviderDatabaseTransactionAttempt
                    ):
                        raise _pin_unavailable()
                    _validate_memory_profile_provider_database_snapshot(database_custody.snapshot)
                    return None
                if database_custody.state == "spent":
                    if any(
                        item is not None
                        for item in (
                            winning_claim,
                            database_custody.prepared,
                            database_custody.operation,
                            database_custody.snapshot,
                            current_transaction_attempt,
                        )
                    ):
                        raise _pin_unavailable()
                    return None
                if type(winning_claim) is not _MemoryProfileProviderDatabaseActivationAttempt:
                    raise _pin_unavailable()
                if (terminal_claim is not None and terminal_claim is not winning_claim) or (
                    type(database_custody.prepared) is not _PreparedMemoryProfileProviderDatabase
                    or database_custody.state not in ("active", "closing")
                    or type(database_custody.operation)
                    is not _MemoryProfileProviderDatabaseOperation
                    or database_custody.snapshot is not None
                ):
                    raise _pin_unavailable()
                database_custody.state = "closing"
            elif capsule_state in ("revoking", "revoked"):
                if terminal_claim is not winning_claim:
                    raise _pin_unavailable()
                if database_custody.state == "revoked_closed":
                    if (
                        database_custody.prepared is not None
                        or database_custody.operation is not None
                        or database_custody.transaction_attempt is not None
                    ):
                        raise _pin_unavailable()
                    return _validate_memory_profile_provider_database_snapshot(
                        database_custody.snapshot
                    )
                if (
                    database_custody.state != "revoking"
                    or database_custody.prepared is not None
                    or type(database_custody.operation)
                    is not _MemoryProfileProviderDatabaseOperation
                    or database_custody.snapshot is not None
                    or database_custody.transaction_attempt is not None
                ):
                    raise _pin_unavailable()
            else:
                raise _pin_unavailable()
            operation = database_custody.operation
        try:
            validated: MemoryProviderDatabaseOperationSnapshot | None = None
            if capsule_state != "prepared":
                with suppress(BaseException):
                    validated = _validate_memory_profile_provider_database_snapshot(
                        operation.snapshot
                    )
            if validated is None:
                snapshot = (
                    operation.interrupt_and_revoke()
                    if interrupt or capsule_state != "prepared"
                    else operation.freeze_and_revoke()
                )
                validated = _validate_memory_profile_provider_database_snapshot(snapshot)
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                if (
                    self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                        ordinal
                    ]
                    is database_custody
                    and database_custody.token is admission
                    and database_custody.activation_attempt is winning_claim
                    and database_custody.state in ("closing", "revoking")
                    and database_custody.operation is operation
                    and database_custody.snapshot is None
                ):
                    database_custody.prepared = None
                    database_custody.operation = None
                    database_custody.snapshot = validated
                    database_custody.state = (
                        "closed"
                        if self._VolatileMemoryProfilePlanCoordinationCapsule__state == "prepared"
                        else "revoked_closed"
                    )
                elif (
                    self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                        ordinal
                    ]
                    is database_custody
                    and database_custody.token is admission
                    and database_custody.activation_attempt is winning_claim
                    and database_custody.state in ("closed", "revoked_closed")
                    and database_custody.prepared is None
                    and database_custody.operation is None
                ):
                    validated = _validate_memory_profile_provider_database_snapshot(
                        database_custody.snapshot
                    )
            return validated
        except BaseException:
            _interrupt_profile_provider_database_operation_no_raise(operation)
            raise

    def _profile_lane_persistence_denied_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: object,
        participant_seal: _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> tuple[PreparedMemoryObserveParticipant, str]:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = custody.participant
        if (
            not self._is_exact_memory_observe_profile_lane_execution_custody(lane_custody)
            or type(participant) is not PreparedMemoryObserveParticipant
            or _resolve_memory_observe_execution_profile(
                participant=self._profile_participant_metadata(participant)
            ).persistence_admitted
        ):
            raise _pin_unavailable()
        return participant, custody.operation_nonce

    def _release_profile_lane_execution(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: object,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        self._release_profile_provider_database_custody(ordinal=ordinal)
        _revoke_admitted_lanes_no_raise((custody.lane,))

    def _settle_exact_profile_provider_database_failure_custody(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: object,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        allowed_states: tuple[str, ...],
        activation_attempt: _MemoryProfileProviderDatabaseActivationAttempt | None,
        terminal_claim: _MemoryProfileProviderDatabaseActivationAttempt | None,
        transaction_attempt: _MemoryProfileProviderDatabaseTransactionAttempt | None,
    ) -> bool:
        """Atomically classify a lane-local failure and consume unwind custody."""

        try:
            if (
                _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD
                or type(admission) is not _PreparedMemoryProfileProviderDatabaseAdmission
                or (
                    activation_attempt is not None
                    and type(activation_attempt)
                    is not _MemoryProfileProviderDatabaseActivationAttempt
                )
                or (
                    terminal_claim is not None
                    and type(terminal_claim) is not _MemoryProfileProviderDatabaseActivationAttempt
                )
                or (
                    transaction_attempt is not None
                    and type(transaction_attempt)
                    is not _MemoryProfileProviderDatabaseTransactionAttempt
                )
                or sum(
                    item is not None
                    for item in (activation_attempt, terminal_claim, transaction_attempt)
                )
                > 1
                or type(allowed_states) is not tuple
                or not allowed_states
                or any(
                    type(state) is not str
                    or state
                    not in (
                        "preparing",
                        "prepared",
                        "consuming",
                        "active",
                        "closing",
                        "closed",
                        "releasing",
                        "spent_pending_transaction",
                    )
                    for state in allowed_states
                )
            ):
                return False
            custody = self._profile_lane_database_cleanup_custody(
                prepared_owner=prepared_owner,
                lane_custody=lane_custody,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            _require_memory_profile_database_cleanup_lane_identity(
                custody=custody,
                lane_custody=lane_custody,
                admitted_lane=admitted_lane,
                recall_lane_custody_type=self._memory_recall_profile_lane_execution_custody_type(),
                observe_lane_custody_type=self._memory_observe_profile_lane_execution_custody_type(),
            )
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                database_custodies = object.__getattribute__(
                    self,
                    "_VolatileMemoryProfilePlanCoordinationCapsule__"
                    "profile_provider_database_custody",
                )
                database_custody = database_custodies[ordinal]
                if (
                    self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
                    or type(database_custody) is not _MemoryProfileProviderDatabaseCustody
                    or database_custody.token is not admission
                    or database_custody.state not in allowed_states
                ):
                    return False
                state = database_custody.state
                current_activation_attempt = database_custody.activation_attempt
                prepared = database_custody.prepared
                operation = database_custody.operation
                snapshot = database_custody.snapshot
                current_transaction_attempt = database_custody.transaction_attempt
                if state == "preparing":
                    return (
                        activation_attempt is None
                        and terminal_claim is None
                        and transaction_attempt is None
                        and current_activation_attempt is None
                        and current_transaction_attempt is None
                        and prepared is None
                        and operation is None
                        and snapshot is None
                    )
                if state == "prepared":
                    return (
                        activation_attempt is None
                        and terminal_claim is None
                        and transaction_attempt is None
                        and current_activation_attempt is None
                        and current_transaction_attempt is None
                        and type(prepared) is _PreparedMemoryProfileProviderDatabase
                        and operation is None
                        and snapshot is None
                    )
                if state == "consuming":
                    return (
                        terminal_claim is None
                        and transaction_attempt is None
                        and type(activation_attempt)
                        is _MemoryProfileProviderDatabaseActivationAttempt
                        and current_activation_attempt is activation_attempt
                        and current_transaction_attempt is None
                        and type(prepared) is _PreparedMemoryProfileProviderDatabase
                        and operation is None
                        and snapshot is None
                    )
                if state in ("active", "closing"):
                    if transaction_attempt is not None:
                        transaction_is_exact = current_transaction_attempt is transaction_attempt
                    elif terminal_claim is not None:
                        transaction_is_exact = (
                            current_transaction_attempt is None
                            or type(current_transaction_attempt)
                            is _MemoryProfileProviderDatabaseTransactionAttempt
                        )
                    else:
                        transaction_is_exact = current_transaction_attempt is None
                    valid = (
                        activation_attempt is None
                        and type(current_activation_attempt)
                        is _MemoryProfileProviderDatabaseActivationAttempt
                        and (terminal_claim is None or terminal_claim is current_activation_attempt)
                        and transaction_is_exact
                        and type(prepared) is _PreparedMemoryProfileProviderDatabase
                        and type(operation) is _MemoryProfileProviderDatabaseOperation
                        and snapshot is None
                    )
                    if valid and transaction_attempt is not None:
                        database_custody.transaction_attempt = None
                    return valid
                if state == "releasing":
                    valid = (
                        activation_attempt is None
                        and terminal_claim is None
                        and type(transaction_attempt)
                        is _MemoryProfileProviderDatabaseTransactionAttempt
                        and current_transaction_attempt is transaction_attempt
                        and type(current_activation_attempt)
                        is _MemoryProfileProviderDatabaseActivationAttempt
                        and (
                            (
                                type(prepared) is _PreparedMemoryProfileProviderDatabase
                                and type(operation) is _MemoryProfileProviderDatabaseOperation
                                and snapshot is None
                            )
                            or (
                                prepared is None
                                and operation is None
                                and type(snapshot) is MemoryProviderDatabaseOperationSnapshot
                            )
                        )
                    )
                    if valid:
                        if snapshot is not None:
                            _validate_memory_profile_provider_database_snapshot(snapshot)
                        database_custody.transaction_attempt = None
                    return valid
                if state == "closed":
                    valid = (
                        activation_attempt is None
                        and terminal_claim is None
                        and type(transaction_attempt)
                        is _MemoryProfileProviderDatabaseTransactionAttempt
                        and current_transaction_attempt is transaction_attempt
                        and type(current_activation_attempt)
                        is _MemoryProfileProviderDatabaseActivationAttempt
                        and prepared is None
                        and operation is None
                        and type(snapshot) is MemoryProviderDatabaseOperationSnapshot
                    )
                    if valid:
                        _validate_memory_profile_provider_database_snapshot(snapshot)
                        database_custody.transaction_attempt = None
                    return valid
                if state != "spent_pending_transaction":
                    return False
                valid = (
                    activation_attempt is None
                    and terminal_claim is None
                    and type(transaction_attempt)
                    is _MemoryProfileProviderDatabaseTransactionAttempt
                    and current_transaction_attempt is transaction_attempt
                    and current_activation_attempt is None
                    and prepared is None
                    and operation is None
                    and type(snapshot) is MemoryProviderDatabaseOperationSnapshot
                )
                if valid:
                    _validate_memory_profile_provider_database_snapshot(snapshot)
                    database_custody.transaction_attempt = None
                    database_custody.snapshot = None
                    database_custody.state = "spent"
                return valid
        except BaseException:
            return False

    def _release_profile_provider_database_custody(self, *, ordinal: int) -> None:
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            database_custody = self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                ordinal
            ]
            if database_custody is None:
                return
            if type(database_custody) is not _MemoryProfileProviderDatabaseCustody:
                raise _pin_unavailable()
            transaction_attempt = database_custody.transaction_attempt
            if (
                transaction_attempt is not None
                and type(transaction_attempt)
                is not _MemoryProfileProviderDatabaseTransactionAttempt
            ):
                raise _pin_unavailable()
            if database_custody.state == "preparing":
                if (
                    database_custody.activation_attempt is not None
                    or database_custody.prepared is not None
                    or database_custody.operation is not None
                    or database_custody.snapshot is not None
                    or transaction_attempt is not None
                ):
                    raise _pin_unavailable()
            elif database_custody.state == "prepared":
                if (
                    database_custody.activation_attempt is not None
                    or type(database_custody.prepared) is not _PreparedMemoryProfileProviderDatabase
                    or database_custody.operation is not None
                    or database_custody.snapshot is not None
                    or transaction_attempt is not None
                ):
                    raise _pin_unavailable()
            elif database_custody.state == "consuming":
                if (
                    type(database_custody.activation_attempt)
                    is not _MemoryProfileProviderDatabaseActivationAttempt
                    or type(database_custody.prepared) is not _PreparedMemoryProfileProviderDatabase
                    or database_custody.operation is not None
                    or database_custody.snapshot is not None
                    or transaction_attempt is not None
                ):
                    raise _pin_unavailable()
            elif database_custody.state in ("active", "closing"):
                if (
                    type(database_custody.activation_attempt)
                    is not _MemoryProfileProviderDatabaseActivationAttempt
                    or type(database_custody.prepared) is not _PreparedMemoryProfileProviderDatabase
                    or type(database_custody.operation)
                    is not _MemoryProfileProviderDatabaseOperation
                    or database_custody.snapshot is not None
                ):
                    raise _pin_unavailable()
            elif database_custody.state == "closed":
                if (
                    type(database_custody.activation_attempt)
                    is not _MemoryProfileProviderDatabaseActivationAttempt
                    or database_custody.prepared is not None
                    or database_custody.operation is not None
                    or type(database_custody.snapshot)
                    is not MemoryProviderDatabaseOperationSnapshot
                ):
                    raise _pin_unavailable()
            else:
                raise _pin_unavailable()
            operation = database_custody.operation
            snapshot = database_custody.snapshot
            database_custody.state = "releasing"
        terminal_snapshot: MemoryProviderDatabaseOperationSnapshot | None = None
        if operation is not None:
            terminal_snapshot = _validate_memory_profile_provider_database_snapshot(
                operation.interrupt_and_revoke()
            )
        elif snapshot is not None:
            terminal_snapshot = _validate_memory_profile_provider_database_snapshot(snapshot)
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            current_transaction_attempt = database_custody.transaction_attempt
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody[
                    ordinal
                ]
                is not database_custody
                or database_custody.state != "releasing"
                or database_custody.operation is not operation
                or database_custody.snapshot is not snapshot
                or (
                    current_transaction_attempt is not transaction_attempt
                    and current_transaction_attempt is not None
                )
            ):
                raise _pin_unavailable()
            database_custody.prepared = None
            database_custody.activation_attempt = None
            database_custody.operation = None
            if current_transaction_attempt is None:
                database_custody.transaction_attempt = None
                database_custody.snapshot = None
                database_custody.state = "spent"
            else:
                if type(terminal_snapshot) is not MemoryProviderDatabaseOperationSnapshot:
                    raise _pin_unavailable()
                database_custody.snapshot = terminal_snapshot
                database_custody.state = "spent_pending_transaction"


__all__: tuple[str, ...] = ()


class _MemoryProfileSelectedCleanupMixin:
    """Own retryable retirement of the exact capsule's process-local authorities."""

    __slots__ = ()

    def _revoke_for_sequential_response_construction_cleanup(self) -> None:
        from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
            _pin_unavailable,
        )

        if not self._response_construction_cleanup_attempt():
            raise _pin_unavailable() from None

    def _response_construction_cleanup_attempt(self) -> bool:
        """Retire exact local authorities; never claim a provider effect was cancelled."""

        from branespace.app.services.memory.operation_authority.caller_owners import (
            _FinalizedMemoryObserveCallerSeal,
            _FinalizedMemoryRecallCallerSeal,
        )
        from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
            _VolatileMemoryActiveGenerationPin,
            _VolatileMemorySemanticInvocationClaim,
        )

        capsule = self
        lock = capsule._VolatileMemoryProfilePlanCoordinationCapsule__lock
        try:
            with lock:
                state = capsule._VolatileMemoryProfilePlanCoordinationCapsule__state
                if state not in {
                    "unbound",
                    "ready",
                    "prepared",
                    "claimed",
                    "revoking",
                    "revoked",
                    "cleanup_pending",
                }:
                    return False
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__state = "cleanup_pending"
                lane_custodies = (
                    capsule._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies
                )
                admissions = (
                    capsule._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody
                )
                caller_seal = capsule._VolatileMemoryProfilePlanCoordinationCapsule__caller_seal
            failed = not capsule._revoke_profile_provider_databases_for_sequential_response_construction_cleanup()
            if type(lane_custodies) is tuple:
                for lane_custody in lane_custodies:
                    try:
                        lane_custody._revoke_from_capsule()
                    except BaseException:
                        failed = True
            for admission in admissions:
                active_pin = admission.active_pin
                semantic_claim = admission.semantic_claim
                if type(active_pin) is _VolatileMemoryActiveGenerationPin:
                    try:
                        active_pin._revoke()
                    except BaseException:
                        failed = True
                if type(semantic_claim) is _VolatileMemorySemanticInvocationClaim:
                    try:
                        semantic_claim._revoke()
                    except BaseException:
                        failed = True
            if type(caller_seal) in {
                _FinalizedMemoryRecallCallerSeal,
                _FinalizedMemoryObserveCallerSeal,
            }:
                try:
                    caller_seal._revoke()
                except BaseException:
                    failed = True
            if failed:
                return False
            with lock:
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__admissions = ()
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody = ()
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__caller_seal = None
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity = None
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__lanes = ()
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies = ()
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__owner = None
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals = ()
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner = None
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__state = "revoked"
            return True
        except BaseException:
            return False


__all__: tuple[str, ...] = ()
