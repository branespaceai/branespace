"""Current saved Profile evidence for the additive function-tool host path.

This read-only composition retains exact selected tools and native roles. It
creates no Run, grant, challenge, worker, or leaf scope. A bound Memory pair
must come from the existing paired preparation owner.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import get_ident

from branespace.app.services.agent_runs.memory_aware.outer_evidence import (
    _require_source_activation,
    _source_evidence,
)
from branespace.app.services.agent_runs.sequential.computer_resource_profile import (
    SequentialRunComputerResourcePreparation,
)
from branespace.app.services.agent_runs.sequential.currentness_computer import (
    _facet_identity,
    _sequential_binding_matches_direct,
)
from branespace.app.services.agent_runs.sequential.native_tool_preparation import (
    PreparedSequentialNativeTool,
    prepare_sequential_native_tool,
)
from branespace.app.services.agent_runs.sequential.preparation import (
    _memory_disabled_binding_fields,
)
from branespace.app.services.agent_tools.function_tool_agent_preparation import (
    PreparedFunctionToolAgent,
    prepare_function_tool_agent,
)
from branespace.app.services.agent_tools.function_tool_model_preparation import (
    prepare_function_tool_model,
)
from branespace.app.services.agent_tools.function_tool_preparation import (
    ResolvedTypedToolProjection,
    resolve_typed_tool_projection,
)
from branespace.app.services.computer_executions.queries import (
    durable_quarantined_computer_resource_lock_ids,
)
from branespace.app.services.connections.remote_catalog_bindings import (
    PreparedRemoteFunctionTool,
    prepare_remote_function_tools,
)
from branespace.app.services.connections.remote_catalog_discovery import RemoteCatalogDiscovery
from branespace.app.services.plugin_runtime import (
    MountedPluginRuntime,
    load_plugin_runtime_providers,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.plugin_settings.store import read_plugin_settings
from branespace.data_layer.sqlite.sequential_agent_run_composition_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.kernel.domain.agents.composition_presets import (
    AgentRunCompositionPresetStatus,
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetRecord,
    SequentialAgentRunFunctionToolPresetDocument,
    SequentialAgentRunMemoryMode,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.agents.sequential_worker_contracts import (
    AgentRunSequentialWorkerSettings,
)
from branespace.kernel.services.plugins.activation import manifest_contract_digest

__all__: tuple[str, ...] = ()


class FunctionToolProfileUnavailable(RuntimeError):
    """Fixed, content-free pre-effect failure; never an effect settlement."""


@dataclass(frozen=True, slots=True, repr=False)
class PreparedFunctionToolProfile:
    home: Path
    source_roots: tuple[Path, ...]
    record: SequentialAgentRunCompositionPresetRecord
    agent: PreparedFunctionToolAgent
    worker_settings: AgentRunSequentialWorkerSettings
    computer_resource_reference: str
    image_generation: PreparedSequentialNativeTool | None
    web_search: PreparedSequentialNativeTool | None
    projections: tuple[ResolvedTypedToolProjection, ...]
    mounted_runtime: MountedPluginRuntime = field(compare=False)
    owner_thread: int = field(compare=False)
    remote_tools: tuple[PreparedRemoteFunctionTool, ...] = ()

    def require_current(self) -> None:
        """Re-read the exact revision and every prepared role on its owning host."""
        if self.owner_thread != get_ident():
            raise FunctionToolProfileUnavailable("function_tool_profile_stale")
        try:
            for tool in self.remote_tools:
                tool._require_route_current()
        except Exception:
            raise FunctionToolProfileUnavailable("function_tool_profile_stale") from None
        current = prepare_function_tool_profile(
            home=self.home,
            plugin_source_roots=self.source_roots,
            mounted_runtime=self.mounted_runtime,
            preset_id=self.record.preset_id,
            expected_revision=self.record.revision,
            remote_catalog=self.remote_tools[0]._catalog if self.remote_tools else None,
        )
        if (
            current != self
            or current.agent.generation is not self.agent.generation
            or current.agent.worker_recipe is not self.agent.worker_recipe
            or current.agent.model.handler is not self.agent.model.handler
            or any(
                fresh.handler is not old.handler
                for fresh, old in zip(current.projections, self.projections, strict=True)
            )
            or any(
                fresh.handler is not old.handler
                for fresh, old in zip(current.remote_tools, self.remote_tools, strict=True)
            )
            or any(
                fresh is not None and fresh.resolved.handler is not old.resolved.handler
                for fresh, old in (
                    (current.image_generation, self.image_generation),
                    (current.web_search, self.web_search),
                )
            )
        ):
            raise FunctionToolProfileUnavailable("function_tool_profile_stale")

    def bind_memory_disabled(
        self, *, computer: SequentialRunComputerResourcePreparation
    ) -> SequentialAgentRunBinding:
        return self.bind(computer=computer)

    def bind(self, *, computer, memory=None) -> SequentialAgentRunBinding:
        """Build exact v2 facts with an already prepared selected computer policy.

        This is not a session or dispatch seal. The eventual host must retain
        computer custody, explicit consent, leaf scopes, and callback currentness.
        """
        try:
            with self.mounted_runtime.open_operation_scope() as operation:
                return operation._run_while_active(lambda: self._binding(computer, memory))
        except Exception:
            raise FunctionToolProfileUnavailable(
                "function_tool_profile_binding_unavailable"
            ) from None

    def _binding(self, computer, memory):
        from branespace.app.services.agent_runs.sequential.memory_bound_preparation import (
            _SequentialBoundMemoryPreparation,
        )

        self.require_current()
        document = self.record.document
        if document.memory_mode is SequentialAgentRunMemoryMode.DISABLED:
            if memory is not None:
                raise ValueError
            memory_fields = _memory_disabled_binding_fields()
        else:
            if type(memory) is not _SequentialBoundMemoryPreparation:
                raise ValueError
            memory_fields = memory.binding_fields()
            if any(
                memory_fields[key] != getattr(document, key)
                for key in (
                    "memory_plugin_id",
                    "memory_recall_provider_id",
                    "memory_observe_provider_id",
                    "memory_scope_id",
                )
            ):
                raise ValueError
        if (
            type(computer) is not SequentialRunComputerResourcePreparation
            or computer._catalog is not self.mounted_runtime.computer_resources
            or computer._app_home != self.home
            or computer.binding["resource_reference"] != self.computer_resource_reference
            or computer.binding["host_generation_id"]
            != self.mounted_runtime.computer_resources.host_generation_id
        ):
            raise ValueError
        _require_computer_source(self, computer)
        agent, model = self.agent.role, self.agent.model
        sidecar = agent.contract_sidecar_snapshot
        model_sidecar = model.provider_contract
        document = self.record.document
        return SequentialAgentRunBinding(
            {
                "schema_id": "agent.run.sequential.binding.v2",
                "schema_version": 2,
                "execution_profile": document.execution_profile,
                "capability_name": "agent.run",
                "host_generation_id": computer.binding["host_generation_id"],
                "agent_provider_id": document.agent_provider_id,
                "agent_provider_plugin_id": document.agent_provider_plugin_id,
                "agent_manifest_digest": agent.activation_snapshot.manifest_digest,
                "agent_runtime_artifact_revision": agent.activation_snapshot.runtime_artifact_revision,
                "agent_contract_steward_plugin_id": sidecar.steward_plugin_id,
                "agent_contract_id": sidecar.contract_id,
                "agent_contract_digest": sidecar.contract_digest,
                "agent_runtime_sidecar_steward_plugin_id": sidecar.steward_plugin_id,
                "agent_runtime_sidecar_contract_id": sidecar.contract_id,
                "agent_runtime_sidecar_contract_digest": sidecar.contract_digest,
                "agent_worker_handler_facet_id": self.agent.worker_recipe.facet_id,
                "agent_settings_revision": self.worker_settings.payload["revision"],
                "model_provider_id": document.model_provider_id,
                "model_provider_plugin_id": document.model_provider_plugin_id,
                "model_id": document.model_id,
                "model_manifest_digest": model.provider_activation.manifest_digest,
                "model_runtime_artifact_revision": model.provider_activation.runtime_artifact_revision,
                "model_contract_steward_plugin_id": model_sidecar.steward_plugin_id,
                "model_contract_id": model_sidecar.contract_id,
                "model_contract_digest": model_sidecar.contract_digest,
                "model_runtime_sidecar_steward_plugin_id": model_sidecar.steward_plugin_id,
                "model_runtime_sidecar_contract_id": model_sidecar.contract_id,
                "model_runtime_sidecar_contract_digest": model_sidecar.contract_digest,
                "model_authority_scope_schema_id": model.authority_scope.schema_id,
                "model_authority_scope_digest": model.authority_scope.digest,
                "model_tools_authority_scope": model.authority_scope.payload,
                "function_tool_binding_set_digest": document.function_tool_bindings.digest,
                "function_tool_bindings": [
                    item.payload for item in document.function_tool_bindings.bindings
                ],
                "runtime_requirement_digest": agent.runtime_requirement_snapshot.digest,
                "computer_binding": computer.binding,
                "computer_output_flow_id": SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
                "image_generation_binding": (
                    None if self.image_generation is None else self.image_generation.binding.payload
                ),
                "web_search_binding": None
                if self.web_search is None
                else self.web_search.binding.payload,
                **memory_fields,
            }
        )


def prepare_function_tool_profile(
    *,
    home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    preset_id: str,
    expected_revision: str,
    remote_catalog: RemoteCatalogDiscovery | None = None,
) -> PreparedFunctionToolProfile:
    try:
        validate_preset_id(preset_id)
        validate_preset_revision(expected_revision)
        if (
            not isinstance(home, Path)
            or type(plugin_source_roots) is not tuple
            or not plugin_source_roots
            or any(not isinstance(root, Path) for root in plugin_source_roots)
            or type(mounted_runtime) is not MountedPluginRuntime
        ):
            raise ValueError
        home = resolve_home(home)
        roots = tuple(root.resolve() for root in plugin_source_roots)
        with mounted_runtime.open_operation_scope() as scope:
            return scope._run_while_active(
                lambda: _prepare(
                    home, roots, mounted_runtime, preset_id, expected_revision, remote_catalog
                )
            )
    except Exception:
        raise FunctionToolProfileUnavailable("function_tool_profile_unavailable") from None


def _record(home, preset_id, revision):
    with closing(connect_readonly_database(database_path(home))) as connection:
        record = SQLiteSequentialAgentRunCompositionPresetStore(connection).get(preset_id)
    if (
        type(record) is not SequentialAgentRunCompositionPresetRecord
        or record.revision != revision
        or record.status is not AgentRunCompositionPresetStatus.ACTIVE
        or type(record.document) is not SequentialAgentRunFunctionToolPresetDocument
    ):
        raise ValueError
    return record


def _prepare(home, roots, mounted, preset_id, revision, remote_catalog):
    record = _record(home, preset_id, revision)
    document = record.document
    model = prepare_function_tool_model(
        home=home, plugin_source_roots=roots, mounted_runtime=mounted, document=document
    )
    agent = prepare_function_tool_agent(
        home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted,
        document=document,
        model=model,
    )
    settings = _settings(home, agent)
    computer = mounted.computer_resources.resolve_current_resource_reference_for_selection(
        selection_id=document.computer_selection_id,
        durable_quarantined_physical_resource_lock_ids=(
            durable_quarantined_computer_resource_lock_ids(home=home)
        ),
    )
    image = _native(home, roots, mounted, document, "image_generation", "image.generate")
    web = _native(home, roots, mounted, document, "web_search", "web.search")
    projections = _projections(home, roots, agent, document, mounted=mounted)
    remote_tools = prepare_remote_function_tools(
        catalog=remote_catalog,
        bindings=document.function_tool_bindings,
        home=home,
        roots=roots,
        mounted=mounted,
    )
    if (
        _record(home, preset_id, revision) != record
        or _settings(home, agent) != settings
        or mounted.loading_result_for_host(app_home=home, source_roots=roots)
        is not agent.generation
    ):
        raise ValueError
    return PreparedFunctionToolProfile(
        home,
        roots,
        record,
        agent,
        settings,
        computer,
        image,
        web,
        projections,
        mounted,
        get_ident(),
        remote_tools,
    )


def _settings(home, agent):
    activation = agent.caller_activation
    snapshot = read_plugin_settings(database_path(home), plugin_id=activation.plugin_id)
    if snapshot is not None and (
        snapshot.plugin_version != activation.version
        or snapshot.manifest_digest != activation.manifest_digest
    ):
        raise ValueError
    return AgentRunSequentialWorkerSettings(
        {
            "schema_id": "agent.run.sequential.worker_settings.v1",
            "schema_version": 1,
            "plugin_id": activation.plugin_id,
            "plugin_version": activation.version,
            "manifest_digest": activation.manifest_digest,
            "revision": None if snapshot is None else snapshot.revision,
            "settings": {} if snapshot is None else snapshot.settings,
        }
    )


def _native(home, roots, mounted, document, role, capability):
    provider = getattr(document, role + "_provider_id")
    if provider is None:
        return None
    result = prepare_sequential_native_tool(
        home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted,
        capability_name=capability,
        provider_id=provider,
        provider_plugin_id=getattr(document, role + "_provider_plugin_id"),
        model_id=getattr(document, role + "_model_id"),
    )
    if result is None:
        raise ValueError
    resolved = result.resolved
    source = _source_evidence(
        app_home=home,
        source_roots=roots,
        selected_plugin_ids=(
            resolved.provider.provider_plugin_id,
            resolved.contract.steward_plugin_id,
        ),
    )
    _require_source_activation(source=source, activation=resolved.activation)
    fresh = load_plugin_runtime_providers(home=home, plugin_source_roots=roots)
    for expected, candidates in (
        (resolved.provider, fresh.active_capabilities.descriptors_for(capability)),
        (resolved.authority, fresh.agent_tool_authorities),
        (resolved.contract, fresh.provider_contract_sidecars),
        (resolved.resolver, fresh.agent_tool_provider_option_resolvers),
    ):
        matches = tuple(
            item
            for item in candidates
            if (item.provider_id, item.provider_plugin_id, item.capability_name)
            == (resolved.provider.provider_id, resolved.provider.provider_plugin_id, capability)
        )
        if len(matches) != 1 or matches[0] != expected:
            raise ValueError
    _require_steward_package(source, resolved.contract)
    return result


def _require_steward_package(source, sidecar):
    # These retained-role stewards supply inert packages; runtime activation is
    # not a prerequisite for declaring an exact native or computer contract.
    packages = tuple(
        package
        for package in source.catalog.packages()
        if (
            package.declared_steward_plugin_id,
            package.capability_name,
            package.contract_id,
            package.contract_digest,
        )
        == (
            sidecar.steward_plugin_id,
            sidecar.capability_name,
            sidecar.contract_id,
            sidecar.contract_digest,
        )
    )
    if len(packages) != 1:
        raise ValueError


def _require_computer_source(profile, computer):
    """Use the retained computer preparation's exact catalog and current source."""
    catalog = computer._catalog
    with catalog._lock:
        catalog._require_live_preparation_locked(computer._prepared_resource_for_currentness())
    if computer._used or not _sequential_binding_matches_direct(
        sequential=computer.binding, direct=computer._direct_binding_for_currentness()
    ):
        raise ValueError
    context = computer._web_presenter_context_for_operation_approval()
    if (
        context is not None
        and context.registry.resolve_active_successor(
            presenter_session_id=context.session.presenter_session_id,
            shell_origin=context.shell_origin,
            actor_id="local.node.operator",
            authority_scope=f"app_home:{profile.home}",
            host_generation_id=computer.binding["host_generation_id"],
        )
        is None
    ):
        raise ValueError
    runtime = profile.agent.generation
    fresh = load_plugin_runtime_providers(
        home=profile.home, plugin_source_roots=profile.source_roots
    )
    value = computer.binding
    source = _source_evidence(
        app_home=profile.home,
        source_roots=profile.source_roots,
        selected_plugin_ids=(value["provider_plugin_id"], value["contract_steward_plugin_id"]),
    )
    facets = []
    for snapshot in (runtime, fresh):
        matches = tuple(
            facet
            for facet in snapshot.computer_provider_runtime_facets
            if (facet.provider_id, facet.provider_plugin_id)
            == (value["provider_id"], value["provider_plugin_id"])
        )
        if len(matches) != 1:
            raise ValueError
        facets.append(_facet_identity(matches[0]))
    if facets[0] != facets[1]:
        raise ValueError
    activations = tuple(
        item
        for item in fresh.activated_manifest_digests
        if item.plugin_id == value["provider_plugin_id"]
    )
    if len(activations) != 1:
        raise ValueError
    _require_source_activation(source=source, activation=activations[0])
    _require_steward_package(source, matches[0].contract_sidecar)


def _projections(home, roots, agent, document, *, mounted, selected=None, fresh_runtime=None):
    from branespace.app.services.agent_tools.function_tool_leaf_authority import (
        typed_read_leaf_scope,
    )
    from branespace.app.services.authorizations.resource_authorization import (
        resolve_oauth_typed_binding_authorization,
    )

    runtime = agent.generation
    bindings = tuple(
        item
        for item in document.function_tool_bindings.bindings
        if item.payload["source_class"] == "typed_capability"
        and (selected is None or item.digest in selected)
    )
    if not bindings:
        return ()
    fresh = fresh_runtime
    if fresh is None:
        fresh = load_plugin_runtime_providers(home=home, plugin_source_roots=roots)
    source = _source_evidence(
        app_home=home,
        source_roots=roots,
        selected_plugin_ids=tuple(
            plugin_id
            for binding in bindings
            for plugin_id in (
                binding.payload["provider_plugin_id"],
                binding.payload["contract_steward_plugin_id"],
            )
        ),
    )
    records = {record.manifest.id: record for record in source.records}
    projections = []
    for binding in bindings:
        value = binding.payload
        oauth = value["authentication_class"] == "oauth_bearer"
        if (
            value["source_class"] != "typed_capability"
            or value["authentication_class"] not in {"none", "oauth_bearer"}
            or (value["connection_binding_digest"] is not None) != oauth
        ):
            raise ValueError
        current = resolve_typed_tool_projection(runtime, projection_id=value["projection_id"])
        renewed = resolve_typed_tool_projection(fresh, projection_id=value["projection_id"])
        current.require_saved_binding(binding)
        renewed.require_saved_binding(binding)
        typed_read_leaf_scope(binding, current)
        if (
            replace(current, handler=renewed.handler) != renewed
            or current.handler.accepts_context is not oauth
            or current.effective_policy["network_policy_class"] != "none"
            or current.effective_policy["effect_floor"] != "read_only"
            or current.effective_policy["data_egress_floor"]
            != ("external_provider" if oauth else "none")
            or not oauth
            and records[value["provider_plugin_id"]].manifest.connection_types
        ):
            raise ValueError
        if oauth:
            resolve_oauth_typed_binding_authorization(
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted,
                binding=binding,
                maintenance=True,
            )
        for contribution in (current.provider_contribution, current.steward_contribution):
            record = records[contribution.plugin_id]
            if manifest_contract_digest(record.manifest) != contribution.activated_manifest_digest:
                raise ValueError
            activations = tuple(
                item
                for item in runtime.activated_manifest_digests
                if item.plugin_id == contribution.plugin_id
            )
            if len(activations) != 1:
                raise ValueError
            if record.manifest.runtime_artifacts:
                _require_source_activation(source=source, activation=activations[0])
        projections.append(current)
    return tuple(projections)
