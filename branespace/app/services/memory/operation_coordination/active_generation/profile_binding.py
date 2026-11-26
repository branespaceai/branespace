from __future__ import annotations

from pathlib import Path

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.memory.operation_authority.caller_execution_identity import (
    _MemoryProfileCallerExecutionIdentity,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _FinalizedMemoryObserveCallerSeal,
    _FinalizedMemoryRecallCallerSeal,
    _MemoryObserveParticipantCallerSeal,
    _MemoryRecallParticipantCallerSeal,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
    _pin_unavailable,
    _validate_operation_nonce,
)
from branespace.app.services.memory.operation_contracts.execution_profiles import (
    _resolve_memory_observe_execution_profile,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)

from .admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
    _MEMORY_PROFILE_PREPARED_COORDINATION_OWNER_GUARD,
    _AdmittedMemoryObserveLane,
    _AdmittedMemoryRecallLane,
    _MemoryProfilePreparedCoordinationOwner,
    _require_memory_profile_lane_admission_custody_current,
)


class _MemoryProfileBindingMixin:
    __slots__ = ()

    def _bind(
        self,
        *,
        admitted_plan: object,
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        lanes: tuple[_AdmittedMemoryRecallLane, ...] | tuple[_AdmittedMemoryObserveLane, ...],
    ) -> None:
        try:
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                if (
                    self._VolatileMemoryProfilePlanCoordinationCapsule__state != "unbound"
                    or not (
                        self._is_exact_admitted_memory_recall_profile_plan(admitted_plan)
                        or self._is_exact_admitted_memory_observe_profile_plan(admitted_plan)
                    )
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__owner is not None
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__lanes is not None
                    or final_plan
                    is not self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
                ):
                    self._VolatileMemoryProfilePlanCoordinationCapsule__state = "revoked"
                    raise _pin_unavailable()
                self._validate_static_custody()
                if len(lanes) != len(
                    self._VolatileMemoryProfilePlanCoordinationCapsule__admissions
                ) or any(
                    lane is not admission.lane
                    for lane, admission in zip(
                        lanes,
                        self._VolatileMemoryProfilePlanCoordinationCapsule__admissions,
                        strict=True,
                    )
                ):
                    self._VolatileMemoryProfilePlanCoordinationCapsule__state = "revoked"
                    raise _pin_unavailable()
                for (
                    custody
                ) in self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody:
                    custody.semantic_claim._claim_for_semantic_invocation()
                self._VolatileMemoryProfilePlanCoordinationCapsule__owner = admitted_plan
                self._VolatileMemoryProfilePlanCoordinationCapsule__lanes = lanes
                self._VolatileMemoryProfilePlanCoordinationCapsule__state = "ready"
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _take_for_profile_coordination(
        self,
        *,
        admitted_plan: object,
        lanes: tuple[_AdmittedMemoryRecallLane, ...] | tuple[_AdmittedMemoryObserveLane, ...],
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        runtime: PluginRuntimeLoadingResult,
        caller_activation: ActivatedPluginManifestDigest,
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> object:
        try:
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                if (
                    self._VolatileMemoryProfilePlanCoordinationCapsule__state != "ready"
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__owner
                    is not admitted_plan
                    or type(lanes) is not tuple
                    or lanes is not self._VolatileMemoryProfilePlanCoordinationCapsule__lanes
                    or object.__getattribute__(admitted_plan, "plan") is not final_plan
                    or object.__getattribute__(admitted_plan, "lanes") is not lanes
                    or app_home != self._VolatileMemoryProfilePlanCoordinationCapsule__app_home
                    or plugin_source_roots
                    != self._VolatileMemoryProfilePlanCoordinationCapsule__plugin_source_roots
                    or mounted_runtime
                    is not self._VolatileMemoryProfilePlanCoordinationCapsule__mounted_runtime
                    or runtime is not self._VolatileMemoryProfilePlanCoordinationCapsule__runtime
                    or caller_activation
                    is not self._VolatileMemoryProfilePlanCoordinationCapsule__caller_activation
                    or final_plan
                    is not self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
                ):
                    self._VolatileMemoryProfilePlanCoordinationCapsule__state = "revoked"
                    raise _pin_unavailable()
                self._validate_static_custody()
                self._VolatileMemoryProfilePlanCoordinationCapsule__state = "transferred"
                return self
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _revalidate_for_profile_authority(
        self,
        *,
        admitted_plan: object,
        lanes: tuple[_AdmittedMemoryRecallLane, ...] | tuple[_AdmittedMemoryObserveLane, ...],
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        storage_session=None,
    ) -> None:
        """Recheck a ready profile without transferring semantic custody."""

        try:
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                if (
                    self._VolatileMemoryProfilePlanCoordinationCapsule__state != "ready"
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__owner
                    is not admitted_plan
                    or type(lanes) is not tuple
                    or lanes is not self._VolatileMemoryProfilePlanCoordinationCapsule__lanes
                    or object.__getattribute__(admitted_plan, "plan") is not final_plan
                    or object.__getattribute__(admitted_plan, "lanes") is not lanes
                    or final_plan
                    is not self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
                ):
                    raise _pin_unavailable()
            self._validate_static_custody()
            self._validate_runtime_currentness(storage_session=storage_session)
            self._validate_static_custody()
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                if (
                    self._VolatileMemoryProfilePlanCoordinationCapsule__state != "ready"
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__owner
                    is not admitted_plan
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__lanes is not lanes
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
                    is not final_plan
                ):
                    raise _pin_unavailable()
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _join_finalized_profile_caller(
        self,
        *,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ) -> None:
        """Legacy ADR-121 adapter; the capsule retains only the closed identity."""

        try:
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                final_plan = self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
            execution_identity = self._legacy_execution_identity_for_caller(
                binding=binding,
                authority_scope=authority_scope,
                caller_seal=caller_seal,
                final_plan=final_plan,
            )
            self._join_finalized_profile_caller_execution_identity(
                execution_identity=execution_identity,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_join_candidate_no_raise(caller_seal)
            raise
        except Exception:
            self._revoke_join_candidate_no_raise(caller_seal)
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_join_candidate_no_raise(caller_seal)
            raise

    def _join_finalized_profile_caller_execution_identity(
        self,
        *,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
        storage_session=None,
    ) -> None:
        try:
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                if (
                    self._VolatileMemoryProfilePlanCoordinationCapsule__state != "transferred"
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity
                    is not None
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner
                    is not None
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__caller_seal is not None
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals
                    is not None
                ):
                    raise _pin_unavailable()
                final_plan = self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
            self._validate_finalized_profile_caller(
                final_plan=final_plan,
                execution_identity=execution_identity,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
            self._validate_runtime_currentness(storage_session=storage_session)
            self._validate_finalized_profile_caller(
                final_plan=final_plan,
                execution_identity=execution_identity,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                if (
                    self._VolatileMemoryProfilePlanCoordinationCapsule__state != "transferred"
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
                    is not final_plan
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity
                    is not None
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner
                    is not None
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__caller_seal is not None
                    or self._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals
                    is not None
                ):
                    raise _pin_unavailable()
                self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity = (
                    execution_identity
                )
                self._VolatileMemoryProfilePlanCoordinationCapsule__caller_seal = caller_seal
                self._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals = (
                    participant_seals
                )
                self._VolatileMemoryProfilePlanCoordinationCapsule__state = "joined"
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_join_candidate_no_raise(caller_seal)
            raise
        except Exception:
            self._revoke_join_candidate_no_raise(caller_seal)
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_join_candidate_no_raise(caller_seal)
            raise

    def _revalidate_joined_profile_coordination(
        self,
        *,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ) -> None:
        """Legacy ADR-121 adapter for an already joined capsule."""

        try:
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                final_plan = self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
            execution_identity = self._legacy_execution_identity_for_caller(
                binding=binding,
                authority_scope=authority_scope,
                caller_seal=caller_seal,
                final_plan=final_plan,
            )
            self._revalidate_joined_profile_coordination_execution_identity(
                execution_identity=execution_identity,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _revalidate_joined_profile_coordination_execution_identity(
        self,
        *,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ) -> None:
        try:
            self._revalidate_profile_coordination_snapshot(
                expected_state="joined",
                prepared_owner=None,
                execution_identity=execution_identity,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _bind_prepared_profile_coordination(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ) -> None:
        """Legacy ADR-121 adapter for prepared-owner custody."""

        try:
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                final_plan = self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
            execution_identity = self._legacy_execution_identity_for_caller(
                binding=binding,
                authority_scope=authority_scope,
                caller_seal=caller_seal,
                final_plan=final_plan,
            )
            self._bind_prepared_profile_coordination_execution_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
                execution_identity=execution_identity,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _bind_prepared_profile_coordination_execution_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
        storage_session=None,
    ) -> None:
        try:
            with self._runtime_read(storage_session=storage_session) as (session, observed):
                if (
                    _guard is not _MEMORY_PROFILE_PREPARED_COORDINATION_OWNER_GUARD
                    or prepared_owner is None
                ):
                    raise _pin_unavailable()
                self._revalidate_profile_coordination_snapshot(
                    expected_state="joined",
                    prepared_owner=None,
                    execution_identity=execution_identity,
                    caller_seal=caller_seal,
                    participant_seals=participant_seals,
                    runtime_observation=observed,
                    storage_session=session,
                )
                with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                    if (
                        self._VolatileMemoryProfilePlanCoordinationCapsule__state != "joined"
                        or self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner
                        is not None
                        or self._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies
                        is not None
                        or self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity
                        is not execution_identity
                        or self._VolatileMemoryProfilePlanCoordinationCapsule__caller_seal
                        is not caller_seal
                        or self._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals
                        is not participant_seals
                    ):
                        raise _pin_unavailable()
                    if (
                        type(self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan)
                        is PreparedMemoryRecallPlan
                    ):
                        lane_custody_type = (
                            self._memory_recall_profile_lane_execution_custody_type()
                        )
                    elif (
                        type(self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan)
                        is PreparedMemoryObservePlan
                    ):
                        lane_custody_type = (
                            self._memory_observe_profile_lane_execution_custody_type()
                        )
                    else:
                        raise _pin_unavailable()
                    lane_execution_custodies = tuple(
                        lane_custody_type(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            capsule=self,
                            prepared_owner=prepared_owner,
                            participant_seal=participant_seal,
                            ordinal=ordinal,
                        )
                        for ordinal, participant_seal in enumerate(participant_seals)
                    )
                    self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner = (
                        prepared_owner
                    )
                    self._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies = (
                        lane_execution_custodies
                    )
                    self._VolatileMemoryProfilePlanCoordinationCapsule__state = "prepared"
                self._revalidate_profile_coordination_snapshot(
                    expected_state="prepared",
                    prepared_owner=prepared_owner,
                    execution_identity=execution_identity,
                    caller_seal=caller_seal,
                    participant_seals=participant_seals,
                    runtime_observation=observed,
                    storage_session=session,
                )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _profile_fanout_inputs_structure(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> tuple[
        tuple[object, ...],
        tuple[tuple[PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant, str], ...],
    ]:
        """Collect one exact ready-lane vector without refreshing sibling runtimes."""
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
                or self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner
                is not prepared_owner
                or self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity
                is not execution_identity
                or self._VolatileMemoryProfilePlanCoordinationCapsule__caller_seal
                is not caller_seal
                or self._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals
                is not participant_seals
                or self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan is not final_plan
            ):
                raise _pin_unavailable()
            lane_custodies = (
                self._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies
            )
            admissions = self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody
        self._validate_finalized_profile_caller(
            final_plan=final_plan,
            execution_identity=execution_identity,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        if type(final_plan) is PreparedMemoryRecallPlan:
            lane_type = self._memory_recall_profile_lane_execution_custody_type()
        elif type(final_plan) is PreparedMemoryObservePlan:
            lane_type = self._memory_observe_profile_lane_execution_custody_type()
        else:
            raise _pin_unavailable()
        if (
            type(lane_custodies) is not tuple
            or type(admissions) is not tuple
            or len(lane_custodies) != len(final_plan.participants)
            or len(admissions) != len(lane_custodies)
            or any(type(lane) is not lane_type for lane in lane_custodies)
        ):
            raise _pin_unavailable()
        identities = []
        for ordinal, (lane, custody, participant, seal) in enumerate(
            zip(lane_custodies, admissions, final_plan.participants, participant_seals, strict=True)
        ):
            lane._require_ready_fanout_link(
                _guard=_guard,
                capsule=self,
                prepared_owner=prepared_owner,
                participant_seal=seal,
                ordinal=ordinal,
            )
            if (
                _require_memory_profile_lane_admission_custody_current(
                    admission=custody.admission,
                    custody=custody,
                    plan_snapshot=self._profile_plan_metadata_snapshot(),
                )
                is not participant
            ):
                raise _pin_unavailable()
            _validate_operation_nonce(custody.operation_nonce)
            identities.append((participant, custody.operation_nonce))
        self._validate_finalized_profile_caller(
            final_plan=final_plan,
            execution_identity=execution_identity,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        for ordinal, (lane, seal) in enumerate(zip(lane_custodies, participant_seals, strict=True)):
            lane._require_ready_fanout_link(
                _guard=_guard,
                capsule=self,
                prepared_owner=prepared_owner,
                participant_seal=seal,
                ordinal=ordinal,
            )
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
                or self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner
                is not prepared_owner
                or self._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity
                is not execution_identity
                or self._VolatileMemoryProfilePlanCoordinationCapsule__caller_seal
                is not caller_seal
                or self._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals
                is not participant_seals
                or self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan is not final_plan
                or self._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies
                is not lane_custodies
                or self._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody
                is not admissions
            ):
                raise _pin_unavailable()
        return lane_custodies, tuple(identities)

    def _ordered_profile_lane_execution_custodies(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ) -> tuple[object, ...] | tuple[object, ...]:
        """Legacy ADR-121 adapter for ordered lane custody."""

        try:
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                final_plan = self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
            execution_identity = self._legacy_execution_identity_for_caller(
                binding=binding,
                authority_scope=authority_scope,
                caller_seal=caller_seal,
                final_plan=final_plan,
            )
            return self._ordered_profile_lane_execution_custodies_execution_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
                execution_identity=execution_identity,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _ordered_profile_lane_execution_custodies_execution_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
    ) -> tuple[object, ...] | tuple[object, ...]:
        try:
            if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
                raise _pin_unavailable()
            self._revalidate_profile_coordination_snapshot(
                expected_state="prepared",
                prepared_owner=prepared_owner,
                execution_identity=execution_identity,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                lane_custodies = (
                    self._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies
                )
                if type(lane_custodies) is not tuple:
                    raise _pin_unavailable()
                return lane_custodies
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise

    def _revalidate_profile_lane_execution_custody(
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
        execution_identity, caller_seal, participant_seals = self._profile_lane_outer_evidence(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        self._revalidate_profile_coordination_snapshot(
            expected_state="prepared",
            prepared_owner=prepared_owner,
            execution_identity=execution_identity,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )

    def _revalidate_profile_lane_execution_owner_link(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: object,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            lane_custodies = (
                self._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies
            )
            participant_seals = (
                self._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals
            )
            if (
                self._VolatileMemoryProfilePlanCoordinationCapsule__state != "prepared"
                or self._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner
                is not prepared_owner
                or type(lane_custodies) is not tuple
                or type(participant_seals) is not tuple
                or len(lane_custodies) != len(participant_seals)
            ):
                raise _pin_unavailable()
            matches = tuple(
                ordinal
                for ordinal, candidate in enumerate(lane_custodies)
                if candidate is lane_custody
            )
        if len(matches) != 1:
            raise _pin_unavailable()
        ordinal = matches[0]
        self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seals[ordinal],
            ordinal=ordinal,
        )
        self._validate_static_custody()

    def _revalidate_profile_lane_execution_host(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: object,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        inspect_authority: bool = False,
        storage_session=None,
        transaction_scope=None,
    ) -> str | None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        execution_identity, caller_seal, participant_seals = self._profile_lane_outer_evidence(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        _require_memory_profile_lane_admission_custody_current(
            admission=custody.admission,
            custody=custody,
            plan_snapshot=self._profile_plan_metadata_snapshot(),
        )
        try:
            resolved_home = resolve_home(app_home)
            if (
                type(plugin_source_roots) is not tuple
                or not plugin_source_roots
                or any(not isinstance(root, Path) for root in plugin_source_roots)
            ):
                raise ValueError
            resolved_roots = tuple(root.resolve() for root in plugin_source_roots)
        except Exception:
            raise _pin_unavailable() from None
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            owned_roots = tuple(
                root.resolve()
                for root in self._VolatileMemoryProfilePlanCoordinationCapsule__plugin_source_roots
            )
            final_plan = self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
            if (
                resolved_home != self._VolatileMemoryProfilePlanCoordinationCapsule__app_home
                or resolved_roots != owned_roots
                or mounted_runtime
                is not self._VolatileMemoryProfilePlanCoordinationCapsule__mounted_runtime
                or mounted_runtime.loading_result
                is not self._VolatileMemoryProfilePlanCoordinationCapsule__runtime
            ):
                raise _pin_unavailable()
        self._validate_finalized_profile_caller(
            final_plan=final_plan,
            execution_identity=execution_identity,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        authority_state = None
        if inspect_authority:
            from .profile_participant_admission import _inspect_profile_lane_authority

            authority_state = _inspect_profile_lane_authority(
                self,
                custody=custody,
                ordinal=ordinal,
                storage_session=storage_session,
                transaction_scope=transaction_scope,
            )
        else:
            self._validate_profile_lane_runtime_currentness(custody=custody, ordinal=ordinal)
        self._validate_finalized_profile_caller(
            final_plan=final_plan,
            execution_identity=execution_identity,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        current_custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        if current_custody is not custody:
            raise _pin_unavailable()
        with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
            if (
                resolved_home != self._VolatileMemoryProfilePlanCoordinationCapsule__app_home
                or resolved_roots != owned_roots
                or mounted_runtime
                is not self._VolatileMemoryProfilePlanCoordinationCapsule__mounted_runtime
                or mounted_runtime.loading_result
                is not self._VolatileMemoryProfilePlanCoordinationCapsule__runtime
                or self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan is not final_plan
            ):
                raise _pin_unavailable()
        return authority_state

    def _profile_lane_fanout_identity(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: object,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> tuple[
        PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant,
        str,
    ]:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = _require_memory_profile_lane_admission_custody_current(
            admission=custody.admission,
            custody=custody,
            plan_snapshot=self._profile_plan_metadata_snapshot(),
        )
        return participant, custody.operation_nonce

    def _claim_profile_lane_execution(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: object,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
        claim_mode: str,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = _require_memory_profile_lane_admission_custody_current(
            admission=custody.admission,
            custody=custody,
            plan_snapshot=self._profile_plan_metadata_snapshot(),
        )
        if self._is_exact_memory_recall_profile_lane_execution_custody(lane_custody):
            if claim_mode != "recall" or type(participant) is not PreparedMemoryRecallParticipant:
                raise _pin_unavailable()
        elif self._is_exact_memory_observe_profile_lane_execution_custody(lane_custody):
            if type(participant) is not PreparedMemoryObserveParticipant:
                raise _pin_unavailable()
            persistence_admitted = _resolve_memory_observe_execution_profile(
                participant=self._profile_participant_metadata(participant)
            ).persistence_admitted
            if (claim_mode == "observe") is not persistence_admitted or claim_mode not in (
                "observe",
                "persistence_denied",
            ):
                raise _pin_unavailable()
        else:
            raise _pin_unavailable()

    def _profile_lane_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        lane_custody: object,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        custody = self._profile_lane_admission_custody(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            participant_seal=participant_seal,
            ordinal=ordinal,
        )
        participant = custody.participant
        if self._is_exact_memory_recall_profile_lane_execution_custody(lane_custody):
            if type(participant) is not PreparedMemoryRecallParticipant:
                raise _pin_unavailable()
        elif self._is_exact_memory_observe_profile_lane_execution_custody(lane_custody):
            if (
                type(participant) is not PreparedMemoryObserveParticipant
                or not _resolve_memory_observe_execution_profile(
                    participant=self._profile_participant_metadata(participant)
                ).persistence_admitted
            ):
                raise _pin_unavailable()
        else:
            raise _pin_unavailable()
        return custody.lane

    def _revalidate_prepared_profile_coordination(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
        runtime_observation=None,
    ) -> None:
        """Legacy ADR-121 adapter for prepared coordination currentness."""

        try:
            with self._VolatileMemoryProfilePlanCoordinationCapsule__lock:
                final_plan = self._VolatileMemoryProfilePlanCoordinationCapsule__final_plan
            execution_identity = self._legacy_execution_identity_for_caller(
                binding=binding,
                authority_scope=authority_scope,
                caller_seal=caller_seal,
                final_plan=final_plan,
            )
            self._revalidate_prepared_profile_coordination_execution_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
                execution_identity=execution_identity,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
                final_plan=final_plan,
                runtime_observation=runtime_observation,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke_no_raise()
            raise
        except Exception:
            self._revoke_no_raise()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke_no_raise()
            raise


__all__: tuple[str, ...] = ()
