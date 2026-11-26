from __future__ import annotations

from pathlib import Path

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryObserveParticipantCallerSeal,
    _MemoryRecallParticipantCallerSeal,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
    _pin_unavailable,
    _validate_operation_nonce,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)

from .admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
    _AdmittedMemoryObserveLane,
    _AdmittedMemoryRecallLane,
    _MemoryProfilePreparedCoordinationOwner,
)


class _MemoryProfileLaneClaimsMixin:
    __slots__ = ()

    def _require_ready_fanout_link(
        self,
        *,
        _guard: object,
        capsule: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> None:
        """Check only this lane's local custody during a callback-free batch read."""
        self._require_lane_guard(_guard)
        if self._is_exact_memory_recall_profile_lane_execution_custody(self):
            seal_type = _MemoryRecallParticipantCallerSeal
        elif self._is_exact_memory_observe_profile_lane_execution_custody(self):
            seal_type = _MemoryObserveParticipantCallerSeal
        else:
            raise _pin_unavailable()
        if type(participant_seal) is not seal_type or type(ordinal) is not int or ordinal < 0:
            raise _pin_unavailable()
        with self._MemoryProfileLaneExecutionCustody__lock:
            if (
                self._MemoryProfileLaneExecutionCustody__state != "ready"
                or self._MemoryProfileLaneExecutionCustody__claim_mode is not None
                or self._MemoryProfileLaneExecutionCustody__capsule is not capsule
                or self._MemoryProfileLaneExecutionCustody__prepared_owner is not prepared_owner
                or self._MemoryProfileLaneExecutionCustody__participant_seal is not participant_seal
                or type(self._MemoryProfileLaneExecutionCustody__ordinal) is not int
                or self._MemoryProfileLaneExecutionCustody__ordinal != ordinal
            ):
                raise _pin_unavailable()

    def _participant_and_operation_nonce_for_fanout(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> tuple[
        PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
        str,
    ]:
        try:
            self._require_lane_guard(_guard)
            self._require_lane_prepared_owner(prepared_owner)
            self._revalidate_lane_snapshot(expected_state="ready", expected_claim_mode=None)
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "ready"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode is not None
                ):
                    raise _pin_unavailable()
                capsule = self._MemoryProfileLaneExecutionCustody__capsule
                prepared_owner = self._MemoryProfileLaneExecutionCustody__prepared_owner
                participant_seal = self._MemoryProfileLaneExecutionCustody__participant_seal
                ordinal = self._MemoryProfileLaneExecutionCustody__ordinal
            participant, operation_nonce = capsule._profile_lane_fanout_identity(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=prepared_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            self._revalidate_lane_snapshot(expected_state="ready", expected_claim_mode=None)
            return participant, operation_nonce
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _revalidate_claimed_for_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> None:
        try:
            self._require_lane_guard(_guard)
            self._require_lane_prepared_owner(prepared_owner)
            expected_claim_mode = (
                "recall"
                if self._is_exact_memory_recall_profile_lane_execution_custody(self)
                else "observe"
            )
            self._revalidate_lane_snapshot(
                expected_state="effect_taken",
                expected_claim_mode=expected_claim_mode,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _admitted_lane_for_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane:
        try:
            self._require_lane_guard(_guard)
            self._require_lane_prepared_owner(prepared_owner)
            expected_claim_mode = (
                "recall"
                if self._is_exact_memory_recall_profile_lane_execution_custody(self)
                else "observe"
            )
            self._revalidate_lane_snapshot(
                expected_state="claimed",
                expected_claim_mode=expected_claim_mode,
            )
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "claimed"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode != expected_claim_mode
                ):
                    raise _pin_unavailable()
                capsule = self._MemoryProfileLaneExecutionCustody__capsule
                bound_owner = self._MemoryProfileLaneExecutionCustody__prepared_owner
                participant_seal = self._MemoryProfileLaneExecutionCustody__participant_seal
                ordinal = self._MemoryProfileLaneExecutionCustody__ordinal
                self._MemoryProfileLaneExecutionCustody__state = "taking_effect"
            lane = capsule._profile_lane_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            self._revalidate_lane_snapshot(
                expected_state="taking_effect",
                expected_claim_mode=expected_claim_mode,
            )
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "taking_effect"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode != expected_claim_mode
                ):
                    raise _pin_unavailable()
                self._MemoryProfileLaneExecutionCustody__state = "effect_taken"
            self._revalidate_claimed_for_effect(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            return lane
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _take_semantic_effect_for_profile_fanout(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        participant: PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
        operation_nonce: str,
    ) -> _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane:
        """Take one pre-snapshotted lane without revalidating its siblings."""

        try:
            self._require_lane_guard(_guard)
            self._require_lane_prepared_owner(prepared_owner)
            _validate_operation_nonce(operation_nonce)
            if self._is_exact_memory_recall_profile_lane_execution_custody(self):
                claim_mode = "recall"
                participant_type = PreparedMemoryRecallParticipant
            elif self._is_exact_memory_observe_profile_lane_execution_custody(self):
                claim_mode = "observe"
                participant_type = PreparedMemoryObserveParticipant
            else:
                raise _pin_unavailable()
            if type(participant) is not participant_type:
                raise _pin_unavailable()
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "ready"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode is not None
                ):
                    raise _pin_unavailable()
                capsule = self._MemoryProfileLaneExecutionCustody__capsule
                bound_owner = self._MemoryProfileLaneExecutionCustody__prepared_owner
                participant_seal = self._MemoryProfileLaneExecutionCustody__participant_seal
                ordinal = self._MemoryProfileLaneExecutionCustody__ordinal
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            current_participant, current_nonce = capsule._profile_lane_fanout_identity(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            if current_participant is not participant or current_nonce != operation_nonce:
                raise _pin_unavailable()
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "ready"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode is not None
                    or self._MemoryProfileLaneExecutionCustody__capsule is not capsule
                    or self._MemoryProfileLaneExecutionCustody__prepared_owner is not bound_owner
                    or self._MemoryProfileLaneExecutionCustody__participant_seal
                    is not participant_seal
                    or self._MemoryProfileLaneExecutionCustody__ordinal != ordinal
                ):
                    raise _pin_unavailable()
                self._MemoryProfileLaneExecutionCustody__state = "claiming"
                self._MemoryProfileLaneExecutionCustody__claim_mode = claim_mode
            capsule._claim_profile_lane_execution(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                claim_mode=claim_mode,
            )
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "claiming"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode != claim_mode
                ):
                    raise _pin_unavailable()
                self._MemoryProfileLaneExecutionCustody__state = "taking_effect"
            admitted_lane = capsule._profile_lane_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "taking_effect"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode != claim_mode
                ):
                    raise _pin_unavailable()
                self._MemoryProfileLaneExecutionCustody__state = "effect_taken"
            if (
                admitted_lane.participant is not participant
                or admitted_lane.operation_nonce != operation_nonce
            ):
                raise _pin_unavailable()
            return admitted_lane
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _take_persistence_denied_outcome_for_profile_fanout(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        participant: PreparedMemoryObserveParticipant,
        operation_nonce: str,
    ) -> None:
        """Take one pre-snapshotted no-persistence outcome lane."""

        try:
            self._require_lane_guard(_guard)
            self._require_lane_prepared_owner(prepared_owner)
            _validate_operation_nonce(operation_nonce)
            if (
                not self._is_exact_memory_observe_profile_lane_execution_custody(self)
                or type(participant) is not PreparedMemoryObserveParticipant
            ):
                raise _pin_unavailable()
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "ready"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode is not None
                ):
                    raise _pin_unavailable()
                capsule = self._MemoryProfileLaneExecutionCustody__capsule
                bound_owner = self._MemoryProfileLaneExecutionCustody__prepared_owner
                participant_seal = self._MemoryProfileLaneExecutionCustody__participant_seal
                ordinal = self._MemoryProfileLaneExecutionCustody__ordinal
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            current_participant, current_nonce = capsule._profile_lane_fanout_identity(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            if current_participant is not participant or current_nonce != operation_nonce:
                raise _pin_unavailable()
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "ready"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode is not None
                    or self._MemoryProfileLaneExecutionCustody__capsule is not capsule
                    or self._MemoryProfileLaneExecutionCustody__prepared_owner is not bound_owner
                    or self._MemoryProfileLaneExecutionCustody__participant_seal
                    is not participant_seal
                    or self._MemoryProfileLaneExecutionCustody__ordinal != ordinal
                ):
                    raise _pin_unavailable()
                self._MemoryProfileLaneExecutionCustody__state = "claiming"
                self._MemoryProfileLaneExecutionCustody__claim_mode = "persistence_denied"
            capsule._claim_profile_lane_execution(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                claim_mode="persistence_denied",
            )
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "claiming"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode != "persistence_denied"
                ):
                    raise _pin_unavailable()
                self._MemoryProfileLaneExecutionCustody__state = "taking_outcome"
            outcome_participant, outcome_nonce = capsule._profile_lane_persistence_denied_identity(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "taking_outcome"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode != "persistence_denied"
                ):
                    raise _pin_unavailable()
                self._MemoryProfileLaneExecutionCustody__state = "outcome_taken"
            if outcome_participant is not participant or outcome_nonce != operation_nonce:
                raise _pin_unavailable()
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _revalidate_claimed_execution_host(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
    ) -> None:
        """Join caller-supplied composition inputs to the capsule-owned host."""

        try:
            self._require_lane_guard(_guard)
            self._require_lane_prepared_owner(prepared_owner)
            with self._MemoryProfileLaneExecutionCustody__lock:
                claim_mode = self._MemoryProfileLaneExecutionCustody__claim_mode
                if claim_mode in ("recall", "observe"):
                    expected_state = "effect_taken"
                elif claim_mode == "persistence_denied":
                    expected_state = "outcome_taken"
                else:
                    raise _pin_unavailable()
            self._revalidate_lane_snapshot(
                expected_state=expected_state,
                expected_claim_mode=claim_mode,
            )
            with self._MemoryProfileLaneExecutionCustody__lock:
                capsule = self._MemoryProfileLaneExecutionCustody__capsule
                bound_owner = self._MemoryProfileLaneExecutionCustody__prepared_owner
                participant_seal = self._MemoryProfileLaneExecutionCustody__participant_seal
                ordinal = self._MemoryProfileLaneExecutionCustody__ordinal
            capsule._revalidate_profile_lane_execution_host(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
            )
            self._revalidate_lane_snapshot(
                expected_state=expected_state,
                expected_claim_mode=claim_mode,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _embedding_operation_inputs(self, *, _guard, prepared_owner, outer_in_session):
        from .profile_participant_admission import _profile_embedding_inputs

        identity = self._local_claimed_effect_identity(
            _guard=_guard,
            prepared_owner=prepared_owner,
        )
        return _profile_embedding_inputs(
            self,
            identity,
            outer_in_session=outer_in_session,
        )

    def _revalidate_claimed_semantic_currentness(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        storage_session=None,
        transaction_scope=None,
    ) -> str | None:
        """Inspect one lane's runtime and authority at the same owned read point."""

        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self._local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            state = capsule._revalidate_profile_lane_execution_host(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                inspect_authority=True,
                storage_session=storage_session,
                transaction_scope=transaction_scope,
            )
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            current_identity = self._local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            if (
                current_identity[0] is not capsule
                or current_identity[1] is not bound_owner
                or current_identity[2] is not participant_seal
                or current_identity[3] != ordinal
            ):
                raise _pin_unavailable()
            return state
        except _MemoryActiveGenerationPinUnavailable:
            raise
        except Exception:
            raise _pin_unavailable() from None
        except BaseException:
            raise

    def _revalidate_claimed_persistence_denied_host(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
    ) -> None:
        """Join one claimed omission outcome to its exact profile host."""

        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self._local_persistence_denied_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            capsule._revalidate_profile_lane_execution_host(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
            )
            bound_owner._revalidate_profile_lane_execution_owner(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                lane_custody=self,
            )
            current_identity = self._local_persistence_denied_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            if (
                current_identity[0] is not capsule
                or current_identity[1] is not bound_owner
                or current_identity[2] is not participant_seal
                or current_identity[3] != ordinal
            ):
                raise _pin_unavailable()
        except _MemoryActiveGenerationPinUnavailable:
            raise
        except Exception:
            raise _pin_unavailable() from None
        except BaseException:
            raise

    def _participant_and_operation_nonce_for_persistence_denied_outcome(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> tuple[PreparedMemoryObserveParticipant, str]:
        try:
            self._require_lane_guard(_guard)
            self._require_lane_prepared_owner(prepared_owner)
            if not self._is_exact_memory_observe_profile_lane_execution_custody(self):
                raise _pin_unavailable()
            self._revalidate_lane_snapshot(
                expected_state="claimed",
                expected_claim_mode="persistence_denied",
            )
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "claimed"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode != "persistence_denied"
                ):
                    raise _pin_unavailable()
                capsule = self._MemoryProfileLaneExecutionCustody__capsule
                bound_owner = self._MemoryProfileLaneExecutionCustody__prepared_owner
                participant_seal = self._MemoryProfileLaneExecutionCustody__participant_seal
                ordinal = self._MemoryProfileLaneExecutionCustody__ordinal
                self._MemoryProfileLaneExecutionCustody__state = "taking_outcome"
            participant, operation_nonce = capsule._profile_lane_persistence_denied_identity(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            self._revalidate_lane_snapshot(
                expected_state="taking_outcome",
                expected_claim_mode="persistence_denied",
            )
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "taking_outcome"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode != "persistence_denied"
                ):
                    raise _pin_unavailable()
                self._MemoryProfileLaneExecutionCustody__state = "outcome_taken"
            self._revalidate_lane_snapshot(
                expected_state="outcome_taken",
                expected_claim_mode="persistence_denied",
            )
            return participant, operation_nonce
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _release_after_invocation(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> None:
        try:
            self._require_lane_guard(_guard)
            self._require_lane_prepared_owner(prepared_owner)
            with self._MemoryProfileLaneExecutionCustody__lock:
                claim_mode = self._MemoryProfileLaneExecutionCustody__claim_mode
                if claim_mode in ("recall", "observe"):
                    expected_state = "effect_taken"
                elif claim_mode == "persistence_denied":
                    expected_state = "outcome_taken"
                else:
                    raise _pin_unavailable()
                if self._MemoryProfileLaneExecutionCustody__state != expected_state:
                    raise _pin_unavailable()
                capsule = self._MemoryProfileLaneExecutionCustody__capsule
                participant_seal = self._MemoryProfileLaneExecutionCustody__participant_seal
                ordinal = self._MemoryProfileLaneExecutionCustody__ordinal
                self._MemoryProfileLaneExecutionCustody__state = "releasing"
            capsule._release_profile_lane_execution(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=prepared_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "releasing"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode != claim_mode
                ):
                    raise _pin_unavailable()
                self._MemoryProfileLaneExecutionCustody__state = "spent"
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _revoke(self) -> None:
        with self._MemoryProfileLaneExecutionCustody__lock:
            self._MemoryProfileLaneExecutionCustody__state = "revoked"
            capsule = self._MemoryProfileLaneExecutionCustody__capsule
        capsule._revoke_no_raise()

    def _revoke_from_capsule(self) -> None:
        with self._MemoryProfileLaneExecutionCustody__lock:
            self._MemoryProfileLaneExecutionCustody__state = "revoked"

    def _is_exact_capsule_link(
        self,
        *,
        capsule: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> bool:
        with self._MemoryProfileLaneExecutionCustody__lock:
            return (
                self._MemoryProfileLaneExecutionCustody__capsule is capsule
                and self._MemoryProfileLaneExecutionCustody__prepared_owner is prepared_owner
                and self._MemoryProfileLaneExecutionCustody__participant_seal is participant_seal
                and self._MemoryProfileLaneExecutionCustody__ordinal == ordinal
            )

    def _claim(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        claim_mode: str,
    ) -> None:
        try:
            self._require_lane_guard(_guard)
            self._require_lane_prepared_owner(prepared_owner)
            if self._is_exact_memory_recall_profile_lane_execution_custody(self):
                valid_modes = ("recall",)
            elif self._is_exact_memory_observe_profile_lane_execution_custody(self):
                valid_modes = ("observe", "persistence_denied")
            else:
                raise _pin_unavailable()
            if claim_mode not in valid_modes:
                raise _pin_unavailable()
            self._revalidate_lane_snapshot(expected_state="ready", expected_claim_mode=None)
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "ready"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode is not None
                ):
                    raise _pin_unavailable()
                capsule = self._MemoryProfileLaneExecutionCustody__capsule
                prepared_owner = self._MemoryProfileLaneExecutionCustody__prepared_owner
                participant_seal = self._MemoryProfileLaneExecutionCustody__participant_seal
                ordinal = self._MemoryProfileLaneExecutionCustody__ordinal
                self._MemoryProfileLaneExecutionCustody__state = "claiming"
                self._MemoryProfileLaneExecutionCustody__claim_mode = claim_mode
            capsule._claim_profile_lane_execution(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=prepared_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                claim_mode=claim_mode,
            )
            with self._MemoryProfileLaneExecutionCustody__lock:
                if (
                    self._MemoryProfileLaneExecutionCustody__state != "claiming"
                    or self._MemoryProfileLaneExecutionCustody__claim_mode != claim_mode
                ):
                    raise _pin_unavailable()
                self._MemoryProfileLaneExecutionCustody__state = "claimed"
            self._revalidate_lane_snapshot(
                expected_state="claimed",
                expected_claim_mode=claim_mode,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise


__all__: tuple[str, ...] = ()
