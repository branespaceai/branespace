from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from threading import RLock
from typing import NoReturn

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.memory.operation_authority.authority_checks import (
    _inspect_memory_plan_snapshot_authority,
    _MemoryOperationAuthorityInspectionState,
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
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
    _MEMORY_PROFILE_PREPARED_COORDINATION_OWNER_GUARD,
)
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _AdmittedMemoryObserveProfilePlan,
    _AdmittedMemoryRecallProfilePlan,
    _MemoryObserveProfileLaneExecutionCustody,
    _MemoryRecallProfileLaneExecutionCustody,
    _VolatileMemoryProfilePlanCoordinationCapsule,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryObservePlan,
    PreparedMemoryRecallParticipant,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.memory.operation_coordination.profiles.failures import (
    _UNAVAILABLE_REASON,
    _MemoryProfileCoordinationUnavailable,
    _revoke_failed_profile_coordination_no_raise,
    _revoke_on_profile_coordination_failure,
    _unavailable,
)
from branespace.app.services.memory.operation_coordination.profiles.metadata import (
    _ProfileCoordinationMetadata,
)
from branespace.app.services.memory.operation_coordination.profiles.routes import (
    _bind_prepared_coordination_route,
    _ordered_lane_custodies_route,
    _prepare_profile_coordination_route,
    _revalidate_prepared_coordination_route,
    _revalidate_retired_coordination_route,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)

__all__: tuple[str, ...] = ()

_PREPARED_COORDINATION_GUARD = object()
_PAIR_IDENTITY_GUARD = object()


class _MemoryProfileCoordinationPairIdentity:
    """Opaque identity shared only by one atomically prepared Recall/Observe pair."""

    __slots__ = ()

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _PAIR_IDENTITY_GUARD:
            raise _unavailable()


class _PreparedMemoryProfileCoordination(_ProfileCoordinationMetadata):
    __slots__ = (
        "__app_home",
        "__caller_seal",
        "__capsule",
        "__execution_identity",
        "__legacy_backed",
        "__lock",
        "__mounted_runtime",
        "__pair_identity",
        "__participant_seals",
        "__plan",
        "__source_roots",
        "__state",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        pair_identity: _MemoryProfileCoordinationPairIdentity,
        capsule: _VolatileMemoryProfilePlanCoordinationCapsule,
        caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
        participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...],
        execution_identity: _MemoryProfileCallerExecutionIdentity | None = None,
        binding: AgentRunMemoryAwareBinding | None = None,
        authority_scope: AgentRunMemoryAwareAuthorityScope | None = None,
        plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    ) -> None:
        if _guard is not _PREPARED_COORDINATION_GUARD:
            raise _unavailable()
        if type(self) is _PreparedMemoryRecallProfileCoordination:
            caller_type = _FinalizedMemoryRecallCallerSeal
            participant_seal_type = _MemoryRecallParticipantCallerSeal
            plan_type = PreparedMemoryRecallPlan
        elif type(self) is _PreparedMemoryObserveProfileCoordination:
            caller_type = _FinalizedMemoryObserveCallerSeal
            participant_seal_type = _MemoryObserveParticipantCallerSeal
            plan_type = PreparedMemoryObservePlan
        else:
            raise _unavailable()
        if (
            type(capsule) is not _VolatileMemoryProfilePlanCoordinationCapsule
            or not isinstance(app_home, Path)
            or type(source_roots) is not tuple
            or not source_roots
            or any(not isinstance(root, Path) for root in source_roots)
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(pair_identity) is not _MemoryProfileCoordinationPairIdentity
            or type(caller_seal) is not caller_type
            or type(participant_seals) is not tuple
            or any(type(seal) is not participant_seal_type for seal in participant_seals)
            or type(plan) is not plan_type
            or len(plan.participants) != len(participant_seals)
        ):
            raise _unavailable()
        if execution_identity is None:
            if (
                type(binding) is not AgentRunMemoryAwareBinding
                or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            ):
                raise _unavailable()
            execution_identity = caller_seal._execution_identity_for_coordination(plan=plan)
            execution_identity._require_exact_legacy(
                binding=binding,
                authority_scope=authority_scope,
            )
        elif (
            type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
            or binding is not None
            or authority_scope is not None
        ):
            raise _unavailable()
        self.__app_home = app_home
        self.__source_roots = source_roots
        self.__mounted_runtime = mounted_runtime
        self.__pair_identity = pair_identity
        self.__capsule = capsule
        self.__caller_seal = caller_seal
        self.__participant_seals = participant_seals
        self.__execution_identity = execution_identity
        self.__legacy_backed = binding is not None
        self.__plan = plan
        self.__state = "ready"
        self.__lock = RLock()
        with _revoke_on_profile_coordination_failure(self):
            _bind_prepared_coordination_route(
                capsule=capsule,
                guard=_MEMORY_PROFILE_PREPARED_COORDINATION_OWNER_GUARD,
                prepared_owner=self,
                execution_identity=execution_identity,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
                plan=plan,
                legacy_backed=self.__legacy_backed,
            )
            self.__revalidate_snapshot(expected_state="ready")

    @property
    def __binding(self) -> AgentRunMemoryAwareBinding:
        """Legacy inspection adapter; the prepared owner stores no raw binding."""

        binding, _authority_scope, recall_plan, observe_plan = (
            self.__execution_identity._legacy_evidence()
        )
        if self.__plan is not recall_plan and self.__plan is not observe_plan:
            raise _unavailable()
        return binding

    @property
    def __authority_scope(self) -> AgentRunMemoryAwareAuthorityScope:
        """Legacy inspection adapter; the prepared owner stores no raw scope."""

        _binding, authority_scope, recall_plan, observe_plan = (
            self.__execution_identity._legacy_evidence()
        )
        if self.__plan is not recall_plan and self.__plan is not observe_plan:
            raise _unavailable()
        return authority_scope

    def _revalidate_ready(self) -> None:
        with _revoke_on_profile_coordination_failure(self):
            self.__revalidate_snapshot(expected_state="ready")

    def _revalidate_agent_execution_join(
        self,
        *,
        app_home: Path,
        source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
    ) -> None:
        """Legacy ADR-121 adapter for one exact outer execution owner."""
        with _revoke_on_profile_coordination_failure(self):
            if (
                type(binding) is not AgentRunMemoryAwareBinding
                or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            ):
                raise _unavailable()
            with self.__lock:
                execution_identity = self.__execution_identity
            execution_identity._require_exact_legacy(
                binding=binding,
                authority_scope=authority_scope,
            )
            self._revalidate_agent_execution_identity_join(
                app_home=app_home,
                source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                execution_identity=execution_identity,
            )

    def _revalidate_agent_execution_identity_join(
        self,
        *,
        app_home: Path,
        source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
    ) -> None:
        """Prove this coordination belongs to one exact closed execution identity."""
        with _revoke_on_profile_coordination_failure(self):
            if (
                not isinstance(app_home, Path)
                or type(source_roots) is not tuple
                or not source_roots
                or any(not isinstance(root, Path) for root in source_roots)
                or type(mounted_runtime) is not MountedPluginRuntime
                or type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
            ):
                raise _unavailable()
            self.__revalidate_snapshot(expected_state="ready")
            with self.__lock:
                if (
                    self.__state != "ready"
                    or app_home != self.__app_home
                    or source_roots != self.__source_roots
                    or mounted_runtime is not self.__mounted_runtime
                    or execution_identity is not self.__execution_identity
                ):
                    raise _unavailable()
            loading_result = mounted_runtime.loading_result_for_host(
                app_home=app_home,
                source_roots=source_roots,
            )
            if loading_result is not mounted_runtime.loading_result:
                raise _unavailable()
            self.__revalidate_snapshot(expected_state="ready")
            with self.__lock:
                if (
                    self.__state != "ready"
                    or app_home != self.__app_home
                    or source_roots != self.__source_roots
                    or mounted_runtime is not self.__mounted_runtime
                    or execution_identity is not self.__execution_identity
                ):
                    raise _unavailable()

    def _revalidate_agent_execution_pair(
        self,
        counterpart: _PreparedMemoryProfileCoordination,
    ) -> None:
        """Prove Recall and Observe came from one atomic profile preparation."""
        try:
            if (
                type(self) is _PreparedMemoryRecallProfileCoordination
                and type(counterpart) is _PreparedMemoryObserveProfileCoordination
            ) or (
                type(self) is _PreparedMemoryObserveProfileCoordination
                and type(counterpart) is _PreparedMemoryRecallProfileCoordination
            ):
                pass
            else:
                raise _unavailable()
            self.__revalidate_snapshot(expected_state="ready")
            counterpart.__revalidate_snapshot(expected_state="ready")
            with self.__lock:
                if self.__state != "ready":
                    raise _unavailable()
                pair_identity = self.__pair_identity
            with counterpart.__lock:
                if counterpart.__state != "ready":
                    raise _unavailable()
                counterpart_pair_identity = counterpart.__pair_identity
            if pair_identity is not counterpart_pair_identity:
                raise _unavailable()
            self.__revalidate_snapshot(expected_state="ready")
            counterpart.__revalidate_snapshot(expected_state="ready")
        except _MemoryProfileCoordinationUnavailable:
            self._revoke()
            if type(counterpart) in {
                _PreparedMemoryRecallProfileCoordination,
                _PreparedMemoryObserveProfileCoordination,
            }:
                counterpart._revoke()
            raise
        except Exception:
            self._revoke()
            if type(counterpart) in {
                _PreparedMemoryRecallProfileCoordination,
                _PreparedMemoryObserveProfileCoordination,
            }:
                counterpart._revoke()
            raise _unavailable() from None
        except BaseException:
            self._revoke()
            if type(counterpart) in {
                _PreparedMemoryRecallProfileCoordination,
                _PreparedMemoryObserveProfileCoordination,
            }:
                counterpart._revoke()
            raise

    def _capture_profile_pair_currentness_seal(
        self,
        *,
        counterpart: _PreparedMemoryProfileCoordination,
    ) -> tuple[object, ...]:
        if (
            type(self) is not _PreparedMemoryRecallProfileCoordination
            or type(counterpart) is not _PreparedMemoryObserveProfileCoordination
        ):
            raise _unavailable()
        self._revalidate_agent_execution_pair(counterpart)
        with self.__lock:
            common = (
                self.__app_home,
                self.__source_roots,
                self.__mounted_runtime,
                self.__pair_identity,
                self.__execution_identity,
            )
            recall_plan = self.__plan
        with counterpart.__lock:
            observe_plan = counterpart.__plan
        counterpart.__require_profile_pair_currentness_snapshot(
            snapshot=(*common, observe_plan),
            expected_state="ready",
        )
        self._revalidate_agent_execution_pair(counterpart)
        return (*common, recall_plan, observe_plan)

    def _profile_pair_phase_custody(
        self,
        *,
        snapshot: tuple[object, ...],
        phase: str,
    ) -> _VolatileMemoryProfilePlanCoordinationCapsule:
        """Check exact phase and custody around a callback-free pair inspection."""
        if phase not in {"ready", "claimed", "retired_terminal"}:
            raise _unavailable()
        expected_state = "revoked" if phase == "retired_terminal" else phase
        capsule = self.__require_profile_pair_currentness_snapshot(
            snapshot=snapshot, expected_state=expected_state
        )
        if type(capsule) is not _VolatileMemoryProfilePlanCoordinationCapsule:
            raise _unavailable()
        with self.__lock:
            caller_seal = self.__caller_seal
            participant_seals = self.__participant_seals
        capsule._require_profile_pair_custody_structure(
            _guard=_MEMORY_PROFILE_PREPARED_COORDINATION_OWNER_GUARD,
            expected_state="revoked" if phase == "retired_terminal" else "prepared",
            prepared_owner=self,
            execution_identity=snapshot[4],
            final_plan=snapshot[5],
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        if (
            self.__require_profile_pair_currentness_snapshot(
                snapshot=snapshot, expected_state=expected_state
            )
            is not capsule
        ):
            raise _unavailable()
        with self.__lock:
            if (
                self.__state != expected_state
                or self.__capsule is not capsule
                or self.__caller_seal is not caller_seal
                or self.__participant_seals is not participant_seals
            ):
                raise _unavailable()
        return capsule

    def _revalidate_profile_pair_currentness_seal(
        self,
        *,
        snapshot: tuple[object, ...],
        phase: str,
    ) -> None:
        if phase not in {"ready", "claimed", "retired_terminal"}:
            raise _unavailable()
        live_phase = phase in {"ready", "claimed"}
        expected_state = phase if live_phase else "revoked"
        # Join the exact sealed pair before the full runtime check. The local
        # capsule reference only fences custody across that check; it does not
        # carry currentness into another inspection or across a callback.
        capsule = self.__require_profile_pair_currentness_snapshot(
            snapshot=snapshot,
            expected_state=expected_state,
        )
        if live_phase:
            self.__revalidate_snapshot(expected_state=expected_state)
        else:
            _revalidate_retired_coordination_route(
                capsule=capsule,
                guard=_MEMORY_PROFILE_PREPARED_COORDINATION_OWNER_GUARD,
                prepared_owner=self,
                execution_identity=snapshot[4],  # type: ignore[arg-type]
                plan=snapshot[5],  # type: ignore[arg-type]
                legacy_backed=self.__legacy_backed,
            )
        if (
            self.__require_profile_pair_currentness_snapshot(
                snapshot=snapshot,
                expected_state=expected_state,
            )
            is not capsule
        ):
            raise _unavailable()

    def __require_profile_pair_currentness_snapshot(
        self,
        *,
        snapshot: tuple[object, ...],
        expected_state: str,
    ) -> _VolatileMemoryProfilePlanCoordinationCapsule:
        if type(snapshot) is not tuple or len(snapshot) != 6:
            raise _unavailable()
        with self.__lock:
            current = (
                self.__app_home,
                self.__source_roots,
                self.__mounted_runtime,
                self.__pair_identity,
                self.__execution_identity,
                self.__plan,
            )
            if self.__state != expected_state or any(
                value is not sealed for value, sealed in zip(current, snapshot, strict=True)
            ):
                raise _unavailable()
            return self.__capsule

    def _runtime_publications(self):
        with self.__lock:
            if self.__state not in {"ready", "claimed"}:
                raise _unavailable()
            return self.__capsule._runtime_publications()

    def _claim_for_fanout(self, *, runtime_observation=None) -> None:
        with _revoke_on_profile_coordination_failure(self):
            self.__revalidate_snapshot(expected_state="ready", runtime_observation=runtime_observation)
            with self.__lock:
                if self.__state != "ready":
                    raise _unavailable()
                self.__state = "claimed"
            self.__revalidate_snapshot(expected_state="claimed", runtime_observation=runtime_observation)

    def _inspect_current_plan_authority(
        self,
        *,
        app_home: Path,
    ) -> _MemoryOperationAuthorityInspectionState:
        """Inspect every exact lane and child grant before lifecycle creation."""
        with _revoke_on_profile_coordination_failure(self):
            if not isinstance(app_home, Path):
                raise _unavailable()
            self.__revalidate_snapshot(expected_state="ready")
            with self.__lock:
                if self.__state != "ready" or app_home != self.__app_home:
                    raise _unavailable()
                plan = self.__plan
            state = _inspect_memory_plan_snapshot_authority(
                app_home=app_home,
                snapshot=self._plan_snapshot(),
                plan=plan,
                runtime_snapshot=self.__mounted_runtime.loading_result,
            )
            if type(state) is not _MemoryOperationAuthorityInspectionState:
                raise _unavailable()
            self.__revalidate_snapshot(expected_state="ready")
            return state

    def _metadata_snapshot(self):
        with self.__lock:
            if self.__state not in ("ready", "claimed"):
                raise _unavailable()
            return self.__plan, self.__execution_identity

    def _revalidate_for_fanout(self) -> None:
        with _revoke_on_profile_coordination_failure(self):
            self.__revalidate_snapshot(expected_state="claimed")

    def _fanout_inputs(
        self,
        *, runtime_observation=None, preparing_intent=False,
    ) -> tuple[
        PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        tuple[_MemoryRecallProfileLaneExecutionCustody, ...]
        | tuple[_MemoryObserveProfileLaneExecutionCustody, ...],
        tuple[tuple[PreparedMemoryRecallParticipant | PreparedMemoryObserveParticipant, str], ...],
    ]:
        """Inspect ready intent metadata or claimed fanout using the caller's facts."""
        expected_state = "ready" if preparing_intent else "claimed"
        with _revoke_on_profile_coordination_failure(self):
            with self.__lock:
                if self.__state != expected_state:
                    raise _unavailable()
                app_home = self.__app_home
                source_roots = self.__source_roots
                mounted_runtime = self.__mounted_runtime
                pair_identity = self.__pair_identity
                capsule = self.__capsule
                execution_identity = self.__execution_identity
                caller_seal = self.__caller_seal
                participant_seals = self.__participant_seals
                plan = self.__plan
            if type(capsule) is not _VolatileMemoryProfilePlanCoordinationCapsule:
                raise _unavailable()
            arguments = dict(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=self,
                execution_identity=execution_identity,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
                final_plan=plan,
            )
            lane_custodies, identities = capsule._profile_fanout_inputs_structure(**arguments)
            # The collector invokes no provider or caller callback. Refresh after
            # collection, then fence only exact local custody again before return.
            self.__revalidate_snapshot(expected_state=expected_state, runtime_observation=runtime_observation)
            current_lanes, current_identities = capsule._profile_fanout_inputs_structure(
                **arguments
            )
            if (
                current_lanes is not lane_custodies
                or len(current_identities) != len(identities)
                or any(
                    current[0] is not captured[0] or current[1] != captured[1]
                    for current, captured in zip(current_identities, identities, strict=True)
                )
            ):
                raise _unavailable()
            with self.__lock:
                if (
                    self.__state != expected_state
                    or self.__app_home != app_home
                    or self.__source_roots != source_roots
                    or self.__mounted_runtime is not mounted_runtime
                    or self.__pair_identity is not pair_identity
                    or self.__capsule is not capsule
                    or self.__execution_identity is not execution_identity
                    or self.__caller_seal is not caller_seal
                    or self.__participant_seals is not participant_seals
                    or self.__plan is not plan
                ):
                    raise _unavailable()
            return plan, lane_custodies, identities

    def _plan_for_fanout(self) -> PreparedMemoryRecallPlan | PreparedMemoryObservePlan:
        self._revalidate_for_fanout()
        with self.__lock:
            if self.__state != "claimed":
                raise _unavailable()
            return self.__plan

    def _ordered_participant_seals_for_fanout(
        self,
    ) -> (
        tuple[_MemoryRecallParticipantCallerSeal, ...]
        | tuple[_MemoryObserveParticipantCallerSeal, ...]
    ):
        self._revalidate_for_fanout()
        with self.__lock:
            if self.__state != "claimed":
                raise _unavailable()
            return self.__participant_seals

    def _ordered_lane_execution_custodies_for_fanout(
        self,
    ) -> (
        tuple[_MemoryRecallProfileLaneExecutionCustody, ...]
        | tuple[_MemoryObserveProfileLaneExecutionCustody, ...]
    ):
        with _revoke_on_profile_coordination_failure(self):
            self._revalidate_for_fanout()
            with self.__lock:
                if self.__state != "claimed":
                    raise _unavailable()
                capsule = self.__capsule
                caller_seal = self.__caller_seal
                participant_seals = self.__participant_seals
                execution_identity = self.__execution_identity
                plan = self.__plan
            lane_custodies = _ordered_lane_custodies_route(
                capsule=capsule,
                guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=self,
                execution_identity=execution_identity,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
                plan=plan,
                legacy_backed=self.__legacy_backed,
            )
            if type(self) is _PreparedMemoryRecallProfileCoordination:
                lane_type = _MemoryRecallProfileLaneExecutionCustody
            elif type(self) is _PreparedMemoryObserveProfileCoordination:
                lane_type = _MemoryObserveProfileLaneExecutionCustody
            else:
                raise _unavailable()
            if (
                type(lane_custodies) is not tuple
                or any(type(lane) is not lane_type for lane in lane_custodies)
                or len(lane_custodies) != len(participant_seals)
            ):
                raise _unavailable()
            self._revalidate_for_fanout()
            return lane_custodies

    def _revalidate_profile_lane_execution_owner(
        self,
        *,
        _guard: object,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
    ) -> None:
        with _revoke_on_profile_coordination_failure(self):
            if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
                raise _unavailable()
            if (
                type(self) is _PreparedMemoryRecallProfileCoordination
                and type(lane_custody) is not _MemoryRecallProfileLaneExecutionCustody
            ) or (
                type(self) is _PreparedMemoryObserveProfileCoordination
                and type(lane_custody) is not _MemoryObserveProfileLaneExecutionCustody
            ):
                raise _unavailable()
            with self.__lock:
                if self.__state != "claimed":
                    raise _unavailable()
                capsule = self.__capsule
            capsule._revalidate_profile_lane_execution_owner_link(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=self,
                lane_custody=lane_custody,
            )
            with self.__lock:
                if self.__state != "claimed" or self.__capsule is not capsule:
                    raise _unavailable()

    def _revoke(self) -> None:
        with self.__lock:
            self.__state = "revoked"
            capsule = self.__capsule
            caller_seal = self.__caller_seal
            execution_identity = self.__execution_identity
            plan = self.__plan
        with suppress(BaseException):
            capsule._revoke()
        with suppress(BaseException):
            caller_seal._revoke()
        with suppress(BaseException):
            execution_identity._retire_plan_from_coordination(plan)

    def _revoke_for_sequential_response_construction_cleanup(self) -> None:
        """Retry proof-bearing process-local retirement for selected-v2 cleanup."""

        with self.__lock:
            capsule = self.__capsule
            caller_seal = self.__caller_seal
            execution_identity = self.__execution_identity
            plan = self.__plan
            if all(value is None for value in (capsule, caller_seal, execution_identity, plan)):
                self.__state = "revoked"
                return
            if self.__state not in {"ready", "claimed", "revoked", "cleanup_pending"}:
                raise _unavailable() from None
            self.__state = "cleanup_pending"
        if capsule is not None:
            try:
                capsule._revoke_for_sequential_response_construction_cleanup()
            except BaseException:
                pass
            else:
                capsule = None
        if caller_seal is not None:
            try:
                caller_seal._revoke()
            except BaseException:
                pass
            else:
                caller_seal = None
        if execution_identity is not None and plan is not None:
            try:
                execution_identity._retire_plan_from_response_construction_cleanup(plan)
            except BaseException:
                pass
            else:
                execution_identity = plan = None
        with self.__lock:
            self.__capsule = capsule
            self.__caller_seal = caller_seal
            self.__execution_identity = execution_identity
            self.__plan = plan
            if any(value is not None for value in (capsule, caller_seal, execution_identity, plan)):
                self.__state = "cleanup_pending"
                failed = True
            else:
                self.__participant_seals = ()
                self.__state = "revoked"
                failed = False
        if failed:
            raise _unavailable() from None

    def __revalidate_snapshot(self, *, expected_state: str, runtime_observation=None) -> None:
        with self.__lock:
            if self.__state != expected_state:
                raise _unavailable()
            app_home = self.__app_home
            source_roots = self.__source_roots
            mounted_runtime = self.__mounted_runtime
            capsule = self.__capsule
            caller_seal = self.__caller_seal
            participant_seals = self.__participant_seals
            execution_identity = self.__execution_identity
            plan = self.__plan
        loading_result = mounted_runtime.loading_result_for_host(
            app_home=app_home,
            source_roots=source_roots,
        )
        if (
            type(loading_result) is not PluginRuntimeLoadingResult
            or loading_result is not mounted_runtime.loading_result
        ):
            raise _unavailable()
        _revalidate_prepared_coordination_route(
            capsule=capsule,
            guard=_MEMORY_PROFILE_PREPARED_COORDINATION_OWNER_GUARD,
            prepared_owner=self,
            execution_identity=execution_identity,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
            plan=plan,
            legacy_backed=self.__legacy_backed,
            runtime_observation=runtime_observation,
        )
        with self.__lock:
            if (
                self.__state != expected_state
                or self.__app_home != app_home
                or self.__source_roots != source_roots
                or self.__mounted_runtime is not mounted_runtime
                or self.__capsule is not capsule
                or self.__caller_seal is not caller_seal
                or self.__participant_seals is not participant_seals
                or self.__execution_identity is not execution_identity
                or self.__plan is not plan
            ):
                raise _unavailable()

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<prepared Memory profile coordination>"


class _PreparedMemoryRecallProfileCoordination(_PreparedMemoryProfileCoordination):
    __slots__ = ()


class _PreparedMemoryObserveProfileCoordination(_PreparedMemoryProfileCoordination):
    __slots__ = ()


def _prepare_memory_profile_plan_coordinations(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    recall_admitted: _AdmittedMemoryRecallProfilePlan,
    observe_admitted: _AdmittedMemoryObserveProfilePlan,
    recall_caller_seal: _FinalizedMemoryRecallCallerSeal,
    observe_caller_seal: _FinalizedMemoryObserveCallerSeal,
) -> tuple[
    _PreparedMemoryRecallProfileCoordination,
    _PreparedMemoryObserveProfileCoordination,
]:
    """Legacy ADR-121 adapter for one atomically prepared profile pair."""

    try:
        if (
            type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            or type(recall_admitted) is not _AdmittedMemoryRecallProfilePlan
            or type(observe_admitted) is not _AdmittedMemoryObserveProfilePlan
            or type(recall_caller_seal) is not _FinalizedMemoryRecallCallerSeal
            or type(observe_caller_seal) is not _FinalizedMemoryObserveCallerSeal
        ):
            raise _unavailable()
        recall_plan = recall_admitted.plan
        observe_plan = observe_admitted.plan
        execution_identity = recall_caller_seal._execution_identity_for_coordination(
            plan=recall_plan
        )
        if (
            observe_caller_seal._execution_identity_for_coordination(plan=observe_plan)
            is not execution_identity
        ):
            raise _unavailable()
        execution_identity._require_exact_legacy(
            binding=binding,
            authority_scope=authority_scope,
        )
        execution_identity._revalidate_pair_structure(
            recall_plan=recall_plan,
            observe_plan=observe_plan,
        )
    except BaseException as error:
        _revoke_failed_profile_coordination_no_raise(
            recall_admitted,
            observe_admitted,
            recall_caller_seal,
            observe_caller_seal,
        )
        if isinstance(error, _MemoryProfileCoordinationUnavailable):
            raise
        if isinstance(error, Exception):
            raise _unavailable() from None
        raise
    return _prepare_memory_profile_plan_coordinations_for_execution_identity(
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        execution_identity=execution_identity,
        binding=binding,
        authority_scope=authority_scope,
        recall_admitted=recall_admitted,
        observe_admitted=observe_admitted,
        recall_caller_seal=recall_caller_seal,
        observe_caller_seal=observe_caller_seal,
    )


def _prepare_sequential_memory_profile_plan_coordinations(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    recall_admitted: _AdmittedMemoryRecallProfilePlan,
    observe_admitted: _AdmittedMemoryObserveProfilePlan,
    recall_caller_seal: _FinalizedMemoryRecallCallerSeal,
    observe_caller_seal: _FinalizedMemoryObserveCallerSeal,
) -> tuple[
    _PreparedMemoryRecallProfileCoordination,
    _PreparedMemoryObserveProfileCoordination,
]:
    """ADR-123 adapter for an exact sequential bound-Memory execution."""

    try:
        if (
            type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
            or type(recall_admitted) is not _AdmittedMemoryRecallProfilePlan
            or type(observe_admitted) is not _AdmittedMemoryObserveProfilePlan
            or type(recall_caller_seal) is not _FinalizedMemoryRecallCallerSeal
            or type(observe_caller_seal) is not _FinalizedMemoryObserveCallerSeal
        ):
            raise _unavailable()
        recall_plan = recall_admitted.plan
        observe_plan = observe_admitted.plan
        execution_identity._revalidate_currentness()
        _binding, _authority_scope, sealed_recall_plan, sealed_observe_plan = (
            execution_identity._sequential_evidence_structure()
        )
        if sealed_recall_plan is not recall_plan or sealed_observe_plan is not observe_plan:
            raise _unavailable()
        if (
            recall_caller_seal._execution_identity_for_coordination(plan=recall_plan)
            is not execution_identity
            or observe_caller_seal._execution_identity_for_coordination(plan=observe_plan)
            is not execution_identity
        ):
            raise _unavailable()
        execution_identity._revalidate_pair_structure(
            recall_plan=recall_plan,
            observe_plan=observe_plan,
        )
    except BaseException as error:
        _revoke_failed_profile_coordination_no_raise(
            recall_admitted,
            observe_admitted,
            recall_caller_seal,
            observe_caller_seal,
        )
        with suppress(BaseException):
            execution_identity._revoke()
        if isinstance(error, _MemoryProfileCoordinationUnavailable):
            raise
        if isinstance(error, Exception):
            raise _unavailable() from None
        raise
    try:
        return _prepare_memory_profile_plan_coordinations_for_execution_identity(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            execution_identity=execution_identity,
            recall_admitted=recall_admitted,
            observe_admitted=observe_admitted,
            recall_caller_seal=recall_caller_seal,
            observe_caller_seal=observe_caller_seal,
        )
    except BaseException:
        with suppress(BaseException):
            execution_identity._revoke()
        raise


def _prepare_memory_profile_plan_coordinations_for_execution_identity(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    recall_admitted: _AdmittedMemoryRecallProfilePlan,
    observe_admitted: _AdmittedMemoryObserveProfilePlan,
    recall_caller_seal: _FinalizedMemoryRecallCallerSeal,
    observe_caller_seal: _FinalizedMemoryObserveCallerSeal,
    binding: AgentRunMemoryAwareBinding | None = None,
    authority_scope: AgentRunMemoryAwareAuthorityScope | None = None,
) -> tuple[
    _PreparedMemoryRecallProfileCoordination,
    _PreparedMemoryObserveProfileCoordination,
]:
    """Join one exact closed execution identity to both admitted Memory lanes."""
    recall, observe = _prepare_profile_coordination_route(
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        execution_identity=execution_identity,
        recall_admitted=recall_admitted,
        observe_admitted=observe_admitted,
        recall_caller_seal=recall_caller_seal,
        observe_caller_seal=observe_caller_seal,
        pair_identity=_MemoryProfileCoordinationPairIdentity(_guard=_PAIR_IDENTITY_GUARD),
        prepared_guard=_PREPARED_COORDINATION_GUARD,
        recall_coordination_factory=_PreparedMemoryRecallProfileCoordination,
        observe_coordination_factory=_PreparedMemoryObserveProfileCoordination,
        binding=binding,
        authority_scope=authority_scope,
    )
    if (
        type(recall) is not _PreparedMemoryRecallProfileCoordination
        or type(observe) is not _PreparedMemoryObserveProfileCoordination
    ):
        _revoke_failed_profile_coordination_no_raise(recall, observe)
        raise _unavailable()
    return recall, observe
