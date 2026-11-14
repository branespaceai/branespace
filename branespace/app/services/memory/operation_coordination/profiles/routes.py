"""Nominal legacy/identity dispatch for prepared Memory coordination."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from branespace.app.services.extensions.runtime import (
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
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _AdmittedMemoryObserveProfilePlan,
    _AdmittedMemoryRecallProfilePlan,
    _VolatileMemoryProfilePlanCoordinationCapsule,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.memory.operation_coordination.profiles.failures import (
    _MemoryProfileCoordinationUnavailable,
    _revoke_failed_profile_coordination_no_raise,
    _unavailable,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)

__all__: tuple[str, ...] = ()

if TYPE_CHECKING:
    from .coordination import (
        _PreparedMemoryObserveProfileCoordination,
        _PreparedMemoryRecallProfileCoordination,
    )


def _prepare_profile_coordination_route(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    recall_admitted: _AdmittedMemoryRecallProfilePlan,
    observe_admitted: _AdmittedMemoryObserveProfilePlan,
    recall_caller_seal: _FinalizedMemoryRecallCallerSeal,
    observe_caller_seal: _FinalizedMemoryObserveCallerSeal,
    pair_identity: object,
    prepared_guard: object,
    recall_coordination_factory: type,
    observe_coordination_factory: type,
    binding: AgentRunMemoryAwareBinding | None = None,
    authority_scope: AgentRunMemoryAwareAuthorityScope | None = None,
    storage_session=None,
) -> tuple[object, object]:
    """Join one closed identity through its exact legacy or sequential route."""

    recall_capsule: _VolatileMemoryProfilePlanCoordinationCapsule | None = None
    observe_capsule: _VolatileMemoryProfilePlanCoordinationCapsule | None = None
    recall_coordination: object | None = None
    observe_coordination: object | None = None
    try:
        if (
            type(plugin_source_roots) is not tuple
            or not plugin_source_roots
            or any(not isinstance(root, Path) for root in plugin_source_roots)
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
            or type(recall_admitted) is not _AdmittedMemoryRecallProfilePlan
            or type(observe_admitted) is not _AdmittedMemoryObserveProfilePlan
            or type(recall_caller_seal) is not _FinalizedMemoryRecallCallerSeal
            or type(observe_caller_seal) is not _FinalizedMemoryObserveCallerSeal
        ):
            raise _unavailable()
        legacy_backed = binding is not None
        if legacy_backed:
            if (
                type(binding) is not AgentRunMemoryAwareBinding
                or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            ):
                raise _unavailable()
            execution_identity._require_exact_legacy(
                binding=binding,
                authority_scope=authority_scope,
            )
        elif authority_scope is not None:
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
        _revalidate_finalized_caller_route(
            caller_seal=recall_caller_seal,
            execution_identity=execution_identity,
            plan=recall_plan,
            legacy_backed=legacy_backed,
        )
        _revalidate_finalized_caller_route(
            caller_seal=observe_caller_seal,
            execution_identity=execution_identity,
            plan=observe_plan,
            legacy_backed=legacy_backed,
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
        _join_finalized_caller_route(
            capsule=recall_capsule,
            execution_identity=execution_identity,
            caller_seal=recall_caller_seal,
            participant_seals=recall_participant_seals,
            plan=recall_plan,
            legacy_backed=legacy_backed,
            storage_session=storage_session,
        )
        _join_finalized_caller_route(
            capsule=observe_capsule,
            execution_identity=execution_identity,
            caller_seal=observe_caller_seal,
            participant_seals=observe_participant_seals,
            plan=observe_plan,
            legacy_backed=legacy_backed,
            storage_session=storage_session,
        )
        recall_coordination = recall_coordination_factory(
            _guard=prepared_guard,
            app_home=app_home,
            source_roots=canonical_roots,
            mounted_runtime=mounted_runtime,
            pair_identity=pair_identity,
            capsule=recall_capsule,
            caller_seal=recall_caller_seal,
            participant_seals=recall_participant_seals,
            execution_identity=None if legacy_backed else execution_identity,
            binding=binding,
            authority_scope=authority_scope,
            plan=recall_plan,
            storage_session=storage_session,
        )
        observe_coordination = observe_coordination_factory(
            _guard=prepared_guard,
            app_home=app_home,
            source_roots=canonical_roots,
            mounted_runtime=mounted_runtime,
            pair_identity=pair_identity,
            capsule=observe_capsule,
            caller_seal=observe_caller_seal,
            participant_seals=observe_participant_seals,
            execution_identity=None if legacy_backed else execution_identity,
            binding=binding,
            authority_scope=authority_scope,
            plan=observe_plan,
            storage_session=storage_session,
        )
        recall_coordination._revalidate_ready(storage_session=storage_session)
        observe_coordination._revalidate_ready(storage_session=storage_session)
        return recall_coordination, observe_coordination
    except BaseException as error:
        _revoke_failed_profile_coordination_no_raise(
            recall_coordination,
            observe_coordination,
            recall_capsule,
            observe_capsule,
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


def _bind_prepared_coordination_route(
    *,
    capsule: _VolatileMemoryProfilePlanCoordinationCapsule,
    guard: object,
    prepared_owner: object,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
    participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
    | tuple[_MemoryObserveParticipantCallerSeal, ...],
    plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    legacy_backed: bool,
    storage_session=None,
) -> None:
    if legacy_backed:
        binding, authority_scope = _legacy_pair(execution_identity, plan)
        capsule._bind_prepared_profile_coordination(
            _guard=guard,
            prepared_owner=prepared_owner,
            binding=binding,
            authority_scope=authority_scope,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        return
    capsule._bind_prepared_profile_coordination_execution_identity(
        _guard=guard,
        prepared_owner=prepared_owner,
        execution_identity=execution_identity,
        caller_seal=caller_seal,
        participant_seals=participant_seals,
        storage_session=storage_session,
    )


def _join_finalized_caller_route(
    *,
    capsule: _VolatileMemoryProfilePlanCoordinationCapsule,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
    participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
    | tuple[_MemoryObserveParticipantCallerSeal, ...],
    plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    legacy_backed: bool,
    storage_session=None,
) -> None:
    if legacy_backed:
        binding, authority_scope = _legacy_pair(execution_identity, plan)
        capsule._join_finalized_profile_caller(
            binding=binding,
            authority_scope=authority_scope,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
        return
    capsule._join_finalized_profile_caller_execution_identity(
        execution_identity=execution_identity,
        caller_seal=caller_seal,
        participant_seals=participant_seals,
        storage_session=storage_session,
    )


def _revalidate_finalized_caller_route(
    *,
    caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    legacy_backed: bool,
) -> None:
    if legacy_backed:
        binding, authority_scope = _legacy_pair(execution_identity, plan)
        caller_seal._revalidate_caller_and_seal_structure(
            binding=binding,
            authority_scope=authority_scope,
            plan=plan,
        )
        return
    caller_seal._revalidate_execution_identity_and_seal_structure(
        execution_identity=execution_identity,
        plan=plan,
    )


def _revalidate_prepared_coordination_route(
    *,
    capsule: _VolatileMemoryProfilePlanCoordinationCapsule,
    guard: object,
    prepared_owner: object,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
    participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
    | tuple[_MemoryObserveParticipantCallerSeal, ...],
    plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    legacy_backed: bool,
    runtime_observation=None,
    storage_session=None,
) -> None:
    if type(capsule) is not _VolatileMemoryProfilePlanCoordinationCapsule:
        raise _unavailable()
    if legacy_backed:
        _revalidate_finalized_caller_route(
            caller_seal=caller_seal,
            execution_identity=execution_identity,
            plan=plan,
            legacy_backed=True,
        )
        binding, authority_scope = _legacy_pair(execution_identity, plan)
        capsule._revalidate_prepared_profile_coordination(
            _guard=guard,
            prepared_owner=prepared_owner,
            binding=binding,
            authority_scope=authority_scope,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
            runtime_observation=runtime_observation,
        )
        _revalidate_finalized_caller_route(
            caller_seal=caller_seal,
            execution_identity=execution_identity,
            plan=plan,
            legacy_backed=True,
        )
        return
    capsule._revalidate_prepared_profile_coordination_execution_identity(
        _guard=guard,
        prepared_owner=prepared_owner,
        execution_identity=execution_identity,
        caller_seal=caller_seal,
        participant_seals=participant_seals,
        final_plan=plan,
        runtime_observation=runtime_observation,
        storage_session=storage_session,
    )


def _ordered_lane_custodies_route(
    *,
    capsule: _VolatileMemoryProfilePlanCoordinationCapsule,
    guard: object,
    prepared_owner: object,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    caller_seal: _FinalizedMemoryRecallCallerSeal | _FinalizedMemoryObserveCallerSeal,
    participant_seals: tuple[_MemoryRecallParticipantCallerSeal, ...]
    | tuple[_MemoryObserveParticipantCallerSeal, ...],
    plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    legacy_backed: bool,
) -> tuple[object, ...]:
    if legacy_backed:
        binding, authority_scope = _legacy_pair(execution_identity, plan)
        return capsule._ordered_profile_lane_execution_custodies(
            _guard=guard,
            prepared_owner=prepared_owner,
            binding=binding,
            authority_scope=authority_scope,
            caller_seal=caller_seal,
            participant_seals=participant_seals,
        )
    return capsule._ordered_profile_lane_execution_custodies_execution_identity(
        _guard=guard,
        prepared_owner=prepared_owner,
        execution_identity=execution_identity,
        caller_seal=caller_seal,
        participant_seals=participant_seals,
    )


def _revalidate_retired_coordination_route(
    *,
    capsule: _VolatileMemoryProfilePlanCoordinationCapsule,
    guard: object,
    prepared_owner: object,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
    legacy_backed: bool,
) -> None:
    if legacy_backed:
        binding, authority_scope = _legacy_pair(execution_identity, plan)
        capsule._revalidate_retired_profile_coordination_currentness(
            _guard=guard,
            prepared_owner=prepared_owner,
            binding=binding,
            authority_scope=authority_scope,
            final_plan=plan,
        )
        return
    capsule._revalidate_retired_profile_coordination_currentness_execution_identity(
        _guard=guard,
        prepared_owner=prepared_owner,
        execution_identity=execution_identity,
        final_plan=plan,
    )


def _legacy_pair(
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    plan: PreparedMemoryRecallPlan | PreparedMemoryObservePlan,
) -> tuple[AgentRunMemoryAwareBinding, AgentRunMemoryAwareAuthorityScope]:
    binding, authority_scope, recall_plan, observe_plan = execution_identity._legacy_evidence()
    if plan is not recall_plan and plan is not observe_plan:
        raise ValueError("Memory coordination plan is outside the legacy execution identity.")
    return binding, authority_scope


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
    storage_session=None,
) -> tuple[
    _PreparedMemoryRecallProfileCoordination,
    _PreparedMemoryObserveProfileCoordination,
]:
    """Join one exact closed execution identity to both admitted Memory lanes."""
    from .coordination import (
        _PAIR_IDENTITY_GUARD,
        _PREPARED_COORDINATION_GUARD,
        _MemoryProfileCoordinationPairIdentity,
        _PreparedMemoryObserveProfileCoordination,
        _PreparedMemoryRecallProfileCoordination,
    )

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
        storage_session=storage_session,
    )
    if (
        type(recall) is not _PreparedMemoryRecallProfileCoordination
        or type(observe) is not _PreparedMemoryObserveProfileCoordination
    ):
        _revoke_failed_profile_coordination_no_raise(recall, observe)
        raise _unavailable()
    return recall, observe
