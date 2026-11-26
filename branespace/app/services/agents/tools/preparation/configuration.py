"""Owned immutable Profile configuration with bounded generation retention."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from types import FunctionType as _FunctionType
from typing import NamedTuple

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.governance.connections.catalog.bindings import (
    _TRANSFER_IMPLEMENTATIONS as _remote_methods,
)
from branespace.app.services.governance.connections.catalog.bindings import (
    PreparedRemoteFunctionTool,
)

from .index import ProfilePreparationLease
from .snapshot import _ProfileMetadataSnapshot


class FunctionToolProfileUnavailable(RuntimeError):
    """Fixed, content-free pre-effect failure; never an effect settlement."""


class FunctionToolProfileConfigurationChanged(FunctionToolProfileUnavailable):
    """A captured configuration was invalidated or its detached values changed."""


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
        if type(self.metadata) not in (_ProfileMetadataSnapshot, _UncachedProfileMetadata):
            raise FunctionToolProfileUnavailable("function_tool_profile_unavailable")
        self._require_profile_matches(profile)
        # A cached metadata comparison is pure and bounded. Observe committed
        # dependencies once after it, instead of opening two identical snapshots
        # with no intervening callback or effect.
        self.lease.require_configuration(self)

    def _require_profile_matches(self, profile):
        try:
            metadata = self.metadata if self.cacheable else profile._metadata
            if type(metadata) is not _ProfileMetadataSnapshot:
                raise FunctionToolProfileUnavailable("function_tool_profile_unavailable")
            metadata.require_matches(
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

    @contextmanager
    def observe_profile_in_storage(self, profile, session, *, scope):
        """One explicit observation for the caller's host metadata validation.

        The caller keeps its native operation. No provisional frontier or
        invalidation is published, and no observation escapes this context.
        """
        publication = profile.agent.generation._publication_metadata
        if publication is None or publication.history != session.admitted_history:
            raise FunctionToolProfileUnavailable("function_tool_profile_unavailable")
        if scope is None:
            session.require_coherent_read()
        else:
            session.require_participant_lifetime(scope)
        self._require_profile_matches(profile)
        observation = self.lease.capture_storage_observation(self)
        try:
            changes = session.preparation_changes.read(cursor=observation.cursor, scope=scope)
        except BaseException:
            self.lease.fail_observation(observation)
            raise
        self.lease.reconcile_observation(observation, changes, publish=False)
        yield
        self.lease.require_local_configuration(self)
        self._require_profile_matches(profile)
        if scope is None:
            session.require_coherent_read()
        else:
            session.require_participant_lifetime(scope)

    def capture_profile_observation(self, profile):
        self._require_profile_matches(profile)
        return self.lease.capture_observation(self)

    def reconcile_profile_observation(self, profile, observation, changes):
        self.lease.reconcile_observation(observation, changes)
        self._require_profile_matches(profile)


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

    def materialize(self, *, read_cancellation=None):
        from .profile import _configuration_values

        values, _ = _configuration_values(
            self.home, self.roots, self.mounted, self.preset_id, self.revision, read_cancellation
        )
        return values


_TRANSFER_DISPATCH = tuple(
    (name, descriptor)
    for name, descriptor in _PreparedFunctionToolConfiguration.__dict__.items()
    if isinstance(descriptor, (_FunctionType, staticmethod, classmethod, property))
)


_INITIAL_REMOTE_METHODS = (
    *_remote_methods,
    *tuple(
        (name, getattr(PreparedRemoteFunctionTool, name))
        for name in (
            "_require_current_with_observations",
            "_require_lifetime_current",
        )
    ),
)


def _initial_profile_sources(profile, provider, *, consumer_local=False, native_metadata=False):
    from branespace.app.services.agents.tools.authority.binding_observation import (
        _original_dispatch,
        _plain_fields,
        original_profile_configuration,
    )
    from branespace.app.services.agents.tools.preparation.services import original_profile_services
    from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
    from branespace.app.services.agents.tools.preparation.tools import (
        _PROJECTION_DISPATCH,
        ResolvedTypedToolProjection,
    )
    from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
        _mounted_publication_state,
    )
    from branespace.app.services.governance.connections.catalog.saved_observations import (
        _original_source_pipeline,
        preparation_materializers_original,
    )

    if (
        not preparation_materializers_original()
        or type(profile).__getattribute__ is not object.__getattribute__
        or getattr(type(profile), "__getattr__", None) is not None
        or not original_profile_configuration(profile, consumer_local=consumer_local)
        or not native_metadata
        and (
            profile.projections
            or profile._host_tool_services
            or not profile.remote_tools
            or profile.image_generation is not None
            or profile.web_search is not None
        )
        or not original_profile_services(profile, provider)
        or any(
            not _original_dispatch(item, ResolvedTypedToolProjection, _PROJECTION_DISPATCH)
            for item in profile.projections
        )
    ):
        return False
    if (
        type(profile._configuration).__getattribute__ is not tuple.__getattribute__
        or getattr(type(profile._configuration), "__getattr__", None) is not None
    ):
        return False
    bindings = profile.record.document.function_tool_bindings.bindings
    remote_bindings = tuple(
        binding for binding in bindings if binding.payload["source_class"] == "remote_mcp"
    )
    typed = tuple(
        binding for binding in bindings if binding.payload["source_class"] == "typed_capability"
    )
    if (
        len(remote_bindings) != len(profile.remote_tools)
        or len(remote_bindings) + len(typed) != len(bindings)
        or typed
        and not native_metadata
        or any(binding.payload["authentication_class"] != "none" for binding in typed)
        or any(
            binding.payload["schema_version"] != 1
            or binding.payload["authentication_class"]
            not in (
                ("none", "static_bearer", "oauth_bearer")
                if native_metadata
                else ("none", "static_bearer")
            )
            for binding in remote_bindings
        )
    ):
        return False
    generation = profile.agent.generation
    if (
        provider is not runtime_storage_provider(profile.home, generation)
        or generation._publication_metadata is None
    ):
        return False
    for tool in profile.remote_tools:
        if not _original_dispatch(
            tool, PreparedRemoteFunctionTool, _INITIAL_REMOTE_METHODS
        ) or not _plain_fields(
            tool,
            (
                "binding",
                "_catalog",
                "_route",
                "_cutoff_ns",
                "_expires_at_epoch_ms",
                "_review_destination",
            ),
        ):
            return False
        catalog = tool._catalog
        if (
            not _plain_fields(catalog, ("_authority", "_mounted", "_provider", "_closed"))
            or type(catalog).__getattribute__ is not object.__getattribute__
            or getattr(type(catalog), "__getattr__", None) is not None
        ):
            return False
        authority = catalog._authority
        if (
            not _plain_fields(authority, ("_options", "_closed", "_home", "_roots"))
            or not _plain_fields(
                authority._options, ("_clock", "_mounted", "_published_declarations")
            )
            or not _plain_fields(tool._route, ("_runtime_snapshot",))
            or type(authority).__getattribute__ is not object.__getattribute__
            or getattr(type(authority), "__getattr__", None) is not None
            or type(authority._options).__getattribute__ is not object.__getattribute__
            or getattr(type(authority._options), "__getattr__", None) is not None
            or not _original_source_pipeline(catalog)
            or authority._options._clock
            is not type(authority._options).__init__.__kwdefaults__["monotonic"]
            or tool._route._runtime_snapshot is not generation
            or catalog._mounted is not profile.mounted_runtime
            or catalog._provider is not provider
        ):
            return False
    state = _mounted_publication_state(profile.home, profile.mounted_runtime, generation)
    with state.lock:
        state._require_namespace_inputs()
        return state.namespace_ready


def _configuration_dependencies(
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
    session,
):
    from branespace.app.services.agents.runs.memory_aware.outer_evidence import (
        _require_source_activation,
        _source_evidence,
    )
    from branespace.app.services.agents.tools.preparation.selection import (
        saved_tool_connection_ids,
    )
    from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
    from branespace.app.services.agents.tools.preparation.tools import _current_contributions
    from branespace.kernel.services.extensions.plugins.activated_contracts import (
        ActivatedPluginManifest,
    )

    document = record.document
    plugin_ids = {
        document.agent_provider_plugin_id,
        document.model_provider_plugin_id,
        "ai.branespace.core.agent_runtime",
        "ai.branespace.core.models",
    }
    if document.memory_plugin_id is not None:
        plugin_ids.add(document.memory_plugin_id)
    if document.compaction_provider_plugin_id is not None:
        plugin_ids.update(
            (document.compaction_provider_plugin_id, "ai.branespace.core.context_assembly")
        )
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
            storage_provider=runtime_storage_provider(home, generation),
            storage_session=session,
        ).values()
    )
    store = session.connections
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
