"""Private ADR-123 outer proof for an exact ADR-121 Memory plan pair."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock
from typing import NoReturn

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
    rematerialize_agent_run_sequential_worker_launch_recipe,
)
from branespace.app.services.agents.runs.memory_aware.outer_evidence import (
    _exact_activation,
    _exact_provider,
    _prepared_outer_source,
    _PreparedMemoryOuterSource,
    _require_exact_model_contract_package,
    _require_source_activation,
    _resolve_model_role,
)
from branespace.app.services.agents.runs.memory_aware.outer_evidence_values import (
    _AgentRunMemoryAwareModelRoleEvidence,
    _canonical_source_roots,
    _required_model_id,
    _snapshot_activation,
    _snapshot_load_result,
    _snapshot_provider,
    _snapshot_sidecar,
    _snapshot_source_roots,
)
from branespace.app.services.agents.runs.sequential.execution.host.custody import (
    _sequential_exact_host_loading_result,
    _sequential_runtime_has_ordinary_provider_handler,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.facets.requirement_normalization import (
    AgentRunSequentialWorkerHandlerRegistration,
    AgentRunSequentialWorkerRuntimeFacet,
)
from branespace.app.services.memory.operation_authority.caller_evidence import (
    _build_sequential_caller_evidence,
    _ProfileScopedCallerEvidence,
)
from branespace.app.services.memory.operation_authority.caller_execution_identity import (
    _MemoryProfileCallerExecutionIdentity,
    _mint_sequential_memory_profile_caller_execution_identity,  # noqa: F401 — existing private import seam
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _CONSTRUCTION_GUARD,
    _MemoryObserveProfileCallerConstructionClaim,
    _MemoryRecallProfileCallerConstructionClaim,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.memory_corpus.coordination import (
    MemoryActiveGenerationFenceCustody,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
    AgentRunSequentialRuntimeRequirementDescriptor,
    agent_run_sequential_contract_digest,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)

from .generation_fence import (
    _acquire_sequential_memory_generation_fence,
    _revalidate_sequential_memory_generation_evidence,
)
from .outer_prebinding_cleanup import (
    _SequentialResponseConstructionFenceSourceMixin,
    _SequentialResponseConstructionPairSourceMixin,
)
from .outer_values import (
    _require_same_evidence,
    _require_sequential_outer_execution_values,
    _sequential_outer_model_scope,
    _sequential_outer_model_scope_for_binding,
    _SequentialAgentRoleEvidence,
)

__all__: tuple[str, ...] = ()

_PREBINDING_GUARD = object()
_PAIR_CUSTODY_GUARD = object()
_UNAVAILABLE_REASON = "sequential agent Memory outer prebinding unavailable."


class _AgentRunSequentialMemoryOuterPrebindingUnavailable(RuntimeError):
    """Raised when exact sequential outer-role evidence is unavailable."""


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialOuterEvidence:
    app_home: Path
    source_roots: tuple[Path, ...]
    mounted_runtime: MountedPluginRuntime = field(repr=False, compare=False)
    loading_result: PluginRuntimeLoadingResult = field(repr=False, compare=False)
    agent: _SequentialAgentRoleEvidence = field(repr=False)
    model: _AgentRunMemoryAwareModelRoleEvidence = field(repr=False)
    source_preparation: _PreparedMemoryOuterSource | None = field(
        default=None, repr=False, compare=False
    )


class _AgentRunSequentialMemoryOuterPrebinding(_SequentialResponseConstructionFenceSourceMixin):
    __slots__ = (
        "__construction_pair_custody",
        "__evidence",
        "__lock",
        "__memory_active_generation_fence",
        "__response_construction_fence_receipt",
        "__memory_activation",
        "__memory_activation_snapshot",
        "__memory_provider_ids",
        "__state",
    )

    def __init__(
        self,
        *,
        _guard: object,
        evidence: _SequentialOuterEvidence,
        _response_construction_handoff: object | None = None,
    ) -> None:
        if _guard is not _PREBINDING_GUARD or type(evidence) is not _SequentialOuterEvidence:
            raise _unavailable()
        self.__evidence = evidence
        self.__construction_pair_custody: (
            _SequentialMemoryProfileCallerConstructionPairCustody | None
        ) = None
        self.__memory_provider_ids: tuple[str, str] | None = None
        self.__memory_active_generation_fence: MemoryActiveGenerationFenceCustody | None = None
        self.__response_construction_fence_receipt: object | None = None
        self.__memory_activation: ActivatedPluginManifestDigest | None = None
        self.__memory_activation_snapshot: ActivatedPluginManifestDigest | None = None
        self.__lock = RLock()
        self.__state = "live"
        self._deposit_response_construction_outer_source(_response_construction_handoff)

    def _runtime_publications(self):
        with self.__lock:
            source = self.__live_evidence().source_preparation
            if source is None:
                return (None,)
            if type(source) is not _PreparedMemoryOuterSource:
                raise _unavailable()
            return (source.publication,)

    def _revalidate_currentness(self, *, runtime_observation=None) -> None:
        try:
            with self.__lock:
                evidence = self.__live_evidence()
                current = _resolve_sequential_outer_evidence(
                    app_home=evidence.app_home,
                    source_roots=evidence.source_roots,
                    mounted_runtime=evidence.mounted_runtime,
                    worker_facet=evidence.agent.facet,
                    model_provider_id=evidence.model.provider_snapshot.provider_id,
                    model_id=evidence.model.model_id,
                    source_preparation=evidence.source_preparation,
                    runtime_observation=runtime_observation,
                    expected_requirement=evidence.agent.runtime_requirement_snapshot,
                )
                _require_same_evidence(current=current, expected=evidence)
                self.__revalidate_memory_pair_currentness(evidence.loading_result)
        except _AgentRunSequentialMemoryOuterPrebindingUnavailable:
            raise
        except Exception:
            raise _unavailable() from None

    def _caller_activation_for_exact_mounted_runtime(
        self,
        *,
        mounted_runtime: MountedPluginRuntime,
        app_home: Path,
        source_roots: tuple[Path, ...],
        runtime_observation=None,
    ) -> ActivatedPluginManifestDigest:
        try:
            with self.__lock:
                evidence = self.__live_evidence()
                if (
                    type(mounted_runtime) is not MountedPluginRuntime
                    or mounted_runtime is not evidence.mounted_runtime
                    or resolve_home(app_home) != evidence.app_home
                    or _canonical_source_roots(source_roots) != evidence.source_roots
                    or _sequential_exact_host_loading_result(
                        mounted_runtime=mounted_runtime,
                        app_home=evidence.app_home,
                        source_roots=evidence.source_roots,
                    )
                    is not evidence.loading_result
                ):
                    raise _unavailable()
            self._revalidate_currentness(runtime_observation=runtime_observation)
            with self.__lock:
                return self.__live_evidence().agent.activation
        except _AgentRunSequentialMemoryOuterPrebindingUnavailable:
            raise
        except Exception:
            raise _unavailable() from None

    def _revalidate_memory_plan_caller_activation(
        self,
        caller_activation: ActivatedPluginManifestDigest,
        *,
        runtime_observation=None,
    ) -> None:
        self._revalidate_currentness(runtime_observation=runtime_observation)
        with self.__lock:
            if caller_activation is not self.__live_evidence().agent.activation:
                raise _unavailable()

    def _claim_construction_pair_custody(
        self,
        custody: _SequentialMemoryProfileCallerConstructionPairCustody,
    ) -> None:
        with self.__lock:
            if (
                self.__state != "live"
                or self.__construction_pair_custody is not None
                or self.__memory_provider_ids is None
                or type(self.__memory_active_generation_fence)
                is not MemoryActiveGenerationFenceCustody
                or self.__memory_activation is None
                or self.__memory_activation_snapshot is None
                or type(custody) is not _SequentialMemoryProfileCallerConstructionPairCustody
            ):
                raise _unavailable()
            self.__memory_active_generation_fence._require_active()
            self.__construction_pair_custody = custody

    def _revalidate_construction_pair_custody(
        self,
        custody: _SequentialMemoryProfileCallerConstructionPairCustody,
        *,
        runtime_observation=None,
    ) -> None:
        with self.__lock:
            if self.__state != "live" or self.__construction_pair_custody is not custody:
                raise _unavailable()
        self._revalidate_currentness(runtime_observation=runtime_observation)

    def _revalidate_selection_pair(
        self,
        *,
        recall_selections: tuple[_MemoryRecallPrebindingSelection, ...],
        observe_selections: tuple[_MemoryObservePrebindingSelection, ...],
        runtime_observation=None,
    ) -> None:
        try:
            self._revalidate_currentness(runtime_observation=runtime_observation)
            with self.__lock:
                evidence = self.__live_evidence()
                if (
                    self.__memory_provider_ids is not None
                    or self.__memory_activation is not None
                    or self.__memory_activation_snapshot is not None
                    or self.__memory_active_generation_fence is not None
                ):
                    raise _unavailable()
                fenced = _acquire_sequential_memory_generation_fence(
                    app_home=evidence.app_home,
                    runtime=evidence.loading_result,
                    recall_selections=recall_selections,
                    observe_selections=observe_selections,
                    forbidden_provider_plugin_ids=(
                        evidence.agent.provider_snapshot.provider_plugin_id,
                        evidence.model.provider_snapshot.provider_plugin_id,
                    ),
                )
                self.__memory_provider_ids = fenced.provider_ids
                self.__memory_activation = fenced.activation
                self.__memory_activation_snapshot = fenced.activation_snapshot
                self.__memory_active_generation_fence = fenced.custody
            self._revalidate_currentness(runtime_observation=runtime_observation)
            with self.__lock:
                if self.__memory_active_generation_fence is not fenced.custody:
                    raise _unavailable()
                fenced.custody._require_active()
        except _AgentRunSequentialMemoryOuterPrebindingUnavailable:
            raise
        except Exception:
            raise _unavailable() from None

    def _revalidate_execution_join_structure(
        self,
        *,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        recall_plan: PreparedMemoryRecallPlan,
        observe_plan: PreparedMemoryObservePlan,
    ) -> None:
        try:
            if (
                type(binding) is not SequentialAgentRunBinding
                or type(authority_scope) is not SequentialAgentRunAuthorityScope
                or type(recall_plan) is not PreparedMemoryRecallPlan
                or type(observe_plan) is not PreparedMemoryObservePlan
            ):
                raise _unavailable()
            with self.__lock:
                evidence = self.__live_evidence()
                payload = binding.payload
                agent = evidence.agent
                model = evidence.model
                model_scope = _sequential_outer_model_scope_for_binding(model, payload)
                _require_sequential_outer_execution_values(
                    payload=payload,
                    agent=agent,
                    model=model,
                    recall_plan=recall_plan,
                    observe_plan=observe_plan,
                    memory_provider_ids=self.__memory_provider_ids,
                    memory_activation_snapshot=self.__memory_activation_snapshot,
                )
                if (
                    authority_scope.payload["binding_digest"] != binding.digest
                    or payload["model_authority_scope_schema_id"] != model_scope.schema_id
                    or payload["model_authority_scope_digest"] != model_scope.digest
                ):
                    raise _unavailable()
        except _AgentRunSequentialMemoryOuterPrebindingUnavailable:
            raise
        except Exception:
            raise _unavailable() from None

    def _revalidate_retained_execution_join_structure(
        self, *, execution_identity, binding, authority_scope, recall_plan, observe_plan
    ) -> dict[str, object]:
        """Join exact outer facts and return the same identity's fresh exit snapshot."""
        try:
            if type(execution_identity) is not _MemoryProfileCallerExecutionIdentity:
                raise _unavailable()
            with self.__lock:
                evidence = self.__live_evidence()
                payload, _ = execution_identity._require_sequential_payloads(
                    outer_prebinding=self,
                    binding=binding,
                    authority_scope=authority_scope,
                    recall_plan=recall_plan,
                    observe_plan=observe_plan,
                )
                snapshots = (
                    execution_identity._snapshot_for_plan(recall_plan),
                    execution_identity._snapshot_for_plan(observe_plan),
                )
                model_scope = _sequential_outer_model_scope(evidence.model)
                if payload["schema_id"] == "agent.run.sequential.binding.v2":
                    # The full unchanged tool-set envelope was validated at mint;
                    # rejoin every current ordinary model scope coordinate here.
                    if any(
                        payload["model_tools_authority_scope"][key] != value
                        for key, value in model_scope.payload.items()
                    ):
                        raise _unavailable()
                elif (
                    payload["model_authority_scope_schema_id"] != model_scope.schema_id
                    or payload["model_authority_scope_digest"] != model_scope.digest
                ):
                    raise _unavailable()
                _require_sequential_outer_execution_values(
                    payload=payload,
                    agent=evidence.agent,
                    model=evidence.model,
                    recall_plan=recall_plan,
                    observe_plan=observe_plan,
                    memory_provider_ids=self.__memory_provider_ids,
                    memory_activation_snapshot=self.__memory_activation_snapshot,
                    snapshots=snapshots,
                )
                current_payload, _ = execution_identity._require_sequential_payloads(
                    outer_prebinding=self,
                    binding=binding,
                    authority_scope=authority_scope,
                    recall_plan=recall_plan,
                    observe_plan=observe_plan,
                )
                if self.__live_evidence() is not evidence:
                    raise _unavailable()
                return current_payload
        except _AgentRunSequentialMemoryOuterPrebindingUnavailable:
            raise
        except Exception:
            raise _unavailable() from None

    def _revoke(self) -> None:
        from .outer_prebinding_cleanup import (
            _revoke_sequential_memory_outer_prebinding_checked,
        )

        _revoke_sequential_memory_outer_prebinding_checked(self)

    def _revoke_for_response_construction_preparation_handoff(self) -> None:
        self._revoke()

    def __revalidate_memory_pair_currentness(
        self,
        runtime: PluginRuntimeLoadingResult,
    ) -> None:
        provider_ids = self.__memory_provider_ids
        retained_activation = self.__memory_activation
        activation_snapshot = self.__memory_activation_snapshot
        if provider_ids is None:
            if (
                retained_activation is not None
                or activation_snapshot is not None
                or self.__memory_active_generation_fence is not None
            ):
                raise _unavailable()
            return
        fence = self.__memory_active_generation_fence
        if (
            retained_activation is None
            or activation_snapshot is None
            or (fence is not None and type(fence) is not MemoryActiveGenerationFenceCustody)
        ):
            raise _unavailable()
        if fence is not None:
            fence._require_active()
        _revalidate_sequential_memory_generation_evidence(
            runtime=runtime,
            provider_ids=provider_ids,
            retained_activation=retained_activation,
            activation_snapshot=activation_snapshot,
        )

    def __live_evidence(self) -> _SequentialOuterEvidence:
        if self.__state != "live":
            raise _unavailable()
        return self.__evidence

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<sequential agent Memory outer prebinding>"


class _SequentialMemoryProfileCallerConstructionPairCustody(
    _SequentialResponseConstructionPairSourceMixin
):
    """One-use owner joining both lanes before any Memory plan preflight."""

    __slots__ = (
        "__execution_identity",
        "__lock",
        "__observe_evidence",
        "__outer_prebinding",
        "__recall_evidence",
        "__response_construction_admission_claims",
        "__state",
    )

    def __init__(
        self,
        *,
        _guard: object,
        outer_prebinding: _AgentRunSequentialMemoryOuterPrebinding,
    ) -> None:
        if (
            _guard is not _PAIR_CUSTODY_GUARD
            or type(outer_prebinding) is not _AgentRunSequentialMemoryOuterPrebinding
        ):
            raise _unavailable()
        self.__outer_prebinding = outer_prebinding
        self.__recall_evidence: _ProfileScopedCallerEvidence | None = None
        self.__observe_evidence: _ProfileScopedCallerEvidence | None = None
        self.__execution_identity: _MemoryProfileCallerExecutionIdentity | None = None
        self.__response_construction_admission_claims: list[object | None] = [None, None]
        self.__state = "assembling"
        self.__lock = RLock()
        outer_prebinding._claim_construction_pair_custody(self)

    def _register_caller_evidence(
        self, evidence: _ProfileScopedCallerEvidence, *, runtime_observation=None
    ) -> None:
        with self.__lock:
            if (
                self.__state != "assembling"
                or type(evidence) is not _ProfileScopedCallerEvidence
                or evidence.profile != "sequential"
                or evidence.outer_prebinding is not self.__outer_prebinding
                or evidence.construction_pair_custody is not self
            ):
                raise _unavailable()
            if evidence.capability_name == "memory.recall":
                if self.__recall_evidence is not None:
                    raise _unavailable()
                self.__recall_evidence = evidence
            elif evidence.capability_name == "memory.observe":
                if self.__observe_evidence is not None:
                    raise _unavailable()
                self.__observe_evidence = evidence
            else:
                raise _unavailable()
        self.__outer_prebinding._revalidate_construction_pair_custody(
            self, runtime_observation=runtime_observation
        )

    def _revalidate_caller_evidence(
        self, evidence: _ProfileScopedCallerEvidence, *, runtime_observation=None
    ) -> None:
        with self.__lock:
            if self.__state not in ("assembling", "ready", "transferred"):
                raise _unavailable()
            if (
                evidence is not self.__recall_evidence
                and evidence is not self.__observe_evidence
                or evidence.outer_prebinding is not self.__outer_prebinding
            ):
                raise _unavailable()
            outer = self.__outer_prebinding
        outer._revalidate_construction_pair_custody(self, runtime_observation=runtime_observation)

    def _complete_assembly(
        self,
        *,
        recall_evidence: _ProfileScopedCallerEvidence,
        observe_evidence: _ProfileScopedCallerEvidence,
        runtime_observation=None,
    ) -> None:
        with self.__lock:
            if (
                self.__state != "assembling"
                or self.__recall_evidence is not recall_evidence
                or self.__observe_evidence is not observe_evidence
            ):
                raise _unavailable()
            self.__state = "ready"
        self.__outer_prebinding._revalidate_construction_pair_custody(
            self, runtime_observation=runtime_observation
        )

    def _transfer_to_execution_identity(
        self,
        *,
        recall_evidence: _ProfileScopedCallerEvidence,
        observe_evidence: _ProfileScopedCallerEvidence,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
        runtime_observation=None,
    ) -> None:
        try:
            with self.__lock:
                if (
                    self.__state != "ready"
                    or self.__recall_evidence is not recall_evidence
                    or self.__observe_evidence is not observe_evidence
                    or type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
                    or self.__execution_identity is not None
                ):
                    raise _unavailable()
                outer = self.__outer_prebinding
            execution_identity._revalidate_caller_evidence(
                outer_prebinding=outer,
                profile="sequential",
                runtime_observation=runtime_observation,
            )
            outer._revalidate_construction_pair_custody(
                self, runtime_observation=runtime_observation
            )
            with self.__lock:
                if self.__state != "ready" or self.__execution_identity is not None:
                    raise _unavailable()
                self.__execution_identity = execution_identity
                self.__state = "transferred"
        except BaseException:
            self._revoke_before_transfer()
            raise

    def _revoke_before_transfer(self) -> None:
        with self.__lock:
            if self.__state == "transferred":
                return
            self.__state = "revoked"
            outer = self.__outer_prebinding
        outer._revoke()

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<sequential Memory caller construction-pair custody>"


def _prepare_agent_run_sequential_memory_outer_prebinding(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    worker_facet: AgentRunSequentialWorkerRuntimeFacet,
    model_provider_id: str,
    model_id: str,
    _response_construction_handoff: object | None = None,
    host_observations=None,
) -> _AgentRunSequentialMemoryOuterPrebinding:
    try:
        app_home = resolve_home(home)
        source_roots = _snapshot_source_roots(plugin_source_roots)
        evidence = _resolve_sequential_outer_evidence(
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            worker_facet=worker_facet,
            model_provider_id=model_provider_id,
            model_id=_required_model_id(model_id),
            host_observations=host_observations,
        )
        return _AgentRunSequentialMemoryOuterPrebinding(
            _guard=_PREBINDING_GUARD,
            evidence=evidence,
            _response_construction_handoff=_response_construction_handoff,
        )
    except _AgentRunSequentialMemoryOuterPrebindingUnavailable:
        raise
    except Exception:
        raise _unavailable() from None


def _begin_sequential_memory_profile_caller_construction_pair(
    *,
    outer_prebinding: _AgentRunSequentialMemoryOuterPrebinding,
    recall_selections: tuple[_MemoryRecallPrebindingSelection, ...],
    observe_selections: tuple[_MemoryObservePrebindingSelection, ...],
    runtime_observation=None,
) -> tuple[
    _MemoryRecallProfileCallerConstructionClaim,
    _MemoryObserveProfileCallerConstructionClaim,
]:
    custody: _SequentialMemoryProfileCallerConstructionPairCustody | None = None
    try:
        if type(outer_prebinding) is not _AgentRunSequentialMemoryOuterPrebinding:
            raise _unavailable()
        outer_prebinding._revalidate_selection_pair(
            recall_selections=recall_selections,
            observe_selections=observe_selections,
            runtime_observation=runtime_observation,
        )
        custody = _SequentialMemoryProfileCallerConstructionPairCustody(
            _guard=_PAIR_CUSTODY_GUARD,
            outer_prebinding=outer_prebinding,
        )
        recall_evidence = _build_sequential_caller_evidence(
            outer_prebinding=outer_prebinding,
            selections=recall_selections,
            role="agent.run.memory_recall_provider",
            capability_name="memory.recall",
            construction_pair_custody=custody,
            runtime_observation=runtime_observation,
        )
        observe_evidence = _build_sequential_caller_evidence(
            outer_prebinding=outer_prebinding,
            selections=observe_selections,
            role="agent.run.memory_observe_provider",
            capability_name="memory.observe",
            construction_pair_custody=custody,
            runtime_observation=runtime_observation,
        )
        custody._complete_assembly(
            recall_evidence=recall_evidence,
            observe_evidence=observe_evidence,
            runtime_observation=runtime_observation,
        )
        return (
            _MemoryRecallProfileCallerConstructionClaim(
                _guard=_CONSTRUCTION_GUARD,
                evidence=recall_evidence,
            ),
            _MemoryObserveProfileCallerConstructionClaim(
                _guard=_CONSTRUCTION_GUARD,
                evidence=observe_evidence,
            ),
        )
    except BaseException:
        if custody is not None:
            custody._revoke_before_transfer()
        elif type(outer_prebinding) is _AgentRunSequentialMemoryOuterPrebinding:
            outer_prebinding._revoke()
        raise


def _resolve_sequential_outer_evidence(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    worker_facet: AgentRunSequentialWorkerRuntimeFacet,
    model_provider_id: str,
    model_id: str,
    source_preparation: _PreparedMemoryOuterSource | None = None,
    runtime_observation=None,
    host_observations=None,
    expected_requirement=None,
) -> _SequentialOuterEvidence:
    if type(mounted_runtime) is not MountedPluginRuntime:
        raise _unavailable()
    runtime = _sequential_exact_host_loading_result(
        mounted_runtime=mounted_runtime,
        app_home=app_home,
        source_roots=source_roots,
    )
    if (
        type(runtime) is not PluginRuntimeLoadingResult
        or runtime is not mounted_runtime.loading_result
        or runtime_admission_unavailable_reason(runtime, caller_plugin_id=None) is not None
        or type(runtime.active_capabilities) is not ActiveCapabilityRegistry
        or not runtime.active_capabilities.sealed
    ):
        raise _unavailable()
    if type(worker_facet) is not AgentRunSequentialWorkerRuntimeFacet:
        raise _unavailable()
    agent_provider = _exact_provider(
        runtime=runtime,
        capability_name="agent.run",
        provider_id=worker_facet.provider_id,
    )
    model_provider = _exact_provider(
        runtime=runtime,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        provider_id=model_provider_id,
    )
    if agent_provider.provider_plugin_id == model_provider.provider_plugin_id:
        raise _unavailable()
    source, source_preparation = _prepared_outer_source(
        mounted_runtime=mounted_runtime,
        app_home=app_home,
        source_roots=source_roots,
        runtime=runtime,
        selected_runtime_plugin_ids=(
            agent_provider.provider_plugin_id,
            model_provider.provider_plugin_id,
        ),
        prepared=source_preparation,
        runtime_observation=runtime_observation,
        host_observations=host_observations,
        source_plugin_ids=(
            AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
            MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
            agent_provider.provider_plugin_id,
            model_provider.provider_plugin_id,
        ),
    )
    requirement = worker_facet.runtime_requirement
    model_contract_id = requirement.payload["model_contract_id"]
    model_contract_digest = requirement.payload["model_contract_digest"]
    _require_exact_model_contract_package(
        source.catalog,
        contract_id=model_contract_id,
        contract_digest=model_contract_digest,
    )
    agent = _resolve_sequential_agent_role(
        runtime=runtime,
        source=source,
        provider=agent_provider,
        worker_facet=worker_facet,
        source_preparation=source_preparation,
        expected_requirement=expected_requirement,
    )
    model = _resolve_model_role(
        runtime=runtime,
        source=source,
        provider_id=model_provider_id,
        model_id=model_id,
        model_contract_id=model_contract_id,
        model_contract_digest=model_contract_digest,
        _source_preparation=source_preparation,
    )
    return _SequentialOuterEvidence(
        app_home=app_home,
        source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        loading_result=runtime,
        agent=agent,
        model=model,
        source_preparation=source_preparation,
    )


def _resolve_sequential_agent_role(
    *,
    runtime: PluginRuntimeLoadingResult,
    source: object,
    provider: object,
    worker_facet: AgentRunSequentialWorkerRuntimeFacet,
    source_preparation: _PreparedMemoryOuterSource | None = None,
    expected_requirement: AgentRunSequentialRuntimeRequirementDescriptor | None = None,
) -> _SequentialAgentRoleEvidence:
    plugin_id = provider.provider_plugin_id
    if (
        runtime_admission_unavailable_reason(runtime, caller_plugin_id=plugin_id) is not None
        or MODEL_INFER_CAPABILITY_NAME
        not in runtime.active_capabilities.required_by_plugin(plugin_id)
        or _sequential_runtime_has_ordinary_provider_handler(
            loading_result=runtime,
            provider_id=provider.provider_id,
            provider_plugin_id=plugin_id,
        )
        or any(
            requirement.provider_id == provider.provider_id
            for requirement in runtime.agent_run_memory_aware_requirements
        )
        or any(
            requirement.provider_id == provider.provider_id
            for requirement in runtime.agent_run_model_requirements
        )
    ):
        raise _unavailable()
    facets = tuple(
        facet
        for facet in runtime.agent_run_sequential_worker_facets
        if facet.provider_id == provider.provider_id
        and facet.provider_plugin_id == plugin_id
        and facet.runtime_requirement.execution_profile
        == worker_facet.runtime_requirement.execution_profile
    )
    if len(facets) != 1 or facets[0] is not worker_facet:
        raise _unavailable()
    activation = _exact_activation(runtime, plugin_id=plugin_id, require_artifact=True)
    source_record = _require_source_activation(
        source=source,
        activation=activation,
        prepared=source_preparation,
    )
    requirement = worker_facet.runtime_requirement
    # The outer owns an independent copy of the fixed host contract. Compare
    # the live facet, payload and digest below on every handoff.
    exact_requirement = expected_requirement
    if exact_requirement is None:
        exact_requirement = AgentRunSequentialRuntimeRequirementDescriptor(
            provider_id=provider.provider_id,
            provider_plugin_id=plugin_id,
            execution_profile=requirement.execution_profile,
        )
    elif (
        exact_requirement is requirement
        or exact_requirement.provider_id != provider.provider_id
        or exact_requirement.provider_plugin_id != plugin_id
        or exact_requirement.execution_profile != requirement.execution_profile
    ):
        raise _unavailable()
    recipe = worker_facet.worker_launch_recipe
    recipe_snapshot = rematerialize_agent_run_sequential_worker_launch_recipe(recipe)
    registration = worker_facet.handler_registration
    if (
        worker_facet.provider != provider
        or type(requirement) is not AgentRunSequentialRuntimeRequirementDescriptor
        or requirement != exact_requirement
        or requirement.payload != exact_requirement.payload
        or requirement.digest != exact_requirement.digest
        or type(recipe) is not AgentRunSequentialWorkerLaunchRecipe
        or recipe.provider_id != provider.provider_id
        or recipe.provider_plugin_id != plugin_id
        or recipe.activated_manifest_digest != activation.manifest_digest
        or recipe.runtime_artifact_revision != activation.runtime_artifact_revision
        or recipe.execution_profile != requirement.execution_profile
        or type(registration) is not AgentRunSequentialWorkerHandlerRegistration
        or registration.provider_id != provider.provider_id
        or registration.provider_plugin_id != plugin_id
    ):
        raise _unavailable()
    load_result = _exact_sequential_load_result(
        runtime=runtime,
        provider=provider,
        worker_facet=worker_facet,
    )
    sidecar = _exact_sequential_sidecar(
        runtime=runtime,
        provider=provider,
        activation=activation,
        execution_profile=requirement.execution_profile,
    )
    return _SequentialAgentRoleEvidence(
        facet=worker_facet,
        provider_snapshot=_snapshot_provider(provider),
        activation=activation,
        activation_snapshot=_snapshot_activation(activation),
        load_result=load_result,
        load_result_snapshot=_snapshot_load_result(load_result),
        runtime_requirement=requirement,
        runtime_requirement_snapshot=exact_requirement,
        worker_recipe=recipe,
        worker_recipe_snapshot=recipe_snapshot,
        contract_sidecar=sidecar,
        contract_sidecar_snapshot=_snapshot_sidecar(sidecar),
        handler_registration=registration,
        handler_registration_snapshot=AgentRunSequentialWorkerHandlerRegistration(
            provider_id=registration.provider_id,
            provider_plugin_id=registration.provider_plugin_id,
        ),
        plugin_version=source_record.manifest.version,
    )


def _exact_sequential_load_result(
    *,
    runtime: PluginRuntimeLoadingResult,
    provider: ActiveCapabilityProviderDescriptor,
    worker_facet: AgentRunSequentialWorkerRuntimeFacet,
) -> PluginRuntimeLoadResult:
    matches = tuple(
        result
        for result in runtime.plugin_results
        if result.plugin_id == provider.provider_plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not PluginRuntimeLoadResult:
        raise _unavailable()
    result = matches[0]
    if (
        result.state is not PluginRuntimeLoadState.LOADED
        or result.provider_ids.count(provider.provider_id) != 1
        or result.provider_handler_ids.count(provider.provider_id) != 1
        or type(result.agent_run_sequential_worker_facets) is not tuple
        or worker_facet not in result.agent_run_sequential_worker_facets
        or sum(
            facet.runtime_requirement.execution_profile
            == worker_facet.runtime_requirement.execution_profile
            for facet in result.agent_run_sequential_worker_facets
        )
        != 1
        or worker_facet.handler_registration.provider_id != provider.provider_id
        or worker_facet.handler_registration.provider_plugin_id != provider.provider_plugin_id
    ):
        raise _unavailable()
    _snapshot_load_result(result)
    return result


def _exact_sequential_sidecar(
    *,
    runtime: PluginRuntimeLoadingResult,
    provider: object,
    activation: ActivatedPluginManifestDigest,
    execution_profile: str,
) -> ProviderContractSidecarResult:
    contract_digest = agent_run_sequential_contract_digest(execution_profile)
    matches = tuple(
        sidecar
        for sidecar in runtime.provider_contract_sidecars
        if (
            sidecar.provider_id,
            sidecar.provider_plugin_id,
            sidecar.capability_name,
            sidecar.steward_plugin_id,
            sidecar.contract_id,
            sidecar.contract_digest,
        )
        == (
            provider.provider_id,
            provider.provider_plugin_id,
            "agent.run",
            AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
            execution_profile,
            contract_digest,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not ProviderContractSidecarResult:
        raise _unavailable()
    sidecar = matches[0]
    if (
        sidecar.activated_manifest_digest != activation.manifest_digest
        or sidecar.runtime_artifact_revision != activation.runtime_artifact_revision
    ):
        raise _unavailable()
    return sidecar


def _unavailable() -> _AgentRunSequentialMemoryOuterPrebindingUnavailable:
    return _AgentRunSequentialMemoryOuterPrebindingUnavailable(_UNAVAILABLE_REASON)
