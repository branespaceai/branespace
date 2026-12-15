"""Exact mounted model preparation for a saved function-tool Profile.

This seals provider evidence and a scope, never a grant or result-release seal.
The Run coordinator still owns worker, parent, leaf and context-egress admission.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.agents.tools.preparation.tools import (
    resolve_model_tool_contract_compatibility,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ModelInferenceProviderAuthorityDescriptor,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    ProviderContractSidecarResult,
    handler_ready_active_capabilities,
)
from branespace.app.services.extensions.runtime.loading.dtos import ProviderHandlerReference
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _require_mounted_runtime_current,
)
from branespace.app.services.models.inference.bindings import (
    ModelInferenceProviderBindingContext,
    model_inference_provider_binding_context_from_plan,
    plan_model_inference_provider_bindings,
)
from branespace.app.services.models.provider_options import resolve_model_provider_option
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunFunctionToolPresetDocument,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AgentRunSequentialRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.tools.agent.authority.scopes import ModelToolsAuthorityScope
from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest
from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor

__all__: tuple[str, ...] = ()


class FunctionToolModelUnavailable(RuntimeError):
    """Content-free failed preparation, never evidence about a dispatched effect."""


class FunctionToolModelToolsChanged(FunctionToolModelUnavailable):
    """Current model evidence no longer matches the Profile's saved selections."""


@dataclass(frozen=True, slots=True, repr=False)
class _ResolvedFunctionToolModel:
    provider: ActiveCapabilityProviderDescriptor
    provider_activation: ActivatedPluginManifestDigest
    provider_contract: ProviderContractSidecarResult
    authority_scope: ModelToolsAuthorityScope
    binding_context: ModelInferenceProviderBindingContext
    model_compatibility_digest: str
    handler: ProviderHandlerReference = field(compare=False)
    reviewed_scope: Mapping | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True, slots=True, repr=False)
class PreparedFunctionToolModel(_ResolvedFunctionToolModel):
    model_options_observation_digest: str
    generation: PluginRuntimeLoadingResult = field(compare=False)
    mounted_runtime: MountedPluginRuntime = field(compare=False)

    def _require_loaded_route(
        self,
        document: SequentialAgentRunFunctionToolPresetDocument,
        *,
        session=None,
        metadata_only=False,
    ) -> None:
        """Compare mounted route facts without repeating a provider-options callback.

        The configured Profile separately owns metadata integrity, dependency
        invalidation and mounted-generation identity. A replaced registration
        must still fail even when the generation object itself is unchanged.
        """
        current = _resolve(
            self.generation,
            document,
            self.provider_contract.contract_id,
            session=session,
            detached=metadata_only,
            reviewed_scope=self.reviewed_scope,
        )
        expected = _ResolvedFunctionToolModel(
            self.provider,
            self.provider_activation,
            self.provider_contract,
            self.authority_scope,
            self.binding_context,
            self.model_compatibility_digest,
            self.handler,
            reviewed_scope=self.reviewed_scope,
        )
        if current != expected or current.handler is not self.handler:
            raise FunctionToolModelUnavailable("function_tool_model_stale")

    def require_current(
        self,
        *,
        home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        document: SequentialAgentRunFunctionToolPresetDocument,
        _fresh_runtime: PluginRuntimeLoadingResult | None = None,
    ) -> None:
        self._validated_current_observation(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            document=document,
            _fresh_runtime=_fresh_runtime,
        )

    def _validated_current_observation(
        self,
        *,
        home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        document: SequentialAgentRunFunctionToolPresetDocument,
        _fresh_runtime: PluginRuntimeLoadingResult | None = None,
    ) -> PreparedFunctionToolModel:
        """Return detached current evidence after the ordinary exact comparison."""
        if mounted_runtime is not self.mounted_runtime:
            raise FunctionToolModelUnavailable("function_tool_model_stale")
        current = prepare_function_tool_model(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            document=document,
            _fresh_runtime=_fresh_runtime,
        )
        if (
            current.generation is not self.generation
            or current.handler is not self.handler
            or current != self
        ):
            raise FunctionToolModelUnavailable("function_tool_model_stale")
        return current


def prepare_function_tool_model(
    *,
    home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    document: SequentialAgentRunFunctionToolPresetDocument,
    _fresh_runtime: PluginRuntimeLoadingResult | None = None,
    _source_discovery=None,
    _activation_candidates=None,
) -> PreparedFunctionToolModel:
    """Read one exact current model; never substitute a model, mode or binding.

    The caller supplies already resolved saved intent. Reading the current
    Profile revision and admitting a Run or grants remain its separate duties.
    """
    try:
        if (
            type(document) is not SequentialAgentRunFunctionToolPresetDocument
            or type(mounted_runtime) is not MountedPluginRuntime
            or not isinstance(home, Path)
            or type(plugin_source_roots) is not tuple
            or not plugin_source_roots
            or any(not isinstance(root, Path) for root in plugin_source_roots)
        ):
            raise ValueError
        document.__post_init__()
        resolved_home = resolve_home(home)
        roots = tuple(root.resolve() for root in plugin_source_roots)
        with mounted_runtime.open_operation_scope() as scope:
            return scope._run_while_active(
                lambda: _prepare_current(
                    resolved_home,
                    roots,
                    mounted_runtime,
                    document,
                    _fresh_runtime,
                    _source_discovery,
                    _activation_candidates,
                )
            )
    except FunctionToolModelToolsChanged:
        raise
    except Exception:
        raise FunctionToolModelUnavailable("function_tool_model_unavailable") from None


def _prepare_current(
    home,
    roots,
    mounted,
    document,
    fresh_runtime=None,
    source_discovery=None,
    activation_candidates=None,
):
    from branespace.app.services.agents.tools.native.model_checks import (
        ModelCompatibilityReviewRequired,
    )

    generation = mounted.loading_result_for_host(app_home=home, source_roots=roots)
    if generation is None:
        raise ValueError
    requirement = AgentRunSequentialRuntimeRequirementDescriptor(
        provider_id=document.agent_provider_id,
        provider_plugin_id=document.agent_provider_plugin_id,
        execution_profile=document.execution_profile,
    ).payload
    contract = requirement["model_contract_id"]
    try:
        current = _resolve(generation, document, contract)
    except ModelCompatibilityReviewRequired as missing:
        if missing.plugin_id == document.model_provider_plugin_id and any(
            binding.payload["model_tool_compatibility_digest"] != missing.scope_digest
            for binding in document.function_tool_bindings.bindings
        ):
            raise FunctionToolModelToolsChanged("profile_tools_changed") from None
        raise
    if fresh_runtime is None:
        fresh_runtime = _require_mounted_runtime_current(
            home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted,
            selected_plugin_ids=tuple(
                item.provider_plugin_id for item in current.binding_context.bindings
            ),
        )
    fresh = _resolve(fresh_runtime, document, contract)
    if fresh != current:
        raise ValueError
    option = resolve_model_provider_option(
        home=home,
        plugin_source_roots=roots,
        runtime_snapshot=fresh_runtime,
        storage_provider=runtime_storage_provider(home, generation),
        provider_id=document.model_provider_id,
        model_id=document.model_id,
        _source_discovery=source_discovery,
        _activation_candidates=activation_candidates,
    )
    authority = fresh.authority_scope.payload
    if (
        option.capability_name != "model.infer"
        or option.provider_id != document.model_provider_id
        or option.provider_plugin_id != document.model_provider_plugin_id
        or option.model_id != document.model_id
        or option.provider_artifact_digest != fresh.provider_activation.runtime_artifact_revision
        or option.provider_class != authority["provider"]["provider_class"]
        or option.data_egress_class != authority["data_egress"]["class"]
        or option.connection_type_id != authority["connection"]["connection_type_id"]
        or option.availability != "available"
    ):
        raise ValueError
    observation = tool_value_digest(
        "model.provider_options.observation.v1", option.binding_observation()
    )
    if mounted.loading_result_for_host(app_home=home, source_roots=roots) is not generation:
        raise ValueError
    if any(
        binding.payload["model_options_observation_digest"] != observation
        or binding.payload["model_tool_compatibility_digest"] != fresh.model_compatibility_digest
        for binding in document.function_tool_bindings.bindings
    ):
        raise FunctionToolModelToolsChanged("profile_tools_changed")
    # Keep the actual mounted handler and detached current role evidence.
    return PreparedFunctionToolModel(
        current.provider,
        current.provider_activation,
        current.provider_contract,
        current.authority_scope,
        current.binding_context,
        current.model_compatibility_digest,
        current.handler,
        observation,
        generation,
        mounted,
        reviewed_scope=current.reviewed_scope,
    )


def _resolve(runtime, document, contract, *, session=None, detached=False, reviewed_scope=None):
    from branespace.app.services.agents.tools.native.model_checks import ReviewedModelCompatibility

    owner, compatibility = resolve_model_tool_contract_compatibility(
        runtime,
        provider_id=document.model_provider_id,
        model_id=document.model_id,
        contract_id=contract,
        session=session,
        detached=detached,
        reviewed_scope=reviewed_scope,
    )
    if owner.plugin_id != document.model_provider_plugin_id:
        raise ValueError
    provider = _one(
        item
        for item in runtime.active_capabilities.descriptors_for("model.infer")
        if (item.provider_id, item.provider_plugin_id)
        == (document.model_provider_id, document.model_provider_plugin_id)
    )
    if provider.risk_class is not RiskClass.HIGH:
        raise ValueError
    activation = _one(
        item
        for item in runtime.activated_manifest_digests
        if (item.plugin_id, item.manifest_digest, item.runtime_artifact_revision)
        == (owner.plugin_id, owner.activated_manifest_digest, owner.runtime_artifact_revision)
    )
    sidecar = _one(
        item
        for item in runtime.provider_contract_sidecars
        if (item.provider_id, item.provider_plugin_id, item.capability_name, item.contract_id)
        == (provider.provider_id, provider.provider_plugin_id, "model.infer", contract)
    )
    if (
        sidecar.activated_manifest_digest,
        sidecar.runtime_artifact_revision,
        sidecar.steward_plugin_id,
        sidecar.contract_digest,
    ) != (
        activation.manifest_digest,
        activation.runtime_artifact_revision,
        "ai.branespace.core.models",
        compatibility.payload["contract_digest"],
    ):
        raise ValueError
    authority = _one(
        item
        for item in runtime.model_inference_authorities
        if (item.provider_id, item.provider_plugin_id)
        == (provider.provider_id, provider.provider_plugin_id)
    )
    if (
        type(authority) is not ModelInferenceProviderAuthorityDescriptor
        or authority.provider_class == PROVIDER_CLASS_COMPOSITE_MODEL
        or authority.data_egress_class == DATA_EGRESS_CLASS_DELEGATED
    ):
        raise ValueError
    model_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_class=authority.provider_class,
        model_id=document.model_id,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    binding = model_inference_provider_binding_context_from_plan(
        plan_model_inference_provider_bindings(
            active_capabilities=handler_ready_active_capabilities(
                runtime, capability_name="model.infer"
            ),
            primary_provider_id=provider.provider_id,
            downstream_provider_id=None,
            downstream_requirements=runtime.model_inference_downstream_requirements,
        )
    )
    if binding is None or binding.downstream_required or binding.downstream is not None:
        raise ValueError
    handler = _one(
        item
        for item in runtime.provider_handlers
        if (item.provider_id, item.provider_plugin_id, item.capability_name)
        == (provider.provider_id, provider.provider_plugin_id, "model.infer")
    )
    if not callable(handler.handler):
        raise ValueError
    return _ResolvedFunctionToolModel(
        provider,
        activation,
        sidecar,
        ModelToolsAuthorityScope.from_binding_set(
            execution_profile=document.execution_profile,
            model=model_scope,
            bindings=document.function_tool_bindings,
        ),
        binding,
        compatibility.digest,
        handler,
        reviewed_scope=compatibility.payload
        if isinstance(compatibility, ReviewedModelCompatibility)
        else None,
    )


def _one(values):
    items = tuple(values)
    if len(items) != 1:
        raise ValueError
    return items[0]
