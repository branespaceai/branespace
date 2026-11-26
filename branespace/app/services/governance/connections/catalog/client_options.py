"""Finite explicit source/client selection before catalog or tool authority."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import islice
from pathlib import Path
from types import FunctionType as _FunctionType

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.agents.tools.preparation.tools import (
    resolve_remote_tool_client,
    resolve_remote_tool_source,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    materialize_remote_sources,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_published_runtime_sources,
    _MountedRuntimeNamespaceChanged,
    _require_mounted_runtime_current,
)
from branespace.app.services.governance.connections.catalog.runtime_observation import (
    _catalog_read_session,
    _CatalogRuntimeObservation,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    resolve_activated_connection_type_in_session,
)
from branespace.app.services.governance.connections.lifecycle.storage import (
    connection_storage,
)
from branespace.bootstrap.home.paths import resolve_home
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
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.kernel.domain.tools.agent.declarations.facets import (
    REMOTE_PACKAGE_COORDINATES,
    AgentToolRemoteClientBinding,
    AgentToolRemoteEndpointProjection,
    AgentToolRemoteSourceBinding,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    bounded_text,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.remote.client_selections import (
    REMOTE_CLIENT_SELECTION_SCHEMA_ID,
    SavedRemoteClientSelection,
    remote_client_selection_id,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.ports.tools.remote_client_selections import RemoteClientSelectionConflict
from branespace.kernel.services.commands import CommandPolicy
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest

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


class RemoteToolClientSelectionRequired(RemoteToolClientOptionsConflict):
    """The saved source/client/connection choice needs explicit review and selection."""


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
        storage_provider=None,
    ) -> None:
        self._home = resolve_home(home)
        self._provider = connection_storage(storage_provider)
        self._roots = tuple(Path(root).resolve() for root in plugin_source_roots)
        self._mounted = mounted_runtime
        self._clock = monotonic
        self._lock = threading.RLock()
        self._snapshots: dict[str, _RemoteClientSnapshot] = {}
        self._published_declarations = None
        self._client_binding_metadata = (None, {})
        self._closed = False

    def issue(
        self, *, source_id: str, connection_id: str, _storage_session=None
    ) -> RemoteToolClientOptionsResult:
        with self._lock:
            self._expire()
            if len(self._snapshots) >= MAX_SNAPSHOTS:
                raise RemoteToolClientOptionsUnavailable("remote_client_options_capacity_reached")
            identity = str(uuid.uuid4())
            result, selections, generation, digest = self._capture(
                identity,
                source_id,
                connection_id,
                **(
                    {}
                    if _storage_session is None
                    else {"_storage_session": _storage_session, "_include_saved": True}
                ),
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
        _runtime_observation=None,
        _storage_session=None,
        _transaction_scope=None,
        _include_saved=False,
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
                    remote_client_options_snapshot_id,
                    source_id,
                    connection_id,
                    _runtime_observation=_runtime_observation,
                    _storage_session=_storage_session,
                    _transaction_scope=_transaction_scope,
                    **({"_include_saved": True} if _include_saved else {}),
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

    def read_selection(self, *, source_id: str, connection_id: str, _storage_session=None):
        """Inspect durable intent, including a cleared or currently stale choice."""
        try:
            identity = remote_client_selection_id(connection_id=connection_id, source_id=source_id)
            with (
                (
                    _catalog_read_session(self)
                    if _storage_session is None
                    else nullcontext(_storage_session)
                ) as storage,
            ):
                return storage.remote_client_selections.get(identity)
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
        with _catalog_read_session(self) as storage:
            record = storage.idempotency.get(scope=scope, idempotency_key=key)
            if record is None:
                return None
            if record.request_digest != digest:
                raise RemoteToolClientOptionsConflict(
                    "remote_client_selection_idempotency_conflict"
                )
            if record.state is not CommandIdempotencyRecordState.COMPLETED:
                raise RemoteToolClientSelectionOutcomeUnknown(
                    "remote_client_selection_outcome_unknown"
                )
            identity = remote_client_selection_id(
                source_id=payload["source_id"], connection_id=payload["connection_id"]
            )
            selected = storage.remote_client_selections.get(identity)
            if selected is None:
                raise RemoteToolClientSelectionOutcomeUnknown(
                    "remote_client_selection_outcome_unknown"
                )
            return RemoteClientSelectionMutation(selected, True)

    def _mutate_selection(self, action, origin, key, payload):
        identity = remote_client_selection_id(
            connection_id=payload["connection_id"], source_id=payload["source_id"]
        )
        command_scope, digest = self._selection_intent(action, origin, payload)
        now = datetime.now(UTC)
        timestamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        with _selection_writer(self._provider) as (storage, scope):
            store, commands = storage.remote_client_selections, storage.idempotency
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
                raise RemoteToolClientOptionsConflict("remote_client_selection_revision_conflict")
            if action == "select":
                replacement = self._save_selection(storage, scope, current, payload, identity)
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

    def _save_selection(self, storage, scope, current, payload, identity):
        store = storage.remote_client_selections
        query = {
            key: payload[key]
            for key in (
                "source_id",
                "connection_id",
                "remote_client_options_snapshot_id",
                "option_id",
            )
        }
        selected = self.resolve(**query, _storage_session=storage, _transaction_scope=scope)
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
        if (
            self.resolve(**query, _storage_session=storage, _transaction_scope=scope)
            is not selected
        ):
            raise RemoteToolClientOptionsConflict("remote_client_options_stale")
        return replacement

    def _require_saved_selection(self, selected, *, _storage_session=None):
        if type(selected) is not RemoteToolClientSelection:
            raise RemoteToolClientOptionsConflict("remote_client_selection_conflict")
        record = self.read_selection(
            source_id=selected.source_binding.payload["source_id"],
            connection_id=selected.connection_id,
            _storage_session=_storage_session,
        )
        return self._require_selection_record(selected, record)

    @staticmethod
    def _require_selection_record(selected, record):
        """Validate exact intent already read by the caller's observation."""
        if type(selected) is not RemoteToolClientSelection:
            raise RemoteToolClientOptionsConflict("remote_client_selection_conflict")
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
            raise RemoteToolClientSelectionRequired("remote_client_selection_required")
        return record

    def _revalidate_selection(
        self,
        selection,
        generation,
        *,
        _storage_session=None,
        _source_inputs=None,
        _transaction_scope=None,
        _prompt_observations=None,
        _catalog_grant=None,
    ):
        """Check sealed operation metadata without renewing its original selection token.

        The owning operation must separately retain its private identity and deadline.
        A fabricated or replayed selection passed here gains no authority.
        """
        with self._lock:
            self._expire()
            if type(selection) is not RemoteToolClientSelection:
                raise RemoteToolClientOptionsConflict("remote_client_selection_conflict")
            result = self._capture(
                selection.remote_client_options_snapshot_id,
                selection.source_binding.payload["source_id"],
                selection.connection_id,
                _storage_session=_storage_session,
                _source_inputs=_source_inputs,
                _transaction_scope=_transaction_scope,
                _selection_check=(selection, generation, _prompt_observations, _catalog_grant),
            )
            if result is not True:
                raise RemoteToolClientOptionsConflict("remote_client_selection_stale")

    def _deadline_for_selection(self, selection: RemoteToolClientSelection) -> float:
        """Host metadata only; never extend an explicitly selected snapshot's lifetime."""
        with self._lock:
            self._expire()
            snapshot = self._snapshots.get(selection.remote_client_options_snapshot_id)
            if snapshot is None or not any(item is selection for item in snapshot.selections):
                raise RemoteToolClientOptionsConflict("remote_client_selection_conflict")
            return snapshot.deadline

    def _capture(
        self,
        identity,
        source_id,
        connection_id,
        *,
        _runtime_observation=None,
        _storage_session=None,
        _source_inputs=None,
        _transaction_scope=None,
        _selection_check=None,
        _include_saved=False,
    ):
        try:
            validate_connection_id(connection_id)
            if type(self._mounted) is not MountedPluginRuntime:
                raise ValueError
            with self._mounted.open_operation_scope() as scope:
                return scope._run_while_active(
                    lambda: self._capture_active(
                        identity,
                        source_id,
                        connection_id,
                        _runtime_observation,
                        _storage_session,
                        _source_inputs,
                        _transaction_scope,
                        _selection_check,
                        **({"include_saved": True} if _include_saved else {}),
                    )
                )
        except Exception:
            raise RemoteToolClientOptionsUnavailable("remote_client_options_unavailable") from None

    def _capture_active(
        self,
        identity,
        source_id,
        connection_id,
        runtime_observation=None,
        storage_session=None,
        source_inputs=None,
        transaction_scope=None,
        selection_check=None,
        *,
        include_saved=False,
    ):
        if storage_session is None:
            observations = None if selection_check is None else selection_check[2]
            with (
                nullcontext() if observations is None else observations.decode_events(),
                _catalog_read_session(self) as storage,
            ):
                return self._capture_active(
                    identity,
                    source_id,
                    connection_id,
                    runtime_observation,
                    storage,
                    source_inputs,
                    selection_check=selection_check,
                    **({"include_saved": True} if include_saved else {}),
                )
        generation = self._mounted.loading_result_for_host(
            app_home=self._home, source_roots=self._roots
        )
        if generation is None:
            raise ValueError
        sources = (
            nullcontext(source_inputs)
            if source_inputs is not None
            else (
                _borrow_published_runtime_sources(
                    home=self._home,
                    plugin_source_roots=self._roots,
                    mounted_runtime=self._mounted,
                    runtime=generation,
                    storage_session=storage_session,
                    transaction_scope=transaction_scope,
                )
                if runtime_observation is None
                else nullcontext(None)
            )
        )
        with (
            sources as published_inputs,
            (
                _catalog_read_session(self)
                if storage_session is None
                else nullcontext(storage_session)
            ) as storage,
            (
                nullcontext()
                if selection_check is None or selection_check[2] is None
                else selection_check[2].bind_session(storage)
            ),
        ):
            metadata = generation._publication_metadata
            history = None if metadata is None else metadata.history
            storage.history.require_current(history)
            result = self._capture_inputs(
                identity,
                source_id,
                connection_id,
                generation,
                runtime_observation,
                published_inputs,
                storage,
                selection_check,
                **({"include_saved": True} if include_saved else {}),
            )
            storage.history.require_current(history)
            return result

    def _capture_inputs(
        self,
        identity,
        source_id,
        connection_id,
        generation,
        runtime_observation,
        published_inputs,
        storage,
        selection_check=None,
        *,
        include_saved=False,
    ):
        fresh = None
        if runtime_observation is not None:
            if type(runtime_observation) is not _CatalogRuntimeObservation:
                raise ValueError
            fresh = runtime_observation.fresh(
                home=self._home, roots=self._roots, mounted=self._mounted, generation=generation
            )
        discovery, activation_candidates = (
            (None, None) if published_inputs is None else published_inputs
        )
        if discovery is None:
            discovery = discover_source_plugins(self._roots)
        if discovery.errors or discovery.conflicts:
            raise ValueError
        manifests = {record.manifest.id: record.manifest for record in discovery.records}
        _require_remote_catalog_packages(manifests)
        store = getattr(storage, "catalog_operations", None)
        acquire = getattr(type(store), "acquire_client_selection", None)
        with_grant = getattr(type(store), "acquire_client_selection_for_grant", None)
        prepared = NotImplemented
        if (
            with_grant is not None
            and selection_check is not None
            and selection_check[3] is not None
        ):
            prepared = with_grant(store, source_id, connection_id, selection_check[3])
        if prepared is NotImplemented and acquire is not None:
            acquire(
                store,
                source_id,
                connection_id,
                include_saved=include_saved or selection_check is not None,
            )
        connection, connection_revision = storage.connections.get_active_with_event_revision(
            connection_id
        )
        try:
            require_correlation_id(source_id)
        except ValueError:
            custom_source = None
        else:
            custom_source = storage.remote_sources.get(source_id)
            if custom_source is None:
                raise ValueError
        declaration = self._connection_declaration(
            generation if published_inputs is not None else None,
            connection.connection_type_id,
            discovery,
            activation_candidates,
            storage,
        )

        def read():
            return self._materialize_inputs(
                identity,
                source_id,
                connection_id,
                connection,
                connection_revision,
                declaration,
                generation=generation,
                runtime_observation=runtime_observation,
                fresh=fresh,
                published_inputs=published_inputs,
                discovery=discovery,
                manifests=manifests,
                custom_source=custom_source,
            )

        if selection_check is None:
            return read()
        from .prompt_observation import checked_selection

        expected, selected_generation, observations, _ = selection_check
        return checked_selection(
            self,
            read,
            expected=expected,
            generation=selected_generation,
            storage=storage,
            observations=observations,
            published_inputs=published_inputs,
        )

    def _materialize_inputs(
        self,
        identity,
        source_id,
        connection_id,
        connection,
        connection_revision,
        declaration,
        *,
        generation,
        runtime_observation,
        fresh,
        published_inputs,
        discovery,
        manifests,
        custom_source,
    ):
        """Materialize captured inputs inside the caller's existing runtime custody."""
        mounted_source = resolve_remote_tool_source(
            generation,
            source_id=source_id,
            connection=connection,
            declaration=declaration,
            custom_source=custom_source,
        )
        if runtime_observation is None and published_inputs is None:
            fresh = self._independent_runtime_if_needed(
                generation, mounted_source, connection.connection_type_id, discovery
            )
        source = mounted_source
        if fresh is not None:
            source = resolve_remote_tool_source(
                fresh,
                source_id=source_id,
                connection=connection,
                declaration=declaration,
                custom_source=custom_source,
            )
            if source != mounted_source:
                raise ValueError
        observed = generation if fresh is None else fresh
        identifiers = sorted(
            islice(
                (
                    facet.payload["client_id"]
                    for owner in observed.function_tool_contributions
                    for facet in owner.remote_clients
                    if connection.connection_type_id in facet.payload["connection_type_ids"]
                ),
                MAX_OPTIONS + 1,
            )
        )
        if len(identifiers) > MAX_OPTIONS or len(set(identifiers)) != len(identifiers):
            raise ValueError
        selections, options = [], []
        with self._lock:
            if self._client_binding_metadata[0] is not observed:
                self._client_binding_metadata = (observed, {})
            binding_metadata = self._client_binding_metadata[1]
        for client_id in identifiers:
            with self._lock:
                client = resolve_remote_tool_client(
                    observed,
                    client_id=client_id,
                    connection_type_id=connection.connection_type_id,
                    _binding_metadata=binding_metadata,
                )
            if fresh is not None:
                mounted_client = resolve_remote_tool_client(
                    generation,
                    client_id=client_id,
                    connection_type_id=connection.connection_type_id,
                )
                if client.binding != mounted_client.binding:
                    raise ValueError
                if runtime_observation is not None:
                    runtime_observation.retain_client(fresh, client)
                    runtime_observation.retain_client(generation, mounted_client)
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

    def _published_inputs(self, generation, *, storage_session=None, transaction_scope=None):
        """Existing catalog-authority join, with its own later namespace fence."""
        with self._lock:
            self._expire()
            with _borrow_published_runtime_sources(
                home=self._home,
                plugin_source_roots=self._roots,
                mounted_runtime=self._mounted,
                runtime=generation,
                storage_session=storage_session,
                transaction_scope=transaction_scope,
            ) as inputs:
                return inputs

    def _connection_declaration(
        self, generation, connection_type_id, discovery, candidates, storage
    ):
        """Private declaration facts; every reuse is inside the strict release borrow."""
        with self._lock:
            self._expire()
            if generation is not None:
                publication = generation._publication_metadata
                if self._published_declarations is None:
                    self._published_declarations = (generation, publication, {})
                retained = self._published_declarations
                if retained[0] is not generation or retained[1] is not publication:
                    raise ValueError("remote_client_published_source_changed")
                if connection_type_id in retained[2]:
                    return retained[2][connection_type_id]
            declaration = resolve_activated_connection_type_in_session(
                self._home,
                self._roots,
                connection_type_id,
                _source_discovery=discovery,
                _activation_candidates=candidates,
                storage_session=storage,
            )
            if generation is not None:
                self._published_declarations[2][connection_type_id] = declaration
            return declaration

    def _independent_runtime_if_needed(self, generation, source, connection_type_id, discovery):
        """Observe the mounted catalog's inputs; retain full loading for namespace changes."""
        selected = tuple(
            dict.fromkeys(
                owner.plugin_id
                for owner in generation.function_tool_contributions
                if owner is source.owner
                or any(
                    connection_type_id in facet.payload["connection_type_ids"]
                    for facet in owner.remote_clients
                )
            )
        )
        if selected:
            try:
                current = _require_mounted_runtime_current(
                    home=self._home,
                    plugin_source_roots=self._roots,
                    mounted_runtime=self._mounted,
                    selected_plugin_ids=selected,
                    require_unchanged_activation_namespace=True,
                    _source_discovery=discovery,
                )
            except _MountedRuntimeNamespaceChanged:
                if generation._publication_metadata is not None:
                    # The published release cannot silently acquire a newly
                    # imported namespace during saved-catalog currentness.
                    raise
            else:
                if current is not generation:
                    raise ValueError
                if source.owner is not None:
                    owner = source.owner
                    record = next(
                        item for item in discovery.records if item.manifest.id == owner.plugin_id
                    )
                    manifest = record.manifest
                    digest = manifest_contract_digest(manifest)
                    if digest != owner.activated_manifest_digest:
                        raise ValueError
                    # Rejoin source fields, including OAuth declarations, to
                    # the independent captured release (or fresh legacy input).
                    # Canonical eligibility was checked above.
                    materialize_remote_sources(
                        ActivatedPluginManifest(
                            plugin_id=owner.plugin_id,
                            name=manifest.name,
                            version=manifest.version,
                            manifest_path=str(record.manifest_path),
                            manifest_digest=digest,
                            manifest=manifest,
                            runtime_artifact_revision=owner.runtime_artifact_revision,
                        ),
                        owner.remote_sources,
                    )
                return None
        # A changed/loose/failed runtime can introduce another compatible
        # client or a global provider collision. Keep the complete original
        # loader in those cases, including an empty custom-source catalog.
        return load_plugin_runtime_providers(
            home=self._home, plugin_source_roots=self._roots, storage_provider=self._provider
        )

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
            self._published_declarations = None
            self._client_binding_metadata = (None, {})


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


@contextmanager
def _selection_writer(provider):
    committed = False
    try:
        with provider.session() as storage:
            scope = None
            try:
                with storage.transaction() as scope:
                    yield storage, scope
            except Exception:
                if scope is not None:
                    try:
                        storage.require_rolled_back(scope)
                    except Exception:
                        raise RemoteToolClientSelectionOutcomeUnknown(
                            "remote_client_selection_outcome_unknown"
                        ) from None
                raise
            committed = True
    except Exception:
        if committed:
            raise RemoteToolClientSelectionOutcomeUnknown(
                "remote_client_selection_outcome_unknown"
            ) from None
        raise


_TRANSFER_DISPATCH = tuple(
    (name, descriptor)
    for name, descriptor in RemoteToolClientOptionsCatalog.__dict__.items()
    if isinstance(descriptor, (_FunctionType, staticmethod, classmethod, property))
)

_SELECTION_MATERIALIZERS = tuple(
    (name, getattr(RemoteToolClientOptionsCatalog, name))
    for name in (
        "_capture",
        "_capture_active",
        "_capture_inputs",
        "_materialize_inputs",
        "_connection_declaration",
    )
)
_SELECTION_READERS = tuple(
    (name, globals()[name])
    for name in (
        "resolve_remote_tool_source",
        "resolve_remote_tool_client",
        "_require_remote_catalog_packages",
    )
)
