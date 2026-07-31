from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from threading import RLock
from typing import NoReturn

from branespace.app.services.memory.operation_authority.authority_checks import (
    _inspect_memory_observe_plan_authority,
    _inspect_memory_recall_plan_authority,
    _MemoryOperationAuthorityInspectionState,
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
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.plugin_runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)

__all__: tuple[str, ...] = ()

_MEMORY_PROFILE_COORDINATION_UNAVAILABLE_REASON = "Memory profile coordination unavailable."
_PREPARED_COORDINATION_GUARD = object()
_PAIR_IDENTITY_GUARD = object()


class _MemoryProfileCoordinationUnavailable(RuntimeError):
    """Fixed host-only failure for invalid Memory profile coordination."""


class _MemoryProfileCoordinationPairIdentity:
    """Opaque identity shared only by one atomically prepared Recall/Observe pair."""

    __slots__ = ()

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _PAIR_IDENTITY_GUARD:
            raise _unavailable()


class _PreparedMemoryProfileCoordination:
    __slots__ = (
        "__app_home",
        "__authority_scope",
        "__binding",
        "__caller_seal",
        "__capsule",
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
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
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
            or type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            or type(plan) is not plan_type
            or len(plan.participants) != len(participant_seals)
        ):
            raise _unavailable()
        self.__app_home = app_home
        self.__source_roots = source_roots
        self.__mounted_runtime = mounted_runtime
        self.__pair_identity = pair_identity
        self.__capsule = capsule
        self.__caller_seal = caller_seal
        self.__participant_seals = participant_seals
        self.__binding = binding
        self.__authority_scope = authority_scope
        self.__plan = plan
        self.__state = "ready"
        self.__lock = RLock()
        try:
            capsule._bind_prepared_profile_coordination(
                _guard=_MEMORY_PROFILE_PREPARED_COORDINATION_OWNER_GUARD,
                prepared_owner=self,
                binding=binding,
                authority_scope=authority_scope,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
            )
            self.__revalidate_snapshot(expected_state="ready")
        except _MemoryProfileCoordinationUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _revalidate_ready(self) -> None:
        try:
            self.__revalidate_snapshot(expected_state="ready")
        except _MemoryProfileCoordinationUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _revalidate_agent_execution_join(
        self,
        *,
        app_home: Path,
        source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
    ) -> None:
        """Prove this coordination belongs to one exact outer execution owner."""
        try:
            if (
                not isinstance(app_home, Path)
                or type(source_roots) is not tuple
                or not source_roots
                or any(not isinstance(root, Path) for root in source_roots)
                or type(mounted_runtime) is not MountedPluginRuntime
                or type(binding) is not AgentRunMemoryAwareBinding
                or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            ):
                raise _unavailable()
            self.__revalidate_snapshot(expected_state="ready")
            with self.__lock:
                if (
                    self.__state != "ready"
                    or app_home != self.__app_home
                    or source_roots != self.__source_roots
                    or mounted_runtime is not self.__mounted_runtime
                    or binding is not self.__binding
                    or authority_scope is not self.__authority_scope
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
                    or binding is not self.__binding
                    or authority_scope is not self.__authority_scope
                ):
                    raise _unavailable()
        except _MemoryProfileCoordinationUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _unavailable() from None
        except BaseException:
            self._revoke()
            raise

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

    def _claim_for_fanout(self) -> None:
        try:
            self.__revalidate_snapshot(expected_state="ready")
            with self.__lock:
                if self.__state != "ready":
                    raise _unavailable()
                self.__state = "claimed"
            self.__revalidate_snapshot(expected_state="claimed")
        except _MemoryProfileCoordinationUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _inspect_current_plan_authority(
        self,
        *,
        app_home: Path,
    ) -> _MemoryOperationAuthorityInspectionState:
        """Inspect every exact lane and child grant before lifecycle creation."""
        try:
            if not isinstance(app_home, Path):
                raise _unavailable()
            self.__revalidate_snapshot(expected_state="ready")
            with self.__lock:
                if self.__state != "ready" or app_home != self.__app_home:
                    raise _unavailable()
                plan = self.__plan
            if type(self) is _PreparedMemoryRecallProfileCoordination:
                if type(plan) is not PreparedMemoryRecallPlan:
                    raise _unavailable()
                state = _inspect_memory_recall_plan_authority(
                    app_home=app_home,
                    plan=plan,
                )
            elif type(self) is _PreparedMemoryObserveProfileCoordination:
                if type(plan) is not PreparedMemoryObservePlan:
                    raise _unavailable()
                state = _inspect_memory_observe_plan_authority(
                    app_home=app_home,
                    plan=plan,
                )
            else:
                raise _unavailable()
            if type(state) is not _MemoryOperationAuthorityInspectionState:
                raise _unavailable()
            self.__revalidate_snapshot(expected_state="ready")
            return state
        except _MemoryProfileCoordinationUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _revalidate_for_fanout(self) -> None:
        try:
            self.__revalidate_snapshot(expected_state="claimed")
        except _MemoryProfileCoordinationUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _unavailable() from None
        except BaseException:
            self._revoke()
            raise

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
        try:
            self._revalidate_for_fanout()
            with self.__lock:
                if self.__state != "claimed":
                    raise _unavailable()
                capsule = self.__capsule
                caller_seal = self.__caller_seal
                participant_seals = self.__participant_seals
                binding = self.__binding
                authority_scope = self.__authority_scope
            lane_custodies = capsule._ordered_profile_lane_execution_custodies(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=self,
                binding=binding,
                authority_scope=authority_scope,
                caller_seal=caller_seal,
                participant_seals=participant_seals,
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
        except _MemoryProfileCoordinationUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _revalidate_profile_lane_execution_owner(
        self,
        *,
        _guard: object,
        lane_custody: _MemoryRecallProfileLaneExecutionCustody
        | _MemoryObserveProfileLaneExecutionCustody,
    ) -> None:
        try:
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
        except _MemoryProfileCoordinationUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _revoke(self) -> None:
        with self.__lock:
            self.__state = "revoked"
            capsule = self.__capsule
            caller_seal = self.__caller_seal
        with suppress(BaseException):
            capsule._revoke()
        with suppress(BaseException):
            caller_seal._revoke()

    def __revalidate_snapshot(self, *, expected_state: str) -> None:
        with self.__lock:
            if self.__state != expected_state:
                raise _unavailable()
            app_home = self.__app_home
            source_roots = self.__source_roots
            mounted_runtime = self.__mounted_runtime
            capsule = self.__capsule
            caller_seal = self.__caller_seal
            participant_seals = self.__participant_seals
            binding = self.__binding
            authority_scope = self.__authority_scope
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
        caller_seal._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
        )
        capsule._revalidate_prepared_profile_coordination(
            _guard=_MEMORY_PROFILE_PREPARED_COORDINATION_OWNER_GUARD,
            prepared_owner=self,
            binding=binding,
            authority_scope=authority_scope,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        caller_seal._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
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
                or self.__binding is not binding
                or self.__authority_scope is not authority_scope
                or self.__plan is not plan
            ):
                raise _unavailable()

    def __copy__(self) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_COORDINATION_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_COORDINATION_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_COORDINATION_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_MEMORY_PROFILE_COORDINATION_UNAVAILABLE_REASON)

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
    """Atomically join exact profile admissions to their finalized caller seals."""

    recall_capsule: _VolatileMemoryProfilePlanCoordinationCapsule | None = None
    observe_capsule: _VolatileMemoryProfilePlanCoordinationCapsule | None = None
    recall_coordination: _PreparedMemoryRecallProfileCoordination | None = None
    observe_coordination: _PreparedMemoryObserveProfileCoordination | None = None
    pair_identity = _MemoryProfileCoordinationPairIdentity(_guard=_PAIR_IDENTITY_GUARD)
    try:
        if (
            type(plugin_source_roots) is not tuple
            or not plugin_source_roots
            or any(not isinstance(root, Path) for root in plugin_source_roots)
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            or type(recall_admitted) is not _AdmittedMemoryRecallProfilePlan
            or type(observe_admitted) is not _AdmittedMemoryObserveProfilePlan
            or type(recall_caller_seal) is not _FinalizedMemoryRecallCallerSeal
            or type(observe_caller_seal) is not _FinalizedMemoryObserveCallerSeal
        ):
            raise _unavailable()
        canonical_roots = tuple(root.resolve() for root in plugin_source_roots)
        if len(canonical_roots) != len(set(canonical_roots)) or any(
            not root.is_dir() for root in canonical_roots
        ):
            raise _unavailable()
        app_home = resolve_home(home)
        runtime = mounted_runtime.loading_result
        if type(runtime) is not PluginRuntimeLoadingResult:
            raise _unavailable()
        recall_plan = recall_admitted.plan
        observe_plan = observe_admitted.plan
        recall_caller_seal._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority_scope,
            plan=recall_plan,
        )
        observe_caller_seal._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority_scope,
            plan=observe_plan,
        )
        recall_participant_seals = recall_caller_seal._ordered_participant_seals()
        observe_participant_seals = observe_caller_seal._ordered_participant_seals()
        recall_capsule = recall_admitted._take_for_profile_coordination(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            runtime=runtime,
            caller_activation=recall_plan.caller_activation,
            final_plan=recall_plan,
        )
        observe_capsule = observe_admitted._take_for_profile_coordination(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            runtime=runtime,
            caller_activation=observe_plan.caller_activation,
            final_plan=observe_plan,
        )
        recall_capsule._join_finalized_profile_caller(
            binding=binding,
            authority_scope=authority_scope,
            caller_seal=recall_caller_seal,
            participant_seals=recall_participant_seals,
        )
        observe_capsule._join_finalized_profile_caller(
            binding=binding,
            authority_scope=authority_scope,
            caller_seal=observe_caller_seal,
            participant_seals=observe_participant_seals,
        )
        recall_coordination = _PreparedMemoryRecallProfileCoordination(
            _guard=_PREPARED_COORDINATION_GUARD,
            app_home=app_home,
            source_roots=canonical_roots,
            mounted_runtime=mounted_runtime,
            pair_identity=pair_identity,
            capsule=recall_capsule,
            caller_seal=recall_caller_seal,
            participant_seals=recall_participant_seals,
            binding=binding,
            authority_scope=authority_scope,
            plan=recall_plan,
        )
        observe_coordination = _PreparedMemoryObserveProfileCoordination(
            _guard=_PREPARED_COORDINATION_GUARD,
            app_home=app_home,
            source_roots=canonical_roots,
            mounted_runtime=mounted_runtime,
            pair_identity=pair_identity,
            capsule=observe_capsule,
            caller_seal=observe_caller_seal,
            participant_seals=observe_participant_seals,
            binding=binding,
            authority_scope=authority_scope,
            plan=observe_plan,
        )
        recall_coordination._revalidate_ready()
        observe_coordination._revalidate_ready()
        return recall_coordination, observe_coordination
    except _MemoryProfileCoordinationUnavailable:
        _revoke_failed_profile_coordination_no_raise(
            recall_coordination=recall_coordination,
            observe_coordination=observe_coordination,
            recall_capsule=recall_capsule,
            observe_capsule=observe_capsule,
            recall_admitted=recall_admitted,
            observe_admitted=observe_admitted,
            recall_caller_seal=recall_caller_seal,
            observe_caller_seal=observe_caller_seal,
        )
        raise
    except Exception:
        _revoke_failed_profile_coordination_no_raise(
            recall_coordination=recall_coordination,
            observe_coordination=observe_coordination,
            recall_capsule=recall_capsule,
            observe_capsule=observe_capsule,
            recall_admitted=recall_admitted,
            observe_admitted=observe_admitted,
            recall_caller_seal=recall_caller_seal,
            observe_caller_seal=observe_caller_seal,
        )
        raise _unavailable() from None
    except BaseException:
        _revoke_failed_profile_coordination_no_raise(
            recall_coordination=recall_coordination,
            observe_coordination=observe_coordination,
            recall_capsule=recall_capsule,
            observe_capsule=observe_capsule,
            recall_admitted=recall_admitted,
            observe_admitted=observe_admitted,
            recall_caller_seal=recall_caller_seal,
            observe_caller_seal=observe_caller_seal,
        )
        raise


def _revoke_failed_profile_coordination_no_raise(
    *,
    recall_coordination: _PreparedMemoryRecallProfileCoordination | None,
    observe_coordination: _PreparedMemoryObserveProfileCoordination | None,
    recall_capsule: _VolatileMemoryProfilePlanCoordinationCapsule | None,
    observe_capsule: _VolatileMemoryProfilePlanCoordinationCapsule | None,
    recall_admitted: object,
    observe_admitted: object,
    recall_caller_seal: object,
    observe_caller_seal: object,
) -> None:
    for owner in (
        recall_coordination,
        observe_coordination,
        recall_capsule,
        observe_capsule,
        recall_admitted,
        observe_admitted,
        recall_caller_seal,
        observe_caller_seal,
    ):
        with suppress(BaseException):
            revoke = object.__getattribute__(owner, "_revoke")
            revoke()


def _unavailable() -> _MemoryProfileCoordinationUnavailable:
    return _MemoryProfileCoordinationUnavailable(_MEMORY_PROFILE_COORDINATION_UNAVAILABLE_REASON)
