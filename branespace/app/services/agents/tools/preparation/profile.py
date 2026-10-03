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
from typing import NamedTuple

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.agents.runs.memory_aware.outer_evidence import (
    _require_source_activation,
    _source_evidence,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialRunComputerResourcePreparation,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    NativeToolCompatibilityReviewRequired,
    PreparedSequentialNativeTool,
    prepare_sequential_native_tool,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    _facet_identity,
    _sequential_binding_matches_direct,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.preparation import (
    _memory_disabled_binding_fields,
)
from branespace.app.services.agents.tools.authority.execution_facts import (
    function_tool_profile_binding_payload,
)
from branespace.app.services.agents.tools.preparation.agent import (
    PreparedFunctionToolAgent,
    prepare_function_tool_agent,
)
from branespace.app.services.agents.tools.preparation.index import (
    ProfilePreparationLease,
    ProfilePreparationStale,
)
from branespace.app.services.agents.tools.preparation.model import (
    FunctionToolModelToolsChanged,
    PreparedFunctionToolModel,
    prepare_function_tool_model,
)
from branespace.app.services.agents.tools.preparation.services import (
    ToolHostServiceBindingChanged,
)
from branespace.app.services.agents.tools.preparation.snapshot import (
    _ProfileMetadataCacheIneligible,
    _ProfileMetadataSnapshot,
    capture_profile_metadata,
)
from branespace.app.services.agents.tools.preparation.tools import (
    ResolvedTypedToolProjection,
    _current_contributions,
    resolve_typed_tool_projection,
)
from branespace.app.services.computer_executions.direct.queries import (
    durable_quarantined_computer_resource_lock_ids,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _require_mounted_runtime_current,
)
from branespace.app.services.governance.connections.catalog.bindings import (
    PreparedRemoteFunctionTool,
    RemoteFunctionToolCatalogChanged,
    RemoteFunctionToolPreparationExpired,
    prepare_remote_function_tools,
)
from branespace.app.services.governance.connections.catalog.discovery import RemoteCatalogDiscovery
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import read_plugin_settings
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetRecord,
    SequentialAgentRunFunctionToolPresetDocument,
    SequentialAgentRunMemoryMode,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialWorkerSettings,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest

__all__: tuple[str, ...] = ()


class FunctionToolProfileUnavailable(RuntimeError):
    """Fixed, content-free pre-effect failure; never an effect settlement."""


class FunctionToolProfileConfigurationChanged(FunctionToolProfileUnavailable):
    """A captured configuration was invalidated or its detached values changed."""


class FunctionToolProfileToolsChanged(FunctionToolProfileUnavailable):
    """Saved model/tool evidence or native compatibility requires explicit review."""


class FunctionToolProfileToolsExpired(FunctionToolProfileUnavailable):
    """Selected remote tools lack readiness within their fixed validity window."""


class _PreparedFunctionToolConfiguration(NamedTuple):
    """Immutable configured values; no Run, permission verdict or readiness lease."""

    metadata: object
    dependency_keys: frozenset[tuple[str, str]]
    lease: ProfilePreparationLease

    def __repr__(self):
        return "<prepared Profile configuration>"

    @property
    def cacheable(self) -> bool:
        return type(self.metadata) is _ProfileMetadataSnapshot

    def require_integrity(self) -> None:
        if type(self.metadata) not in (_ProfileMetadataSnapshot, _UncachedProfileMetadata):
            raise FunctionToolProfileUnavailable("function_tool_profile_unavailable")
        self.metadata.require_integrity()

    def require_profile(self, profile) -> None:
        self.lease.require_configuration(self)
        if type(self.metadata) not in (_ProfileMetadataSnapshot, _UncachedProfileMetadata):
            raise FunctionToolProfileUnavailable("function_tool_profile_unavailable")
        try:
            self.metadata.require_matches(
                profile.record,
                profile.agent,
                profile.worker_settings,
                profile.computer_resource_reference,
                profile.image_generation,
                profile.web_search,
                profile.projections,
                profile._manifests,
            )
        except Exception:
            # Consumer DTOs are detached; a forged consumer cannot poison the
            # immutable configuration or another Run's copies.
            raise FunctionToolProfileConfigurationChanged("function_tool_profile_stale") from None
        self.lease.require_configuration(self)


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
    _configuration: _PreparedFunctionToolConfiguration | None = field(
        default=None, repr=False, compare=False
    )
    _manifests: tuple[ActivatedPluginManifest, ...] = field(default=(), repr=False)
    _host_tool_services: tuple = field(default=(), repr=False, compare=False)

    def _require_configuration_current(self) -> None:
        if (
            self.owner_thread != get_ident()
            or type(self._configuration) is not _PreparedFunctionToolConfiguration
            or self.mounted_runtime is not self.agent.mounted_runtime
            or self.mounted_runtime.loading_result_for_host(
                app_home=self.home, source_roots=self.source_roots
            )
            is not self.agent.generation
        ):
            raise FunctionToolProfileUnavailable("function_tool_profile_stale")
        try:
            self._configuration.require_profile(self)
        except ProfilePreparationStale as error:
            if str(error) == "profile_preparation_stale":
                raise FunctionToolProfileConfigurationChanged(
                    "function_tool_profile_stale"
                ) from None
            raise FunctionToolProfileUnavailable("function_tool_profile_unavailable") from None

    def require_current(self) -> None:
        """Check immutable configuration and retained remote readiness, never recompile."""
        self._require_configuration_current()
        _require_typed_authorizations(self)
        observations = {}
        for tool in self.remote_tools:
            tool._require_current_with_observations(observations)
        self._require_configuration_current()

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
        except FunctionToolProfileToolsChanged:
            raise
        except Exception:
            raise FunctionToolProfileUnavailable(
                "function_tool_profile_binding_unavailable"
            ) from None

    def require_binding_current(self, binding, *, computer, memory=None):
        """Recheck live inputs against existing facts without reconstructing the binding."""
        if type(binding) is not SequentialAgentRunBinding:
            raise FunctionToolProfileUnavailable("function_tool_profile_binding_unavailable")
        with self.mounted_runtime.open_operation_scope() as operation:
            operation._run_while_active(lambda: self._binding(computer, memory, expected=binding))

    def _binding(self, computer, memory, *, expected=None):
        from branespace.app.services.agents.runs.sequential.memory.preparation.bound_preparation import (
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
        payload = function_tool_profile_binding_payload(self, computer, memory_fields)
        if expected is None:
            return SequentialAgentRunBinding(payload)
        if type(expected) is not SequentialAgentRunBinding or canonical_json_bytes(
            expected.payload
        ) != canonical_json_bytes(payload):
            raise ValueError
        return expected


def prepare_function_tool_profile(
    *,
    home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    preset_id: str,
    expected_revision: str,
    remote_catalog: RemoteCatalogDiscovery | None = None,
    _retained_remote_tools: tuple[PreparedRemoteFunctionTool, ...] | None = None,
    _retained_model: PreparedFunctionToolModel | None = None,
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
            or _retained_model is not None
            and type(_retained_model) is not PreparedFunctionToolModel
        ):
            raise ValueError
        home = resolve_home(home)
        roots = tuple(root.resolve() for root in plugin_source_roots)
        with mounted_runtime.open_operation_scope() as scope:
            return scope._run_while_active(
                lambda: _prepare(
                    home,
                    roots,
                    mounted_runtime,
                    preset_id,
                    expected_revision,
                    remote_catalog,
                    _retained_remote_tools,
                    _retained_model,
                )
            )
    except (
        RemoteFunctionToolCatalogChanged,
        FunctionToolModelToolsChanged,
        NativeToolCompatibilityReviewRequired,
        ToolHostServiceBindingChanged,
    ):
        raise FunctionToolProfileToolsChanged("profile_tools_changed") from None
    except RemoteFunctionToolPreparationExpired:
        raise FunctionToolProfileToolsExpired("profile_tools_expired") from None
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


def warm_function_tool_profile_configuration(
    *, home, plugin_source_roots, mounted_runtime, preset_id, expected_revision
):
    """Compile local configuration after Save/startup without preparing a Run."""
    home = resolve_home(home)
    roots = tuple(Path(root).resolve() for root in plugin_source_roots)
    validate_preset_id(preset_id)
    validate_preset_revision(expected_revision)
    if type(mounted_runtime) is not MountedPluginRuntime:
        raise FunctionToolProfileUnavailable("function_tool_profile_unavailable")
    with mounted_runtime.open_operation_scope() as scope:
        return scope._run_while_active(
            lambda: mounted_runtime.profile_preparations.get_or_prepare(
                preset_id,
                expected_revision,
                lambda lease: _compile_configuration(
                    home, roots, mounted_runtime, preset_id, expected_revision, lease
                ),
            )
        )


def _prepare(
    home,
    roots,
    mounted,
    preset_id,
    revision,
    remote_catalog,
    retained_remote_tools,
    retained_model=None,
):
    configuration = warm_function_tool_profile_configuration(
        home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted,
        preset_id=preset_id,
        expected_revision=revision,
    )
    record, agent, settings, computer, image, web, projections, manifests = (
        configuration.metadata.materialize()
    )
    current_computer = mounted.computer_resources.resolve_current_resource_reference_for_selection(
        selection_id=record.document.computer_selection_id,
        durable_quarantined_physical_resource_lock_ids=(
            durable_quarantined_computer_resource_lock_ids(home=home)
        ),
    )
    if current_computer != computer:
        raise FunctionToolProfileUnavailable("function_tool_profile_computer_changed")
    remote_tools = prepare_remote_function_tools(
        catalog=remote_catalog,
        bindings=record.document.function_tool_bindings,
        home=home,
        roots=roots,
        mounted=mounted,
        _retained=retained_remote_tools,
    )
    profile = PreparedFunctionToolProfile(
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
        configuration,
        manifests,
    )
    profile._require_configuration_current()
    from .services import prepare_profile_tool_services

    profile = replace(profile, _host_tool_services=prepare_profile_tool_services(profile))
    _require_typed_authorizations(profile)
    profile._require_configuration_current()
    return profile


def _compile_configuration(home, roots, mounted, preset_id, revision, lease):
    values, dependencies = _configuration_values(home, roots, mounted, preset_id, revision)
    try:
        metadata = capture_profile_metadata(*values)
    except _ProfileMetadataCacheIneligible:
        # Cache limits are implementation bounds, not new Profile validity
        # limits. This strategy retains no prepared DTO and redoes the original
        # proof on every acquisition/check; authority failures never select it.
        metadata = _UncachedProfileMetadata(home, roots, mounted, preset_id, revision)
    return _PreparedFunctionToolConfiguration(metadata, dependencies, lease)


class _UncachedProfileMetadata(NamedTuple):
    home: Path
    roots: tuple[Path, ...]
    mounted: MountedPluginRuntime
    preset_id: str
    revision: str

    def __repr__(self):
        return "<uncached Profile configuration>"

    def require_integrity(self):
        if type(self.mounted) is not MountedPluginRuntime:
            raise FunctionToolProfileUnavailable("function_tool_profile_unavailable")

    def materialize(self):
        values, _ = _configuration_values(
            self.home, self.roots, self.mounted, self.preset_id, self.revision
        )
        return values

    def require_matches(self, *values):
        from branespace.app.services.agents.runs.sequential.memory.preparation.outer_values import (
            _worker_recipe_identity,
        )

        current = self.materialize()
        if len(values) != 8 or current != values:
            raise FunctionToolProfileConfigurationChanged("function_tool_profile_stale")
        old_agent, fresh_agent = values[1], current[1]
        if (
            fresh_agent.generation is not old_agent.generation
            or fresh_agent.worker_recipe is not old_agent.worker_recipe
            or fresh_agent.model.handler is not old_agent.model.handler
            or fresh_agent.role.facet is not old_agent.role.facet
            or fresh_agent.role.handler_registration is not old_agent.role.handler_registration
            or _worker_recipe_identity(fresh_agent.role.worker_recipe_snapshot)
            != _worker_recipe_identity(old_agent.role.worker_recipe_snapshot)
            or any(
                fresh.handler is not old.handler
                for fresh, old in zip(current[6], values[6], strict=True)
            )
            or any(
                fresh is not None and fresh.resolved.handler is not old.resolved.handler
                for fresh, old in zip(current[4:6], values[4:6], strict=True)
            )
        ):
            raise FunctionToolProfileConfigurationChanged("function_tool_profile_stale")


def _configuration_values(home, roots, mounted, preset_id, revision):
    record = _record(home, preset_id, revision)
    document = record.document
    generation = mounted.loading_result_for_host(app_home=home, source_roots=roots)
    discovery = generation._published_source_discovery
    activation_candidates = generation._published_activation_candidates
    model = prepare_function_tool_model(
        home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted,
        document=document,
        _source_discovery=discovery,
        _activation_candidates=activation_candidates,
    )
    agent = prepare_function_tool_agent(
        home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted,
        document=document,
        model=model,
        _configured_model=True,
        _source_discovery=discovery,
    )
    settings = _settings(home, agent)
    computer = mounted.computer_resources.resolve_current_resource_reference_for_selection(
        selection_id=document.computer_selection_id,
        durable_quarantined_physical_resource_lock_ids=(
            durable_quarantined_computer_resource_lock_ids(home=home)
        ),
    )
    image = _native(
        home,
        roots,
        mounted,
        document,
        "image_generation",
        "image.generate",
        _source_discovery=discovery,
        _activation_candidates=activation_candidates,
    )
    web = _native(
        home,
        roots,
        mounted,
        document,
        "web_search",
        "web.search",
        _source_discovery=discovery,
        _activation_candidates=activation_candidates,
    )
    dependencies = {("profile", record.preset_id)}
    projections = _projections(
        home,
        roots,
        agent,
        document,
        mounted=mounted,
        _source_discovery=discovery,
        _dependencies=dependencies,
    )
    dependencies, manifests = _configuration_dependencies(
        home,
        roots,
        generation,
        record,
        model,
        image,
        web,
        projections,
        dependencies,
        discovery,
    )
    if (
        _record(home, preset_id, revision) != record
        or _settings(home, agent) != settings
        or mounted.loading_result_for_host(app_home=home, source_roots=roots) is not generation
    ):
        raise ValueError
    return (
        (record, agent, settings, computer, image, web, projections, manifests),
        frozenset(dependencies),
    )


def _configuration_dependencies(
    home, roots, generation, record, model, image, web, projections, dependencies, discovery
):
    from branespace.app.services.agents.tools.preparation.selection import (
        saved_tool_connection_ids,
    )
    from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore

    document = record.document
    plugin_ids = {
        document.agent_provider_plugin_id,
        document.model_provider_plugin_id,
        "ai.branespace.core.agent_runtime",
        "ai.branespace.core.models",
    }
    if document.memory_plugin_id is not None:
        plugin_ids.add(document.memory_plugin_id)
    plugin_ids.update(item.provider_plugin_id for item in model.binding_context.bindings)
    connection_types = set()
    model_type = model.authority_scope.payload["connection"]["connection_type_id"]
    if model_type is not None:
        connection_types.add(model_type)
    for native in (image, web):
        if native is not None:
            plugin_ids.update(
                (
                    native.resolved.provider.provider_plugin_id,
                    native.resolved.contract.steward_plugin_id,
                )
            )
            if native.resolved.authority.connection_type_id is not None:
                connection_types.add(native.resolved.authority.connection_type_id)
    for binding in document.function_tool_bindings.bindings:
        value = binding.payload
        plugin_ids.update((value["provider_plugin_id"], value["contract_steward_plugin_id"]))
    remote_sources = {
        item.payload["source_id"]
        for item in document.function_tool_bindings.bindings
        if item.payload["source_class"] == "remote_mcp"
    }
    for contribution in _current_contributions(generation):
        for source in contribution.remote_sources:
            if source.payload["source_id"] in remote_sources:
                plugin_ids.add(contribution.plugin_id)
    connection_ids = set(
        saved_tool_connection_ids(
            home=home,
            bindings=tuple(item.payload for item in document.function_tool_bindings.bindings),
        ).values()
    )
    with closing(connect_readonly_database(database_path(home))) as db:
        store = SQLiteConnectionStore(db)
        for connection_type in connection_types:
            default = store.get_global_default(connection_type)
            if default is not None:
                connection_ids.add(default.connection_id)
        for connection_id in connection_ids:
            connection = store.get(connection_id)
            if connection is None:
                raise ValueError
            plugin_ids.add(connection.declaring_plugin_id)
    dependencies.update(("connection", item) for item in connection_ids)
    dependencies.update(("connection_type", item) for item in connection_types)
    dependencies.update(("plugin", item) for item in plugin_ids)
    source = _source_evidence(
        app_home=home,
        source_roots=roots,
        selected_plugin_ids=tuple(sorted(plugin_ids)),
        _source_discovery=discovery,
    )
    manifests = []
    for activation in generation.activated_manifest_digests:
        if activation.plugin_id not in plugin_ids:
            continue
        item = _require_source_activation(source=source, activation=activation)
        manifests.append(
            ActivatedPluginManifest(
                plugin_id=item.manifest.id,
                manifest=item.manifest,
                name=item.manifest.name,
                version=item.manifest.version,
                manifest_path=item.manifest_path,
                manifest_digest=activation.manifest_digest,
                runtime_artifact_revision=activation.runtime_artifact_revision,
            )
        )
    return dependencies, tuple(manifests)


def _require_typed_authorizations(profile, *, selected=None):
    from branespace.app.services.agents.tools.preparation.services import (
        require_profile_tool_services,
    )
    from branespace.app.services.governance.authorizations.lifecycle.readiness import (
        resolve_oauth_typed_binding_authorization,
    )

    require_profile_tool_services(profile, selected=selected)
    for binding in profile.record.document.function_tool_bindings.bindings:
        if (
            binding.payload["source_class"] == "typed_capability"
            and binding.payload["authentication_class"] == "oauth_bearer"
            and (selected is None or binding.digest in selected)
        ):
            resolve_oauth_typed_binding_authorization(
                home=profile.home,
                plugin_source_roots=profile.source_roots,
                mounted_runtime=profile.mounted_runtime,
                binding=binding,
                maintenance=True,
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


def _native(
    home,
    roots,
    mounted,
    document,
    role,
    capability,
    *,
    _source_discovery=None,
    _activation_candidates=None,
):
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
        _source_discovery=_source_discovery,
        _activation_candidates=_activation_candidates,
    )
    if result is None:
        raise ValueError
    resolved = result.resolved
    # Keep this observation after the provider's options callback, and share
    # only its inert source across the following source/runtime checks.
    discovery = _source_discovery or discover_source_plugins(roots)
    source = _source_evidence(
        app_home=home,
        source_roots=roots,
        selected_plugin_ids=(
            resolved.provider.provider_plugin_id,
            resolved.contract.steward_plugin_id,
        ),
        _source_discovery=discovery,
    )
    _require_source_activation(source=source, activation=resolved.activation)
    fresh = _require_mounted_runtime_current(
        home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted,
        selected_plugin_ids=(resolved.provider.provider_plugin_id,),
        _source_discovery=discovery,
    )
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
        resource = catalog._require_live_preparation_locked(
            computer._prepared_resource_for_currentness()
        )
        catalog._require_current_challenge_runtime_identity_locked(resource)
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
    published = runtime._publication_metadata is not None
    discovery = None if published else discover_source_plugins(profile.source_roots)
    fresh = _require_mounted_runtime_current(
        home=profile.home,
        plugin_source_roots=profile.source_roots,
        mounted_runtime=profile.mounted_runtime,
        selected_plugin_ids=(computer.binding["provider_plugin_id"],),
        _source_discovery=discovery,
    )
    if fresh is not runtime:
        raise ValueError
    value = computer.binding
    matches = tuple(
        facet
        for facet in runtime.computer_provider_runtime_facets
        if (facet.provider_id, facet.provider_plugin_id)
        == (value["provider_id"], value["provider_plugin_id"])
    )
    if len(matches) != 1:
        raise ValueError
    if _facet_identity(matches[0]) != _facet_identity(resource.facet):
        raise ValueError
    if published:
        # Canonical publication renewed provider/steward dependencies above;
        # resource, binding and presenter custody remain separate live checks.
        return
    activations = tuple(
        item
        for item in fresh.activated_manifest_digests
        if item.plugin_id == value["provider_plugin_id"]
    )
    if len(activations) != 1:
        raise ValueError
    source = _source_evidence(
        app_home=profile.home,
        source_roots=profile.source_roots,
        selected_plugin_ids=(value["provider_plugin_id"], value["contract_steward_plugin_id"]),
        _source_discovery=discovery,
    )
    _require_source_activation(source=source, activation=activations[0])
    _require_steward_package(source, matches[0].contract_sidecar)


def _projections(
    home,
    roots,
    agent,
    document,
    *,
    mounted,
    selected=None,
    fresh_runtime=None,
    _source_discovery=None,
    _dependencies=None,
):
    from branespace.app.services.agents.tools.authority.leaf import (
        typed_read_leaf_scope,
    )
    from branespace.app.services.agents.tools.preparation.services import prepare_tool_services
    from branespace.app.services.governance.authorizations.lifecycle.readiness import (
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
        fresh = _require_mounted_runtime_current(
            home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted,
            selected_plugin_ids=tuple(
                plugin_id
                for binding in bindings
                for plugin_id in (
                    binding.payload["provider_plugin_id"],
                    binding.payload["contract_steward_plugin_id"],
                )
            ),
        )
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
        _source_discovery=_source_discovery,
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
        if replace(current, handler=renewed.handler) != renewed:
            raise ValueError
        if current.family.execution_context is not None:
            services = prepare_tool_services(
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted,
                resolved=current,
                binding=binding,
            )
            services.require_current()
            if _dependencies is not None:
                _dependencies.update(services.dependencies)
        elif (
            current.handler.accepts_context is not oauth
            or current.effective_policy["network_policy_class"] != "none"
            or current.effective_policy["effect_floor"] != "read_only"
            or current.effective_policy["data_egress_floor"]
            != ("external_provider" if oauth else "none")
            or not oauth
            and records[value["provider_plugin_id"]].manifest.connection_types
        ):
            raise ValueError
        if oauth:
            authorization = resolve_oauth_typed_binding_authorization(
                home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted,
                binding=binding,
                maintenance=True,
            )
            if _dependencies is not None:
                _dependencies.add(("connection", authorization.snapshot.binding["connection_id"]))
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
