from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from threading import RLock, get_ident
from typing import NoReturn

from branespace.app.services.agents.runs.memory_aware.bindings import (
    _AgentRunMemoryAwareOuterPrebinding,
    _prepare_agent_run_memory_aware_outer_prebinding,
)
from branespace.app.services.agents.runs.memory_aware.dtos import (
    MemoryAwareAgentRunProfilePlan,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.memory.operation_authority.caller_operations import (
    _begin_memory_observe_profile_caller_construction,
    _begin_memory_recall_profile_caller_construction,
    _finalize_memory_profile_scoped_callers,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _FinalizedMemoryObserveCallerSeal,
    _FinalizedMemoryRecallCallerSeal,
    _MemoryObserveProfileCallerConstructionClaim,
    _MemoryRecallProfileCallerConstructionClaim,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingPlan,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingPlan,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _AdmittedMemoryObserveProfilePlan,
    _AdmittedMemoryRecallProfilePlan,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _admit_memory_observe_profile_plan,
    _admit_memory_recall_profile_plan,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)
from branespace.app.services.memory.operation_coordination.plans.retention_dependencies import (
    _resolve_memory_retention_dependency_from_settings,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _prepare_memory_profile_plan_coordinations,
    _PreparedMemoryObserveProfileCoordination,
    _PreparedMemoryRecallProfileCoordination,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)

__all__: tuple[str, ...] = ()

_RECIPIENT_ID = "agent.memory_recipient.memory_aware_agent.v1"
_DOWNSTREAM_FLOW_ID = "agent.memory_downstream_flow.final_model.v1"
_PERSISTENCE_POLICY_ID = "agent.memory_policy.persistence_admitted.v1"
_BOUNDED_LIMITS_ID = "agent.memory_limits.bounded.v1"
_RECALL_DEPENDENCY_ID = "agent.memory_dependency.recall.v1"
_OBSERVE_DEPENDENCY_ID = "agent.memory_dependency.observe.v1"
_PROFILE_GUARD = object()
_PROFILE_UNAVAILABLE_REASON = "Memory-aware agent profile unavailable."


class _AgentRunMemoryAwareProfileUnavailable(RuntimeError):
    """Fixed host-only failure for unavailable exact profile evidence."""


class _PreparedAgentRunMemoryAwareProfile:
    """Own one jointly finalized, content-free Memory-aware agent profile."""

    __slots__ = (
        "__app_home",
        "__authority_scope",
        "__binding",
        "__lock",
        "__mounted_runtime",
        "__observe_admitted",
        "__observe_caller_seal",
        "__observe_claim",
        "__observe_coordination",
        "__outer",
        "__owner_thread_id",
        "__recall_admitted",
        "__recall_caller_seal",
        "__recall_claim",
        "__recall_coordination",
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
        outer: _AgentRunMemoryAwareOuterPrebinding,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        recall_claim: _MemoryRecallProfileCallerConstructionClaim,
        observe_claim: _MemoryObserveProfileCallerConstructionClaim,
        recall_admitted: _AdmittedMemoryRecallProfilePlan,
        observe_admitted: _AdmittedMemoryObserveProfilePlan,
        recall_caller_seal: _FinalizedMemoryRecallCallerSeal,
        observe_caller_seal: _FinalizedMemoryObserveCallerSeal,
    ) -> None:
        if (
            _guard is not _PROFILE_GUARD
            or not isinstance(app_home, Path)
            or type(source_roots) is not tuple
            or not source_roots
            or any(not isinstance(root, Path) for root in source_roots)
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(outer) is not _AgentRunMemoryAwareOuterPrebinding
            or type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            or type(recall_claim) is not _MemoryRecallProfileCallerConstructionClaim
            or type(observe_claim) is not _MemoryObserveProfileCallerConstructionClaim
            or type(recall_admitted) is not _AdmittedMemoryRecallProfilePlan
            or type(observe_admitted) is not _AdmittedMemoryObserveProfilePlan
            or type(recall_caller_seal) is not _FinalizedMemoryRecallCallerSeal
            or type(observe_caller_seal) is not _FinalizedMemoryObserveCallerSeal
        ):
            raise _unavailable()
        self.__app_home = app_home
        self.__authority_scope = authority_scope
        self.__binding = binding
        self.__lock = RLock()
        self.__mounted_runtime = mounted_runtime
        self.__observe_admitted = observe_admitted
        self.__observe_caller_seal = observe_caller_seal
        self.__observe_claim = observe_claim
        self.__observe_coordination: _PreparedMemoryObserveProfileCoordination | None = None
        self.__outer = outer
        self.__owner_thread_id = get_ident()
        self.__recall_admitted = recall_admitted
        self.__recall_caller_seal = recall_caller_seal
        self.__recall_claim = recall_claim
        self.__recall_coordination: _PreparedMemoryRecallProfileCoordination | None = None
        self.__source_roots = source_roots
        self.__state = "ready"
        self._revalidate_finalized_profile()

    def _binding_and_authority(
        self,
    ) -> tuple[AgentRunMemoryAwareBinding, AgentRunMemoryAwareAuthorityScope]:
        self._revalidate_finalized_profile()
        return self.__binding, self.__authority_scope

    def _outer_prebinding(self) -> _AgentRunMemoryAwareOuterPrebinding:
        self._revalidate_finalized_profile()
        return self.__outer

    def _recall_participant(self, *, provider_id: str) -> PreparedMemoryRecallParticipant:
        self._revalidate_finalized_profile()
        matches = tuple(
            participant
            for participant in self.__recall_admitted.plan.participants
            if participant.selection.provider_id == provider_id
        )
        if len(matches) != 1 or type(matches[0]) is not PreparedMemoryRecallParticipant:
            raise _unavailable()
        matches[0].__post_init__()
        return matches[0]

    def _observe_participant(self, *, provider_id: str) -> PreparedMemoryObserveParticipant:
        self._revalidate_finalized_profile()
        matches = tuple(
            participant
            for participant in self.__observe_admitted.plan.participants
            if participant.selection.provider_id == provider_id
        )
        if len(matches) != 1 or type(matches[0]) is not PreparedMemoryObserveParticipant:
            raise _unavailable()
        matches[0].__post_init__()
        return matches[0]

    def _revalidate_for_authority(self) -> None:
        """Recheck finalized structure and every lane's dynamic currentness."""

        self._revalidate_finalized_profile()
        self.__recall_admitted._revalidate_for_profile_authority()
        self.__observe_admitted._revalidate_for_profile_authority()
        self._revalidate_finalized_profile()

    def _prepare_execution_coordinations(
        self,
    ) -> tuple[
        _PreparedMemoryRecallProfileCoordination,
        _PreparedMemoryObserveProfileCoordination,
    ]:
        self._revalidate_finalized_profile()
        try:
            recall, observe = _prepare_memory_profile_plan_coordinations(
                home=self.__app_home,
                plugin_source_roots=self.__source_roots,
                mounted_runtime=self.__mounted_runtime,
                binding=self.__binding,
                authority_scope=self.__authority_scope,
                recall_admitted=self.__recall_admitted,
                observe_admitted=self.__observe_admitted,
                recall_caller_seal=self.__recall_caller_seal,
                observe_caller_seal=self.__observe_caller_seal,
            )
            with self.__lock:
                if self.__state != "ready" or get_ident() != self.__owner_thread_id:
                    raise _unavailable()
                self.__recall_coordination = recall
                self.__observe_coordination = observe
                self.__state = "coordinated"
            return recall, observe
        except _AgentRunMemoryAwareProfileUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _revalidate_finalized_profile(self) -> None:
        try:
            with self.__lock:
                if self.__state != "ready" or get_ident() != self.__owner_thread_id:
                    raise _unavailable()
            self.__outer._revalidate_currentness()
            self.__recall_admitted.plan.__post_init__()
            self.__observe_admitted.plan.__post_init__()
            self.__recall_caller_seal._revalidate_caller_and_seal_structure(
                binding=self.__binding,
                authority_scope=self.__authority_scope,
                plan=self.__recall_admitted.plan,
            )
            self.__observe_caller_seal._revalidate_caller_and_seal_structure(
                binding=self.__binding,
                authority_scope=self.__authority_scope,
                plan=self.__observe_admitted.plan,
            )
        except _AgentRunMemoryAwareProfileUnavailable:
            raise
        except Exception:
            raise _unavailable() from None

    def _revoke(self) -> None:
        with self.__lock:
            self.__state = "revoked"
            owners = (
                self.__observe_coordination,
                self.__recall_coordination,
                self.__observe_caller_seal,
                self.__recall_caller_seal,
                self.__observe_admitted,
                self.__recall_admitted,
                self.__observe_claim,
                self.__recall_claim,
                self.__outer,
            )
        for owner in owners:
            _revoke_no_raise(owner)

    def __copy__(self) -> NoReturn:
        raise TypeError(_PROFILE_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_PROFILE_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_PROFILE_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_PROFILE_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<prepared Memory-aware agent profile>"


def _prepare_agent_run_memory_aware_profile(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    profile_plan: MemoryAwareAgentRunProfilePlan,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
) -> _PreparedAgentRunMemoryAwareProfile:
    owners: list[object] = []
    completed = False
    try:
        if (
            not isinstance(app_home, Path)
            or type(source_roots) is not tuple
            or not source_roots
            or any(not isinstance(root, Path) for root in source_roots)
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(profile_plan) is not MemoryAwareAgentRunProfilePlan
        ):
            raise _unavailable()
        profile_plan.__post_init__()
        canonical_roots = tuple(root.resolve() for root in source_roots)
        if len(canonical_roots) != len(set(canonical_roots)) or any(
            not root.is_dir() for root in canonical_roots
        ):
            raise _unavailable()
        runtime_snapshot = mounted_runtime.loading_result_for_host(
            app_home=app_home,
            source_roots=source_roots,
        )
        if (
            type(runtime_snapshot) is not PluginRuntimeLoadingResult
            or runtime_snapshot is not mounted_runtime.loading_result
        ):
            raise _unavailable()
        outer = _prepare_agent_run_memory_aware_outer_prebinding(
            home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
        )
        owners.append(outer)
        caller_activation = outer._caller_activation_for_exact_mounted_runtime(
            mounted_runtime=mounted_runtime,
            app_home=app_home,
            source_roots=source_roots,
        )
        recall_selections = _recall_selections(profile_plan)
        observe_selections = _observe_selections(
            app_home=app_home,
            source_roots=source_roots,
            runtime_snapshot=runtime_snapshot,
            profile_plan=profile_plan,
        )
        recall_claim = _begin_memory_recall_profile_caller_construction(
            outer_prebinding=outer,
            selections=recall_selections,
        )
        owners.append(recall_claim)
        observe_claim = _begin_memory_observe_profile_caller_construction(
            outer_prebinding=outer,
            selections=observe_selections,
        )
        owners.append(observe_claim)
        recall_admitted = _admit_memory_recall_profile_plan(
            home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            prebinding_plan=_MemoryRecallPrebindingPlan(
                caller_plugin_id=caller_activation.plugin_id,
                selections=recall_selections,
            ),
            admission_lease=recall_claim._begin_plan_admission(
                selections=recall_selections,
            ),
        )
        owners.append(recall_admitted)
        observe_admitted = _admit_memory_observe_profile_plan(
            home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            prebinding_plan=_MemoryObservePrebindingPlan(
                caller_plugin_id=caller_activation.plugin_id,
                selections=observe_selections,
            ),
            admission_lease=observe_claim._begin_plan_admission(
                selections=observe_selections,
            ),
        )
        owners.append(observe_admitted)
        binding, authority_scope = outer._seal_complete_binding(
            recall_plan=recall_admitted.plan,
            observe_plan=observe_admitted.plan,
        )
        recall_seal, observe_seal = _finalize_memory_profile_scoped_callers(
            recall_claim=recall_claim,
            observe_claim=observe_claim,
            binding=binding,
            authority_scope=authority_scope,
            recall_plan=recall_admitted.plan,
            observe_plan=observe_admitted.plan,
        )
        owners.extend((recall_seal, observe_seal))
        prepared = _PreparedAgentRunMemoryAwareProfile(
            _guard=_PROFILE_GUARD,
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            outer=outer,
            binding=binding,
            authority_scope=authority_scope,
            recall_claim=recall_claim,
            observe_claim=observe_claim,
            recall_admitted=recall_admitted,
            observe_admitted=observe_admitted,
            recall_caller_seal=recall_seal,
            observe_caller_seal=observe_seal,
        )
        completed = True
        return prepared
    except _AgentRunMemoryAwareProfileUnavailable:
        raise
    except Exception:
        raise _unavailable() from None
    finally:
        if not completed:
            for owner in reversed(owners):
                _revoke_no_raise(owner)


def _recall_selections(
    profile_plan: MemoryAwareAgentRunProfilePlan,
) -> tuple[_MemoryRecallPrebindingSelection, ...]:
    return tuple(
        _MemoryRecallPrebindingSelection(
            provider_id=selection.provider_id,
            participant_ordinal=ordinal,
            participant_required=selection.required,
            memory_scope=MemoryScopeProfile(selection.memory_scope_id),
            recipient=MemoryRecipientProfile(_RECIPIENT_ID),
            downstream_flow=MemoryDownstreamFlowProfile(_DOWNSTREAM_FLOW_ID),
            policy=MemoryPolicyProfile(_PERSISTENCE_POLICY_ID),
            limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
            dependency_id=_RECALL_DEPENDENCY_ID,
        )
        for ordinal, selection in enumerate(profile_plan.recall)
    )


def _observe_selections(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    profile_plan: MemoryAwareAgentRunProfilePlan,
) -> tuple[_MemoryObservePrebindingSelection, ...]:
    return tuple(
        _MemoryObservePrebindingSelection(
            provider_id=selection.provider_id,
            participant_ordinal=ordinal,
            participant_required=selection.required,
            memory_scope=MemoryScopeProfile(selection.memory_scope_id),
            recipient=MemoryRecipientProfile(_RECIPIENT_ID),
            downstream_flow=MemoryDownstreamFlowProfile(_DOWNSTREAM_FLOW_ID),
            policy=MemoryPolicyProfile(_PERSISTENCE_POLICY_ID),
            limits=MemoryLimitsProfile(_BOUNDED_LIMITS_ID),
            dependency_id=_OBSERVE_DEPENDENCY_ID,
            retention_inference=_resolve_memory_retention_dependency_from_settings(
                home=app_home,
                plugin_source_roots=source_roots,
                runtime_snapshot=runtime_snapshot,
                memory_observe_provider_id=selection.provider_id,
            ),
        )
        for ordinal, selection in enumerate(profile_plan.observe)
    )


def _revoke_no_raise(owner: object) -> None:
    with suppress(BaseException):
        object.__getattribute__(owner, "_revoke")()


def _unavailable() -> _AgentRunMemoryAwareProfileUnavailable:
    return _AgentRunMemoryAwareProfileUnavailable(_PROFILE_UNAVAILABLE_REASON)
