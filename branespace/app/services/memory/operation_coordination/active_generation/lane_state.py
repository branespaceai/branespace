from __future__ import annotations

from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryObserveParticipantCallerSeal,
    _MemoryRecallParticipantCallerSeal,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryObserveParticipant,
    _CertifiedUnpinnedMemoryRecallParticipant,
    _MaterializedMemoryObserveParticipant,
    _MaterializedMemoryRecallParticipant,
    _pin_unavailable,
)
from branespace.app.services.memory.operation_contracts.execution_profiles import (
    _resolve_memory_observe_execution_profile,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)

from .admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
    _AdmittedMemoryObserveLane,
    _AdmittedMemoryRecallLane,
    _MemoryProfileLaneAdmissionCustody,
    _MemoryProfilePreparedCoordinationOwner,
    _MemoryProfileProviderDatabaseActivationAttempt,
    _MemoryProfileProviderDatabaseTransactionAttempt,
    _PreparedMemoryProfileProviderDatabaseAdmission,
)


def _require_memory_profile_database_cleanup_lane_identity(
    *,
    custody: _MemoryProfileLaneAdmissionCustody,
    lane_custody: object,
    admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
    recall_lane_custody_type: type[object],
    observe_lane_custody_type: type[object],
) -> None:
    """Validate immutable lane identity without reviving semantic authority."""

    if (
        type(custody) is not _MemoryProfileLaneAdmissionCustody
        or admitted_lane is not custody.lane
        or admitted_lane.participant is not custody.participant
        or admitted_lane.operation_nonce != custody.operation_nonce
    ):
        raise _pin_unavailable()
    participant = custody.participant
    if type(lane_custody) is recall_lane_custody_type:
        if type(participant) is not PreparedMemoryRecallParticipant or type(admitted_lane) not in (
            _MaterializedMemoryRecallParticipant,
            _CertifiedUnpinnedMemoryRecallParticipant,
        ):
            raise _pin_unavailable()
    elif type(lane_custody) is observe_lane_custody_type:
        if (
            type(participant) is not PreparedMemoryObserveParticipant
            or type(admitted_lane)
            not in (
                _MaterializedMemoryObserveParticipant,
                _CertifiedUnpinnedMemoryObserveParticipant,
            )
            or not _resolve_memory_observe_execution_profile(
                participant=participant
            ).persistence_admitted
        ):
            raise _pin_unavailable()
    else:
        raise _pin_unavailable()


class _MemoryProfileLaneStateMixin:
    __slots__ = ()

    def _revalidate_lane_snapshot(
        self,
        *,
        expected_state: str,
        expected_claim_mode: str | None,
    ) -> None:
        with self._MemoryProfileLaneExecutionCustody__lock:
            if (
                self._MemoryProfileLaneExecutionCustody__state != expected_state
                or self._MemoryProfileLaneExecutionCustody__claim_mode != expected_claim_mode
            ):
                raise _pin_unavailable()
            capsule = self._MemoryProfileLaneExecutionCustody__capsule
            prepared_owner = self._MemoryProfileLaneExecutionCustody__prepared_owner
            participant_seal = self._MemoryProfileLaneExecutionCustody__participant_seal
            ordinal = self._MemoryProfileLaneExecutionCustody__ordinal
        prepared_owner._revalidate_profile_lane_execution_owner(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            lane_custody=self,
        )
        capsule._revalidate_profile_lane_execution_custody(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=prepared_owner,
            lane_custody=self,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        prepared_owner._revalidate_profile_lane_execution_owner(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            lane_custody=self,
        )
        with self._MemoryProfileLaneExecutionCustody__lock:
            if (
                self._MemoryProfileLaneExecutionCustody__state != expected_state
                or self._MemoryProfileLaneExecutionCustody__claim_mode != expected_claim_mode
                or self._MemoryProfileLaneExecutionCustody__capsule is not capsule
                or self._MemoryProfileLaneExecutionCustody__prepared_owner is not prepared_owner
                or self._MemoryProfileLaneExecutionCustody__participant_seal is not participant_seal
                or self._MemoryProfileLaneExecutionCustody__ordinal != ordinal
            ):
                raise _pin_unavailable()

    def _local_claimed_effect_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> tuple[
        object,
        _MemoryProfilePreparedCoordinationOwner,
        _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        int,
    ]:
        """Validate exact local custody without making a new semantic admission."""

        self._require_lane_guard(_guard)
        self._require_lane_prepared_owner(prepared_owner)
        expected_claim_mode = (
            "recall"
            if self._is_exact_memory_recall_profile_lane_execution_custody(self)
            else "observe"
        )
        with self._MemoryProfileLaneExecutionCustody__lock:
            if (
                self._MemoryProfileLaneExecutionCustody__state != "effect_taken"
                or self._MemoryProfileLaneExecutionCustody__claim_mode != expected_claim_mode
            ):
                raise _pin_unavailable()
            return (
                self._MemoryProfileLaneExecutionCustody__capsule,
                self._MemoryProfileLaneExecutionCustody__prepared_owner,
                self._MemoryProfileLaneExecutionCustody__participant_seal,
                self._MemoryProfileLaneExecutionCustody__ordinal,
            )

    def _local_persistence_denied_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> tuple[
        object,
        _MemoryProfilePreparedCoordinationOwner,
        _MemoryObserveParticipantCallerSeal,
        int,
    ]:
        """Validate the exact local custody of one omission outcome."""

        self._require_lane_guard(_guard)
        self._require_lane_prepared_owner(prepared_owner)
        if not self._is_exact_memory_observe_profile_lane_execution_custody(self):
            raise _pin_unavailable()
        with self._MemoryProfileLaneExecutionCustody__lock:
            if (
                self._MemoryProfileLaneExecutionCustody__state != "outcome_taken"
                or self._MemoryProfileLaneExecutionCustody__claim_mode != "persistence_denied"
                or type(self._MemoryProfileLaneExecutionCustody__participant_seal)
                is not _MemoryObserveParticipantCallerSeal
            ):
                raise _pin_unavailable()
            return (
                self._MemoryProfileLaneExecutionCustody__capsule,
                self._MemoryProfileLaneExecutionCustody__prepared_owner,
                self._MemoryProfileLaneExecutionCustody__participant_seal,
                self._MemoryProfileLaneExecutionCustody__ordinal,
            )

    def _local_reserved_transaction_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        transaction_attempt: _MemoryProfileProviderDatabaseTransactionAttempt,
    ) -> tuple[
        object,
        _MemoryProfilePreparedCoordinationOwner,
        _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        int,
    ]:
        """Retain only the exact identity of a capsule-registered transaction."""

        self._require_lane_guard(_guard)
        self._require_lane_prepared_owner(prepared_owner)
        if type(transaction_attempt) is not _MemoryProfileProviderDatabaseTransactionAttempt:
            raise _pin_unavailable()
        expected_claim_mode = (
            "recall"
            if self._is_exact_memory_recall_profile_lane_execution_custody(self)
            else "observe"
        )
        with self._MemoryProfileLaneExecutionCustody__lock:
            if (
                self._MemoryProfileLaneExecutionCustody__state
                not in ("effect_taken", "releasing", "spent", "revoked")
                or self._MemoryProfileLaneExecutionCustody__claim_mode != expected_claim_mode
            ):
                raise _pin_unavailable()
            return (
                self._MemoryProfileLaneExecutionCustody__capsule,
                self._MemoryProfileLaneExecutionCustody__prepared_owner,
                self._MemoryProfileLaneExecutionCustody__participant_seal,
                self._MemoryProfileLaneExecutionCustody__ordinal,
            )

    def _local_profile_database_failure_cleanup_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> tuple[
        object,
        _MemoryProfilePreparedCoordinationOwner,
        _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        int,
    ]:
        """Retain exact cleanup ownership without granting a provider operation."""

        self._require_lane_guard(_guard)
        self._require_lane_prepared_owner(prepared_owner)
        expected_claim_mode = (
            "recall"
            if self._is_exact_memory_recall_profile_lane_execution_custody(self)
            else "observe"
        )
        with self._MemoryProfileLaneExecutionCustody__lock:
            if (
                self._MemoryProfileLaneExecutionCustody__state
                not in ("effect_taken", "releasing", "spent", "revoked")
                or self._MemoryProfileLaneExecutionCustody__claim_mode != expected_claim_mode
            ):
                raise _pin_unavailable()
            return (
                self._MemoryProfileLaneExecutionCustody__capsule,
                self._MemoryProfileLaneExecutionCustody__prepared_owner,
                self._MemoryProfileLaneExecutionCustody__participant_seal,
                self._MemoryProfileLaneExecutionCustody__ordinal,
            )

    def _local_profile_database_cleanup_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> tuple[
        object,
        _MemoryProfilePreparedCoordinationOwner,
        _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        int,
    ]:
        """Retain only exact terminal-evidence retrieval after capsule revocation."""

        self._require_lane_guard(_guard)
        self._require_lane_prepared_owner(prepared_owner)
        expected_claim_mode = (
            "recall"
            if self._is_exact_memory_recall_profile_lane_execution_custody(self)
            else "observe"
        )
        with self._MemoryProfileLaneExecutionCustody__lock:
            if (
                self._MemoryProfileLaneExecutionCustody__state
                not in ("effect_taken", "releasing", "spent", "revoked")
                or self._MemoryProfileLaneExecutionCustody__claim_mode != expected_claim_mode
            ):
                raise _pin_unavailable()
            return (
                self._MemoryProfileLaneExecutionCustody__capsule,
                self._MemoryProfileLaneExecutionCustody__prepared_owner,
                self._MemoryProfileLaneExecutionCustody__participant_seal,
                self._MemoryProfileLaneExecutionCustody__ordinal,
            )

    def _preserve_lane_local_database_failure_or_revoke(
        self,
        *,
        capsule: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        allowed_states: tuple[str, ...],
        activation_attempt: _MemoryProfileProviderDatabaseActivationAttempt | None = None,
        terminal_claim: _MemoryProfileProviderDatabaseActivationAttempt | None = None,
        transaction_attempt: _MemoryProfileProviderDatabaseTransactionAttempt | None = None,
    ) -> None:
        if not capsule._settle_exact_profile_provider_database_failure_custody(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=prepared_owner,
            lane_custody=self,
            participant_seal=participant_seal,
            ordinal=ordinal,
            admitted_lane=admitted_lane,
            admission=admission,
            allowed_states=allowed_states,
            activation_attempt=activation_attempt,
            terminal_claim=terminal_claim,
            transaction_attempt=transaction_attempt,
        ):
            self._revoke()

    @staticmethod
    def _require_lane_guard(_guard: object) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()

    def _require_lane_prepared_owner(
        self,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> None:
        with self._MemoryProfileLaneExecutionCustody__lock:
            if prepared_owner is not self._MemoryProfileLaneExecutionCustody__prepared_owner:
                raise _pin_unavailable()


__all__: tuple[str, ...] = ()
