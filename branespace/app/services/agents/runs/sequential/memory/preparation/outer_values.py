"""Value-only validators used by the sequential Memory outer proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.services.agents.runs.memory_aware.outer_evidence_values import (
    _snapshot_load_result,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
)
from branespace.app.services.extensions.runtime.facets.requirement_normalization import (
    AgentRunSequentialWorkerHandlerRegistration,
    AgentRunSequentialWorkerRuntimeFacet,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
    AgentRunSequentialRuntimeRequirementDescriptor,
    agent_run_sequential_contract_digest,
)
from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor

__all__: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialAgentRoleEvidence:
    facet: AgentRunSequentialWorkerRuntimeFacet = field(repr=False, compare=False)
    provider_snapshot: ActiveCapabilityProviderDescriptor
    activation: ActivatedPluginManifestDigest = field(repr=False, compare=False)
    activation_snapshot: ActivatedPluginManifestDigest
    load_result: PluginRuntimeLoadResult = field(repr=False, compare=False)
    load_result_snapshot: PluginRuntimeLoadResult
    runtime_requirement: AgentRunSequentialRuntimeRequirementDescriptor = field(
        repr=False,
        compare=False,
    )
    runtime_requirement_snapshot: AgentRunSequentialRuntimeRequirementDescriptor
    worker_recipe: AgentRunSequentialWorkerLaunchRecipe = field(
        repr=False,
        compare=False,
    )
    worker_recipe_snapshot: AgentRunSequentialWorkerLaunchRecipe = field(
        repr=False,
        compare=False,
    )
    contract_sidecar: ProviderContractSidecarResult = field(repr=False, compare=False)
    contract_sidecar_snapshot: ProviderContractSidecarResult
    handler_registration: AgentRunSequentialWorkerHandlerRegistration = field(
        repr=False,
        compare=False,
    )
    handler_registration_snapshot: AgentRunSequentialWorkerHandlerRegistration
    plugin_version: str


def _validate_sequential_selection_pair(
    *,
    recall_selections: object,
    observe_selections: object,
) -> None:
    if (
        type(recall_selections) is not tuple
        or len(recall_selections) != 1
        or type(recall_selections[0]) is not _MemoryRecallPrebindingSelection
        or type(observe_selections) is not tuple
        or len(observe_selections) != 1
        or type(observe_selections[0]) is not _MemoryObservePrebindingSelection
    ):
        raise ValueError
    recall = recall_selections[0]
    observe = observe_selections[0]
    recall.__post_init__()
    observe.__post_init__()
    if (
        recall.participant_ordinal != 0
        or recall.participant_required is not True
        or observe.participant_ordinal != 0
        or observe.participant_required is not True
        or recall.memory_scope != observe.memory_scope
        or recall.recipient != observe.recipient
        or recall.downstream_flow != observe.downstream_flow
        or recall.policy != observe.policy
        or recall.limits != observe.limits
        or recall.recipient.recipient_id != "agent.memory_recipient.sequential_agent.v1"
        or recall.downstream_flow.downstream_flow_id
        != "agent.memory_downstream_flow.sequential_bound_model.v1"
        or recall.policy.policy_id != "agent.memory_policy.persistence_admitted.v1"
        or recall.limits.limits_id != "agent.memory_limits.bounded.v1"
        or recall.dependency_id != "agent.memory_dependency.recall.v1"
        or observe.dependency_id != "agent.memory_dependency.observe.v1"
    ):
        raise ValueError


def _worker_recipe_identity(
    recipe: AgentRunSequentialWorkerLaunchRecipe,
) -> tuple[object, ...]:
    if type(recipe) is not AgentRunSequentialWorkerLaunchRecipe:
        raise ValueError
    return (
        recipe.provider_id,
        recipe.provider_plugin_id,
        recipe.execution_profile,
        recipe.facet_id,
        recipe.activated_manifest_digest,
        recipe.runtime_artifact_revision,
        recipe.runtime_artifact_paths,
        recipe.staged_module_name,
        recipe.handler_name,
        recipe.contract_sidecar_identity,
    )


def _sequential_outer_model_scope(model):
    from branespace.kernel.domain.models.model_inference_authority import (
        ModelInferenceAuthorityScope,
    )

    return ModelInferenceAuthorityScope.from_parts(
        provider_id=model.provider_snapshot.provider_id,
        provider_plugin_id=model.provider_snapshot.provider_plugin_id,
        provider_class=model.authority_snapshot.provider_class,
        model_id=model.model_id,
        data_egress_class=model.authority_snapshot.data_egress_class,
        connection_type_id=model.authority_snapshot.connection_type_id,
    )


def _require_sequential_outer_execution_values(
    *,
    payload,
    agent,
    model,
    recall_plan,
    observe_plan,
    memory_provider_ids,
    memory_activation_snapshot,
    snapshots=None,
) -> None:
    sidecar = agent.contract_sidecar
    model_sidecar = model.contract_sidecar_snapshot
    if snapshots is not None:
        from branespace.app.services.memory.operation_authority.prepared_pair_snapshot import (
            _PreparedMemoryPlanSnapshot,
        )

        if (
            type(snapshots) is not tuple
            or len(snapshots) != 2
            or any(type(value) is not _PreparedMemoryPlanSnapshot for value in snapshots)
        ):
            raise ValueError
        recall, observe = snapshots
        if recall.plan_token is not recall_plan or observe.plan_token is not observe_plan:
            raise ValueError
        recall._require_tokens()
        observe._require_tokens()
        if (
            memory_activation_snapshot is None
            or memory_provider_ids != (*recall.provider_ids, *observe.provider_ids)
            or recall.caller_activation_token is not agent.activation
            or observe.caller_activation_token is not agent.activation
        ):
            raise ValueError
        activation = (
            memory_activation_snapshot.plugin_id,
            memory_activation_snapshot.manifest_digest,
            memory_activation_snapshot.runtime_artifact_revision,
        )
        if recall.provider_activation_values != (
            activation,
        ) or observe.provider_activation_values != (activation,):
            raise ValueError
    elif (
        memory_provider_ids
        != (
            recall_plan.participants[0].provider.provider_id,
            observe_plan.participants[0].provider.provider_id,
        )
        or memory_activation_snapshot is None
        or recall_plan.participants[0].provider_activation != memory_activation_snapshot
        or observe_plan.participants[0].provider_activation != memory_activation_snapshot
    ):
        raise ValueError
    if (
        (snapshots is None and recall_plan.caller_activation is not agent.activation)
        or (snapshots is None and observe_plan.caller_activation is not agent.activation)
        or payload["agent_provider_id"] != agent.facet.provider.provider_id
        or payload["agent_provider_plugin_id"] != agent.facet.provider.provider_plugin_id
        or payload["agent_manifest_digest"] != agent.activation_snapshot.manifest_digest
        or payload["agent_runtime_artifact_revision"]
        != agent.activation_snapshot.runtime_artifact_revision
        or payload["agent_contract_steward_plugin_id"] != sidecar.steward_plugin_id
        or payload["agent_contract_id"] != sidecar.contract_id
        or payload["agent_contract_digest"] != sidecar.contract_digest
        or payload["agent_runtime_sidecar_steward_plugin_id"] != sidecar.steward_plugin_id
        or payload["agent_runtime_sidecar_contract_id"] != sidecar.contract_id
        or payload["agent_runtime_sidecar_contract_digest"] != sidecar.contract_digest
        or payload["agent_worker_handler_facet_id"] != agent.worker_recipe.facet_id
        or payload["runtime_requirement_digest"] != agent.runtime_requirement_snapshot.digest
        or payload["model_provider_id"] != model.provider_snapshot.provider_id
        or payload["model_provider_plugin_id"] != model.provider_snapshot.provider_plugin_id
        or payload["model_id"] != model.model_id
        or payload["model_manifest_digest"] != model.activation_snapshot.manifest_digest
        or payload["model_runtime_artifact_revision"]
        != model.activation_snapshot.runtime_artifact_revision
        or payload["model_contract_steward_plugin_id"] != model_sidecar.steward_plugin_id
        or payload["model_contract_id"] != model_sidecar.contract_id
        or payload["model_contract_digest"] != model_sidecar.contract_digest
        or payload["model_runtime_sidecar_steward_plugin_id"] != model_sidecar.steward_plugin_id
        or payload["model_runtime_sidecar_contract_id"] != model_sidecar.contract_id
        or payload["model_runtime_sidecar_contract_digest"] != model_sidecar.contract_digest
    ):
        raise ValueError


def _sequential_outer_model_scope_for_binding(model, payload):
    model_scope = _sequential_outer_model_scope(model)
    if payload["schema_id"] == "agent.run.sequential.binding.v2":
        from branespace.kernel.domain.tools.agent.authority.scopes import (
            ModelToolsAuthorityScope,
        )
        from branespace.kernel.domain.tools.agent.declarations.bindings import (
            SavedToolBinding,
            SavedToolBindingSet,
        )

        model_scope = ModelToolsAuthorityScope.from_binding_set(
            execution_profile=payload["execution_profile"],
            model=model_scope,
            bindings=SavedToolBindingSet(
                tuple(SavedToolBinding(item) for item in payload["function_tool_bindings"])
            ),
        )
    return model_scope


def _require_same_evidence(
    *,
    current,
    expected,
) -> None:
    if (
        current.app_home != expected.app_home
        or current.source_roots != expected.source_roots
        or current.mounted_runtime is not expected.mounted_runtime
        or current.loading_result is not expected.loading_result
        or current.agent.facet is not expected.agent.facet
        or current.agent.provider_snapshot != expected.agent.provider_snapshot
        or current.agent.activation is not expected.agent.activation
        or current.agent.activation_snapshot != expected.agent.activation_snapshot
        or current.agent.load_result is not expected.agent.load_result
        or current.agent.load_result_snapshot != expected.agent.load_result_snapshot
        or current.agent.runtime_requirement is not expected.agent.runtime_requirement
        or current.agent.runtime_requirement_snapshot != expected.agent.runtime_requirement_snapshot
        or current.agent.worker_recipe is not expected.agent.worker_recipe
        or _worker_recipe_identity(current.agent.worker_recipe_snapshot)
        != _worker_recipe_identity(expected.agent.worker_recipe_snapshot)
        or current.agent.contract_sidecar is not expected.agent.contract_sidecar
        or current.agent.contract_sidecar_snapshot != expected.agent.contract_sidecar_snapshot
        or current.agent.handler_registration is not expected.agent.handler_registration
        or current.agent.handler_registration_snapshot
        != expected.agent.handler_registration_snapshot
        or current.agent.plugin_version != expected.agent.plugin_version
        or current.model.provider is not expected.model.provider
        or current.model.provider_snapshot != expected.model.provider_snapshot
        or current.model.handler is not expected.model.handler
        or current.model.handler_callable is not expected.model.handler_callable
        or current.model.activation is not expected.model.activation
        or current.model.activation_snapshot != expected.model.activation_snapshot
        or current.model.load_result is not expected.model.load_result
        or current.model.load_result_snapshot != expected.model.load_result_snapshot
        or current.model.authority is not expected.model.authority
        or current.model.authority_snapshot != expected.model.authority_snapshot
        or current.model.contract_sidecar is not expected.model.contract_sidecar
        or current.model.contract_sidecar_snapshot != expected.model.contract_sidecar_snapshot
        or current.model.model_id != expected.model.model_id
    ):
        raise ValueError("sequential Memory outer evidence changed")


_UNAVAILABLE_REASON = "sequential agent Memory outer prebinding unavailable."


class _AgentRunSequentialMemoryOuterPrebindingUnavailable(RuntimeError):
    """Raised when exact sequential outer-role evidence is unavailable."""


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
