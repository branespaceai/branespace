"""Finite explicit source/client selection before catalog or tool authority."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass, field
from itertools import islice
from pathlib import Path

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.app.services.agent_tools.function_tool_preparation import (
    resolve_remote_tool_client,
    resolve_remote_tool_source,
)
from branespace.app.services.connections.contract_resolution import (
    resolve_activated_connection_type,
)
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
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.domain.substrate.connections import validate_connection_id

MAX_OPTIONS = 256
MAX_SNAPSHOTS = 16
SNAPSHOT_LIFETIME_SECONDS = 60


class RemoteToolClientOptionsUnavailable(RuntimeError):
    """Fixed remote selection diagnostic; no provider details are exposed."""


class RemoteToolClientOptionsConflict(RemoteToolClientOptionsUnavailable):
    """Refresh and explicitly select again from a current source/client snapshot."""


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
                raise RemoteToolClientOptionsUnavailable("remote_client_options_capacity_reached")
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
                raise RemoteToolClientOptionsConflict("remote_client_selection_conflict") from None
            try:
                _, _, generation, digest = self._capture(
                    remote_client_options_snapshot_id, source_id, connection_id
                )
            except RemoteToolClientOptionsUnavailable:
                self._snapshots.pop(remote_client_options_snapshot_id, None)
                raise
            if (
                generation is not snapshot.generation
                or digest != snapshot.observation_digest
                or self._clock() >= snapshot.deadline
            ):
                self._snapshots.pop(remote_client_options_snapshot_id, None)
                raise RemoteToolClientOptionsConflict("remote_client_options_stale")
            return selected[0]

    def _revalidate_selection(self, selection, generation):
        """Check sealed operation metadata without renewing its original selection token.

        The owning operation must separately retain its private identity and deadline.
        A fabricated or replayed selection passed here gains no authority.
        """
        with self._lock:
            self._expire()
            if type(selection) is not RemoteToolClientSelection:
                raise RemoteToolClientOptionsConflict("remote_client_selection_conflict")
            _, selections, current_generation, _ = self._capture(
                selection.remote_client_options_snapshot_id,
                selection.source_binding.payload["source_id"],
                selection.connection_id,
            )
            if (
                current_generation is not generation
                or sum(item == selection for item in selections) != 1
            ):
                raise RemoteToolClientOptionsConflict("remote_client_selection_stale")

    def _deadline_for_selection(self, selection: RemoteToolClientSelection) -> float:
        """Host metadata only; never extend an explicitly selected snapshot's lifetime."""
        with self._lock:
            self._expire()
            snapshot = self._snapshots.get(selection.remote_client_options_snapshot_id)
            if snapshot is None or not any(item is selection for item in snapshot.selections):
                raise RemoteToolClientOptionsConflict("remote_client_selection_conflict")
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
            raise RemoteToolClientOptionsUnavailable("remote_client_options_unavailable") from None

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
            raise RemoteToolClientOptionsUnavailable("remote_client_options_closed")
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
