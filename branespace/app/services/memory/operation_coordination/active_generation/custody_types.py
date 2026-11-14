from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import NoReturn

from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryObserveParticipantCallerSeal,
    _MemoryRecallParticipantCallerSeal,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON,
    _CertifiedUnpinnedMemoryObserveParticipant,
    _CertifiedUnpinnedMemoryRecallParticipant,
    _MaterializedMemoryObserveParticipant,
    _MaterializedMemoryRecallParticipant,
    _pin_unavailable,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)

from .admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
    _MEMORY_PROFILE_PLAN_COORDINATION_CAPSULE_GUARD,
    _AdmittedMemoryObserveLane,
    _AdmittedMemoryRecallLane,
    _MemoryProfileLaneAdmission,
    _MemoryProfilePreparedCoordinationOwner,
    _MemoryProfileProviderDatabaseCustody,
    _snapshot_memory_profile_lane_admission_custody,
)
from .binding_resolution import _revoke_admitted_lanes_no_raise, _validate_admitted_plan
from .lane_claims import _MemoryProfileLaneClaimsMixin
from .lane_database import _MemoryProfileLaneDatabaseMixin
from .lane_state import _MemoryProfileLaneStateMixin
from .profile_binding import _MemoryProfileBindingMixin
from .profile_database_admission import _MemoryProfileDatabaseAdmissionMixin
from .profile_database_cleanup import _MemoryProfileDatabaseCleanupMixin
from .profile_validation import _MemoryProfileValidationMixin


class _MemoryProfileLaneExecutionCustody(
    _MemoryProfileLaneClaimsMixin,
    _MemoryProfileLaneDatabaseMixin,
    _MemoryProfileLaneStateMixin,
):
    """One-shot lane owner minted from exact profile-admission custody."""

    __slots__ = (
        "__capsule",
        "__claim_mode",
        "__lock",
        "__ordinal",
        "__participant_seal",
        "__prepared_owner",
        "__state",
    )

    def __init__(
        self,
        *,
        _guard: object,
        capsule: _VolatileMemoryProfilePlanCoordinationCapsule,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        participant_seal: _MemoryRecallParticipantCallerSeal | _MemoryObserveParticipantCallerSeal,
        ordinal: int,
    ) -> None:
        if _guard is not _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD:
            raise _pin_unavailable()
        if type(self) is _MemoryRecallProfileLaneExecutionCustody:
            participant_seal_type = _MemoryRecallParticipantCallerSeal
        elif type(self) is _MemoryObserveProfileLaneExecutionCustody:
            participant_seal_type = _MemoryObserveParticipantCallerSeal
        else:
            raise _pin_unavailable()
        if (
            type(capsule) is not _VolatileMemoryProfilePlanCoordinationCapsule
            or prepared_owner is None
            or type(participant_seal) is not participant_seal_type
            or type(ordinal) is not int
            or ordinal < 0
        ):
            raise _pin_unavailable()
        self.__capsule = capsule
        self.__prepared_owner = prepared_owner
        self.__participant_seal = participant_seal
        self.__ordinal = ordinal
        self.__claim_mode: str | None = None
        self.__state = "ready"
        self.__lock = RLock()

    @staticmethod
    def _is_exact_memory_recall_profile_lane_execution_custody(value: object) -> bool:
        return type(value) is _MemoryRecallProfileLaneExecutionCustody

    @staticmethod
    def _is_exact_memory_observe_profile_lane_execution_custody(value: object) -> bool:
        return type(value) is _MemoryObserveProfileLaneExecutionCustody

    @staticmethod
    def _is_exact_memory_profile_plan_coordination_capsule(value: object) -> bool:
        return type(value) is _VolatileMemoryProfilePlanCoordinationCapsule

    def __copy__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory profile lane-execution custody>"


class _MemoryRecallProfileLaneExecutionCustody(_MemoryProfileLaneExecutionCustody):
    __slots__ = ()

    def _claim_for_recall_execution(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> None:
        self._claim(
            _guard=_guard,
            prepared_owner=prepared_owner,
            claim_mode="recall",
        )


class _MemoryObserveProfileLaneExecutionCustody(_MemoryProfileLaneExecutionCustody):
    __slots__ = ()

    def _claim_for_observe_execution(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> None:
        self._claim(
            _guard=_guard,
            prepared_owner=prepared_owner,
            claim_mode="observe",
        )

    def _claim_for_persistence_denied_outcome(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> None:
        self._claim(
            _guard=_guard,
            prepared_owner=prepared_owner,
            claim_mode="persistence_denied",
        )


class _VolatileMemoryProfilePlanCoordinationCapsule(
    _MemoryProfileBindingMixin,
    _MemoryProfileDatabaseAdmissionMixin,
    _MemoryProfileDatabaseCleanupMixin,
    _MemoryProfileValidationMixin,
):
    """One-shot custody transfer for one exact profile-admitted Memory plan."""

    __slots__ = (
        "__admission_custody",
        "__admissions",
        "__app_home",
        "__caller_activation",
        "__caller_seal",
        "__execution_identity",
        "__final_plan",
        "__lanes",
        "__lane_execution_custodies",
        "__lock",
        "__mounted_runtime",
        "__owner",
        "__plugin_source_roots",
        "__prepared_owner",
        "__profile_provider_database_custody",
        "__participant_seals",
        "__runtime",
        "__state",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        runtime: PluginRuntimeLoadingResult,
        caller_activation: ActivatedPluginManifestDigest,
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        admissions: tuple[_MemoryProfileLaneAdmission, ...],
    ) -> None:
        if _guard is not _MEMORY_PROFILE_PLAN_COORDINATION_CAPSULE_GUARD:
            raise _pin_unavailable()
        self.__app_home = app_home
        self.__plugin_source_roots = plugin_source_roots
        self.__mounted_runtime = mounted_runtime
        self.__runtime = runtime
        self.__caller_activation = caller_activation
        self.__caller_seal: object | None = None
        self.__execution_identity: object | None = None
        self.__final_plan = final_plan
        self.__admissions = admissions
        self.__admission_custody = tuple(
            _snapshot_memory_profile_lane_admission_custody(admission) for admission in admissions
        )
        self.__owner: object | None = None
        self.__prepared_owner: _MemoryProfilePreparedCoordinationOwner | None = None
        self.__profile_provider_database_custody: list[
            _MemoryProfileProviderDatabaseCustody | None
        ] = [None] * len(admissions)
        self.__participant_seals: object | None = None
        self.__lanes: object | None = None
        self.__lane_execution_custodies: object | None = None
        self.__state = "unbound"
        self.__lock = RLock()
        self._validate_static_custody()

    @staticmethod
    def _is_exact_memory_recall_profile_lane_execution_custody(value: object) -> bool:
        return type(value) is _MemoryRecallProfileLaneExecutionCustody

    @staticmethod
    def _is_exact_memory_observe_profile_lane_execution_custody(value: object) -> bool:
        return type(value) is _MemoryObserveProfileLaneExecutionCustody

    @staticmethod
    def _memory_recall_profile_lane_execution_custody_type() -> type[
        _MemoryRecallProfileLaneExecutionCustody
    ]:
        return _MemoryRecallProfileLaneExecutionCustody

    @staticmethod
    def _memory_observe_profile_lane_execution_custody_type() -> type[
        _MemoryObserveProfileLaneExecutionCustody
    ]:
        return _MemoryObserveProfileLaneExecutionCustody

    @staticmethod
    def _is_exact_admitted_memory_recall_profile_plan(value: object) -> bool:
        return type(value) is _AdmittedMemoryRecallProfilePlan

    @staticmethod
    def _is_exact_admitted_memory_observe_profile_plan(value: object) -> bool:
        return type(value) is _AdmittedMemoryObserveProfilePlan

    def __copy__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<volatile Memory profile plan-coordination capsule>"


class _VolatileMemoryProfilePlanAdmissionClaim:
    """Exact owner of one profile plan and its coordination capsule."""

    __slots__ = ("__capsule", "__lock", "__owner", "__state")

    def __init__(
        self,
        capsule: _VolatileMemoryProfilePlanCoordinationCapsule,
        *,
        _response_construction_pair: object | None = None,
        _response_construction_role: str | None = None,
    ) -> None:
        if type(capsule) is not _VolatileMemoryProfilePlanCoordinationCapsule:
            raise _pin_unavailable()
        self.__capsule = capsule
        self.__lock = RLock()
        self.__owner: object | None = None
        self.__state = "unbound"
        if _response_construction_pair is not None:
            _response_construction_pair._register_response_construction_admission_claim(
                role=_response_construction_role,
                claim=self,
            )

    def _bind(
        self,
        *,
        admitted_plan: object,
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        lanes: tuple[_AdmittedMemoryRecallLane, ...] | tuple[_AdmittedMemoryObserveLane, ...],
    ) -> None:
        try:
            with self.__lock:
                if self.__state != "unbound" or self.__owner is not None:
                    self.__state = "revoked"
                    raise _pin_unavailable()
                self.__capsule._bind(
                    admitted_plan=admitted_plan,
                    final_plan=final_plan,
                    lanes=lanes,
                )
                self.__owner = admitted_plan
                self.__state = "ready"
        except BaseException:
            self._revoke()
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
    ) -> _VolatileMemoryProfilePlanCoordinationCapsule:
        try:
            with self.__lock:
                if self.__state != "ready" or self.__owner is not admitted_plan:
                    raise _pin_unavailable()
                capsule = self.__capsule._take_for_profile_coordination(
                    admitted_plan=admitted_plan,
                    lanes=lanes,
                    app_home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    mounted_runtime=mounted_runtime,
                    runtime=runtime,
                    caller_activation=caller_activation,
                    final_plan=final_plan,
                )
                self.__state = "transferred"
                return capsule
        except BaseException:
            self._revoke()
            raise

    def _revalidate_for_profile_authority(
        self,
        *,
        admitted_plan: object,
        lanes: tuple[_AdmittedMemoryRecallLane, ...] | tuple[_AdmittedMemoryObserveLane, ...],
        final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
        storage_session=None,
    ) -> None:
        try:
            with self.__lock:
                if self.__state != "ready" or self.__owner is not admitted_plan:
                    raise _pin_unavailable()
                self.__capsule._revalidate_for_profile_authority(
                    admitted_plan=admitted_plan,
                    lanes=lanes,
                    final_plan=final_plan,
                    storage_session=storage_session,
                )
                if self.__state != "ready" or self.__owner is not admitted_plan:
                    raise _pin_unavailable()
        except BaseException:
            self._revoke()
            raise

    def _revoke(self) -> None:
        with self.__lock:
            self.__state = "revoked"
            capsule = self.__capsule
        capsule._revoke()

    def _revoke_for_sequential_response_construction_cleanup(self) -> None:
        with self.__lock:
            capsule = self.__capsule
        capsule._revoke_for_sequential_response_construction_cleanup()
        with self.__lock:
            if self.__capsule is not capsule:
                raise _pin_unavailable() from None
            self.__state = "revoked"

    def __copy__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<volatile Memory profile plan-admission claim>"


@dataclass(frozen=True, slots=True, repr=False)
class _AdmittedMemoryRecallProfilePlan:
    plan: PreparedMemoryRecallPlan
    lanes: tuple[_AdmittedMemoryRecallLane, ...]
    _claim: _VolatileMemoryProfilePlanAdmissionClaim

    def __post_init__(self) -> None:
        if type(self._claim) is not _VolatileMemoryProfilePlanAdmissionClaim:
            raise _pin_unavailable()
        _validate_admitted_plan(
            plan=self.plan,
            plan_type=PreparedMemoryRecallPlan,
            lanes=self.lanes,
            lane_types=(
                _MaterializedMemoryRecallParticipant,
                _CertifiedUnpinnedMemoryRecallParticipant,
            ),
        )
        self._claim._bind(
            admitted_plan=self,
            final_plan=self.plan,
            lanes=self.lanes,
        )

    def _take_for_profile_coordination(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        runtime: PluginRuntimeLoadingResult,
        caller_activation: ActivatedPluginManifestDigest,
        final_plan: PreparedMemoryRecallPlan,
    ) -> _VolatileMemoryProfilePlanCoordinationCapsule:
        return self._claim._take_for_profile_coordination(
            admitted_plan=self,
            lanes=self.lanes,
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            runtime=runtime,
            caller_activation=caller_activation,
            final_plan=final_plan,
        )

    def _revalidate_for_profile_authority(self, *, storage_session=None) -> None:
        self._claim._revalidate_for_profile_authority(
            admitted_plan=self,
            lanes=self.lanes,
            final_plan=self.plan,
            storage_session=storage_session,
        )

    def _revoke(self) -> None:
        _revoke_admitted_lanes_no_raise(self.lanes)
        self._claim._revoke()

    def _revoke_for_sequential_response_construction_cleanup(self) -> None:
        self._claim._revoke_for_sequential_response_construction_cleanup()

    def __copy__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<admitted Memory Recall profile plan>"


@dataclass(frozen=True, slots=True, repr=False)
class _AdmittedMemoryObserveProfilePlan:
    plan: PreparedMemoryObservePlan
    lanes: tuple[_AdmittedMemoryObserveLane, ...]
    _claim: _VolatileMemoryProfilePlanAdmissionClaim

    def __post_init__(self) -> None:
        if type(self._claim) is not _VolatileMemoryProfilePlanAdmissionClaim:
            raise _pin_unavailable()
        _validate_admitted_plan(
            plan=self.plan,
            plan_type=PreparedMemoryObservePlan,
            lanes=self.lanes,
            lane_types=(
                _MaterializedMemoryObserveParticipant,
                _CertifiedUnpinnedMemoryObserveParticipant,
            ),
        )
        self._claim._bind(
            admitted_plan=self,
            final_plan=self.plan,
            lanes=self.lanes,
        )

    def _take_for_profile_coordination(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        runtime: PluginRuntimeLoadingResult,
        caller_activation: ActivatedPluginManifestDigest,
        final_plan: PreparedMemoryObservePlan,
    ) -> _VolatileMemoryProfilePlanCoordinationCapsule:
        return self._claim._take_for_profile_coordination(
            admitted_plan=self,
            lanes=self.lanes,
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            runtime=runtime,
            caller_activation=caller_activation,
            final_plan=final_plan,
        )

    def _revalidate_for_profile_authority(self, *, storage_session=None) -> None:
        self._claim._revalidate_for_profile_authority(
            admitted_plan=self,
            lanes=self.lanes,
            final_plan=self.plan,
            storage_session=storage_session,
        )

    def _revoke(self) -> None:
        _revoke_admitted_lanes_no_raise(self.lanes)
        self._claim._revoke()

    def _revoke_for_sequential_response_construction_cleanup(self) -> None:
        self._claim._revoke_for_sequential_response_construction_cleanup()

    def __copy__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<admitted Memory Observe profile plan>"


__all__: tuple[str, ...] = ()
