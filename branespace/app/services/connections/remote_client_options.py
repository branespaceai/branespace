"""Finite explicit source/client selection before catalog or tool authority."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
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
from branespace.data_layer.sqlite.command_idempotency.store import SQLiteCommandIdempotencyRegistry
from branespace.data_layer.sqlite.connections.remote_client_selections import (
    RemoteClientSelectionConflict,
    SQLiteRemoteClientSelectionStore,
)
from branespace.data_layer.sqlite.connections.remote_sources import SQLiteRemoteSourceStore
from branespace.data_layer.sqlite.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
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
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
)
from branespace.kernel.domain.remote_tools.client_selections import (
    REMOTE_CLIENT_SELECTION_SCHEMA_ID,
    SavedRemoteClientSelection,
    remote_client_selection_id,
)
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy

MAX_OPTIONS = 256
MAX_SNAPSHOTS = 16
SNAPSHOT_LIFETIME_SECONDS = 60
_SELECTION_COMMAND_PREFIX = "kernel.agent_tools.remote_client."
_SELECTION_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(
            name=_SELECTION_COMMAND_PREFIX + action,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        )
        for action in ("select", "clear")
    )
)


class RemoteToolClientSelectionOutcomeUnknown(RuntimeError):
    """Save/clear acknowledgement is uncertain; inspect without replay."""


@dataclass(frozen=True, slots=True, repr=False)
class RemoteClientSelectionMutation:
    selection: SavedRemoteClientSelection
    duplicate: bool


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

    def read_selection(self, *, source_id: str, connection_id: str):
        """Inspect durable intent, including a cleared or currently stale choice."""
        try:
            identity = remote_client_selection_id(connection_id=connection_id, source_id=source_id)
            with closing(connect_readonly_database(database_path(self._home))) as database:
                return SQLiteRemoteClientSelectionStore(
                    database, transactions=SQLiteUnitOfWork(database)
                ).get(identity)
        except Exception:
            raise RemoteToolClientOptionsUnavailable(
                "remote_client_selection_unavailable"
            ) from None

    def save_selection(
        self,
        *,
        source_id: str,
        connection_id: str,
        remote_client_options_snapshot_id: str,
        option_id: str,
        expected_revision: int,
        idempotency_key: str,
        command_origin: str | None,
    ) -> RemoteClientSelectionMutation:
        return self._selection_command(
            "select",
            command_origin,
            idempotency_key,
            {
                "source_id": source_id,
                "connection_id": connection_id,
                "remote_client_options_snapshot_id": remote_client_options_snapshot_id,
                "option_id": option_id,
                "expected_revision": expected_revision,
            },
        )

    def clear_selection(
        self,
        *,
        source_id: str,
        connection_id: str,
        expected_revision: int,
        idempotency_key: str,
        command_origin: str | None,
    ) -> RemoteClientSelectionMutation:
        return self._selection_command(
            "clear",
            command_origin,
            idempotency_key,
            {
                "source_id": source_id,
                "connection_id": connection_id,
                "expected_revision": expected_revision,
            },
        )

    def _selection_command(self, action, origin, key, payload):
        try:
            _SELECTION_POLICY.require_allowed(
                CommandRequest(
                    command_name=_SELECTION_COMMAND_PREFIX + action,
                    origin=origin,
                    actor_id=None,
                )
            )
            validate_idempotency_key(key)
            revision = payload["expected_revision"]
            if type(revision) is not int or not 0 <= revision < 2**63 - 1:
                raise RemoteToolClientOptionsConflict("remote_client_selection_revision_conflict")
            with self._lock:
                duplicate = self._completed_selection(action, origin, key, payload)
                if duplicate is not None:
                    return duplicate
                if action == "select":
                    with self._mounted.open_operation_scope() as operation:
                        return operation._run_while_active(
                            lambda: self._mutate_selection(action, origin, key, payload)
                        )
                return self._mutate_selection(action, origin, key, payload)
        except TransactionOutcomeUnknownError:
            raise RemoteToolClientSelectionOutcomeUnknown(
                "remote_client_selection_outcome_unknown"
            ) from None
        except RemoteClientSelectionConflict:
            raise RemoteToolClientOptionsConflict(
                "remote_client_selection_revision_conflict"
            ) from None
        except RemoteToolClientOptionsUnavailable, RemoteToolClientSelectionOutcomeUnknown:
            raise
        except Exception:
            raise RemoteToolClientOptionsUnavailable(
                "remote_client_selection_unavailable"
            ) from None

    @staticmethod
    def _selection_intent(action, origin, payload):
        command_scope = CommandIdempotencyScope(
            command_name=_SELECTION_COMMAND_PREFIX + action,
            command_origin=origin,
            authority_scope="local_operator",
            profile_namespace="agent_tools.remote_client_selection",
        )
        return command_scope, command_idempotency_request_digest(
            scope=command_scope, payload=payload
        )

    def _completed_selection(self, action, origin, key, payload):
        scope, digest = self._selection_intent(action, origin, payload)
        with closing(connect_readonly_database(database_path(self._home))) as database:
            record = SQLiteCommandIdempotencyRegistry(database).get(
                scope=scope, idempotency_key=key
            )
        if record is None:
            return None
        if record.request_digest != digest:
            raise RemoteToolClientOptionsConflict("remote_client_selection_idempotency_conflict")
        if record.state is not CommandIdempotencyRecordState.COMPLETED:
            raise RemoteToolClientSelectionOutcomeUnknown("remote_client_selection_outcome_unknown")
        selected = self.read_selection(
            source_id=payload["source_id"], connection_id=payload["connection_id"]
        )
        if selected is None:
            raise RemoteToolClientSelectionOutcomeUnknown("remote_client_selection_outcome_unknown")
        return RemoteClientSelectionMutation(selected, True)

    def _mutate_selection(self, action, origin, key, payload):
        identity = remote_client_selection_id(
            connection_id=payload["connection_id"], source_id=payload["source_id"]
        )
        command_scope, digest = self._selection_intent(action, origin, payload)
        now = datetime.now(UTC)
        timestamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        with closing(connect_existing_database(database_path(self._home))) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRemoteClientSelectionStore(database, transactions=transactions)
            commands = SQLiteCommandIdempotencyRegistry(database)
            with transactions.transaction() as scope:
                reservation = commands.reserve(
                    scope=command_scope,
                    idempotency_key=key,
                    request_digest=digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now=timestamp,
                    expires_at=(now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                )
                current = store.get(identity)
                if reservation.state is CommandIdempotencyReservationState.DUPLICATE_COMPLETED:
                    if current is None:
                        raise ValueError
                    return RemoteClientSelectionMutation(current, True)
                if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                    raise RemoteToolClientOptionsConflict(
                        "remote_client_selection_idempotency_conflict"
                    )
                if (0 if current is None else current.payload["revision"]) != payload[
                    "expected_revision"
                ]:
                    raise RemoteToolClientOptionsConflict(
                        "remote_client_selection_revision_conflict"
                    )
                if action == "select":
                    replacement = self._save_selection(store, scope, current, payload, identity)
                else:
                    if current is None or current.payload["state"] != "selected":
                        raise RemoteToolClientOptionsConflict(
                            "remote_client_selection_revision_conflict"
                        )
                    replacement = SavedRemoteClientSelection(
                        dict(
                            current.payload,
                            state="cleared",
                            revision=current.payload["revision"] + 1,
                        )
                    )
                    store.compare_and_set(scope=scope, expected=current, replacement=replacement)
                commands.complete(
                    expected_reservation=reservation.record,
                    scope=command_scope,
                    idempotency_key=key,
                    selected_provider_id=None,
                    invocation_id=None,
                    trace_event_id=None,
                    trace_event_sequence=None,
                    now=timestamp,
                )
        return RemoteClientSelectionMutation(replacement, False)

    def _save_selection(self, store, scope, current, payload, identity):
        query = {
            key: payload[key]
            for key in (
                "source_id",
                "connection_id",
                "remote_client_options_snapshot_id",
                "option_id",
            )
        }
        selected = self.resolve(**query)
        replacement = SavedRemoteClientSelection(
            {
                "schema_id": REMOTE_CLIENT_SELECTION_SCHEMA_ID,
                "schema_version": 1,
                "selection_id": identity,
                "revision": payload["expected_revision"] + 1,
                "state": "selected",
                "source_binding": selected.source_binding.payload,
                "client_binding": selected.client_binding.payload,
                "connection_id": selected.connection_id,
                "connection_revision": selected.connection_revision,
                "connection_event_id": store.connection_event_id(selected.connection_revision),
                "connection_binding_digest": selected.connection_binding_digest,
                "endpoint_projection_digest": selected.endpoint_projection.digest,
                "remote_client_options_snapshot_id": selected.remote_client_options_snapshot_id,
                "option_id": selected.option_id,
            }
        )
        store.compare_and_set(scope=scope, expected=current, replacement=replacement)
        if self.resolve(**query) is not selected:
            raise RemoteToolClientOptionsConflict("remote_client_options_stale")
        return replacement

    def _require_saved_selection(self, selected):
        if type(selected) is not RemoteToolClientSelection:
            raise RemoteToolClientOptionsConflict("remote_client_selection_conflict")
        record = self.read_selection(
            source_id=selected.source_binding.payload["source_id"],
            connection_id=selected.connection_id,
        )
        expected = {
            "source_binding": selected.source_binding.payload,
            "client_binding": selected.client_binding.payload,
            "connection_id": selected.connection_id,
            "connection_revision": selected.connection_revision,
            "connection_binding_digest": selected.connection_binding_digest,
            "endpoint_projection_digest": selected.endpoint_projection.digest,
            "state": "selected",
        }
        if record is None or any(record.payload[name] != value for name, value in expected.items()):
            raise RemoteToolClientOptionsConflict("remote_client_selection_required")
        return record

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
