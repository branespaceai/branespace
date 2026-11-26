from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from threading import RLock

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryObserveProfilePlanAdmissionLease,
    _MemoryRecallProfilePlanAdmissionLease,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryObserveParticipant,
    _CertifiedUnpinnedMemoryRecallParticipant,
    _MaterializedMemoryObserveParticipant,
    _MaterializedMemoryRecallParticipant,
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingPlan,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingPlan,
    _MemoryRecallPrebindingSelection,
    _pin_unavailable,
    _snapshot_prebinding_selection,
)
from branespace.app.services.memory.operation_contracts.execution_profiles import (
    _resolve_memory_observe_execution_profile,
    _resolve_memory_recall_execution_profile,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_PLAN_COORDINATION_CAPSULE_GUARD,
    _NO_PERSISTENCE_POLICY_ID,
    _AdmittedMemoryObserveLane,
    _AdmittedMemoryRecallLane,
    _MemoryProfileAdmissionFence,
    _MemoryProfileLaneAdmission,
)
from branespace.app.services.memory.operation_coordination.active_generation.binding_resolution import (
    _exact_pin_resolver_or_none,
    _new_operation_nonces,
    _observe_contract_identity,
    _recall_contract_identity,
    _resolve_prebinding_runtime_evidence,
    _revoke_admitted_lanes_no_raise,
    _revoke_memory_profile_admission_no_raise,
    _validate_admitted_plan,
)
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _AdmittedMemoryObserveProfilePlan,
    _AdmittedMemoryRecallProfilePlan,
    _VolatileMemoryProfilePlanAdmissionClaim,
    _VolatileMemoryProfilePlanCoordinationCapsule,
)
from branespace.app.services.memory.operation_coordination.active_generation.participant_materialization import (
    _certify_unpinned_memory_observe_participant,
    _certify_unpinned_memory_recall_participant,
    _materialize_memory_observe_participant,
    _materialize_memory_recall_participant,
)
from branespace.app.services.memory.operation_coordination.active_generation.profile_participant_admission import (
    _admit_memory_observe_profile_participant,
    _admit_memory_recall_profile_participant,
    _seal_memory_profile_admitted_lanes_without_callbacks,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.memory.operation_coordination.plans.preparation import (
    prepare_memory_observe_plan,
    prepare_memory_recall_plan,
)
from branespace.app.services.memory.operation_coordination.plans.runtime_evidence import (
    _source_roots,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)


class _VolatileMemoryPlanAdmissionClaim:
    """One-shot owner joining one final plan to its exact ordered admitted lanes."""

    __slots__ = ("__lock", "__owner", "__state")

    def __init__(self) -> None:
        self.__lock = RLock()
        self.__owner: tuple[object, object, object] | None = None
        self.__state = "ready"

    def _bind(
        self,
        *,
        admitted_plan: object,
        final_plan: object,
        lanes: object,
    ) -> None:
        with self.__lock:
            owner = self.__owner
            candidate = (admitted_plan, final_plan, lanes)
            if owner is None:
                self.__owner = candidate
                return
            if owner[0] is not admitted_plan or owner[1] is not final_plan or owner[2] is not lanes:
                raise _pin_unavailable() from None

    def _claim_for_fanout(self, admitted_plan: object) -> None:
        with self.__lock:
            owner = self.__owner
            if owner is None or owner[0] is not admitted_plan or self.__state != "ready":
                raise _pin_unavailable() from None
            self.__state = "claimed"

    def _revoke(self) -> None:
        with self.__lock:
            self.__state = "revoked"

    def __repr__(self) -> str:
        return "<volatile Memory plan-admission claim>"


@dataclass(frozen=True, slots=True, repr=False)
class _AdmittedMemoryRecallPlan:
    plan: PreparedMemoryRecallPlan
    lanes: tuple[_AdmittedMemoryRecallLane, ...]
    _claim: _VolatileMemoryPlanAdmissionClaim

    def __post_init__(self) -> None:
        if type(self._claim) is not _VolatileMemoryPlanAdmissionClaim:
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

    def _claim_for_fanout(self) -> None:
        self._claim._claim_for_fanout(self)

    def _revoke(self) -> None:
        _revoke_admitted_lanes_no_raise(self.lanes)
        self._claim._revoke()


@dataclass(frozen=True, slots=True, repr=False)
class _AdmittedMemoryObservePlan:
    plan: PreparedMemoryObservePlan
    lanes: tuple[_AdmittedMemoryObserveLane, ...]
    _claim: _VolatileMemoryPlanAdmissionClaim

    def __post_init__(self) -> None:
        if type(self._claim) is not _VolatileMemoryPlanAdmissionClaim:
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

    def _claim_for_fanout(self) -> None:
        self._claim._claim_for_fanout(self)

    def _revoke(self) -> None:
        _revoke_admitted_lanes_no_raise(self.lanes)
        self._claim._revoke()


def _admit_memory_recall_plan(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    prebinding_plan: _MemoryRecallPrebindingPlan,
) -> _AdmittedMemoryRecallPlan:
    """Materialize the complete ordered Recall plan before semantic disclosure."""

    admitted: list[_AdmittedMemoryRecallLane] = []
    try:
        if type(prebinding_plan) is not _MemoryRecallPrebindingPlan:
            raise _pin_unavailable()
        prebinding_plan.__post_init__()
        roots = _source_roots(plugin_source_roots)
        operation_nonces = _new_operation_nonces(len(prebinding_plan.selections))
        if not prebinding_plan.selections:
            return _AdmittedMemoryRecallPlan(
                plan=prepare_memory_recall_plan(
                    home=home,
                    plugin_source_roots=roots,
                    runtime_snapshot=mounted_runtime.loading_result,
                    caller_plugin_id=prebinding_plan.caller_plugin_id,
                    selections=(),
                ),
                lanes=(),
                _claim=_VolatileMemoryPlanAdmissionClaim(),
            )
        for selection, operation_nonce in zip(
            prebinding_plan.selections,
            operation_nonces,
            strict=True,
        ):
            lane = _admit_memory_recall_participant(
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted_runtime,
                caller_plugin_id=prebinding_plan.caller_plugin_id,
                selection=selection,
                operation_nonce=operation_nonce,
            )
            admitted.append(lane)
            _resolve_memory_recall_execution_profile(participant=lane.participant)
        plan = PreparedMemoryRecallPlan(
            caller_activation=admitted[0].participant.caller_activation,
            participants=tuple(lane.participant for lane in admitted),
        )
        return _AdmittedMemoryRecallPlan(
            plan=plan,
            lanes=tuple(admitted),
            _claim=_VolatileMemoryPlanAdmissionClaim(),
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_admitted_lanes_no_raise(tuple(admitted))
        raise
    except Exception:
        _revoke_admitted_lanes_no_raise(tuple(admitted))
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_admitted_lanes_no_raise(tuple(admitted))
        raise


def _admit_memory_observe_plan(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    prebinding_plan: _MemoryObservePrebindingPlan,
) -> _AdmittedMemoryObservePlan:
    """Materialize the complete ordered Observe plan before semantic disclosure."""

    admitted: list[_AdmittedMemoryObserveLane] = []
    try:
        if type(prebinding_plan) is not _MemoryObservePrebindingPlan:
            raise _pin_unavailable()
        prebinding_plan.__post_init__()
        roots = _source_roots(plugin_source_roots)
        operation_nonces = _new_operation_nonces(len(prebinding_plan.selections))
        if not prebinding_plan.selections:
            return _AdmittedMemoryObservePlan(
                plan=prepare_memory_observe_plan(
                    home=home,
                    plugin_source_roots=roots,
                    runtime_snapshot=mounted_runtime.loading_result,
                    caller_plugin_id=prebinding_plan.caller_plugin_id,
                    selections=(),
                ),
                lanes=(),
                _claim=_VolatileMemoryPlanAdmissionClaim(),
            )
        for selection, operation_nonce in zip(
            prebinding_plan.selections,
            operation_nonces,
            strict=True,
        ):
            lane = _admit_memory_observe_participant(
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted_runtime,
                caller_plugin_id=prebinding_plan.caller_plugin_id,
                selection=selection,
                operation_nonce=operation_nonce,
            )
            admitted.append(lane)
            profile = _resolve_memory_observe_execution_profile(participant=lane.participant)
            if (
                selection.policy.policy_id == _NO_PERSISTENCE_POLICY_ID
                and profile.persistence_admitted
            ):
                raise _pin_unavailable()
        plan = PreparedMemoryObservePlan(
            caller_activation=admitted[0].participant.caller_activation,
            participants=tuple(lane.participant for lane in admitted),
        )
        return _AdmittedMemoryObservePlan(
            plan=plan,
            lanes=tuple(admitted),
            _claim=_VolatileMemoryPlanAdmissionClaim(),
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_admitted_lanes_no_raise(tuple(admitted))
        raise
    except Exception:
        _revoke_admitted_lanes_no_raise(tuple(admitted))
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_admitted_lanes_no_raise(tuple(admitted))
        raise


def _admit_memory_recall_profile_plan(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    prebinding_plan: _MemoryRecallPrebindingPlan,
    admission_lease: _MemoryRecallProfilePlanAdmissionLease,
    _retain_for_response_construction: bool = False,
    host_observations=None,
) -> _AdmittedMemoryRecallProfilePlan:
    """Admit one exact Memory-aware Recall plan without generic caller authority."""

    admitted: list[_AdmittedMemoryRecallLane] = []
    lane_admissions: list[_MemoryProfileLaneAdmission] = []
    lease = (
        admission_lease if type(admission_lease) is _MemoryRecallProfilePlanAdmissionLease else None
    )
    try:
        if type(prebinding_plan) is not _MemoryRecallPrebindingPlan or lease is None:
            raise _pin_unavailable()
        prebinding_plan.__post_init__()
        fence = _open_memory_profile_admission_fence(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            admission_lease=lease,
            caller_plugin_id=prebinding_plan.caller_plugin_id,
            host_observations=host_observations,
        )
        with fence.host_runtime() as observed:
            lease._revalidate_exact_selections(
                selections=prebinding_plan.selections, runtime_observation=observed
            )
        fence.revalidate_host()
        operation_nonces = _new_operation_nonces(len(prebinding_plan.selections))
        for selection, operation_nonce in zip(
            prebinding_plan.selections,
            operation_nonces,
            strict=True,
        ):
            with fence.host_runtime() as observed:
                sealed_selection = lease._claim_selection_once(
                    selection=selection, runtime_observation=observed
                )
            lane_admission = _admit_memory_recall_profile_participant(
                fence=fence,
                selection=sealed_selection,
                operation_nonce=operation_nonce,
            )
            lane = lane_admission.lane
            if type(lane) not in (
                _MaterializedMemoryRecallParticipant,
                _CertifiedUnpinnedMemoryRecallParticipant,
            ):
                raise _pin_unavailable()
            admitted.append(lane)
            lane_admissions.append(lane_admission)
            _resolve_memory_recall_execution_profile(participant=lane.participant)
        _seal_memory_profile_admitted_lanes_without_callbacks(
            fence=fence,
            admissions=tuple(lane_admissions),
        )
        plan = PreparedMemoryRecallPlan(
            caller_activation=fence.caller_activation,
            participants=tuple(lane.participant for lane in admitted),
        )
        claim = _new_memory_profile_plan_admission_claim(
            fence=fence,
            final_plan=plan,
            admissions=tuple(lane_admissions),
            response_construction_pair=(
                lease._response_construction_pair_custody()
                if _retain_for_response_construction
                else None
            ),
            response_construction_role="recall",
        )
        with fence.host_runtime() as observed:
            lease._complete(plan=plan, runtime_observation=observed)
        return _AdmittedMemoryRecallProfilePlan(
            plan=plan,
            lanes=tuple(admitted),
            _claim=claim,
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_memory_profile_admission_no_raise(lease, tuple(admitted))
        raise
    except Exception:
        _revoke_memory_profile_admission_no_raise(lease, tuple(admitted))
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_memory_profile_admission_no_raise(lease, tuple(admitted))
        raise


def _admit_memory_observe_profile_plan(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    prebinding_plan: _MemoryObservePrebindingPlan,
    admission_lease: _MemoryObserveProfilePlanAdmissionLease,
    _retain_for_response_construction: bool = False,
    host_observations=None,
) -> _AdmittedMemoryObserveProfilePlan:
    """Admit one exact Memory-aware Observe plan without generic caller authority."""

    admitted: list[_AdmittedMemoryObserveLane] = []
    lane_admissions: list[_MemoryProfileLaneAdmission] = []
    lease = (
        admission_lease
        if type(admission_lease) is _MemoryObserveProfilePlanAdmissionLease
        else None
    )
    try:
        if type(prebinding_plan) is not _MemoryObservePrebindingPlan or lease is None:
            raise _pin_unavailable()
        prebinding_plan.__post_init__()
        fence = _open_memory_profile_admission_fence(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            admission_lease=lease,
            caller_plugin_id=prebinding_plan.caller_plugin_id,
            host_observations=host_observations,
        )
        with fence.host_runtime() as observed:
            lease._revalidate_exact_selections(
                selections=prebinding_plan.selections, runtime_observation=observed
            )
        fence.revalidate_host()
        operation_nonces = _new_operation_nonces(len(prebinding_plan.selections))
        for selection, operation_nonce in zip(
            prebinding_plan.selections,
            operation_nonces,
            strict=True,
        ):
            with fence.host_runtime() as observed:
                sealed_selection = lease._claim_selection_once(
                    selection=selection, runtime_observation=observed
                )
            lane_admission = _admit_memory_observe_profile_participant(
                fence=fence,
                selection=sealed_selection,
                operation_nonce=operation_nonce,
            )
            lane = lane_admission.lane
            if type(lane) not in (
                _MaterializedMemoryObserveParticipant,
                _CertifiedUnpinnedMemoryObserveParticipant,
            ):
                raise _pin_unavailable()
            admitted.append(lane)
            lane_admissions.append(lane_admission)
            profile = _resolve_memory_observe_execution_profile(participant=lane.participant)
            if (
                sealed_selection.policy.policy_id == _NO_PERSISTENCE_POLICY_ID
                and profile.persistence_admitted
            ):
                raise _pin_unavailable()
        _seal_memory_profile_admitted_lanes_without_callbacks(
            fence=fence,
            admissions=tuple(lane_admissions),
        )
        plan = PreparedMemoryObservePlan(
            caller_activation=fence.caller_activation,
            participants=tuple(lane.participant for lane in admitted),
        )
        claim = _new_memory_profile_plan_admission_claim(
            fence=fence,
            final_plan=plan,
            admissions=tuple(lane_admissions),
            response_construction_pair=(
                lease._response_construction_pair_custody()
                if _retain_for_response_construction
                else None
            ),
            response_construction_role="observe",
        )
        with fence.host_runtime() as observed:
            lease._complete(plan=plan, runtime_observation=observed)
        return _AdmittedMemoryObserveProfilePlan(
            plan=plan,
            lanes=tuple(admitted),
            _claim=claim,
        )
    except _MemoryActiveGenerationPinUnavailable:
        _revoke_memory_profile_admission_no_raise(lease, tuple(admitted))
        raise
    except Exception:
        _revoke_memory_profile_admission_no_raise(lease, tuple(admitted))
        raise _pin_unavailable() from None
    except BaseException:
        _revoke_memory_profile_admission_no_raise(lease, tuple(admitted))
        raise


def _open_memory_profile_admission_fence(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    admission_lease: _MemoryRecallProfilePlanAdmissionLease
    | _MemoryObserveProfilePlanAdmissionLease,
    caller_plugin_id: str,
    host_observations=None,
) -> _MemoryProfileAdmissionFence:
    if type(mounted_runtime) is not MountedPluginRuntime or type(admission_lease) not in (
        _MemoryRecallProfilePlanAdmissionLease,
        _MemoryObserveProfilePlanAdmissionLease,
    ):
        raise _pin_unavailable()
    roots = _source_roots(plugin_source_roots)
    canonical_roots = tuple(root.resolve() for root in roots)
    if (
        not roots
        or len(canonical_roots) != len(set(canonical_roots))
        or any(not root.is_dir() for root in canonical_roots)
    ):
        raise _pin_unavailable()
    app_home = resolve_home(home)
    from contextlib import nullcontext

    with (
        nullcontext(None)
        if host_observations is None
        else host_observations.host_runtime(admission_lease._runtime_publications())
    ) as observed:
        caller_activation = admission_lease._bind_exact_mounted_runtime(
            mounted_runtime=mounted_runtime,
            app_home=app_home,
            source_roots=roots,
            runtime_observation=observed,
        )
    runtime = mounted_runtime.loading_result
    if (
        caller_activation.plugin_id != caller_plugin_id
        or type(runtime) is not PluginRuntimeLoadingResult
    ):
        raise _pin_unavailable()
    fence = _MemoryProfileAdmissionFence(
        app_home=app_home,
        plugin_source_roots=roots,
        mounted_runtime=mounted_runtime,
        runtime=runtime,
        caller_activation=caller_activation,
        admission_lease=admission_lease,
        host_observations=host_observations,
    )
    fence.revalidate_host()
    return fence


def _new_memory_profile_plan_admission_claim(
    *,
    fence: _MemoryProfileAdmissionFence,
    final_plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    admissions: tuple[_MemoryProfileLaneAdmission, ...],
    response_construction_pair: object | None = None,
    response_construction_role: str | None = None,
) -> _VolatileMemoryProfilePlanAdmissionClaim:
    if (
        type(fence) is not _MemoryProfileAdmissionFence
        or type(final_plan) not in (PreparedMemoryRecallPlan, PreparedMemoryObservePlan)
        or type(admissions) is not tuple
    ):
        raise _pin_unavailable()
    return _VolatileMemoryProfilePlanAdmissionClaim(
        _VolatileMemoryProfilePlanCoordinationCapsule(
            _guard=_MEMORY_PROFILE_PLAN_COORDINATION_CAPSULE_GUARD,
            app_home=fence.app_home,
            plugin_source_roots=fence.plugin_source_roots,
            mounted_runtime=fence.mounted_runtime,
            runtime=fence.runtime,
            caller_activation=fence.caller_activation,
            final_plan=final_plan,
            admissions=admissions,
        ),
        _response_construction_pair=response_construction_pair,
        _response_construction_role=response_construction_role,
    )


def _admit_memory_recall_participant(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    caller_plugin_id: str,
    selection: _MemoryRecallPrebindingSelection,
    operation_nonce: str,
) -> _MaterializedMemoryRecallParticipant | _CertifiedUnpinnedMemoryRecallParticipant:
    """Certify one Recall lane without receiving or exposing semantic input."""

    try:
        selection = _snapshot_prebinding_selection(selection)
        if type(selection) is not _MemoryRecallPrebindingSelection:
            raise _pin_unavailable()
        roots, runtime, evidence = _resolve_prebinding_runtime_evidence(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
            capability_name=MEMORY_RECALL_CAPABILITY_NAME,
            contract_identity=_recall_contract_identity(),
        )
        if _exact_pin_resolver_or_none(runtime, evidence) is not None:
            return _materialize_memory_recall_participant(
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted_runtime,
                caller_plugin_id=caller_plugin_id,
                selection=selection,
                operation_nonce=operation_nonce,
            )
        return _certify_unpinned_memory_recall_participant(
            home=home,
            roots=roots,
            runtime=runtime,
            evidence=evidence,
            selection=selection,
            operation_nonce=operation_nonce,
        )
    except _MemoryActiveGenerationPinUnavailable:
        raise
    except Exception:
        raise _pin_unavailable() from None


def _admit_memory_observe_participant(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    caller_plugin_id: str,
    selection: _MemoryObservePrebindingSelection,
    operation_nonce: str,
) -> _MaterializedMemoryObserveParticipant | _CertifiedUnpinnedMemoryObserveParticipant:
    """Certify one semantic or policy-denied Observe lane without input."""

    try:
        selection = _snapshot_prebinding_selection(selection)
        if type(selection) is not _MemoryObservePrebindingSelection:
            raise _pin_unavailable()
        roots, runtime, evidence = _resolve_prebinding_runtime_evidence(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            caller_plugin_id=caller_plugin_id,
            selection=selection,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            contract_identity=_observe_contract_identity(),
        )
        persistence_denied = selection.policy.policy_id == _NO_PERSISTENCE_POLICY_ID
        resolver = None if persistence_denied else _exact_pin_resolver_or_none(runtime, evidence)
        if resolver is not None:
            return _materialize_memory_observe_participant(
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted_runtime,
                caller_plugin_id=caller_plugin_id,
                selection=selection,
                operation_nonce=operation_nonce,
            )
        return _certify_unpinned_memory_observe_participant(
            home=home,
            roots=roots,
            runtime=runtime,
            evidence=evidence,
            selection=selection,
            operation_nonce=operation_nonce,
            require_resolver_absent=not persistence_denied,
        )
    except _MemoryActiveGenerationPinUnavailable:
        raise
    except Exception:
        raise _pin_unavailable() from None


__all__: tuple[str, ...] = ()
