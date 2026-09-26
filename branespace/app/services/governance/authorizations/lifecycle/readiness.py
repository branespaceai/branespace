"""Current OAuth resource metadata; inspecting readiness never opens the vault or a network."""

import time
from contextlib import closing
from dataclasses import dataclass

from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _borrow_published_runtime_sources,
)
from branespace.app.services.governance.authorizations.ceremony.callback import (
    _inspection_only,
    saved_source,
)
from branespace.app.services.governance.authorizations.ceremony.review import (
    require_saved_ceremony_inputs,
)
from branespace.app.services.governance.authorizations.ceremony.sources import (
    inspect_oauth_discovery_source,
)
from branespace.app.services.governance.authorizations.registration.sources import (
    resolve_oauth_source_origin,
)
from branespace.app.services.governance.connections.lifecycle.queries import list_connections
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    SQLiteAuthorizationCeremonyStore,
)
from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
    require_recipient_current,
)
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    SQLiteCatalogOperationStore,
)
from branespace.data_layer.sqlite.governance.connections.remote_sources import (
    SQLiteRemoteSourceStore,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBinding
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    OAuthCredentialBundleMetadata,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.resource_use import (
    recipient_acceptance,
    resource_commitments,
    resource_use_fences,
)


class OAuthResourceReauthorizationRequired(ValueError):
    """Canonical active connection/source revisions no longer match consumed approval."""


@dataclass(frozen=True, slots=True, repr=False)
class OAuthResourceAuthorization:
    snapshot: object
    metadata: OAuthCredentialBundleMetadata
    commitments: object
    recipient: object
    origin: object

    @property
    def typed_binding_commitments(self):
        if self.origin.consumer_class != "typed_capability":
            raise ValueError("oauth_typed_binding_unavailable")
        return self.commitments | {
            "oauth_protected_resource_compatibility_digest": self.origin.source.owner.digest,
            "oauth_protected_resource_network_policy_digest": self.origin.source.facet.payload[
                "network_policy_digest"
            ],
        }

    def require_typed_binding(self, binding):
        if type(binding) is not SavedToolBinding or (
            binding.payload["source_class"] != "typed_capability"
            or binding.payload["authentication_class"] != "oauth_bearer"
        ):
            raise ValueError("oauth_typed_binding_unavailable")
        expected = self.typed_binding_commitments
        aliases = {
            "typed_contract_policy_digest": "agent_tool_contract_policy_digest",
            "protected_resource_compatibility_facet_digest": "oauth_protected_resource_compatibility_digest",
        }
        expected |= {
            aliases.get(key, key): value for key, value in self.origin.consumer_binding.items()
        }
        if any(binding.payload[key] != value for key, value in expected.items()):
            raise ValueError("oauth_typed_binding_stale")

    def fences(self, operation, kind):
        return resource_use_fences(
            binding=self.snapshot.binding,
            pointer=self.snapshot.pointer,
            mutation_revision=self.snapshot.lease.generation,
            operation=operation,
            kind=kind,
        )


def resolve_oauth_mcp_authorization(
    *, home, plugin_source_roots, mounted_runtime, selection, admission=True, maintenance=False
):
    with mounted_runtime.open_operation_scope() as runtime_scope:

        def read():
            runtime = mounted_runtime.loading_result_for_host(
                app_home=resolve_home(home), source_roots=plugin_source_roots
            )
            # The independent frontier reader must precede and follow this
            # snapshot, never wait for a writer while this reader blocks it.
            with (
                _borrow_published_runtime_sources(
                    home=home,
                    plugin_source_roots=plugin_source_roots,
                    mounted_runtime=mounted_runtime,
                    runtime=runtime,
                ) as source_inputs,
                closing(connect_readonly_database(database_path(resolve_home(home)))) as db,
            ):
                transactions = SQLiteUnitOfWork(db)
                with sqlite_read_snapshot(db):
                    return _resolve(
                        database=db,
                        transactions=transactions,
                        home=home,
                        roots=plugin_source_roots,
                        mounted=mounted_runtime,
                        selection=selection,
                        admission=admission,
                        maintenance=maintenance,
                        source_inputs=source_inputs,
                    )

        return runtime_scope._run_while_active(read)


def ready_oauth_typed_authorizations(*, home, plugin_source_roots, mounted_runtime, maximum=256):
    """Bounded metadata choices; each already has an explicit client and recipient approval.

    No readiness failure selects an alternative connection. This function opens
    neither a credential nor a network connection and grants no invocation authority.
    """
    if type(maximum) is not int or not 1 <= maximum <= 256:
        raise ValueError("oauth_typed_options_limit_invalid")
    with mounted_runtime.open_operation_scope() as operation:

        def read():
            runtime = mounted_runtime.loading_result_for_host(
                app_home=resolve_home(home), source_roots=plugin_source_roots
            )
            if not runtime.authorization_resources:
                return ()
            connections = list_connections(home=home).connections
            candidates = set()
            for facet in runtime.authorization_resources:
                for connection in connections:
                    if (
                        connection.status != "active"
                        or connection.declaring_plugin_id != facet.plugin_id
                        or connection.connection_type_id
                        != facet.descriptor.payload["connection_type_id"]
                    ):
                        continue
                    candidates.add(
                        (facet.descriptor.payload["provider_id"], connection.connection_id)
                    )
                    if len(candidates) > maximum:
                        raise ValueError("oauth_typed_options_limit_exceeded")
            ready = []
            for provider_id, connection_id in sorted(candidates):
                try:
                    authorization = resolve_oauth_typed_authorization(
                        home=home,
                        plugin_source_roots=plugin_source_roots,
                        mounted_runtime=mounted_runtime,
                        provider_id=provider_id,
                        connection_id=connection_id,
                    )
                except Exception:
                    # An unready, revoked, or stale exact pair is not a usable choice.
                    continue
                ready.append(authorization)
            return tuple(ready)

        return operation._run_while_active(read)


def resolve_oauth_typed_binding_authorization(
    *, home, plugin_source_roots, mounted_runtime, binding, maintenance=False
):
    """Resolve a saved digest through canonical publication; never guess its connection."""
    if type(binding) is not SavedToolBinding or (
        binding.payload["source_class"] != "typed_capability"
        or binding.payload["authentication_class"] != "oauth_bearer"
    ):
        raise ValueError("oauth_typed_binding_unavailable")
    with closing(connect_readonly_database(database_path(resolve_home(home)))) as db:
        snapshot = SQLiteAuthorizationCeremonyStore(
            db,
            transactions=SQLiteUnitOfWork(db),
            require_parents_current=_inspection_only,
            require_presenter_decision=_inspection_only,
            require_coordinator_start=_inspection_only,
        ).get_for_binding_digest(binding.payload["authorization_binding_digest"])
    if snapshot is None:
        raise ValueError("oauth_typed_binding_stale")
    authorization = resolve_oauth_typed_authorization(
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        provider_id=binding.payload["provider_id"],
        connection_id=snapshot.binding["connection_id"],
        maintenance=maintenance,
    )
    authorization.require_typed_binding(binding)
    return authorization


def resolve_oauth_typed_authorization(
    *,
    home,
    plugin_source_roots,
    mounted_runtime,
    provider_id,
    connection_id,
    admission=True,
    maintenance=False,
):
    """Read exact typed readiness; neither a token nor a resource invocation grant."""
    with mounted_runtime.open_operation_scope() as runtime_scope:

        def read():
            runtime = mounted_runtime.loading_result_for_host(
                app_home=resolve_home(home), source_roots=plugin_source_roots
            )
            with (
                _borrow_published_runtime_sources(
                    home=home,
                    plugin_source_roots=plugin_source_roots,
                    mounted_runtime=mounted_runtime,
                    runtime=runtime,
                ) as source_inputs,
                closing(connect_readonly_database(database_path(resolve_home(home)))) as db,
            ):
                transactions = SQLiteUnitOfWork(db)
                with sqlite_read_snapshot(db):
                    origin = resolve_oauth_source_origin(
                        database=db,
                        home=home,
                        plugin_source_roots=plugin_source_roots,
                        runtime=runtime,
                        source_id=provider_id,
                        revision=None,
                        connection_id=connection_id,
                        consumer_class="typed_capability",
                    )
                    return _resolve(
                        database=db,
                        transactions=transactions,
                        home=home,
                        roots=plugin_source_roots,
                        mounted=mounted_runtime,
                        selection=None,
                        typed_origin=origin,
                        admission=admission,
                        maintenance=maintenance,
                        source_inputs=source_inputs,
                    )

        return runtime_scope._run_while_active(read)


def _resolve(
    *,
    database,
    transactions,
    home,
    roots,
    mounted,
    selection,
    admission,
    source_inputs,
    maintenance=False,
    typed_origin=None,
):
    store = SQLiteAuthorizationCeremonyStore(
        database,
        transactions=transactions,
        require_parents_current=_inspection_only,
        require_presenter_decision=_inspection_only,
        require_coordinator_start=_inspection_only,
    )
    if typed_origin is None and (
        selection is None
        or selection.endpoint_projection.payload["authentication_class"] != "oauth_bearer"
    ):
        raise ValueError("oauth_resource_authorization_unavailable")
    connection_id = (selection if typed_origin is None else typed_origin).connection_id
    snapshot = store.get_for_connection(connection_id, OAUTH_AUTHORIZATION_PROFILE_ID)
    return _resolve_snapshot(
        database=database,
        transactions=transactions,
        home=home,
        roots=roots,
        mounted=mounted,
        selection=selection,
        snapshot=snapshot,
        admission=admission,
        maintenance=maintenance,
        typed_origin=typed_origin,
        source_inputs=source_inputs,
    )


def _resolve_catalog_dispatch_snapshot(
    *, database, transactions, home, roots, mounted, selection, expected, source_inputs
):
    """Own dispatch and recipient validation in the caller's final SQLite read."""
    _require_catalog_read(database, selection)
    current, snapshot, metadata = SQLiteCatalogOperationStore(
        database, transactions=transactions
    ).require_oauth_dispatch_current(expected)
    resource = _resolve_catalog_authorization(
        database=database,
        transactions=transactions,
        home=home,
        roots=roots,
        mounted=mounted,
        selection=selection,
        snapshot=snapshot,
        metadata=metadata,
        maintenance=False,
        source_inputs=source_inputs,
    )
    return current, resource


def _resolve_saved_catalog_snapshot(
    *,
    database,
    transactions,
    home,
    roots,
    mounted,
    selection,
    revision,
    source_inputs,
    readiness_revision=None,
    maintenance=False,
):
    """Own saved lineage and recipient validation in one final SQLite read."""
    _require_catalog_read(database, selection)
    journal, current_revision, readiness, authorization = SQLiteCatalogOperationStore(
        database, transactions=transactions
    ).saved_observation_with_readiness_and_authorization(
        revision, readiness_revision=readiness_revision
    )
    snapshot, metadata = authorization
    resource = _resolve_catalog_authorization(
        database=database,
        transactions=transactions,
        home=home,
        roots=roots,
        mounted=mounted,
        selection=selection,
        snapshot=snapshot,
        metadata=metadata,
        maintenance=maintenance,
        source_inputs=source_inputs,
    )
    return journal, current_revision, readiness, resource


def _require_catalog_read(database, selection):
    if (
        not database.in_transaction
        or selection.endpoint_projection.payload["authentication_class"] != "oauth_bearer"
    ):
        raise ValueError("oauth_resource_authorization_unavailable")


def _resolve_catalog_authorization(
    *,
    database,
    transactions,
    home,
    roots,
    mounted,
    selection,
    snapshot,
    metadata,
    maintenance,
    source_inputs,
):
    # Both private callers above first obtain this snapshot from the canonical
    # catalog reader, which also checks every recipient resource lineage. No
    # intervening transaction or provider callback can replace that read. Only
    # the remaining application joins belong here; no authority is cached.
    store = SQLiteAuthorizationCeremonyStore(
        database,
        transactions=transactions,
        require_parents_current=_inspection_only,
        require_presenter_decision=_inspection_only,
        require_coordinator_start=_inspection_only,
    )
    if (
        store.authorization_id_for_connection(
            selection.connection_id, OAUTH_AUTHORIZATION_PROFILE_ID
        )
        != snapshot.authorization_id
    ):
        raise ValueError("oauth_resource_authorization_unavailable")
    authorization = _resolve_resource_inputs(
        database=database,
        transactions=transactions,
        home=home,
        roots=roots,
        mounted=mounted,
        selection=selection,
        snapshot=snapshot,
        admission=False,
        maintenance=maintenance,
        source_inputs=source_inputs,
    )
    if authorization.metadata.payload != metadata:
        raise ValueError("oauth_resource_authorization_stale")
    return authorization


def _resolve_snapshot(
    *,
    database,
    transactions,
    home,
    roots,
    mounted,
    selection,
    snapshot,
    admission,
    source_inputs,
    maintenance=False,
    typed_origin=None,
):
    """Apply the complete resource joins to a canonical read owned by this call."""
    resource = _resolve_resource_inputs(
        database=database,
        transactions=transactions,
        home=home,
        roots=roots,
        mounted=mounted,
        selection=selection,
        snapshot=snapshot,
        admission=admission,
        maintenance=maintenance,
        typed_origin=typed_origin,
        source_inputs=source_inputs,
    )
    require_recipient_current(database, transactions, snapshot.pointer["binding_digest"])
    return resource


def _resolve_resource_inputs(
    *,
    database,
    transactions,
    home,
    roots,
    mounted,
    selection,
    snapshot,
    admission,
    source_inputs,
    maintenance=False,
    typed_origin=None,
):
    """Join source/runtime/credential inputs; the owning reader checks recipient history."""
    if (
        snapshot is None
        or snapshot.lifecycle.state not in (("ready", "refreshing") if maintenance else ("ready",))
        or (
            snapshot.lease.operation_id is not None
            and not (
                maintenance
                and snapshot.lifecycle.state == "refreshing"
                and any(
                    o.record.payload["operation_id"] == snapshot.lease.operation_id
                    and o.state.kind == "refresh"
                    and o.state.stage == "refreshing"
                    for o in snapshot.operations
                )
            )
        )
        or snapshot.lease.unresolved
        or snapshot.binding is None
        or snapshot.pointer is None
    ):
        raise ValueError("oauth_resource_authorization_unavailable")
    pointer, binding = snapshot.pointer, snapshot.binding
    validation = next(
        v for v in snapshot.validations if v.digest == pointer["validation_fact_digest"]
    )
    metadata = OAuthCredentialBundleMetadata(validation.payload["candidate_metadata"])
    now = time.time_ns() // 1_000_000
    if not maintenance and (
        not metadata.payload["issued_at_epoch_ms"]
        <= now
        < metadata.payload["expires_at_epoch_ms"] - (60000 if admission else 0)
    ):
        raise ValueError("oauth_resource_authorization_expired")
    approval = next(
        a for a in snapshot.approvals if a.digest == binding["ceremony_approval_digest"]
    )
    operation = next(
        o.record
        for o in snapshot.operations
        if o.record.payload["operation_id"] == approval.payload["operation_id"]
    )
    effect = next(
        e
        for e in snapshot.effects
        if e.record.payload["operation_id"] == approval.payload["operation_id"]
        and e.pending is not None
        and e.record.kind == "code_exchange"
    )
    pending = effect.pending
    runtime = mounted.loading_result_for_host(app_home=resolve_home(home), source_roots=roots)
    route = _seal_exact_provider_runtime_route(
        runtime_snapshot=runtime,
        require_context=True,
        risk_class=RiskClass(effect.record.payload["risk_class"]),
        **{
            k: effect.record.payload[k]
            for k in (
                "provider_id",
                "provider_plugin_id",
                "capability_name",
                "contract_steward_plugin_id",
                "contract_id",
                "contract_digest",
            )
        },
    )
    if route._activation_snapshot[1:] != (
        effect.record.payload["activated_manifest_digest"],
        effect.record.payload["runtime_artifact_revision"],
    ):
        raise ValueError("oauth_resource_provider_stale")
    _revalidate_exact_provider_runtime_route(runtime_snapshot=runtime, seal=route)
    source = saved_source(database, transactions, approval)
    _require_consumed_source_current(database, transactions, approval, source)
    inputs = inspect_oauth_discovery_source(
        database=database,
        transactions=transactions,
        home=home,
        plugin_source_roots=roots,
        runtime=runtime,
        _source_inputs=source_inputs,
        source_id=source["source_id"],
        revision=source["source_revision"],
        consumer_class=source["consumer_class"],
        connection_id=approval.payload["parents"]["connection_id"],
        callback_uri=approval.payload["parents"]["registration_record"]["callback_uri"],
    )
    require_saved_ceremony_inputs(
        inputs=inputs, operation=operation, approval=approval, pending=pending
    )
    if typed_origin is not None:
        matches = (
            inputs.origin.consumer_class == "typed_capability" and typed_origin == inputs.origin
        )
    else:
        matches = (
            inputs.origin.consumer_class == "remote_mcp"
            and selection.source_binding == inputs.origin.source.binding
            and selection.endpoint_projection == inputs.origin.endpoint_projection
            and selection.connection_revision == inputs.origin.connection_revision
            and selection.connection_binding_digest == inputs.origin.connection_digest
        )
    if not matches or not set(approval.payload["parents"]["requested_scopes"]) <= set(
        metadata.payload["granted_scopes"]
    ):
        raise ValueError("oauth_resource_authorization_stale")
    recipient = recipient_acceptance(binding=binding, approval=approval, selection=inputs.selection)
    commitments = resource_commitments(
        binding=binding, approval=approval, selection=inputs.selection
    )
    return OAuthResourceAuthorization(snapshot, metadata, commitments, recipient, inputs.origin)


def _require_consumed_source_current(database, transactions, approval, source):
    """Classify only proven MCP parent drift within the caller's canonical snapshot.

    Expired credentials, unresolved uses, disabled/missing parents, and unexpected
    join failures keep their existing unavailable result; they do not imply consent
    can be recovered by starting a new sign-in.
    """
    if source["consumer_class"] != "remote_mcp" or approval.payload["state"] != "consumed":
        return
    current = None
    if source["origin_class"] == "custom_brane":
        current = SQLiteRemoteSourceStore(database, transactions=transactions).get(
            source["source_id"]
        )
        if current is None or current.state != "active":
            return
    parents = approval.payload["parents"]
    _, revision = SQLiteConnectionStore(database).get_active_with_event_revision(
        parents["connection_id"]
    )
    if revision != parents["connection_revision"]:
        raise OAuthResourceReauthorizationRequired("oauth_resource_reauthorization_required")
    if current is not None and current.revision != source["source_revision"]:
        raise OAuthResourceReauthorizationRequired("oauth_resource_reauthorization_required")
