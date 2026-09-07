"""Explicit catalog discovery through an exact registered client and host journal.

This lane admits unauthenticated sources. A grant, a context, and a complete
catalog observation have separate lifetimes. Only bounded catalog contents
remain in this mounted owner; durable facts never revive private custody.
"""

from __future__ import annotations

import time
import uuid
from contextlib import closing
from dataclasses import asdict, dataclass, field
from threading import Event, RLock

from branespace.app.services.connections.remote_catalog_authority import (
    CATALOG_CALLER,
    CATALOG_CAPABILITY,
    RemoteCatalogAuthority,
)
from branespace.app.services.connections.remote_catalog_context import _CatalogContext
from branespace.app.services.connections.remote_network_policy import (
    CatalogNetworkPolicy,
    RemoteNetworkPolicyUnavailable,
)
from branespace.app.services.plugin_runtime.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.data_layer.sqlite.connections.remote_catalog import SQLiteCatalogOperationStore
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.permissions.scoped_store import SQLiteScopedPermissionGrantStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agent_tools.primitives import require_correlation_id
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.domain.remote_tools.catalog import (
    McpCatalogReadRequest,
    McpCatalogReadResponse,
)
from branespace.kernel.domain.remote_tools.operations import (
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


@dataclass(frozen=True, slots=True)
class CatalogDiscoveryResult:
    operation_id: str
    status: str
    dispatch_status: str
    diagnostic_code: str | None
    response: McpCatalogReadResponse | None = field(default=None, repr=False)
    expires_at_epoch_ms: int | None = None


@dataclass(frozen=True, slots=True, repr=False)
class _Observation:
    result: CatalogDiscoveryResult
    requirement: object
    route: object
    journal: object
    cutoff_ns: int


class RemoteCatalogDiscovery:
    """One active discovery and at most sixteen live observations per owner.

    The selected gateway runs in the existing cooperative plugin trust model.
    Deadlines reject late admission; they do not terminate arbitrary Python.
    Closing the owner revokes contexts immediately and clears catalog custody.
    """

    def __init__(self, *, authority: RemoteCatalogAuthority):
        if type(authority) is not RemoteCatalogAuthority:
            raise RemoteCatalogDiscoveryUnavailable("remote_catalog_authority_unavailable")
        self._authority, self._mounted = authority, authority._mounted
        self._path = database_path(authority._home)
        self._network = CatalogNetworkPolicy()
        self._closed, self._lock = Event(), RLock()
        self._busy, self._live = False, None
        self._observations: dict[str, _Observation] = {}

    def discover(self, *, authority_requirement_id: str, command_origin: str | None):
        try:
            _POLICY.require_allowed(
                CommandRequest(
                    command_name=_COMMAND,
                    origin=command_origin,
                    actor_id=None,
                )
            )
        except Exception:
            raise RemoteCatalogDiscoveryUnavailable("remote_catalog_command_not_allowed") from None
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

    def _discover(self, identity, origin, scope):
        # Selecting and admitting the exact canonical grant precedes all DNS.
        with self._authority._lock:
            requirement = self._authority._require(identity)
            self._authority._require_current(requirement)
            route = self._route(requirement)
            with closing(connect_readonly_database(self._path)) as database:
                grant, revision = SQLiteScopedPermissionGrantStore(
                    database
                ).get_current_with_event_revision(**asdict(requirement.grant))
                self._authority._require_record(requirement, grant)
                if grant is None or grant.status != ScopedPermissionGrantStatus.ACTIVE:
                    raise RemoteCatalogDiscoveryUnavailable("remote_catalog_authorization_required")
            issued, cutoff = time.time_ns() // 1_000_000, time.monotonic_ns() + 60_000_000_000
            record = CatalogOperationRecord(
                {
                    "schema_id": CATALOG_OPERATION_SCHEMA_ID,
                    "schema_version": 1,
                    "operation_id": str(uuid.uuid4()),
                    "authority_scope": requirement.authority.payload,
                    "risk_class": requirement.grant.risk_class.value,
                    "connection_id": requirement.selection.connection_id,
                    "connection_revision": requirement.selection.connection_revision,
                    "grant_event_revision": revision,
                    "request_commitment_digest": McpCatalogReadRequest(
                        {"schema_version": 1}
                    ).digest,
                    "issued_at_epoch_ms": issued,
                    "deadline_epoch_ms": issued + 60_000,
                    "nonce": str(uuid.uuid4()),
                    "credential_fences": dict.fromkeys(
                        (
                            "credential_revision",
                            "access_token_release_seal_digest",
                            "credential_use_fence_digest",
                        )
                    ),
                }
            )
        operation_id = record.payload["operation_id"]
        context = None
        diagnostic = "provider_unavailable"
        try:
            self._write("reserve", record=record)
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
                response_admission_digest=None,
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
        except Exception as exc:
            if isinstance(exc, RemoteNetworkPolicyUnavailable):
                diagnostic = "endpoint_rejected"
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

    def _write(self, method, *, context=None, **fields):
        with closing(connect_existing_database(self._path)) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteCatalogOperationStore(database, transactions=transactions)
            with transactions.transaction() as scope:
                if context is not None:
                    self._require_current(context)
                    if fields["expected"].record != context._record:
                        raise ValueError
                result = getattr(store, method)(scope=scope, **fields)
                if context is not None:
                    context._require_live()
            # Separate post-commit readback; an in-transaction projection read
            # alone is not an acknowledged durable dispatch or publication.
            if self._read(result.record.payload["operation_id"]) != result:
                raise ValueError
            return result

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

    def observation(self, *, operation_id: str):
        """Read admitted transient contents; perform no network work or new grants."""
        try:
            require_correlation_id(operation_id)
            with self._lock:
                self._expire()
                item = self._observations[operation_id]
            with self._mounted.open_operation_scope() as scope:

                def read():
                    with self._authority._lock:
                        self._authority._require_operation_current(item.requirement)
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

    def _binding_observation(self, operation_id):
        """Private metadata join for explicit Profile options; no new authority."""
        result = self.observation(operation_id=operation_id)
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

    def _binding_observation_at(self, revision):
        """Join a saved canonical revision to existing custody, without refresh."""
        with closing(connect_readonly_database(self._path)) as database:
            current = SQLiteCatalogOperationStore(
                database,
                transactions=SQLiteUnitOfWork(database),
            ).observation_at(revision)
        item, observed_revision = self._binding_observation(current.record.payload["operation_id"])
        if observed_revision != revision or item.journal != current:
            raise ValueError
        return item

    def inspect_operation(self, *, operation_id: str):
        """Durable metadata only, including prefixes interrupted by process loss."""
        try:
            current = self._read(operation_id)
            if current is None:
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
