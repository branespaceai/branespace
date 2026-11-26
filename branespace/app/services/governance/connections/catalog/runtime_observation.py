"""One catalog command's independent runtime comparison, never execution authority.

Registration runs once only while all inert inputs remain exactly unchanged.
Every use rereads canonical lifecycle/activation and actual staged bytes. This
owner closes before network preparation and never enters a saved snapshot.
"""

import logging
from contextlib import contextmanager, suppress
from dataclasses import astuple
from datetime import UTC, datetime, timedelta
from threading import get_ident

from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.governance.connections.lifecycle.storage import (
    connection_read_session,
    connection_storage,
    has_connection_history,
)
from branespace.app.services.relevance.maintenance.diagnostics import failure_evidence
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
)
from branespace.kernel.domain.tools.remote.catalog import MCP_CATALOG_FAILURE_CODES
from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.extensions.plugins.activation import (
    activation_statuses_from_events,
    manifest_contract_digest,
)

from .outcomes import RemoteCatalogDiscoveryConflict, RemoteCatalogDiscoveryOutcomeUnknown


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
