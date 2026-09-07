"""Host-owned, bounded selection snapshots over exact mounted tool contributions."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import asdict, dataclass, field
from itertools import islice
from pathlib import Path

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.app.services.agent_tools.function_tool_preparation import (
    resolve_model_tool_contract_compatibility,
    resolve_remote_tool_client,
    resolve_remote_tool_source,
    resolve_typed_tool_projection,
)
from branespace.app.services.connections.contract_resolution import (
    resolve_activated_connection_type,
)
from branespace.app.services.models.provider_options import resolve_model_provider_option
from branespace.app.services.plugin_runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.connections.remote_sources import SQLiteRemoteSourceStore
from branespace.data_layer.sqlite.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agent_tools.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.agent_tools.bindings import SavedToolBinding, SavedToolBindingSet
from branespace.kernel.domain.agent_tools.definitions import AgentToolDefinition
from branespace.kernel.domain.agent_tools.facets import (
    REMOTE_PACKAGE_COORDINATES,
    AgentToolRemoteClientBinding,
    AgentToolRemoteEndpointProjection,
    AgentToolRemoteSourceBinding,
)
from branespace.kernel.domain.agent_tools.json_values import (
    bounded_json_value,
    bounded_text,
    tool_value_digest,
)
from branespace.kernel.domain.agent_tools.primitives import require_correlation_id
from branespace.kernel.domain.agents.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.kernel.services.plugins.activation import manifest_contract_digest

MAX_OPTIONS = 256
MAX_SNAPSHOTS = 16
SNAPSHOT_LIFETIME_SECONDS = 60
SNAPSHOT_SCHEMA_ID = "agent.tool.options_snapshot.v1"


class FunctionToolOptionsUnavailable(RuntimeError):
    """Fixed diagnostics only; provider exceptions and metadata are not diagnostics."""


class FunctionToolOptionsConflict(FunctionToolOptionsUnavailable):
    """The caller must refresh and explicitly select from a current snapshot."""


@dataclass(frozen=True, slots=True)
class FunctionToolOption:
    binding_id: str
    source_class: str
    source_id: str
    public_name: str
    public_description: str
    risk_class: str
    effect_class: str
    data_egress_class: str


@dataclass(frozen=True, slots=True)
class FunctionToolOptionsResult:
    tool_options_snapshot_id: str
    model_provider_id: str
    model_id: str
    model_contract_id: str
    preset_id: str | None
    preset_revision: str | None
    options: tuple[FunctionToolOption, ...]
    expires_in_seconds: int = SNAPSHOT_LIFETIME_SECONDS
    schema_id: str = SNAPSHOT_SCHEMA_ID


@dataclass(frozen=True, slots=True, repr=False)
class _Snapshot:
    result: FunctionToolOptionsResult
    bindings: tuple[SavedToolBinding, ...]
    observation_digest: str
    generation: PluginRuntimeLoadingResult = field(compare=False)
    deadline: float


class FunctionToolOptionsCatalog:
    """Select inert bindings only. No provider handler, grant, secret, or leaf scope is released."""

    def __init__(
        self,
        *,
        home: Path | None,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._home = resolve_home(home)
        self._roots = tuple(Path(root).resolve() for root in plugin_source_roots)
        self._mounted = mounted_runtime
        self._clock = monotonic
        self._lock = threading.RLock()
        self._snapshots: dict[str, _Snapshot] = {}
        self._closed = False

    def issue(
        self,
        *,
        model_provider_id: str,
        model_id: str,
        model_contract_id: str,
        preset_id: str | None = None,
        preset_revision: str | None = None,
    ) -> FunctionToolOptionsResult:
        with self._lock:
            self._require_open()
            self._expire()
            if len(self._snapshots) >= MAX_SNAPSHOTS:
                raise FunctionToolOptionsUnavailable("tool_options_capacity_reached")
            _validate_profile(preset_id, preset_revision)
            identity = str(uuid.uuid4())
            query = FunctionToolOptionsResult(
                identity,
                model_provider_id,
                model_id,
                model_contract_id,
                preset_id,
                preset_revision,
                (),
            )
            generation, bindings, digest = self._capture(query)
            result = FunctionToolOptionsResult(
                identity,
                model_provider_id,
                model_id,
                model_contract_id,
                preset_id,
                preset_revision,
                tuple(_option(binding) for binding in bindings),
            )
            self._snapshots[identity] = _Snapshot(
                result, bindings, digest, generation, self._clock() + SNAPSHOT_LIFETIME_SECONDS
            )
            return result

    def resolve(
        self,
        *,
        tool_options_snapshot_id: str,
        binding_ids: Sequence[str],
        model_provider_id: str,
        model_id: str,
        model_contract_id: str,
        preset_id: str | None = None,
        preset_revision: str | None = None,
    ) -> SavedToolBindingSet:
        with self._lock:
            self._require_open()
            self._expire()
            try:
                require_correlation_id(tool_options_snapshot_id)
                _validate_profile(preset_id, preset_revision)
                if (
                    not isinstance(binding_ids, Sequence)
                    or isinstance(binding_ids, str | bytes)
                    or len(binding_ids) > 32
                ):
                    raise ValueError
                selected = tuple(require_correlation_id(item) for item in binding_ids)
                if len(set(selected)) != len(selected):
                    raise ValueError
                snapshot = self._snapshots[tool_options_snapshot_id]
            except KeyError, TypeError, ValueError:
                raise FunctionToolOptionsConflict("tool_options_selection_conflict") from None
            query = snapshot.result
            if (
                query.model_provider_id,
                query.model_id,
                query.model_contract_id,
                query.preset_id,
                query.preset_revision,
            ) != (model_provider_id, model_id, model_contract_id, preset_id, preset_revision):
                raise FunctionToolOptionsConflict("tool_options_selection_conflict")
            by_id = {binding.payload["binding_id"]: binding for binding in snapshot.bindings}
            if any(identity not in by_id for identity in selected):
                raise FunctionToolOptionsConflict("tool_options_selection_conflict")
            try:
                generation, _, digest = self._capture(query)
            except FunctionToolOptionsUnavailable:
                self._snapshots.pop(tool_options_snapshot_id, None)
                raise
            if (
                generation is not snapshot.generation
                or digest != snapshot.observation_digest
                or self._clock() >= snapshot.deadline
            ):
                self._snapshots.pop(tool_options_snapshot_id, None)
                raise FunctionToolOptionsConflict("tool_options_snapshot_stale")
            return SavedToolBindingSet(
                tuple(
                    _with_ordinal(by_id[identity], ordinal)
                    for ordinal, identity in enumerate(selected, start=1)
                )
            )

    def _capture(
        self, query: FunctionToolOptionsResult
    ) -> tuple[PluginRuntimeLoadingResult, tuple[SavedToolBinding, ...], str]:
        try:
            if type(self._mounted) is not MountedPluginRuntime:
                raise ValueError
            with self._mounted.open_operation_scope() as scope:
                return scope._run_while_active(lambda: self._capture_active(query))
        except Exception:
            raise FunctionToolOptionsUnavailable("tool_options_unavailable") from None

    def _capture_active(
        self, query: FunctionToolOptionsResult
    ) -> tuple[PluginRuntimeLoadingResult, tuple[SavedToolBinding, ...], str]:
        generation = self._mounted.loading_result_for_host(
            app_home=self._home, source_roots=self._roots
        )
        if generation is None:
            raise ValueError
        fresh = load_plugin_runtime_providers(home=self._home, plugin_source_roots=self._roots)
        current_owner, current_compatibility = resolve_model_tool_contract_compatibility(
            generation,
            provider_id=query.model_provider_id,
            model_id=query.model_id,
            contract_id=query.model_contract_id,
        )
        owner, compatibility = resolve_model_tool_contract_compatibility(
            fresh,
            provider_id=query.model_provider_id,
            model_id=query.model_id,
            contract_id=query.model_contract_id,
        )
        if (
            owner.plugin_id,
            owner.activated_manifest_digest,
            owner.runtime_artifact_revision,
            compatibility.digest,
        ) != (
            current_owner.plugin_id,
            current_owner.activated_manifest_digest,
            current_owner.runtime_artifact_revision,
            current_compatibility.digest,
        ):
            raise ValueError
        option = resolve_model_provider_option(
            home=self._home,
            plugin_source_roots=self._roots,
            runtime_snapshot=fresh,
            provider_id=query.model_provider_id,
            model_id=query.model_id,
        )
        if option.provider_plugin_id != owner.plugin_id or option.capability_name != "model.infer":
            raise ValueError
        model_digest = tool_value_digest("model.provider_options.observation.v1", asdict(option))
        discovery = discover_source_plugins(self._roots)
        if discovery.errors or discovery.conflicts:
            raise ValueError
        secretless_manifests = {
            record.manifest.id: manifest_contract_digest(record.manifest)
            for record in discovery.records
            if not record.manifest.connection_types
        }
        bindings = _typed_bindings(
            fresh, query, compatibility.digest, model_digest, secretless_manifests
        )
        mounted_bindings = _typed_bindings(
            generation, query, compatibility.digest, model_digest, secretless_manifests
        )
        if (
            bindings != mounted_bindings
            or self._mounted.loading_result_for_host(app_home=self._home, source_roots=self._roots)
            is not generation
        ):
            raise ValueError
        observation = bounded_json_value(
            {
                "model_option_digest": model_digest,
                "model_compatibility_digest": compatibility.digest,
                "model_activated_manifest_digest": owner.activated_manifest_digest,
                "model_runtime_artifact_revision": owner.runtime_artifact_revision,
                "bindings": [binding.payload for binding in bindings],
            },
            maximum_bytes=2_097_152,
        )
        return generation, bindings, tool_value_digest(SNAPSHOT_SCHEMA_ID, observation)

    def _expire(self) -> None:
        now = self._clock()
        for identity in tuple(self._snapshots):
            if self._snapshots[identity].deadline <= now:
                del self._snapshots[identity]

    def _require_open(self) -> None:
        if self._closed:
            raise FunctionToolOptionsUnavailable("tool_options_closed")

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._snapshots.clear()


def _validate_profile(preset_id: str | None, preset_revision: str | None) -> None:
    if preset_id is None and preset_revision is None:
        return
    validate_preset_id(preset_id)
    validate_preset_revision(preset_revision)


def _typed_bindings(
    runtime: PluginRuntimeLoadingResult,
    query: FunctionToolOptionsResult,
    compatibility_digest: str,
    model_digest: str,
    secretless_manifests: Mapping[str, str],
) -> tuple[SavedToolBinding, ...]:
    identifiers = sorted(
        islice(
            (
                projection.payload["projection_id"]
                for owner in runtime.function_tool_contributions
                for projection in owner.projections
            ),
            MAX_OPTIONS + 1,
        )
    )
    if len(identifiers) > MAX_OPTIONS or len(set(identifiers)) != len(identifiers):
        raise ValueError
    bindings = []
    for identity in identifiers:
        resolved = resolve_typed_tool_projection(runtime, projection_id=identity)
        if resolved.handler.accepts_context or (
            secretless_manifests.get(resolved.provider.provider_plugin_id)
            != resolved.provider_contribution.activated_manifest_digest
            or resolved.effective_policy["network_policy_class"] != "none"
            or resolved.effective_policy["effect_floor"] != "read_only"
            or resolved.effective_policy["data_egress_floor"] != "none"
        ):
            continue
        bindings.append(
            resolved.saved_secretless_binding(
                binding_id=str(uuid.uuid5(uuid.UUID(query.tool_options_snapshot_id), identity)),
                snapshot_id=query.tool_options_snapshot_id,
                ordinal=1,
                model_compatibility_digest=compatibility_digest,
                model_options_observation_digest=model_digest,
            )
        )
    return tuple(bindings)


def _option(binding: SavedToolBinding) -> FunctionToolOption:
    value = binding.payload
    policy = value["effective_policy"]
    return FunctionToolOption(
        value["binding_id"],
        value["source_class"],
        value["source_id"],
        value["public_name"],
        value["public_description"],
        policy["risk_floor"],
        policy["effect_floor"],
        policy["data_egress_floor"],
    )


def _with_ordinal(binding: SavedToolBinding, ordinal: int) -> SavedToolBinding:
    value = dict(binding.payload)
    definition = AgentToolDefinition.create(
        tool_alias=f"tool_{ordinal:04d}",
        public_name=value["public_name"],
        public_description=value["public_description"],
        arguments_schema=AgentToolArgumentsSchema.from_canonical_json(
            value["arguments_schema_canonical_json"]
        ),
    )
    value.update(ordinal=ordinal, definition_digest=definition.payload["definition_digest"])
    return SavedToolBinding(value)


@dataclass(frozen=True, slots=True)
class RemoteToolClientOption:
    option_id: str
    client_id: str
    public_name: str
    provider_plugin_id: str


@dataclass(frozen=True, slots=True)
class RemoteToolClientOptionsResult:
    remote_client_options_snapshot_id: str
    source_id: str
    connection_id: str
    source_public_name: str
    authentication_class: str
    options: tuple[RemoteToolClientOption, ...]
    expires_in_seconds: int = SNAPSHOT_LIFETIME_SECONDS
    schema_id: str = "agent.tool.remote_client_options.v1"


@dataclass(frozen=True, slots=True, repr=False)
class RemoteToolClientSelection:
    """An explicitly selected metadata commitment. No handler, grant, or credential."""

    source_binding: AgentToolRemoteSourceBinding
    client_binding: AgentToolRemoteClientBinding
    endpoint_projection: AgentToolRemoteEndpointProjection
    connection_id: str
    connection_binding_digest: str
    connection_revision: int
    remote_client_options_snapshot_id: str
    option_id: str


@dataclass(frozen=True, slots=True, repr=False)
class _RemoteClientSnapshot:
    result: RemoteToolClientOptionsResult
    selections: tuple[RemoteToolClientSelection, ...]
    observation_digest: str
    generation: PluginRuntimeLoadingResult = field(compare=False)
    deadline: float


class RemoteToolClientOptionsCatalog:
    """Finite, explicit source/connection/client choices over an exact mounted generation."""

    def __init__(
        self,
        *,
        home: Path | None,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._home = resolve_home(home)
        self._roots = tuple(Path(root).resolve() for root in plugin_source_roots)
        self._mounted = mounted_runtime
        self._clock = monotonic
        self._lock = threading.RLock()
        self._snapshots: dict[str, _RemoteClientSnapshot] = {}
        self._closed = False

    def issue(self, *, source_id: str, connection_id: str) -> RemoteToolClientOptionsResult:
        with self._lock:
            self._expire()
            if len(self._snapshots) >= MAX_SNAPSHOTS:
                raise FunctionToolOptionsUnavailable("remote_client_options_capacity_reached")
            identity = str(uuid.uuid4())
            result, selections, generation, digest = self._capture(
                identity, source_id, connection_id
            )
            self._snapshots[identity] = _RemoteClientSnapshot(
                result, selections, digest, generation, self._clock() + SNAPSHOT_LIFETIME_SECONDS
            )
            return result

    def resolve(
        self,
        *,
        remote_client_options_snapshot_id: str,
        option_id: str,
        source_id: str,
        connection_id: str,
    ) -> RemoteToolClientSelection:
        with self._lock:
            self._expire()
            try:
                require_correlation_id(remote_client_options_snapshot_id)
                require_correlation_id(option_id)
                snapshot = self._snapshots[remote_client_options_snapshot_id]
                if (source_id, connection_id) != (
                    snapshot.result.source_id,
                    snapshot.result.connection_id,
                ):
                    raise ValueError
                selected = [item for item in snapshot.selections if item.option_id == option_id]
                if len(selected) != 1:
                    raise ValueError
            except KeyError, TypeError, ValueError:
                raise FunctionToolOptionsConflict("remote_client_selection_conflict") from None
            try:
                _, _, generation, digest = self._capture(
                    remote_client_options_snapshot_id, source_id, connection_id
                )
            except FunctionToolOptionsUnavailable:
                self._snapshots.pop(remote_client_options_snapshot_id, None)
                raise
            if (
                generation is not snapshot.generation
                or digest != snapshot.observation_digest
                or self._clock() >= snapshot.deadline
            ):
                self._snapshots.pop(remote_client_options_snapshot_id, None)
                raise FunctionToolOptionsConflict("remote_client_options_stale")
            return selected[0]

    def _revalidate_selection(self, selection, generation):
        """Check sealed operation metadata without renewing its original selection token.

        The owning operation must separately retain its private identity and deadline.
        A fabricated or replayed selection passed here gains no authority.
        """
        with self._lock:
            self._expire()
            if type(selection) is not RemoteToolClientSelection:
                raise FunctionToolOptionsConflict("remote_client_selection_conflict")
            _, selections, current_generation, _ = self._capture(
                selection.remote_client_options_snapshot_id,
                selection.source_binding.payload["source_id"],
                selection.connection_id,
            )
            if (
                current_generation is not generation
                or sum(item == selection for item in selections) != 1
            ):
                raise FunctionToolOptionsConflict("remote_client_selection_stale")

    def _deadline_for_selection(self, selection: RemoteToolClientSelection) -> float:
        """Host metadata only; never extend an explicitly selected snapshot's lifetime."""
        with self._lock:
            self._expire()
            snapshot = self._snapshots.get(selection.remote_client_options_snapshot_id)
            if snapshot is None or not any(item is selection for item in snapshot.selections):
                raise FunctionToolOptionsConflict("remote_client_selection_conflict")
            return snapshot.deadline

    def _capture(self, identity, source_id, connection_id):
        try:
            validate_connection_id(connection_id)
            if type(self._mounted) is not MountedPluginRuntime:
                raise ValueError
            with self._mounted.open_operation_scope() as scope:
                return scope._run_while_active(
                    lambda: self._capture_active(identity, source_id, connection_id)
                )
        except Exception:
            raise FunctionToolOptionsUnavailable("remote_client_options_unavailable") from None

    def _capture_active(self, identity, source_id, connection_id):
        generation = self._mounted.loading_result_for_host(
            app_home=self._home, source_roots=self._roots
        )
        if generation is None:
            raise ValueError
        fresh = load_plugin_runtime_providers(home=self._home, plugin_source_roots=self._roots)
        discovery = discover_source_plugins(self._roots)
        if discovery.errors or discovery.conflicts:
            raise ValueError
        manifests = {record.manifest.id: record.manifest for record in discovery.records}
        _require_remote_catalog_packages(manifests)
        with closing(connect_readonly_database(database_path(self._home))) as database:
            connection, connection_revision = SQLiteConnectionStore(
                database
            ).get_active_with_event_revision(connection_id)
            try:
                require_correlation_id(source_id)
            except ValueError:
                custom_source = None
            else:
                custom_source = SQLiteRemoteSourceStore(
                    database, transactions=SQLiteUnitOfWork(database)
                ).get(source_id)
                if custom_source is None:
                    raise ValueError
        declaration = resolve_activated_connection_type(
            self._home, self._roots, connection.connection_type_id
        )
        source = resolve_remote_tool_source(
            fresh,
            source_id=source_id,
            connection=connection,
            declaration=declaration,
            custom_source=custom_source,
        )
        mounted_source = resolve_remote_tool_source(
            generation,
            source_id=source_id,
            connection=connection,
            declaration=declaration,
            custom_source=custom_source,
        )
        if source != mounted_source:
            raise ValueError
        identifiers = sorted(
            islice(
                (
                    facet.payload["client_id"]
                    for owner in fresh.function_tool_contributions
                    for facet in owner.remote_clients
                    if connection.connection_type_id in facet.payload["connection_type_ids"]
                ),
                MAX_OPTIONS + 1,
            )
        )
        if len(identifiers) > MAX_OPTIONS or len(set(identifiers)) != len(identifiers):
            raise ValueError
        selections, options = [], []
        for client_id in identifiers:
            client = resolve_remote_tool_client(
                fresh, client_id=client_id, connection_type_id=connection.connection_type_id
            )
            mounted_client = resolve_remote_tool_client(
                generation, client_id=client_id, connection_type_id=connection.connection_type_id
            )
            if client.binding != mounted_client.binding:
                raise ValueError
            option_id = str(uuid.uuid5(uuid.UUID(identity), client_id))
            options.append(
                RemoteToolClientOption(
                    option_id,
                    client_id,
                    bounded_text(manifests[client.owner.plugin_id].name, 128, minimum=1),
                    client.owner.plugin_id,
                )
            )
            selections.append(
                RemoteToolClientSelection(
                    source.binding,
                    client.binding,
                    source.endpoint_projection,
                    connection_id,
                    source.connection_binding_digest,
                    connection_revision,
                    identity,
                    option_id,
                )
            )
        if (
            self._mounted.loading_result_for_host(app_home=self._home, source_roots=self._roots)
            is not generation
        ):
            raise ValueError
        result = RemoteToolClientOptionsResult(
            identity,
            source_id,
            connection_id,
            source.facet.payload["public_name"],
            source.facet.payload["authentication_class"],
            tuple(options),
        )
        observation = bounded_json_value(
            {
                "source_binding_digest": source.binding.digest,
                "endpoint_projection_digest": source.endpoint_projection.digest,
                "connection_binding_digest": source.connection_binding_digest,
                "connection_revision": connection_revision,
                "client_binding_digests": [item.client_binding.digest for item in selections],
                "options": [asdict(item) for item in options],
            },
            maximum_bytes=2_097_152,
        )
        digest = tool_value_digest("agent.tool.remote_client_options_snapshot.v1", observation)
        return result, tuple(selections), generation, digest

    def _expire(self):
        if self._closed:
            raise FunctionToolOptionsUnavailable("remote_client_options_closed")
        now = self._clock()
        for identity in tuple(self._snapshots):
            if self._snapshots[identity].deadline <= now:
                del self._snapshots[identity]

    def close(self):
        with self._lock:
            self._closed = True
            self._snapshots.clear()


def _require_remote_catalog_packages(manifests):
    steward = manifests.get("ai.branespace.core.tools")
    if steward is None:
        raise ValueError
    for role in ("catalog", "invoke"):
        packages = [
            package
            for package in steward.capabilities.contracts
            if package.contract_id == REMOTE_PACKAGE_COORDINATES[f"{role}_contract_id"]
        ]
        if (
            len(packages) != 1
            or capability_contract_digest(steward_plugin_id=steward.id, package=packages[0])
            != REMOTE_PACKAGE_COORDINATES[f"{role}_contract_digest"]
        ):
            raise ValueError
