"""Explicit catalog discovery through an exact registered client and host journal.

This lane admits public and explicitly accepted static-Bearer sources. A grant,
a context, and a complete catalog observation have separate lifetimes. Only bounded catalog contents
remain in this mounted owner; durable facts never revive private custody.
"""

from __future__ import annotations

import time
import uuid
from contextlib import closing, nullcontext
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from threading import Event, RLock

from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_published_runtime_sources,
)
from branespace.app.services.governance.authorizations.lifecycle.readiness import (
    _resolve_saved_catalog_snapshot,
)
from branespace.app.services.governance.connections.catalog.authority import (
    CATALOG_CALLER,
    CATALOG_CAPABILITY,
    RemoteCatalogAuthority,
)
from branespace.app.services.governance.connections.catalog.context import _CatalogContext
from branespace.app.services.governance.connections.catalog.runtime_observation import (
    _CatalogRuntimeObservation,
)
from branespace.app.services.governance.connections.network.policy import (
    CatalogNetworkPolicy,
    RemoteNetworkPolicyUnavailable,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    CatalogObservationChanged,
    SQLiteCatalogOperationStore,
)
from branespace.data_layer.sqlite.governance.connections.remote_client_selections import (
    SQLiteRemoteClientSelectionStore,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
)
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
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.kernel.domain.tools.agent.values.json_values import bounded_text
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.remote.catalog import (
    McpCatalogReadRequest,
    McpCatalogReadResponse,
)
from branespace.kernel.domain.tools.remote.client_selections import remote_client_selection_id
from branespace.kernel.domain.tools.remote.operations import (
    CATALOG_OPERATION_SCHEMA_ID,
    CatalogOperationRecord,
)
from branespace.kernel.services.commands import CommandPolicy

_COMMAND = "kernel.agent_tools.catalog.discover"
_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
    )
)
_MAX_OBSERVATIONS = 16


class RemoteCatalogDiscoveryUnavailable(RuntimeError):
    """A fixed diagnostic. No provider text, endpoint, or credentials are echoed."""


class RemoteCatalogObservationChanged(RemoteCatalogDiscoveryUnavailable):
    """Saved tools need review after their catalog or saved client selection changed."""


class RemoteCatalogDiscoveryConflict(RemoteCatalogDiscoveryUnavailable):
    """The command key or exact reviewed choice/grant changed."""


class RemoteCatalogDiscoveryOutcomeUnknown(RemoteCatalogDiscoveryUnavailable):
    """Only metadata inspection may follow an unconfirmed command completion."""


class _DuplicateCommand(Exception):
    pass


@dataclass(frozen=True, slots=True, repr=False)
class _DiscoveryCommand:
    scope: CommandIdempotencyScope
    key: str
    digest: str
    source_id: str
    connection_id: str
    selection_revision: int
    grant_revision: int


@dataclass(frozen=True, slots=True)
class CatalogDiscoveryResult:
    operation_id: str
    status: str
    dispatch_status: str
    diagnostic_code: str | None
    response: McpCatalogReadResponse | None = field(default=None, repr=False)
    expires_at_epoch_ms: int | None = None
    duplicate: bool = False
    accepted_count: int | None = None
    rejected_count: int | None = None


@dataclass(frozen=True, slots=True, repr=False)
class _Observation:
    result: CatalogDiscoveryResult
    requirement: object
    route: object
    journal: object
    cutoff_ns: int


@dataclass(frozen=True, slots=True, repr=False)
class _SavedBindingObservation:
    """Current lineage metadata only; no recovered catalog or dispatch custody."""

    selection: object
    generation: object
    recipient: object
    authority: object
    journal: object
    readiness_revision: int
    cutoff_ns: int
    expires_at_epoch_ms: int


class RemoteCatalogDiscovery:
    """One active discovery and at most sixteen live observations per owner.

    The selected gateway runs in the existing cooperative plugin trust model.
    Deadlines reject late admission; they do not terminate arbitrary Python.
    Closing the owner revokes contexts immediately and clears catalog custody.
    """

    def __init__(self, *, authority: RemoteCatalogAuthority, vault=None):
        if type(authority) is not RemoteCatalogAuthority:
            raise RemoteCatalogDiscoveryUnavailable("remote_catalog_authority_unavailable")
        self._authority, self._mounted = authority, authority._mounted
        self._path = database_path(authority._home)
        self._network = CatalogNetworkPolicy()
        self._closed, self._lock = Event(), RLock()
        self._busy, self._live = False, None
        self._observations: dict[str, _Observation] = {}
        self._vault = vault

    def discover_command(
        self,
        *,
        authority_requirement_id,
        source_id,
        connection_id,
        expected_selection_revision,
        expected_grant_revision,
        idempotency_key,
        command_origin,
    ):
        _admit(command_origin)
        try:
            validate_idempotency_key(idempotency_key)
            require_correlation_id(authority_requirement_id)
            bounded_text(source_id, 255, minimum=1)
            validate_connection_id(connection_id)
            for revision in (expected_selection_revision, expected_grant_revision):
                if type(revision) is not int or not 1 <= revision < 2**63:
                    raise ValueError
            scope = CommandIdempotencyScope(
                command_name=_COMMAND,
                command_origin=command_origin,
                authority_scope="local_operator",
                profile_namespace="agent_tools.catalog_discovery",
            )
            payload = dict(
                authority_requirement_id=authority_requirement_id,
                source_id=source_id,
                connection_id=connection_id,
                expected_selection_revision=expected_selection_revision,
                expected_grant_revision=expected_grant_revision,
            )
            command = _DiscoveryCommand(
                scope,
                idempotency_key,
                command_idempotency_request_digest(scope=scope, payload=payload),
                source_id,
                connection_id,
                expected_selection_revision,
                expected_grant_revision,
            )
            duplicate = self._duplicate(command)
            if duplicate is not None:
                return duplicate
            result = self.discover(
                authority_requirement_id=authority_requirement_id,
                command_origin=command_origin,
                _command=command,
            )
            if result.duplicate or result.status not in ("observed", "rejected"):
                return result
            return self._complete_command(command, result)
        except RemoteCatalogDiscoveryUnavailable:
            raise
        except Exception:
            raise RemoteCatalogDiscoveryUnavailable("remote_catalog_command_unavailable") from None

    def discover(self, *, authority_requirement_id: str, command_origin: str | None, _command=None):
        """One-off CLI execution, or the already validated idempotent HTTP command."""
        _admit(command_origin)
        if (command_origin == LOCAL_HTTP_COMMAND_ORIGIN and _command is None) or (
            _command is not None
            and (
                type(_command) is not _DiscoveryCommand
                or _command.scope.command_origin != command_origin
            )
        ):
            raise RemoteCatalogDiscoveryUnavailable("remote_catalog_command_key_required")
        with self._lock:
            self._expire()
            if self._busy or len(self._observations) >= _MAX_OBSERVATIONS:
                raise RemoteCatalogDiscoveryUnavailable("remote_catalog_discovery_capacity")
            self._busy = True
        try:
            with self._mounted.open_operation_scope() as scope:
                return scope._run_while_active(
                    lambda: self._discover(
                        authority_requirement_id,
                        command_origin,
                        scope,
                        _command,
                    )
                )
        except RemoteCatalogDiscoveryUnavailable:
            raise
        except Exception:
            raise RemoteCatalogDiscoveryUnavailable(
                "remote_catalog_discovery_unavailable"
            ) from None
        finally:
            with self._lock:
                if self._live is not None:
                    self._live._close()
                self._live, self._busy = None, False

    def _discover(self, identity, origin, scope, command=None):
        if command is None:
            return self._discover_with_observation(identity, origin, scope, command, None)
        with closing(
            _CatalogRuntimeObservation(
                home=self._authority._home, roots=self._authority._roots, mounted=self._mounted
            )
        ) as observation:
            return self._discover_with_observation(identity, origin, scope, command, observation)

    def _discover_with_observation(self, identity, origin, scope, command, observation):
        # Selecting and admitting the exact canonical grant precedes all DNS.
        with self._authority._lock:
            requirement = self._authority._require(identity)
            self._authority._require_current(
                requirement, maintenance=True, _runtime_observation=observation
            )
            route = self._route(requirement)
            with closing(connect_readonly_database(self._path)) as database:
                grant, revision = SQLiteScopedPermissionGrantStore(
                    database
                ).get_current_with_event_revision(**asdict(requirement.grant))
                self._authority._require_record(requirement, grant)
                if grant is None or grant.status != ScopedPermissionGrantStatus.ACTIVE:
                    raise RemoteCatalogDiscoveryUnavailable("remote_catalog_authorization_required")
                if command is not None and (
                    requirement.authority.payload["remote_source_id"],
                    requirement.selection.connection_id,
                    requirement.saved_selection.payload["revision"],
                    revision,
                ) != (
                    command.source_id,
                    command.connection_id,
                    command.selection_revision,
                    command.grant_revision,
                ):
                    raise RemoteCatalogDiscoveryConflict("remote_catalog_review_conflict")
            refresh_deadline = time.time_ns() // 1_000_000 + 60_000
        if requirement.authority.payload["authorization_binding_digest"] is not None:
            from branespace.app.services.governance.authorizations.lifecycle.refresh import (
                refresh_oauth_authorization,
            )
            from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
                POINTER_SCHEMA_ID,
            )
            from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
                value_digest,
            )

            oauth = self._authority._oauth(requirement.selection, maintenance=True)
            if oauth.snapshot.lifecycle.state == "refreshing" or (
                oauth.metadata.payload["refresh_available"]
                and oauth.metadata.payload["expires_at_epoch_ms"] <= refresh_deadline + 60_000
            ):
                refresh_oauth_authorization(
                    home=self._authority._home,
                    plugin_source_roots=self._authority._roots,
                    mounted_runtime=self._mounted,
                    connection_id=requirement.selection.connection_id,
                    expected_pointer_digest=value_digest(POINTER_SCHEMA_ID, oauth.snapshot.pointer),
                    operation_deadline_epoch_ms=refresh_deadline,
                )
        with self._authority._lock:
            self._authority._require_current(requirement, _runtime_observation=observation)
            # Refresh is its own bounded credential mutation. Issue the catalog
            # operation only after it settles and its authority revalidates;
            # never spend or extend an already-issued catalog deadline on refresh.
            issued, cutoff = time.time_ns() // 1_000_000, time.monotonic_ns() + 60_000_000_000
            operation_fields = {
                "schema_id": CATALOG_OPERATION_SCHEMA_ID,
                "schema_version": 1,
                "operation_id": str(uuid.uuid4()),
                "authority_scope": requirement.authority.payload,
                "risk_class": requirement.grant.risk_class.value,
                "connection_id": requirement.selection.connection_id,
                "connection_revision": requirement.selection.connection_revision,
                "grant_event_revision": revision,
                "request_commitment_digest": McpCatalogReadRequest({"schema_version": 1}).digest,
                "issued_at_epoch_ms": issued,
                "deadline_epoch_ms": issued + 60_000,
                "nonce": str(uuid.uuid4()),
            }
            fences = (
                dict.fromkeys(
                    (
                        "credential_revision",
                        "access_token_release_seal_digest",
                        "credential_use_fence_digest",
                    )
                )
                if requirement.authority.payload["authorization_binding_digest"] is None
                else self._authority._oauth(requirement.selection).fences(
                    operation_fields, "catalog"
                )
            )
            record = CatalogOperationRecord(operation_fields | {"credential_fences": fences})
        operation_id = record.payload["operation_id"]
        context = None
        diagnostic = "provider_unavailable"
        try:
            if command is None:
                self._write("reserve", record=record)
            else:
                with self._authority._lock:
                    self._write(
                        "reserve",
                        record=record,
                        command=command,
                        requirement=requirement,
                        runtime_observation=observation,
                    )
            if observation is not None:
                observation.close()
            pin = self._network.prepare(
                requirement.selection.endpoint_projection, deadline_ns=cutoff
            )
            context = _CatalogContext(self, requirement, scope, route, record, pin, cutoff)
            with self._lock:
                if self._closed.is_set():
                    raise ValueError
                self._live = context
            self._require_current(context)
            request = self._envelope(record, route, origin)
            returned = route._handler_callable(request, context)
            diagnostic = "catalog_invalid"
            admission = context._admit_normalized(
                returned.data
                if type(returned) is CapabilityInvocationResponseEnvelope
                else returned.payload
                if type(returned) is McpCatalogReadResponse
                else returned
            )
            response = self._response(request, returned)
            if response.payload["status"] != "succeeded":
                diagnostic = response.payload["failure_code"]
                raise ValueError
            if not context._acknowledged:
                raise ValueError
            context._require_live()
            self._network.require_current(pin, deadline_ns=context._cutoff)
            self._require_current(context)
            observed = self._write(
                "observe",
                expected=self._read(operation_id),
                response=response,
                observed_at_epoch_ms=time.time_ns() // 1_000_000,
                response_admission_digest=admission,
                context=context,
            )
            context._require_live()
            result = CatalogDiscoveryResult(
                operation_id,
                "observed",
                "started",
                None,
                response,
                observed.terminal_fact["expires_at_epoch_ms"],
                accepted_count=observed.terminal_fact["accepted_count"],
                rejected_count=observed.terminal_fact["rejected_count"],
            )
            observation = _Observation(
                result,
                requirement,
                route,
                observed,
                min(
                    time.monotonic_ns() + 300_000_000_000,
                    time.monotonic_ns()
                    + max(0, result.expires_at_epoch_ms - time.time_ns() // 1_000_000) * 1_000_000,
                ),
            )
            with self._lock:
                if self._closed.is_set():
                    raise ValueError
                self._observations[operation_id] = observation
            return result
        except _DuplicateCommand:
            duplicate = self._duplicate(command)
            if duplicate is None:
                raise RemoteCatalogDiscoveryOutcomeUnknown(
                    "remote_catalog_command_outcome_unknown"
                ) from None
            return duplicate
        except RemoteCatalogDiscoveryConflict:
            raise
        except Exception as exc:
            if isinstance(exc, RemoteNetworkPolicyUnavailable):
                diagnostic = "endpoint_rejected"
            if context is not None and context._reflection_blocked:
                diagnostic = "credential_reflection_blocked"
                if context._reflection_fence_unconfirmed:
                    return CatalogDiscoveryResult(
                        operation_id, "unavailable", "unknown", diagnostic
                    )
            if context is not None:
                # A terminal ordinary rejection releases credential use. End
                # host custody first; a failed journal write retains the fence.
                context._close()
            return self._failed(operation_id, diagnostic)
        finally:
            if context is not None:
                context._close()

    def _mark(self, context):
        context._require_live()
        self._network.require_current(context._pin, deadline_ns=context._cutoff)
        self._require_current(context)
        self._write(
            "mark_dispatch_started",
            expected=self._read(context._record.payload["operation_id"]),
            dispatched_at_epoch_ms=time.time_ns() // 1_000_000,
            context=context,
        )
        context._require_live()
        # A lost commit acknowledgement does not reach this point. Neither
        # clock movement nor delivery delay can enlarge the prepared cutoff.
        now = time.monotonic_ns()
        remaining = context._record.payload["deadline_epoch_ms"] - time.time_ns() // 1_000_000
        cutoff = min(context._cutoff, now + remaining * 1_000_000, now + 60_000_000_000)
        if not now < cutoff < 2**63:
            raise ValueError
        return cutoff

    def _require_current(self, context):
        context._require_live()
        with self._authority._lock:
            self._authority._require_operation_current(context._requirement)
        _revalidate_exact_provider_runtime_route(
            runtime_snapshot=context._requirement.generation,
            seal=context._route,
        )
        context._require_live()

    def _write(
        self,
        method,
        *,
        context=None,
        command=None,
        requirement=None,
        runtime_observation=None,
        **fields,
    ):
        with closing(connect_existing_database(self._path)) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteCatalogOperationStore(database, transactions=transactions)
            with transactions.transaction() as scope:
                if command is not None:
                    if method != "reserve" or requirement is None:
                        raise ValueError
                    self._authority._require_current(
                        requirement, _runtime_observation=runtime_observation
                    )
                    self._reserve_command(database, command, fields["record"])
                if context is not None:
                    self._require_current(context)
                    if fields["expected"].record != context._record:
                        raise ValueError
                result = getattr(store, method)(scope=scope, **fields)
                if command is not None:
                    self._authority._require_current(
                        requirement, _runtime_observation=runtime_observation
                    )
                if context is not None:
                    context._require_live()
            # Separate post-commit readback; an in-transaction projection read
            # alone is not an acknowledged durable dispatch or publication.
            if self._read(result.record.payload["operation_id"]) != result:
                raise ValueError
            return result

    def _duplicate(self, command):
        with closing(connect_readonly_database(self._path)) as database:
            entry = SQLiteCommandIdempotencyRegistry(database).get(
                scope=command.scope, idempotency_key=command.key
            )
        if entry is None:
            return None
        if entry.request_digest != command.digest:
            raise RemoteCatalogDiscoveryConflict("remote_catalog_idempotency_conflict")
        # Registry state suppresses replay; canonical operation facts describe outcome.
        current = self._read(entry.invocation_id)
        if current is None or (
            current.record.payload["authority_scope"]["remote_source_id"],
            current.record.payload["connection_id"],
            current.record.payload["grant_event_revision"],
            current.record.payload["authority_scope"]["provider"]["provider_id"],
        ) != (
            command.source_id,
            command.connection_id,
            command.grant_revision,
            entry.selected_provider_id,
        ):
            raise RemoteCatalogDiscoveryOutcomeUnknown("remote_catalog_command_outcome_unknown")
        return replace(self.inspect_operation(operation_id=entry.invocation_id), duplicate=True)

    @staticmethod
    def _reserve_command(database, command, record):
        now = datetime.now(UTC)
        result = SQLiteCommandIdempotencyRegistry(database).reserve(
            scope=command.scope,
            idempotency_key=command.key,
            request_digest=command.digest,
            selected_provider_id=record.payload["authority_scope"]["provider"]["provider_id"],
            invocation_id=record.payload["operation_id"],
            now=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            expires_at=(now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        if result.state is CommandIdempotencyReservationState.CONFLICT:
            raise RemoteCatalogDiscoveryConflict("remote_catalog_idempotency_conflict")
        if result.state is not CommandIdempotencyReservationState.RESERVED:
            raise _DuplicateCommand

    def _complete_command(self, command, result):
        try:
            with closing(connect_existing_database(self._path)) as database:
                transactions = SQLiteUnitOfWork(database)
                commands = SQLiteCommandIdempotencyRegistry(database)
                with transactions.transaction():
                    entry = commands.get(scope=command.scope, idempotency_key=command.key)
                    current = SQLiteCatalogOperationStore(database, transactions=transactions).get(
                        result.operation_id
                    )
                    if (
                        entry is None
                        or entry.request_digest != command.digest
                        or entry.invocation_id != result.operation_id
                        or entry.state is not CommandIdempotencyRecordState.IN_PROGRESS
                        or current is None
                        or current.state != result.status
                    ):
                        raise ValueError
                    completed = commands.complete(
                        expected_reservation=entry,
                        scope=command.scope,
                        idempotency_key=command.key,
                        selected_provider_id=entry.selected_provider_id,
                        invocation_id=entry.invocation_id,
                        trace_event_id=None,
                        trace_event_sequence=None,
                        now=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    )
            with closing(connect_readonly_database(self._path)) as database:
                after = SQLiteCommandIdempotencyRegistry(database).get(
                    scope=command.scope, idempotency_key=command.key
                )
            if after != completed:
                raise ValueError
            return result
        except Exception:
            with self._lock:
                self._observations.pop(result.operation_id, None)
            raise RemoteCatalogDiscoveryOutcomeUnknown(
                "remote_catalog_command_outcome_unknown"
            ) from None

    def _read(self, identity):
        with closing(connect_readonly_database(self._path)) as database:
            return SQLiteCatalogOperationStore(
                database,
                transactions=SQLiteUnitOfWork(database),
            ).get(identity)

    def _failed(self, operation_id, diagnostic):
        # Never reconstruct dispatch state from a possibly stale local value.
        try:
            current = self._read(operation_id)
            if current is None:
                return CatalogDiscoveryResult(
                    operation_id, "unavailable", "not_started", diagnostic
                )
            if current.state in ("reserved", "dispatch_started"):
                current = self._write("reject", expected=current, diagnostic_code=diagnostic)
            # A failed publication acknowledgement with an observed journal
            # still releases no contents. Explicit discovery is needed again.
            return CatalogDiscoveryResult(
                operation_id,
                "rejected" if current.state == "rejected" else "unavailable",
                "started" if current.dispatched else "not_started",
                diagnostic,
            )
        except Exception:
            return CatalogDiscoveryResult(operation_id, "unavailable", "unknown", diagnostic)

    def observation(self, *, operation_id: str, maintenance=False):
        """Read admitted transient contents; perform no network work or new grants."""
        try:
            require_correlation_id(operation_id)
            with self._lock:
                self._expire()
                item = self._observations[operation_id]
            with self._mounted.open_operation_scope() as scope:

                def read():
                    with self._authority._lock:
                        self._authority._require_operation_current(
                            item.requirement, maintenance=maintenance
                        )
                    _revalidate_exact_provider_runtime_route(
                        runtime_snapshot=item.requirement.generation,
                        seal=item.route,
                    )
                    with closing(connect_readonly_database(self._path)) as database:
                        SQLiteCatalogOperationStore(
                            database,
                            transactions=SQLiteUnitOfWork(database),
                        ).require_observation_current(item.journal)
                    with self._lock:
                        self._expire()
                        if self._observations.get(operation_id) is not item:
                            raise ValueError
                    return item.result

                return scope._run_while_active(read)
        except Exception:
            with self._lock:
                if type(operation_id) is str:
                    self._observations.pop(operation_id, None)
            raise RemoteCatalogDiscoveryUnavailable(
                "remote_catalog_observation_unavailable"
            ) from None

    def _binding_observation(self, operation_id, *, maintenance=False):
        """Private metadata join for explicit Profile options; no new authority."""
        result = self.observation(operation_id=operation_id, maintenance=maintenance)
        with self._lock:
            self._expire()
            item = self._observations[operation_id]
            if item.result is not result:
                raise ValueError
        with closing(connect_readonly_database(self._path)) as database:
            revision = SQLiteCatalogOperationStore(
                database,
                transactions=SQLiteUnitOfWork(database),
            ).require_observation_current(item.journal)
        return item, revision

    def _saved_binding_observation_at(
        self, revision, snapshot_id, *, maintenance=False, readiness_revision=None
    ):
        """Validate a saved Profile's lineage without recovering discovery contents."""
        try:
            if self._closed.is_set() or self._authority._closed:
                raise ValueError
            with self._mounted.open_operation_scope() as scope:

                def read():
                    # Anchor before materialization: a backward wall-clock jump
                    # must not extend the final witness's monotonic lifetime.
                    anchor_ms, anchor_ns = time.time_ns() // 1_000_000, time.monotonic_ns()
                    with closing(connect_readonly_database(self._path)) as database:
                        preliminary = SQLiteCatalogOperationStore(
                            database, transactions=SQLiteUnitOfWork(database)
                        ).historical_observation_at(revision)
                    # Historical coordinates supply no currentness. Finish all
                    # runtime materialization before the final fresh read.
                    record = preliminary.record.payload
                    options = self._authority._options
                    saved = options.read_selection(
                        source_id=record["authority_scope"]["remote_source_id"],
                        connection_id=record["connection_id"],
                    )
                    if saved is None:
                        raise ValueError
                    if saved.payload["remote_client_options_snapshot_id"] != snapshot_id:
                        raise RemoteCatalogObservationChanged("profile_tools_changed")
                    _, choices, generation, _ = options._capture(
                        snapshot_id,
                        record["authority_scope"]["remote_source_id"],
                        record["connection_id"],
                    )
                    selected = next(
                        item for item in choices if item.option_id == saved.payload["option_id"]
                    )
                    if (
                        options._require_saved_selection(selected) != saved
                        or selected.connection_revision != record["connection_revision"]
                    ):
                        raise ValueError
                    oauth = (
                        selected.endpoint_projection.payload["authentication_class"]
                        == "oauth_bearer"
                    )
                    if oauth:
                        participants = self._authority._prepare_catalog_participants(
                            selected, generation
                        )
                        source_fence = _borrow_published_runtime_sources(
                            home=self._authority._home,
                            plugin_source_roots=self._authority._roots,
                            mounted_runtime=self._mounted,
                            runtime=generation,
                        )
                    else:
                        source_fence = nullcontext(None)
                        authority, grant, recipient = self._authority._derive_authority(
                            selected, generation, admission=False, maintenance=maintenance
                        )
                    with (
                        source_fence as source_inputs,
                        closing(connect_readonly_database(self._path)) as database,
                    ):
                        transactions = SQLiteUnitOfWork(database)
                        with sqlite_read_snapshot(database):
                            if oauth:
                                journal, current_revision, readiness, resource = (
                                    _resolve_saved_catalog_snapshot(
                                        database=database,
                                        transactions=transactions,
                                        home=self._authority._home,
                                        roots=self._authority._roots,
                                        mounted=self._mounted,
                                        selection=selected,
                                        revision=revision,
                                        readiness_revision=readiness_revision,
                                        maintenance=maintenance,
                                        source_inputs=source_inputs,
                                    )
                                )
                            else:
                                journal, current_revision, readiness, _ = (
                                    SQLiteCatalogOperationStore(
                                        database, transactions=transactions
                                    ).saved_observation_with_readiness_and_authorization(
                                        revision, readiness_revision=readiness_revision
                                    )
                                )
                            current_saved = SQLiteRemoteClientSelectionStore(
                                database, transactions=transactions
                            ).get(
                                remote_client_selection_id(
                                    source_id=record["authority_scope"]["remote_source_id"],
                                    connection_id=record["connection_id"],
                                )
                            )
                            if journal != preliminary or current_saved != saved:
                                raise ValueError
                            if oauth:
                                authority, grant, recipient = (
                                    self._authority._catalog_scope_from_participants(
                                        selected,
                                        generation,
                                        participants,
                                        oauth=resource,
                                        recipient=None,
                                    )
                                )
                            fact = readiness.terminal_fact
                            if (
                                authority.payload != record["authority_scope"]
                                or grant != journal.record.grant
                            ):
                                raise ValueError
                    # Successful snapshot and reader closure precede publication.
                    now = time.time_ns() // 1_000_000
                    cutoff = anchor_ns + (fact["expires_at_epoch_ms"] - anchor_ms) * 1_000_000
                    if (
                        not fact["observed_at_epoch_ms"] <= now < fact["expires_at_epoch_ms"]
                        or time.monotonic_ns() >= cutoff
                    ):
                        raise ValueError
                    return _SavedBindingObservation(
                        selected,
                        generation,
                        recipient,
                        authority,
                        journal,
                        current_revision,
                        cutoff,
                        fact["expires_at_epoch_ms"],
                    )

                return scope._run_while_active(read)
        except CatalogObservationChanged, RemoteCatalogObservationChanged:
            raise RemoteCatalogObservationChanged("profile_tools_changed") from None
        except Exception:
            raise RemoteCatalogDiscoveryUnavailable(
                "remote_catalog_observation_unavailable"
            ) from None

    def inspect_operation(self, *, operation_id: str, source_id=None, connection_id=None):
        """Durable metadata only, including prefixes interrupted by process loss."""
        try:
            current = self._read(operation_id)
            if current is None:
                raise ValueError
            if (source_id is not None or connection_id is not None) and (
                current.record.payload["authority_scope"]["remote_source_id"],
                current.record.payload["connection_id"],
            ) != (source_id, connection_id):
                raise ValueError
            return CatalogDiscoveryResult(
                operation_id,
                current.state,
                "started" if current.dispatched else "not_started",
                current.terminal_fact.get("diagnostic_code") if current.terminal_fact else None,
                expires_at_epoch_ms=(
                    current.terminal_fact.get("expires_at_epoch_ms")
                    if current.terminal_fact
                    else None
                ),
                accepted_count=(
                    current.terminal_fact["accepted_count"] if current.state == "observed" else None
                ),
                rejected_count=(
                    current.terminal_fact["rejected_count"] if current.state == "observed" else None
                ),
            )
        except Exception:
            raise RemoteCatalogDiscoveryUnavailable(
                "remote_catalog_operation_unavailable"
            ) from None

    def inspect_latest(self, *, source_id: str, connection_id: str):
        """Find durable state after response or page loss without live custody."""
        try:
            with closing(connect_readonly_database(self._path)) as database:
                current = SQLiteCatalogOperationStore(
                    database, transactions=SQLiteUnitOfWork(database)
                ).latest_for_source(source_id=source_id, connection_id=connection_id)
            if current is None:
                return None
            return self.inspect_operation(
                operation_id=current.record.payload["operation_id"],
                source_id=source_id,
                connection_id=connection_id,
            )
        except Exception:
            raise RemoteCatalogDiscoveryUnavailable(
                "remote_catalog_operation_unavailable"
            ) from None

    def _expire(self):
        if self._closed.is_set():
            raise RemoteCatalogDiscoveryUnavailable("remote_catalog_discovery_closed")
        for identity, item in tuple(self._observations.items()):
            if (
                time.monotonic_ns() >= item.cutoff_ns
                or time.time_ns() // 1_000_000 >= item.result.expires_at_epoch_ms
            ):
                del self._observations[identity]

    def close(self):
        self._closed.set()
        with self._lock:
            self._observations.clear()

    @staticmethod
    def _route(requirement):
        provider = requirement.authority.payload["provider"]
        descriptor = next(
            item
            for item in requirement.generation.active_capabilities.descriptors_for(
                CATALOG_CAPABILITY
            )
            if item.provider_id == provider["provider_id"]
        )
        return _seal_exact_provider_runtime_route(
            runtime_snapshot=requirement.generation,
            provider_id=provider["provider_id"],
            provider_plugin_id=provider["provider_plugin_id"],
            capability_name=CATALOG_CAPABILITY,
            risk_class=descriptor.risk_class,
            contract_steward_plugin_id=provider["contract_steward_plugin_id"],
            contract_id=provider["contract_id"],
            contract_digest=provider["contract_digest"],
            require_context=True,
        )

    @staticmethod
    def _envelope(record, route, origin):
        provider = route._provider
        return CapabilityInvocationRequestEnvelope(
            invocation_id=record.payload["operation_id"],
            command_name=_COMMAND,
            command_origin=origin,
            caller_plugin_id=CATALOG_CALLER,
            capability_name=CATALOG_CAPABILITY,
            requested_provider_id=provider.provider_id,
            selected_provider_id=provider.provider_id,
            selected_provider_plugin_id=provider.provider_plugin_id,
            selected_capability_name=CATALOG_CAPABILITY,
            selected_risk_class=provider.risk_class.value,
            payload={"schema_version": 1},
        )

    @staticmethod
    def _response(request, returned):
        if type(returned) is CapabilityInvocationResponseEnvelope:
            if (
                returned.invocation_id,
                returned.provider_id,
                returned.provider_plugin_id,
                returned.capability_name,
            ) != (
                request.invocation_id,
                request.selected_provider_id,
                request.selected_provider_plugin_id,
                request.selected_capability_name,
            ):
                raise ValueError
            returned = returned.data
        elif type(returned) is McpCatalogReadResponse:
            returned = returned.payload
        return McpCatalogReadResponse(returned)


def _admit(origin):
    try:
        _POLICY.require_allowed(CommandRequest(command_name=_COMMAND, origin=origin, actor_id=None))
    except Exception:
        raise RemoteCatalogDiscoveryUnavailable("remote_catalog_command_not_allowed") from None
