"""Exact mounted v2 worker evidence for a saved function-tool Profile.

Preparation performs no launch, grant, inference, or Run admission. The eventual
host session must independently bind its retained roles and durable authority.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.runtime.agent_worker.recipe import AgentRunSequentialWorkerLaunchRecipe
from branespace.app.services.agents.runs.memory_aware.outer_evidence import (
    _require_exact_model_contract_package,
    _require_source_activation,
    _source_evidence,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
    _resolve_sequential_agent_role,
    _SequentialAgentRoleEvidence,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.outer_values import (
    _worker_recipe_identity,
)
from branespace.app.services.agents.tools.preparation.model import (
    PreparedFunctionToolModel,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    AgentRunSequentialWorkerHandlerDeclaration,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _require_mounted_runtime_current,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunFunctionToolPresetDocument,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
    AgentRunSequentialRuntimeRequirementDescriptor,
    agent_run_sequential_contract_digest,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)

__all__: tuple[str, ...] = ()


class FunctionToolAgentUnavailable(RuntimeError):
    """Content-free failed preparation; not a tool observation or effect outcome."""


@dataclass(frozen=True, slots=True, repr=False)
class PreparedFunctionToolAgent:
    caller_activation: ActivatedPluginManifest
    worker_facet_digest: str
    role: _SequentialAgentRoleEvidence = field(repr=False)
    model: PreparedFunctionToolModel = field(repr=False)
    generation: PluginRuntimeLoadingResult = field(compare=False)
    mounted_runtime: MountedPluginRuntime = field(compare=False)

    @property
    def worker_recipe(self) -> AgentRunSequentialWorkerLaunchRecipe:
        return self.role.worker_recipe

    def require_current(
        self,
        *,
        home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        document: SequentialAgentRunFunctionToolPresetDocument,
        _fresh_runtime: PluginRuntimeLoadingResult | None = None,
    ) -> None:
        if mounted_runtime is not self.mounted_runtime:
            raise FunctionToolAgentUnavailable("function_tool_agent_stale")
        current = prepare_function_tool_agent(
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            document=document,
            model=self.model,
            _fresh_runtime=_fresh_runtime,
        )
        if (
            current != self
            or current.generation is not self.generation
            or current.role.facet is not self.role.facet
            or current.role.worker_recipe is not self.role.worker_recipe
            or current.role.handler_registration is not self.role.handler_registration
            or _worker_recipe_identity(current.role.worker_recipe_snapshot)
            != _worker_recipe_identity(self.role.worker_recipe_snapshot)
        ):
            raise FunctionToolAgentUnavailable("function_tool_agent_stale")


def prepare_function_tool_agent(
    *,
    home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    document: SequentialAgentRunFunctionToolPresetDocument,
    model: PreparedFunctionToolModel,
    _fresh_runtime: PluginRuntimeLoadingResult | None = None,
    _detach_current_model: bool = False,
    _configured_model: bool = False,
    _source_discovery=None,
) -> PreparedFunctionToolAgent:
    """Retain one actual mounted launch recipe after source and package inspection."""
    try:
        if (
            type(document) is not SequentialAgentRunFunctionToolPresetDocument
            or type(model) is not PreparedFunctionToolModel
            or type(_detach_current_model) is not bool
            or type(_configured_model) is not bool
            or type(mounted_runtime) is not MountedPluginRuntime
            or not isinstance(home, Path)
            or type(plugin_source_roots) is not tuple
            or not plugin_source_roots
            or any(not isinstance(root, Path) for root in plugin_source_roots)
        ):
            raise ValueError
        document.__post_init__()
        home = resolve_home(home)
        roots = tuple(root.resolve() for root in plugin_source_roots)
        with mounted_runtime.open_operation_scope() as operation:
            return operation._run_while_active(
                lambda: _prepare(
                    home,
                    roots,
                    mounted_runtime,
                    document,
                    model,
                    _fresh_runtime,
                    _detach_current_model,
                    _configured_model,
                    _source_discovery,
                )
            )
    except Exception:
        raise FunctionToolAgentUnavailable("function_tool_agent_unavailable") from None


def _prepare(
    home,
    roots,
    mounted,
    document,
    model,
    fresh_runtime=None,
    detach_current_model=False,
    configured_model=False,
    source_discovery=None,
):
    if fresh_runtime is None:
        fresh_runtime = _require_mounted_runtime_current(
            home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted,
            selected_plugin_ids=(document.agent_provider_plugin_id,)
            + tuple(item.provider_plugin_id for item in model.binding_context.bindings),
        )
    # The configuration compiler just admitted this model. Canonical changes
    # during compilation invalidate the unpublished configuration at its exit.
    current_model = (
        model
        if configured_model
        else model._validated_current_observation(
            home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted,
            document=document,
            _fresh_runtime=fresh_runtime,
        )
    )
    generation = mounted.loading_result_for_host(app_home=home, source_roots=roots)
    if generation is not model.generation:
        raise ValueError
    source = _source_evidence(
        app_home=home,
        source_roots=roots,
        selected_plugin_ids=(
            "ai.branespace.core.agent_runtime",
            "ai.branespace.core.models",
            document.agent_provider_plugin_id,
            document.model_provider_plugin_id,
        ),
        _source_discovery=source_discovery,
    )
    role, activation, declaration = _resolve(generation, source, document)
    fresh_role, fresh_activation, fresh_declaration = _resolve(fresh_runtime, source, document)
    if (
        role != fresh_role
        or activation != fresh_activation
        or declaration != fresh_declaration
        or _worker_recipe_identity(role.worker_recipe)
        != _worker_recipe_identity(fresh_role.worker_recipe)
        or mounted.loading_result_for_host(app_home=home, source_roots=roots) is not generation
    ):
        raise ValueError
    return PreparedFunctionToolAgent(
        activation,
        tool_value_digest(declaration.schema_id, declaration.payload),
        role,
        current_model if detach_current_model else model,
        generation,
        mounted,
    )


def _resolve(runtime, source, document):
    if (
        type(runtime) is not PluginRuntimeLoadingResult
        or not runtime.active_capabilities.sealed
        or runtime_admission_unavailable_reason(runtime, caller_plugin_id=None) is not None
    ):
        raise ValueError
    providers = tuple(
        item
        for item in runtime.active_capabilities.descriptors_for("agent.run")
        if (item.provider_id, item.provider_plugin_id)
        == (document.agent_provider_id, document.agent_provider_plugin_id)
    )
    facets = tuple(
        item
        for item in runtime.agent_run_sequential_worker_facets
        if (item.provider_id, item.provider_plugin_id, item.runtime_requirement.execution_profile)
        == (
            document.agent_provider_id,
            document.agent_provider_plugin_id,
            document.execution_profile,
        )
    )
    if (
        len(providers) != 1
        or len(facets) != 1
        or providers[0].risk_class is not RiskClass.HIGH
        or document.agent_provider_plugin_id == document.model_provider_plugin_id
    ):
        raise ValueError
    role = _resolve_sequential_agent_role(
        runtime=runtime, source=source, provider=providers[0], worker_facet=facets[0]
    )
    record = _require_source_activation(source=source, activation=role.activation)
    requirement = role.runtime_requirement
    require_function_tool_model_consumer(record.manifest, requirement)
    _require_exact_model_contract_package(
        source.catalog,
        contract_id=requirement.payload["model_contract_id"],
        contract_digest=requirement.payload["model_contract_digest"],
    )
    recipe = role.worker_recipe
    if (
        recipe.facet_id != "agent.run.worker_handler.sequential.v2"
        or recipe.runtime_artifact_paths != record.manifest.runtime_artifacts
    ):
        raise ValueError
    declaration = AgentRunSequentialWorkerHandlerDeclaration(
        provider_id=recipe.provider_id,
        provider_plugin_id=recipe.provider_plugin_id,
        execution_profile=recipe.execution_profile,
        staged_module_name=recipe.staged_module_name,
        handler_name=recipe.handler_name,
        schema_id=recipe.facet_id,
        schema_version=2,
        host_derived_tool_leaf_requirements=True,
    )
    activation = ActivatedPluginManifest(
        plugin_id=record.manifest.id,
        name=record.manifest.name,
        version=record.manifest.version,
        manifest_path=record.manifest_path,
        manifest_digest=role.activation.manifest_digest,
        manifest=record.manifest,
        runtime_artifact_revision=role.activation.runtime_artifact_revision,
    )
    return role, activation, declaration


def require_function_tool_model_consumer(
    manifest: PluginManifest, requirement: AgentRunSequentialRuntimeRequirementDescriptor
) -> None:
    """Every claimed function-tool Agent package requires its exact static model package."""
    accepted = tuple(
        item for item in manifest.capabilities.contract_requirements if item.name == "model.infer"
    )
    if "model.infer" not in manifest.capabilities.requires or len(accepted) != 1:
        raise ValueError("tool_model_consumer_requirement_missing")
    accepted_models = {
        (item.steward_plugin_id, item.contract_id, item.contract_digest)
        for item in accepted[0].accepts
    }
    claimed = set()
    for provided in manifest.capabilities.provides:
        if provided.name != "agent.run":
            continue
        for reference in provided.contract_references:
            if reference.contract_id not in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES:
                continue
            required = AgentRunSequentialRuntimeRequirementDescriptor(
                provider_id=requirement.provider_id,
                provider_plugin_id=requirement.provider_plugin_id,
                execution_profile=reference.contract_id,
            ).payload
            if (
                reference.steward_plugin_id != "ai.branespace.core.agent_runtime"
                or reference.contract_digest
                != agent_run_sequential_contract_digest(reference.contract_id)
                or (
                    "ai.branespace.core.models",
                    required["model_contract_id"],
                    required["model_contract_digest"],
                )
                not in accepted_models
            ):
                raise ValueError("tool_model_consumer_requirement_missing")
            claimed.add(reference.contract_id)
    if requirement.execution_profile not in claimed:
        raise ValueError("tool_model_consumer_requirement_missing")
