"""Fresh runtime/artifact/grant inspection for sequential agent custody."""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.plugins.artifact_filesystem import (
    PluginRuntimeArtifactError,
)
from branespace.app.runtime.plugins.artifacts import (
    verify_plugin_runtime_artifact_stage,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    PreparedSequentialNativeTool,
)
from branespace.app.services.agents.runs.sequential.execution.host.custody import (
    _sequential_exact_host_loading_result,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ActiveProviderInspectionResult,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    load_plugin_runtime_providers,
    runtime_admission_unavailable_reason,
    runtime_inspection_from_loading_result,
)
from branespace.app.services.extensions.runtime.facets.requirement_normalization import (
    AgentRunSequentialWorkerRuntimeFacet,
)
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_scope
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _MountedRuntimeParticipantChanged,
    _require_mounted_runtime_current,
)
from branespace.app.services.models.inference.bound_invocations import (
    _CurrentInferenceChild,
    _CurrentInferenceChildState,
    _inspect_current_inference_child,
    _PresealedModelInferenceChild,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactValidationError,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)

from .contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
    SequentialExecutionCurrentnessResult,
)


class _SequentialRuntimeIdentityDrift(ValueError):
    """A healthy fresh runtime no longer contains the sealed exact identity."""


def _inspect_sequential_agent_runtime_currentness(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    mounted_loading_result: PluginRuntimeLoadingResult,
    binding: SequentialAgentRunBinding,
    recipe: AgentRunSequentialWorkerLaunchRecipe,
    model_child: _PresealedModelInferenceChild,
    storage_session=None, transaction_scope=None,
) -> SequentialExecutionCurrentnessResult:
    """Revalidate one mounted worker facet and its pinned executable bytes."""

    try:
        if (
            type(mounted_runtime) is not MountedPluginRuntime
            or type(mounted_loading_result) is not PluginRuntimeLoadingResult
            or mounted_runtime.loading_result is not mounted_loading_result
            or _sequential_exact_host_loading_result(
                mounted_runtime=mounted_runtime,
                app_home=app_home,
                source_roots=source_roots,
            )
            is not mounted_loading_result
            or type(binding) is not SequentialAgentRunBinding
            or type(recipe) is not AgentRunSequentialWorkerLaunchRecipe
            or type(model_child) is not _PresealedModelInferenceChild
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED

        stage = verify_plugin_runtime_artifact_stage(
            app_home=app_home,
            plugin_id=recipe.provider_plugin_id,
            runtime_artifact_revision=recipe.runtime_artifact_revision,
        )
    except PluginRuntimeArtifactError, RuntimeArtifactValidationError:
        return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
    except Exception:
        return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE

    try:
        with ExitStack() as owned:
            if mounted_loading_result._publication_metadata is None:
                if storage_session is not None:
                    return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
                # Legacy snapshots lack publication evidence and retain their full
                # observation. Published generations must not re-register a new,
                # unmounted source-catalog snapshot during preflight or execution.
                fresh = owned.enter_context(
                    load_plugin_runtime_providers(
                        home=app_home,
                        plugin_source_roots=source_roots,
                    )
                )
            else:
                fresh = _require_mounted_runtime_current(
                    home=app_home,
                    plugin_source_roots=source_roots,
                    mounted_runtime=mounted_runtime,
                    selected_plugin_ids=(recipe.provider_plugin_id,),
                    storage_session=storage_session, transaction_scope=transaction_scope,
                )
                if fresh is not mounted_loading_result:
                    return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            if type(fresh) is not PluginRuntimeLoadingResult:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
            if (
                runtime_admission_unavailable_reason(fresh, caller_plugin_id=None) is not None
                or runtime_admission_unavailable_reason(
                    fresh,
                    caller_plugin_id=recipe.provider_plugin_id,
                )
                is not None
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
            registry = fresh.active_capabilities
            if type(registry) is not ActiveCapabilityRegistry or not registry.sealed:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE

            provider = _one_exact_provider(
                registry=registry,
                provider_id=recipe.provider_id,
                provider_plugin_id=recipe.provider_plugin_id,
            )
            activation = _one_exact_activation(
                runtime=fresh,
                plugin_id=recipe.provider_plugin_id,
            )
            sidecar = _one_exact_sidecar(
                runtime=fresh,
                recipe=recipe,
            )
            facet = _one_exact_facet(runtime=fresh, recipe=recipe)
            load_result = _one_exact_load_result(runtime=fresh, recipe=recipe, sidecar=sidecar)
            inspection = runtime_inspection_from_loading_result(
                fresh,
                source_roots=source_roots,
            )
            provider_inspection = _one_exact_provider_inspection(
                inspection.active_providers,
                provider_id=recipe.provider_id,
                provider_plugin_id=recipe.provider_plugin_id,
            )
    except _SequentialRuntimeIdentityDrift, _MountedRuntimeParticipantChanged:
        return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
    except Exception:
        return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE

    binding_payload = binding.payload
    if (
        provider.risk_class is not RiskClass.HIGH
        or activation.manifest_digest != recipe.activated_manifest_digest
        or activation.runtime_artifact_revision != recipe.runtime_artifact_revision
        or tuple(artifact.path for artifact in stage.artifacts) != recipe.runtime_artifact_paths
        or sidecar.activated_manifest_digest != recipe.activated_manifest_digest
        or sidecar.runtime_artifact_revision != recipe.runtime_artifact_revision
        or facet.provider != provider
        or facet.runtime_requirement.digest != binding_payload["runtime_requirement_digest"]
        or _recipe_identity(facet.worker_launch_recipe) != _recipe_identity(recipe)
        or load_result.state is not PluginRuntimeLoadState.LOADED
        or provider_inspection.risk_class != RiskClass.HIGH.value
        or provider_inspection.handler_registered is not True
        or provider_inspection.handler_accepts_context is not True
        or (
            recipe.provider_id,
            recipe.provider_plugin_id,
            recipe.activated_manifest_digest,
            recipe.runtime_artifact_revision,
        )
        != (
            binding_payload["agent_provider_id"],
            binding_payload["agent_provider_plugin_id"],
            binding_payload["agent_manifest_digest"],
            binding_payload["agent_runtime_artifact_revision"],
        )
        or (
            sidecar.steward_plugin_id,
            sidecar.contract_id,
            sidecar.contract_digest,
        )
        != (
            binding_payload["agent_runtime_sidecar_steward_plugin_id"],
            binding_payload["agent_runtime_sidecar_contract_id"],
            binding_payload["agent_runtime_sidecar_contract_digest"],
        )
        or (
            model_child.caller_activation.plugin_id,
            model_child.caller_activation.manifest_digest,
            model_child.caller_activation.runtime_artifact_revision,
        )
        != (
            activation.plugin_id,
            activation.manifest_digest,
            activation.runtime_artifact_revision,
        )
    ):
        return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
    return SEQUENTIAL_EXECUTION_CURRENT


def _inspect_sequential_model_runtime_currentness(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    binding: SequentialAgentRunBinding,
    child: _PresealedModelInferenceChild,
    storage_session=None, transaction_scope=None,
) -> SequentialExecutionCurrentnessResult:
    """Use the bound-model leaf's production route, sidecar, grant, and artifact proof."""

    try:
        if type(binding) is not SequentialAgentRunBinding or type(child) is not (
            _PresealedModelInferenceChild
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        payload = binding.payload
        authority_payload = child.authority_scope.payload
        if (
            (
                child.provider.provider_id,
                child.provider.provider_plugin_id,
                child.provider.capability_name,
                child.provider.risk_class,
            )
            != (
                payload["model_provider_id"],
                payload["model_provider_plugin_id"],
                "model.infer",
                RiskClass.HIGH,
            )
            or (
                child.provider_activation.plugin_id,
                child.provider_activation.manifest_digest,
                child.provider_activation.runtime_artifact_revision,
            )
            != (
                payload["model_provider_plugin_id"],
                payload["model_manifest_digest"],
                payload["model_runtime_artifact_revision"],
            )
            or (
                child.provider_contract.steward_plugin_id,
                child.provider_contract.contract_id,
                child.provider_contract.contract_digest,
            )
            != (
                payload["model_runtime_sidecar_steward_plugin_id"],
                payload["model_runtime_sidecar_contract_id"],
                payload["model_runtime_sidecar_contract_digest"],
            )
            or authority_payload["provider"]["provider_id"] != payload["model_provider_id"]
            or authority_payload["provider"]["provider_plugin_id"]
            != payload["model_provider_plugin_id"]
            or authority_payload["model"]["model_id"] != payload["model_id"]
            or child.authority_scope.schema_id != payload["model_authority_scope_schema_id"]
            or child.authority_scope.digest != payload["model_authority_scope_digest"]
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        verify_plugin_runtime_artifact_stage(
            app_home=app_home,
            plugin_id=child.provider_activation.plugin_id,
            runtime_artifact_revision=child.provider_activation.runtime_artifact_revision,
        )
        with ExitStack() as owned:
            current = _inspect_current_inference_child(
                app_home=app_home,
                plugin_source_roots=source_roots,
                child=child,
                storage_session=storage_session, transaction_scope=transaction_scope,
                _own_runtime=lambda runtime: owned.enter_context(
                    runtime_result_scope(runtime, owned=True)
                ),
            )
            if type(current) is not _CurrentInferenceChild:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
            if current.state is _CurrentInferenceChildState.READY:
                return SEQUENTIAL_EXECUTION_CURRENT
            if current.state is _CurrentInferenceChildState.DENIED:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
    except PluginRuntimeArtifactError, RuntimeArtifactValidationError:
        return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
    except Exception:
        return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE


def _inspect_sequential_native_tool_runtime_currentness(
    *, app_home, source_roots, mounted_runtime, binding, prepared, binding_field,
    storage_session, transaction_scope,
) -> SequentialExecutionCurrentnessResult:
    """Validate captured native metadata and grants in the caller's snapshot.

    Compatibility/options and connection callbacks belong to native effect
    preparation. They must not run while validating another role or its result.
    """
    from branespace.app.services.agents.tools.native.bound_invocations import (
        _CurrentNativeToolState,
        _exact_grant_state,
        _validate_prepared,
    )

    try:
        sealed = binding.payload.get(binding_field)
        if sealed is None:
            return (SEQUENTIAL_EXECUTION_CURRENT if prepared is None
                    else SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED)
        if type(prepared) is not PreparedSequentialNativeTool or prepared.binding.payload != sealed:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        _validate_prepared(prepared, capability_name=sealed["capability_name"])
        caller = binding.payload["agent_provider_plugin_id"]
        fresh = _require_mounted_runtime_current(
            home=app_home, plugin_source_roots=source_roots, mounted_runtime=mounted_runtime,
            selected_plugin_ids=(caller, sealed["provider_plugin_id"]),
            storage_session=storage_session, transaction_scope=transaction_scope,
        )
        if fresh is not mounted_runtime.loading_result:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        if runtime_admission_unavailable_reason(fresh, caller_plugin_id=caller) is not None:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        resolved = prepared.resolved
        for expected, candidates in (
            (resolved.provider, fresh.active_capabilities.descriptors_for(sealed["capability_name"])),
            (resolved.authority, fresh.agent_tool_authorities),
            (resolved.activation, fresh.activated_manifest_digests),
            (resolved.contract, fresh.provider_contract_sidecars),
            (resolved.handler, fresh.provider_handlers),
            (resolved.resolver, fresh.agent_tool_provider_option_resolvers),
        ):
            if sum(item is expected for item in candidates) != 1:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        verify_plugin_runtime_artifact_stage(
            app_home=app_home, plugin_id=resolved.activation.plugin_id,
            runtime_artifact_revision=resolved.activation.runtime_artifact_revision,
        )
        state = _exact_grant_state(
            app_home=app_home, caller_plugin_id=caller, prepared=prepared,
            runtime=fresh, storage_session=storage_session,
        )
        return {
            _CurrentNativeToolState.READY: SEQUENTIAL_EXECUTION_CURRENT,
            _CurrentNativeToolState.DENIED: SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
            _CurrentNativeToolState.UNAVAILABLE: SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
        }[state]
    except (PluginRuntimeArtifactError, RuntimeArtifactValidationError,
            _MountedRuntimeParticipantChanged):
        return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
    except Exception:
        return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE


def _one_exact_provider(
    *,
    registry: ActiveCapabilityRegistry,
    provider_id: str,
    provider_plugin_id: str,
) -> ActiveCapabilityProviderDescriptor:
    matches = tuple(
        candidate
        for candidate in registry.descriptors_for(AGENT_RUN_CAPABILITY_NAME)
        if candidate.provider_id == provider_id
        and candidate.provider_plugin_id == provider_plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not ActiveCapabilityProviderDescriptor:
        raise _SequentialRuntimeIdentityDrift
    return matches[0]


def _one_exact_activation(
    *,
    runtime: PluginRuntimeLoadingResult,
    plugin_id: str,
) -> ActivatedPluginManifestDigest:
    matches = tuple(
        candidate
        for candidate in runtime.activated_manifest_digests
        if candidate.plugin_id == plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not ActivatedPluginManifestDigest:
        raise _SequentialRuntimeIdentityDrift
    return matches[0]


def _one_exact_sidecar(
    *,
    runtime: PluginRuntimeLoadingResult,
    recipe: AgentRunSequentialWorkerLaunchRecipe,
) -> ProviderContractSidecarResult:
    steward, contract_id, digest = recipe.contract_sidecar_identity
    matches = tuple(
        candidate
        for candidate in runtime.provider_contract_sidecars
        if (
            candidate.provider_id,
            candidate.provider_plugin_id,
            candidate.capability_name,
            candidate.steward_plugin_id,
            candidate.contract_id,
            candidate.contract_digest,
        )
        == (
            recipe.provider_id,
            recipe.provider_plugin_id,
            AGENT_RUN_CAPABILITY_NAME,
            steward,
            contract_id,
            digest,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not ProviderContractSidecarResult:
        raise _SequentialRuntimeIdentityDrift
    return matches[0]


def _one_exact_facet(
    *,
    runtime: PluginRuntimeLoadingResult,
    recipe: AgentRunSequentialWorkerLaunchRecipe,
) -> AgentRunSequentialWorkerRuntimeFacet:
    matches = tuple(
        candidate
        for candidate in runtime.agent_run_sequential_worker_facets
        if getattr(candidate, "provider_id", None) == recipe.provider_id
        and getattr(candidate, "provider_plugin_id", None) == recipe.provider_plugin_id
        and getattr(candidate, "runtime_requirement", None) is not None
        and candidate.runtime_requirement.execution_profile == recipe.execution_profile
    )
    if len(matches) != 1 or type(matches[0]) is not AgentRunSequentialWorkerRuntimeFacet:
        raise _SequentialRuntimeIdentityDrift
    return matches[0]


def _one_exact_load_result(
    *,
    runtime: PluginRuntimeLoadingResult,
    recipe: AgentRunSequentialWorkerLaunchRecipe,
    sidecar: ProviderContractSidecarResult,
) -> PluginRuntimeLoadResult:
    matches = tuple(
        candidate
        for candidate in runtime.plugin_results
        if candidate.plugin_id == recipe.provider_plugin_id
    )
    if len(matches) != 1 or type(matches[0]) is not PluginRuntimeLoadResult:
        raise _SequentialRuntimeIdentityDrift
    result = matches[0]
    if (
        result.provider_ids.count(recipe.provider_id) != 1
        or result.provider_handler_ids.count(recipe.provider_id) != 1
        or result.provider_contract_sidecars.count(sidecar) != 1
        or len(
            tuple(
                facet
                for facet in result.agent_run_sequential_worker_facets
                if getattr(facet, "provider_id", None) == recipe.provider_id
                and getattr(facet, "runtime_requirement", None) is not None
                and facet.runtime_requirement.execution_profile == recipe.execution_profile
            )
        )
        != 1
    ):
        raise _SequentialRuntimeIdentityDrift
    return result


def _one_exact_provider_inspection(
    values: tuple[ActiveProviderInspectionResult, ...],
    *,
    provider_id: str,
    provider_plugin_id: str,
) -> ActiveProviderInspectionResult:
    matches = tuple(
        candidate
        for candidate in values
        if (
            candidate.provider_id,
            candidate.provider_plugin_id,
            candidate.capability_name,
        )
        == (provider_id, provider_plugin_id, AGENT_RUN_CAPABILITY_NAME)
    )
    if len(matches) != 1 or type(matches[0]) is not ActiveProviderInspectionResult:
        raise _SequentialRuntimeIdentityDrift
    return matches[0]


def _recipe_identity(recipe: AgentRunSequentialWorkerLaunchRecipe) -> tuple[object, ...]:
    if type(recipe) is not AgentRunSequentialWorkerLaunchRecipe:
        raise TypeError
    return (
        recipe.provider_id,
        recipe.provider_plugin_id,
        recipe.activated_manifest_digest,
        recipe.runtime_artifact_revision,
        recipe.runtime_artifact_paths,
        recipe.staged_module_name,
        recipe.handler_name,
        recipe.execution_profile,
        recipe.facet_id,
        recipe.contract_sidecar_identity,
    )
