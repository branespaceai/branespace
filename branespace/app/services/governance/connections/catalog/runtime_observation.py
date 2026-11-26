"""One catalog command's independent runtime comparison, never execution authority.

Registration runs once only while all inert inputs remain exactly unchanged.
Every use rereads canonical lifecycle/activation and actual staged bytes. This
owner closes before network preparation and never enters a saved snapshot.
"""

import logging
import time
from contextlib import contextmanager, suppress
from dataclasses import astuple, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from threading import get_ident

from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
)
from branespace.app.services.extensions.runtime.loading.health import (
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.governance.connections.catalog.recipient_review import (
    StaticRecipientCandidate,
)
from branespace.app.services.governance.connections.lifecycle.storage import (
    connection_read_session,
    connection_storage,
    has_connection_history,
)
from branespace.app.services.relevance.maintenance.diagnostics import failure_evidence
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.tools.agent.authority.scopes import McpAuthorityScope
from branespace.kernel.domain.tools.agent.declarations.facets import REMOTE_PACKAGE_COORDINATES
from branespace.kernel.domain.tools.remote.catalog import (
    MCP_CATALOG_FAILURE_CODES,
    McpCatalogReadResponse,
)
from branespace.kernel.domain.tools.remote.client_selections import SavedRemoteClientSelection
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.extensions.plugins.activation import (
    activation_statuses_from_events,
    manifest_contract_digest,
)

from .outcomes import (
    CATALOG_CALLER,
    CATALOG_CAPABILITY,
    CatalogDiscoveryResult,
    RemoteCatalogAuthorityConflict,
    RemoteCatalogAuthorityOutcomeUnknown,
    RemoteCatalogAuthorityUnavailable,
    RemoteCatalogCallerUnavailable,
    RemoteCatalogClientSelectionRequired,
    RemoteCatalogDiscoveryConflict,
    RemoteCatalogDiscoveryOutcomeUnknown,
    RemoteCatalogDiscoveryUnavailable,
    RemoteToolClientOptionsResult,
    RemoteToolClientSelection,
    RemoteToolClientSelectionOutcomeUnknown,
    RemoteToolClientSelectionRequired,
)


class _DuplicateCommand(Exception):
    """Reservation lost to the same command. Read its canonical outcome."""


def reserve_command(storage, command, record):
    now = datetime.now(UTC)
    result = storage.idempotency.reserve(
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

    return result.record


def finish_reservation(storage, entry, operation):
    if (
        entry.invocation_id != operation.record.payload["operation_id"]
        or entry.state is not CommandIdempotencyRecordState.IN_PROGRESS
        or operation.state not in ("observed", "rejected")
    ):
        raise ValueError("Catalog reservation changed.")
    return storage.idempotency.complete(
        expected_reservation=entry,
        scope=entry.scope,
        idempotency_key=entry.idempotency_key,
        selected_provider_id=entry.selected_provider_id,
        invocation_id=entry.invocation_id,
        trace_event_id=None,
        trace_event_sequence=None,
        now=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def acknowledge_terminal(owner, operation, receipt):
    try:
        with _catalog_read_session(owner) as storage:
            if (
                storage.catalog_operations.get(receipt.invocation_id) != operation
                or storage.idempotency.get(
                    scope=receipt.scope, idempotency_key=receipt.idempotency_key
                )
                != receipt
            ):
                raise ValueError
    except Exception:
        raise RemoteCatalogDiscoveryOutcomeUnknown(
            "remote_catalog_command_outcome_unknown"
        ) from None


def report_catalog_review_failure(error, *, phase, diagnostic_code=None):
    """Observe a failed local review without disclosing payloads or granting retries."""
    with suppress(Exception):
        if phase not in {
            "before_credentials",
            "after_credentials",
            "catalog_result",
            "dispatch",
            "credential_release",
            "response_admission",
        }:
            return
        families, sites, database_errors = failure_evidence(error)
        logging.getLogger(__name__).warning(
            "mcp_catalog_review_failure phase=%s exception_families=%s "
            "host_sites=%s database_errors=%s diagnostic_code=%s",
            phase,
            families,
            sites,
            database_errors,
            diagnostic_code if diagnostic_code in MCP_CATALOG_FAILURE_CODES else "unavailable",
        )


@contextmanager
def _catalog_read_session(owner, *, runtime_cursor=None):
    """Use the mounted publication's prior history pin for this metadata phase.

    Initial unenrolled providers may carry only their storage revision. Their
    publication already captured the complete history; readers must receive
    that expectation, rather than adopting the history from their own query.
    Namespace and generation currentness remain with the catalog operation.
    """
    from branespace.app.runtime.storage.selection import preparation_admission

    publication = owner._mounted.loading_result._publication_metadata
    history = None if publication is None else publication.history
    provider = owner._provider
    if runtime_cursor is None or not has_connection_history(provider, history):
        with connection_read_session(provider, expected_history=history) as session:
            yield session
        return
    with (
        provider.phase_session(readonly=True, expected_history=history) as visit,
        preparation_admission(provider, visit, writer=False, runtime_hint=runtime_cursor) as (
            session,
            _,
        ),
    ):
        yield session


@contextmanager
def _catalog_writer(owner, observations=None, *, check_receipt_expiry=False):
    from contextlib import nullcontext

    from branespace.app.runtime.storage.selection import preparation_admission
    from branespace.app.services.agents.tools.preparation.observations import (
        PreparationObservations,
    )

    publication = owner._mounted.loading_result._publication_metadata
    history = None if publication is None else publication.history
    if not has_connection_history(owner._provider, history):
        with owner._provider.session() as session, session.transaction() as scope:
            yield session, scope
        return
    runtime_cursor, profile_cursor = getattr(publication, "cursor", None), None
    if (
        type(observations) is PreparationObservations
        and observations.provider is owner._provider
        and observations.history == history
    ):
        runtime_cursor, profile_cursor = observations.preparation_cursors
    # The actual reservation still uses its current clock after lock acquisition.
    # Across a clock tick the registry evaluates its ordinary expiry predicate.
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if check_receipt_expiry else None
    with (
        owner._provider.phase_session(expected_history=history) as visit,
        preparation_admission(
            owner._provider,
            visit,
            writer=True,
            runtime_hint=runtime_cursor,
            profile_hint=profile_cursor,
            reservation_time=now,
        ) as (session, scope, _),
        nullcontext() if observations is None else observations.bind_session(session),
    ):
        yield session, scope
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is not None and cleanup.confirmed is not True:
        raise RemoteCatalogDiscoveryOutcomeUnknown("remote_catalog_command_outcome_unknown")


@contextmanager
def _catalog_prompt_namespace(owner, generation, storage, scope):
    """Own fresh runtime custody while a prompt borrows private derivations."""
    from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
        _borrow_observed_runtime_sources,
    )

    with _borrow_observed_runtime_sources(
        home=owner._home,
        plugin_source_roots=owner._roots,
        mounted_runtime=owner._mounted,
        runtime=generation,
    ) as runtime:
        changes = storage.preparation_changes.read(
            cursor=runtime.cursor, runtime_only=True, scope=scope
        )
        with runtime.namespace_observation(changes) as namespace:
            yield runtime.source_inputs, namespace


class _CatalogRuntimeObservation:
    def __init__(self, *, home, roots, mounted):
        self._home, self._roots, self._mounted = home, roots, mounted
        self._thread, self._closed = get_ident(), False
        self._generation = mounted.loading_result_for_host(app_home=home, source_roots=roots)
        self._publication = (
            None if self._generation is None else self._generation._publication_metadata
        )
        self._provider = connection_storage(
            None if self._publication is None else self._publication.storage_provider
        )
        self._history = None if self._publication is None else self._publication.history
        self._scope = mounted.open_operation_scope()
        self._fresh = self._fingerprint = self._namespaces = None
        self._routes = {}

    def fresh(self, *, home, roots, mounted, generation):
        self._require_owner(home, roots, mounted, generation)
        if self._fresh is None:
            before = self._read_fingerprint()
            fresh = load_plugin_runtime_providers(
                home=home, plugin_source_roots=roots, storage_provider=self._provider
            )
            after = self._read_fingerprint()
            if before != after:
                raise ValueError("catalog runtime changed")
            # Loose-source runtime imports have no complete pinned-byte witness.
            # They retain ordinary full loading at every currentness boundary.
            if before is None:
                self._require_owner(home, roots, mounted, generation)
                return fresh
            self._fresh, self._fingerprint = fresh, before
            self._namespaces = (_namespace(generation), _namespace(fresh))
            self._require_owner(home, roots, mounted, generation)
            return fresh
        self.require_current()
        return self._fresh

    def retain_client(self, runtime, client):
        self._require_owner(self._home, self._roots, self._mounted, self._generation)
        if self._fresh is None:
            return
        if runtime is not self._generation and runtime is not self._fresh:
            raise ValueError("catalog runtime changed")
        value = client.binding.payload
        for role, capability in (("catalog", "mcp.catalog.read"), ("invoke", "mcp.tool.invoke")):
            provider_id = value[f"{role}_provider_id"]
            key = (id(runtime), provider_id, capability)
            if key not in self._routes:
                provider = next(
                    item
                    for item in runtime.active_capabilities.descriptors_for(capability)
                    if item.provider_id == provider_id
                )
                self._routes[key] = _seal_exact_provider_runtime_route(
                    runtime_snapshot=runtime,
                    provider_id=provider_id,
                    provider_plugin_id=client.owner.plugin_id,
                    capability_name=capability,
                    risk_class=provider.risk_class,
                    contract_steward_plugin_id="ai.branespace.core.tools",
                    contract_id=value[f"{role}_contract_id"],
                    contract_digest=value[f"{role}_contract_digest"],
                    require_context=True,
                )

    def require_current(self):
        self._require_owner(self._home, self._roots, self._mounted, self._generation)
        if self._fresh is None:
            return
        if (
            self._read_fingerprint() != self._fingerprint
            or (_namespace(self._generation), _namespace(self._fresh)) != self._namespaces
        ):
            raise ValueError("catalog runtime changed")
        for route in self._routes.values():
            _revalidate_exact_provider_runtime_route(
                runtime_snapshot=route._runtime_snapshot, seal=route
            )
        self._require_owner(self._home, self._roots, self._mounted, self._generation)

    def _read_fingerprint(self):
        return _inert_fingerprint(
            self._home, self._roots, storage_provider=self._provider, expected_history=self._history
        )

    def _require_owner(self, home, roots, mounted, generation):
        if (
            self._closed
            or self._thread != get_ident()
            or (home, roots) != (self._home, self._roots)
            or mounted is not self._mounted
            or generation is not self._generation
            or generation is None
            or generation._publication_metadata is not self._publication
            or mounted.loading_result_for_host(app_home=home, source_roots=roots) is not generation
        ):
            raise ValueError("catalog runtime observation unavailable")
        self._scope._run_while_active(lambda: None)

    def close(self):
        self._closed = True
        self._fresh = self._fingerprint = self._namespaces = None
        self._routes.clear()
        self._scope.revoke()


def _inert_fingerprint(home, roots, *, storage_provider=None, expected_history=None):
    discovery = discover_source_plugins(roots)
    if discovery.errors or discovery.conflicts:
        raise ValueError("catalog runtime source unavailable")
    with (
        connection_storage(storage_provider).session(readonly=True) as storage,
        storage.read_snapshot(),
    ):
        history = storage.history.require_current(
            storage.admitted_history if expected_history is None else expected_history
        )
        facts = storage.lifecycle.current_activation_facts()
        lifecycle = tuple(item.lifecycle for item in facts)
        statuses = activation_statuses_from_events(
            item.activation_event for item in facts if item.activation_event is not None
        )
        storage.history.require_current(history)
    activated = currently_activated_plugin_manifests(
        lifecycle_records=lifecycle,
        activation_candidates=discover_activation_manifest_candidates(discovery),
        activation_statuses=statuses,
    )
    stages = []
    for item in activated:
        if item.manifest.entrypoints.get("python") is None:
            continue
        if item.runtime_artifact_revision is None:
            return None
        stage = verify_plugin_runtime_artifact_stage(
            app_home=home,
            plugin_id=item.plugin_id,
            runtime_artifact_revision=item.runtime_artifact_revision,
        )
        if tuple(artifact.path for artifact in stage.artifacts) != item.manifest.runtime_artifacts:
            raise ValueError("catalog runtime artifact changed")
        stages.append(
            (
                item.plugin_id,
                item.runtime_artifact_revision,
                tuple(astuple(artifact) for artifact in stage.artifacts),
            )
        )
    return (
        history,
        tuple(
            (item.source_root, item.manifest_path, manifest_contract_digest(item.manifest))
            for item in discovery.records
        ),
        tuple(sorted(astuple(item) for item in lifecycle)),
        tuple((key, astuple(value)) for key, value in sorted(statuses.items())),
        tuple(
            (
                item.plugin_id,
                item.version,
                item.manifest_path,
                item.manifest_digest,
                item.runtime_artifact_revision,
            )
            for item in activated
        ),
        tuple(stages),
    )


def _namespace(runtime):
    registry = runtime.active_capabilities
    if type(registry) is not ActiveCapabilityRegistry or not registry.sealed:
        raise ValueError("catalog runtime registry unavailable")
    return (
        id(registry),
        tuple(sorted(registry._plugin_ids)),
        tuple(sorted(registry._provider_ids)),
        tuple(
            tuple(
                sorted(
                    (key, tuple(sorted(value))) for key, value in getattr(registry, name).items()
                )
            )
            for name in (
                "_providers_by_capability",
                "_requirements_by_capability",
                "_provided_by_plugin",
                "_required_by_plugin",
            )
        ),
        tuple(astuple(item) for item in registry.descriptors()),
    )


_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(
            name="kernel.agent_tools.catalog." + action,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        )
        for action in ("authorize", "revoke")
    )
)


@dataclass(frozen=True, slots=True, repr=False)
class _Requirement:
    identity: str
    selection: RemoteToolClientSelection
    authority: McpAuthorityScope
    grant: ScopedPermissionGrant
    generation: PluginRuntimeLoadingResult = field(compare=False)
    deadline: float
    saved_selection: SavedRemoteClientSelection
    recipient: StaticRecipientCandidate | None
    issued_at: str
    expires_at: str
    refresh_at_ms: int | None = field(default=None, compare=False)


def _require_catalog_caller(runtime, manifest):
    if (
        type(runtime) is not PluginRuntimeLoadingResult
        or not runtime.active_capabilities.sealed
        or runtime_admission_unavailable_reason(runtime, caller_plugin_id=CATALOG_CALLER)
        is not None
        or manifest.entrypoints
        or manifest.runtime_artifacts
        or manifest.provider_runtime_artifacts
        or manifest.capabilities.provides
        or manifest.capabilities.contracts
        or tuple(manifest.capabilities.requires) != (CATALOG_CAPABILITY,)
    ):
        raise ValueError
    requirements = manifest.capabilities.contract_requirements
    if len(requirements) != 1 or requirements[0].name != CATALOG_CAPABILITY:
        raise ValueError
    coordinates = tuple(
        (item.steward_plugin_id, item.contract_id, item.contract_digest)
        for item in requirements[0].accepts
    )
    if coordinates != (
        (
            "ai.branespace.core.tools",
            REMOTE_PACKAGE_COORDINATES["catalog_contract_id"],
            REMOTE_PACKAGE_COORDINATES["catalog_contract_digest"],
        ),
    ):
        raise ValueError
    activations = [
        item for item in runtime.activated_manifest_digests if item.plugin_id == CATALOG_CALLER
    ]
    requirements = runtime.active_capabilities.required_by_plugin(CATALOG_CALLER)
    providers = runtime.active_capabilities.provided_by_plugin(CATALOG_CALLER)
    if not activations and not requirements and not providers:
        # Only a consistent, healthy published absence is actionable. Corrupt
        # or changed runtime facts keep the existing unavailable classification.
        raise RemoteCatalogCallerUnavailable("remote_catalog_caller_unavailable")
    if (
        len(activations) != 1
        or requirements != (CATALOG_CAPABILITY,)
        or providers
        or activations[0].manifest_digest != manifest_contract_digest(manifest)
        or activations[0].runtime_artifact_revision is not None
    ):
        raise ValueError


def _admit(action, origin):
    try:
        _POLICY.require_allowed(
            CommandRequest(
                command_name="kernel.agent_tools.catalog." + action, origin=origin, actor_id=None
            )
        )
    except CommandPolicyDenied, ValueError:
        raise RemoteCatalogAuthorityUnavailable("remote_catalog_command_not_allowed") from None


@contextmanager
def _boundary():
    try:
        yield
    except TransactionOutcomeUnknownError:
        raise RemoteCatalogAuthorityOutcomeUnknown("remote_catalog_grant_outcome_unknown") from None
    except RemoteToolClientSelectionRequired:
        raise RemoteCatalogClientSelectionRequired("remote_client_selection_required") from None
    except RemoteCatalogAuthorityUnavailable:
        raise
    except Exception:
        raise RemoteCatalogAuthorityUnavailable("remote_catalog_authority_unavailable") from None


@contextmanager
def _grant_writer(provider):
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
                        raise RemoteCatalogAuthorityOutcomeUnknown(
                            "remote_catalog_grant_outcome_unknown"
                        ) from None
                raise
            committed = True
    except Exception:
        if committed:
            raise RemoteCatalogAuthorityOutcomeUnknown(
                "remote_catalog_grant_outcome_unknown"
            ) from None
        raise


@dataclass(frozen=True, slots=True, repr=False)
class _RemoteClientSnapshot:
    result: RemoteToolClientOptionsResult
    selections: tuple[RemoteToolClientSelection, ...]
    observation_digest: str
    generation: PluginRuntimeLoadingResult = field(compare=False)
    deadline: float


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


def completed_catalog_grant(record, digest):
    if record is None:
        return False
    if record.request_digest != digest:
        raise RemoteCatalogAuthorityConflict("remote_catalog_idempotency_conflict")
    if record.state is not CommandIdempotencyRecordState.COMPLETED:
        raise RemoteCatalogAuthorityOutcomeUnknown("remote_catalog_grant_outcome_unknown")
    return True


class _CatalogDiscoveryObservation:
    """Observe the exact catalog operation, durable outcome and saved sources."""

    __slots__ = ()

    def _mark(self, context):
        context._require_live()
        self._network.require_current(context._pin, deadline_ns=context._cutoff)
        # Dispatch is authorized by the following writer's current parent
        # checks, before the durable marker can release network permission.
        context._prefix = self._write(
            "mark_dispatch_started",
            expected=context._prefix,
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

    def _require_current(self, context, *, _storage_session=None, _transaction_scope=None):
        context._require_live()
        with self._authority._lock:
            self._authority._require_operation_current(
                context._requirement,
                _storage_session=_storage_session,
                _transaction_scope=_transaction_scope,
                _prompt_observations=context._observations,
            )
        _revalidate_exact_provider_runtime_route(
            runtime_snapshot=context._requirement.generation,
            seal=context._route,
        )
        context._require_live()

    def _duplicate(self, command):
        with _catalog_read_session(self) as storage:
            current = self._duplicate_record(storage, command)
        return None if current is None else replace(self._inspect_current(current), duplicate=True)

    @staticmethod
    def _duplicate_record(storage, command):
        entry = storage.idempotency.get(scope=command.scope, idempotency_key=command.key)
        if entry is None:
            return None
        if entry.request_digest != command.digest:
            raise RemoteCatalogDiscoveryConflict("remote_catalog_idempotency_conflict")
        # Registry state suppresses replay; canonical operation facts describe outcome.
        current = storage.catalog_operations.get(entry.invocation_id)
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
        return current

    def _read(self, identity):
        with _catalog_read_session(self) as storage:
            return storage.catalog_operations.get(identity)

    def _failed(self, operation_id, diagnostic, command, reservation):
        # Never reconstruct dispatch state from a possibly stale local value.
        try:
            current = self._read(operation_id)
            if current is None:
                return CatalogDiscoveryResult(
                    operation_id, "unavailable", "not_started", diagnostic
                )
            if command is not None and reservation is None:
                # A reserve acknowledgement can be lost after commit. Recover
                # only this operation's original receipt, never a successor's.
                with _catalog_read_session(self) as storage:
                    reservation = storage.idempotency.get(
                        scope=command.scope, idempotency_key=command.key
                    )
                if (
                    reservation is None
                    or reservation.invocation_id != operation_id
                    or reservation.request_digest != command.digest
                ):
                    raise ValueError
            if current.state in ("reserved", "dispatch_started"):
                current = self._write(
                    "reject", expected=current, diagnostic_code=diagnostic, reservation=reservation
                )
            elif current.state == "rejected" and reservation is not None:
                # Credential reflection owns an earlier atomic rejection and
                # recipient invalidation. Complete its command without a new event.
                with _catalog_writer(self) as (storage, _):
                    if storage.catalog_operations.get(operation_id) != current:
                        raise ValueError
                    completed = finish_reservation(storage, reservation, current)
                acknowledge_terminal(self, current, completed)
            # A failed publication acknowledgement with an observed journal
            # still releases no contents. Explicit discovery is needed again.
            return CatalogDiscoveryResult(
                operation_id,
                "rejected" if current.state == "rejected" else "unavailable",
                "started" if current.dispatched else "not_started",
                diagnostic,
            )
        except RemoteCatalogDiscoveryOutcomeUnknown:
            raise
        except Exception:
            if command is not None and reservation is not None:
                raise RemoteCatalogDiscoveryOutcomeUnknown(
                    "remote_catalog_command_outcome_unknown"
                ) from None
            return CatalogDiscoveryResult(operation_id, "unavailable", "unknown", diagnostic)

    def observation(self, *, operation_id: str, maintenance=False):
        """Read admitted transient contents; perform no network work or new grants."""
        item, _ = self._binding_observation(operation_id, maintenance=maintenance)
        return item.result

    def _saved_binding_observation_at(
        self,
        revision,
        snapshot_id,
        *,
        maintenance=False,
        readiness_revision=None,
        _storage_session=None,
        _transaction_scope=None,
        _source_inputs=None,
        _source_id=None,
        _prompt_observations=None,
        _selected_definitions=None,
    ):
        """Require current readiness without recovering discovery contents."""
        from .saved_observations import saved_binding_observation

        return saved_binding_observation(
            self,
            revision,
            snapshot_id,
            maintenance=maintenance,
            readiness_revision=readiness_revision,
            require_readiness=True,
            storage_session=_storage_session,
            transaction_scope=_transaction_scope,
            source_inputs=_source_inputs,
            source_id=_source_id,
            prompt_observations=_prompt_observations,
            selected_definitions=_selected_definitions,
        )

    def _saved_run_source_observation_at(
        self,
        revision,
        snapshot_id,
        *,
        readiness_revision,
        maintenance=False,
        _storage_session=None,
        _transaction_scope=None,
        _source_inputs=None,
        _source_id=None,
        _prompt_observations=None,
        _selected_definitions=None,
        _with_authorization=False,
    ):
        """Read an admitted Run's exact lineage; never renew its original lease."""
        from .saved_observations import saved_binding_observation

        return saved_binding_observation(
            self,
            revision,
            snapshot_id,
            maintenance=maintenance,
            readiness_revision=readiness_revision,
            require_readiness=False,
            storage_session=_storage_session,
            transaction_scope=_transaction_scope,
            source_inputs=_source_inputs,
            source_id=_source_id,
            prompt_observations=_prompt_observations,
            selected_definitions=_selected_definitions,
            with_authorization=_with_authorization,
        )

    def _saved_result_source_observation_at(
        self,
        revision,
        snapshot_id,
        *,
        readiness_revision,
        _storage_session=None,
        _transaction_scope=None,
        _source_inputs=None,
        _source_id=None,
        _prompt_observations=None,
        _selected_definitions=None,
    ):
        """Revalidate a completed result's pinned lineage, never invocation readiness.

        The exact earlier readiness event is mandatory. This cannot select a new
        witness, restore catalog contents or renew any prepared tool deadline.
        """
        return self._saved_run_source_observation_at(
            revision,
            snapshot_id,
            readiness_revision=readiness_revision,
            maintenance=True,
            _storage_session=_storage_session,
            _transaction_scope=_transaction_scope,
            _source_inputs=_source_inputs,
            _source_id=_source_id,
            _prompt_observations=_prompt_observations,
            _selected_definitions=_selected_definitions,
        )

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
            return self._inspect_current(current)
        except Exception:
            raise RemoteCatalogDiscoveryUnavailable(
                "remote_catalog_operation_unavailable"
            ) from None

    @staticmethod
    def _inspect_current(current):
        return CatalogDiscoveryResult(
            current.record.payload["operation_id"],
            current.state,
            "started" if current.dispatched else "not_started",
            current.terminal_fact.get("diagnostic_code") if current.terminal_fact else None,
            operation_deadline_epoch_ms=current.record.payload["deadline_epoch_ms"],
            expires_at_epoch_ms=(
                current.terminal_fact.get("expires_at_epoch_ms") if current.terminal_fact else None
            ),
            accepted_count=(
                current.terminal_fact["accepted_count"] if current.state == "observed" else None
            ),
            rejected_count=(
                current.terminal_fact["rejected_count"] if current.state == "observed" else None
            ),
        )

    def inspect_latest(self, *, source_id: str, connection_id: str):
        """Find durable state after response or page loss without live custody."""
        try:
            with _catalog_read_session(self) as storage:
                current = storage.catalog_operations.latest_for_source(
                    source_id=source_id, connection_id=connection_id
                )
            if current is None:
                return None
            return self._inspect_current(current)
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
