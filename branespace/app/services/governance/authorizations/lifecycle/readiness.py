"""Current OAuth resource metadata; inspecting readiness never opens the vault or a network."""

import time
from contextlib import nullcontext, suppress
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
    saved_source_record,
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
from branespace.app.services.governance.connections.lifecycle.storage import (
    connection_read_session,
    connection_storage,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBinding
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_approvals import (
    ceremony_allows_granted_scopes,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    OAuthCredentialBundleMetadata,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.direct_environment import (
    require_resource_credential,
    require_resource_state,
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
    *,
    home,
    plugin_source_roots,
    mounted_runtime,
    selection,
    admission=True,
    maintenance=False,
    storage_provider,
    storage_session=None,
    transaction_scope=None,
):
    provider = connection_storage(storage_provider)
    with mounted_runtime.open_operation_scope() as runtime_scope:

        def read():
            runtime = mounted_runtime.loading_result_for_host(
                app_home=home, source_roots=plugin_source_roots
            )
            # The independent frontier reader must precede and follow this
            # snapshot, never wait for a writer while this reader blocks it.
            with (
                _borrow_published_runtime_sources(
                    home=home,
                    plugin_source_roots=plugin_source_roots,
                    mounted_runtime=mounted_runtime,
                    runtime=runtime,
                    storage_session=storage_session,
                    transaction_scope=transaction_scope,
                ) as source_inputs,
                (
                    connection_read_session(provider)
                    if storage_session is None
                    else nullcontext(storage_session)
                ) as storage,
            ):
                return _resolve(
                    storage=storage,
                    home=home,
                    roots=plugin_source_roots,
                    mounted=mounted_runtime,
                    selection=selection,
                    admission=admission,
                    maintenance=maintenance,
                    source_inputs=source_inputs,
                )

        return runtime_scope._run_while_active(read)


def ready_oauth_typed_authorizations(
    *, home, plugin_source_roots, mounted_runtime, maximum=256, storage_provider
):
    """Bounded metadata choices; each already has an explicit client and recipient approval.

    No readiness failure selects an alternative connection. This function opens
    neither a credential nor a network connection and grants no invocation authority.
    """
    provider = connection_storage(storage_provider)
    if type(maximum) is not int or not 1 <= maximum <= 256:
        raise ValueError("oauth_typed_options_limit_invalid")
    with mounted_runtime.open_operation_scope() as operation:

        def read():
            runtime = mounted_runtime.loading_result_for_host(
                app_home=home, source_roots=plugin_source_roots
            )
            if not runtime.authorization_resources:
                return ()
            connections = list_connections(home=home, storage_provider=provider).connections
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
                        storage_provider=provider,
                    )
                except Exception:
                    # An unready, revoked, or stale exact pair is not a usable choice.
                    continue
                ready.append(authorization)
            return tuple(ready)

        return operation._run_while_active(read)


def resolve_oauth_typed_binding_authorization(
    *,
    home,
    plugin_source_roots,
    mounted_runtime,
    binding,
    maintenance=False,
    storage_provider,
    storage_session=None,
    transaction_scope=None,
):
    """Resolve a saved digest through canonical publication; never guess its connection."""
    if type(binding) is not SavedToolBinding or (
        binding.payload["source_class"] != "typed_capability"
        or binding.payload["authentication_class"] != "oauth_bearer"
    ):
        raise ValueError("oauth_typed_binding_unavailable")
    provider = connection_storage(storage_provider)
    with (
        nullcontext(storage_session)
        if storage_session is not None
        else connection_read_session(provider)
    ) as storage:
        snapshot = _journal(storage).get_for_binding_digest(
            binding.payload["authorization_binding_digest"]
        )
    if snapshot is None:
        raise ValueError("oauth_typed_binding_stale")
    authorization = resolve_oauth_typed_authorization(
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        provider_id=binding.payload["provider_id"],
        connection_id=snapshot.binding["connection_id"],
        maintenance=maintenance,
        storage_provider=provider,
        storage_session=storage_session,
        transaction_scope=transaction_scope,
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
    storage_provider,
    storage_session=None,
    transaction_scope=None,
):
    """Read exact typed readiness; neither a token nor a resource invocation grant."""
    provider = connection_storage(storage_provider)
    with mounted_runtime.open_operation_scope() as runtime_scope:

        def read():
            runtime = mounted_runtime.loading_result_for_host(
                app_home=home, source_roots=plugin_source_roots
            )
            with (
                _borrow_published_runtime_sources(
                    home=home,
                    plugin_source_roots=plugin_source_roots,
                    mounted_runtime=mounted_runtime,
                    runtime=runtime,
                    storage_session=storage_session,
                    transaction_scope=transaction_scope,
                ) as source_inputs,
                (
                    nullcontext(storage_session)
                    if storage_session is not None
                    else connection_read_session(provider)
                ) as storage,
            ):
                origin = resolve_oauth_source_origin(
                    storage_session=storage,
                    home=home,
                    plugin_source_roots=plugin_source_roots,
                    runtime=runtime,
                    source_id=provider_id,
                    revision=None,
                    connection_id=connection_id,
                    consumer_class="typed_capability",
                )
                return _resolve(
                    storage=storage,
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


def resolve_oauth_typed_authorization_from_facts(
    *,
    home,
    plugin_source_roots,
    mounted_runtime,
    provider_id,
    facts,
    source_inputs,
    admission=True,
    maintenance=False,
):
    """Apply the ordinary typed joins to one freshly acquired closed observation."""
    from branespace.app.services.governance.authorizations.registration.observation import (
        _observe_oauth_sources,
    )
    from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
        _resolve_connection_type_from_activated,
        validate_connection_settings_against_schema,
    )
    from branespace.kernel.domain.substrate.connections import (
        ConnectionRecord,
        ConnectionStatus,
        validate_secret_ref_map,
    )

    facts.require_issued()
    observed = _observe_oauth_sources(
        home=home,
        plugin_source_roots=plugin_source_roots,
        storage_session=None,
        _source_inputs=source_inputs,
        _activation_facts=facts.activations,
    )
    declaration = _resolve_connection_type_from_activated(
        observed.activated_plugins, facts.connection_type_id
    )
    connection = facts.inputs.connection
    if (
        type(connection) is not ConnectionRecord
        or connection.status is not ConnectionStatus.ACTIVE
        or connection.connection_type_id != facts.connection_type_id
        or connection.declaring_plugin_id != declaration.plugin_id
        or connection.connection_type_digest != declaration.digest
    ):
        raise ValueError("oauth_resource_authorization_unavailable")
    validate_connection_settings_against_schema(connection.settings, declaration.settings_schema)
    validate_secret_ref_map(
        connection.secret_refs,
        required_names=declaration.required_secret_names,
        allowed_names=declaration.allowed_secret_names,
    )
    return _resolve_resource_inputs(
        storage=None,
        home=home,
        roots=plugin_source_roots,
        mounted=mounted_runtime,
        selection=None,
        snapshot=facts.current,
        admission=admission,
        maintenance=maintenance,
        source_inputs=source_inputs,
        resource_facts=facts,
        typed_provider_id=provider_id,
    )


def _resolve(
    *,
    storage,
    home,
    roots,
    mounted,
    selection,
    admission,
    source_inputs,
    maintenance=False,
    typed_origin=None,
):
    store = _journal(storage)
    if typed_origin is None and (
        selection is None
        or selection.endpoint_projection.payload["authentication_class"] != "oauth_bearer"
    ):
        raise ValueError("oauth_resource_authorization_unavailable")
    connection_id = (selection if typed_origin is None else typed_origin).connection_id
    source = (
        _catalog_source_plugins(storage, source_inputs) if typed_origin is None else nullcontext()
    )
    with source as selected_source:
        snapshot = store.get_current_for_connection(connection_id, OAUTH_AUTHORIZATION_PROFILE_ID)
    return _resolve_snapshot(
        storage=storage,
        home=home,
        roots=roots,
        mounted=mounted,
        selection=selection,
        snapshot=snapshot,
        admission=admission,
        maintenance=maintenance,
        typed_origin=typed_origin,
        source_inputs=source_inputs,
        catalog_connection=connection_id if selected_source else None,
    )


def _catalog_source_plugins(storage, source_inputs):
    from branespace.kernel.services.extensions.plugins.activation_preflight import (
        ActivationManifestCandidate,
    )

    select = getattr(type(storage.catalog_operations), "select_oauth_source_plugins", None)
    if (
        select is None
        or type(source_inputs) is not tuple
        or len(source_inputs) != 2
        or type(source_inputs[1]) is not tuple
        or not all(type(candidate) is ActivationManifestCandidate for candidate in source_inputs[1])
    ):
        return nullcontext()
    plugin_ids = tuple(sorted({candidate.plugin_id for candidate in source_inputs[1]}))
    return select(storage.catalog_operations, plugin_ids)


def _resolve_catalog_dispatch_snapshot(
    *, storage, home, roots, mounted, selection, expected, source_inputs
):
    """Own dispatch and recipient validation in the caller's selected coherent read."""
    _require_catalog_read(storage, selection)
    with _catalog_source_plugins(storage, source_inputs):
        current, snapshot, metadata = storage.catalog_operations.require_oauth_dispatch_current(
            expected
        )
    resource = _resolve_catalog_authorization(
        storage=storage,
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
    storage,
    home,
    roots,
    mounted,
    selection,
    revision,
    source_inputs,
    readiness_revision=None,
    maintenance=False,
    selected_definitions=None,
    lineage=None,
):
    """Own saved lineage and recipient validation in one selected coherent read."""
    _require_catalog_read(storage, selection)
    with _catalog_source_plugins(storage, source_inputs):
        if lineage is None:
            journal, current_revision, readiness, authorization = (
                storage.catalog_operations.saved_observation_with_readiness_and_authorization(
                    revision,
                    readiness_revision=readiness_revision,
                    selected_definitions=selected_definitions,
                )
            )
        else:
            journal, current_revision, readiness = lineage
            authorization = storage.catalog_operations.require_saved_observation_authorization(
                journal
            )
    snapshot, metadata = authorization
    resource = _resolve_catalog_authorization(
        storage=storage,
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


def _require_catalog_read(storage, selection):
    storage.require_coherent_read()
    if selection.endpoint_projection.payload["authentication_class"] != "oauth_bearer":
        raise ValueError("oauth_resource_authorization_unavailable")


def _resolve_catalog_authorization(
    *,
    storage,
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
    try:
        authorization = _resolve_resource_inputs(
            storage=storage,
            home=home,
            roots=roots,
            mounted=mounted,
            selection=selection,
            snapshot=snapshot,
            admission=False,
            maintenance=maintenance,
            source_inputs=source_inputs,
            catalog_connection=selection.connection_id,
        )
    except Exception:
        # On a rejected acquisition the canonical connection identity still
        # takes precedence over any subordinate credential or source error.
        _require_catalog_coordinate(_journal(storage), selection.connection_id, snapshot)
        raise
    if authorization.metadata.payload != metadata:
        raise ValueError("oauth_resource_authorization_stale")
    return authorization


def _require_catalog_coordinate(store, connection_id, snapshot):
    if (
        store.authorization_id_for_connection(connection_id, OAUTH_AUTHORIZATION_PROFILE_ID)
        != snapshot.authorization_id
    ):
        raise ValueError("oauth_resource_authorization_unavailable")


def _resolve_snapshot(
    *,
    storage,
    home,
    roots,
    mounted,
    selection,
    snapshot,
    admission,
    source_inputs,
    maintenance=False,
    typed_origin=None,
    catalog_connection=None,
):
    """Apply the complete resource joins to a canonical read owned by this call."""
    resource = _resolve_resource_inputs(
        storage=storage,
        home=home,
        roots=roots,
        mounted=mounted,
        selection=selection,
        snapshot=snapshot,
        admission=admission,
        maintenance=maintenance,
        typed_origin=typed_origin,
        source_inputs=source_inputs,
        catalog_connection=catalog_connection,
    )
    _journal(storage).require_recipient_current(snapshot.pointer["binding_digest"])
    return resource


def _resolve_resource_inputs(
    *,
    storage,
    home,
    roots,
    mounted,
    selection,
    snapshot,
    admission,
    source_inputs,
    maintenance=False,
    typed_origin=None,
    resource_facts=None,
    typed_provider_id=None,
    catalog_connection=None,
):
    """Join source/runtime/credential inputs; the owning reader checks recipient history."""
    if resource_facts is None:
        storage.require_coherent_read()
    else:
        resource_facts.require_issued()
        if (
            storage is not None
            or snapshot is not resource_facts.current
            or typed_provider_id is None
        ):
            raise ValueError("oauth_resource_authorization_unavailable")
    if snapshot is None:
        raise ValueError("oauth_resource_authorization_unavailable")
    require_resource_state(
        lifecycle=snapshot.lifecycle,
        lease=snapshot.lease,
        binding=snapshot.binding,
        pointer=snapshot.pointer,
        operations=snapshot.operations,
        maintenance=maintenance,
    )
    pointer, binding = snapshot.pointer, snapshot.binding
    validation = next(
        v for v in snapshot.validations if v.digest == pointer["validation_fact_digest"]
    )
    metadata = OAuthCredentialBundleMetadata(validation.payload["candidate_metadata"])
    now = time.time_ns() // 1_000_000
    require_resource_credential(
        metadata=metadata,
        now_epoch_ms=now,
        admission=admission,
        maintenance=maintenance,
    )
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
    runtime = mounted.loading_result_for_host(app_home=home, source_roots=roots)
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
    if resource_facts is None:
        current_inputs = None
        if selection is not None and typed_origin is None:
            parents = approval.payload["parents"]
            origin = selection.source_binding.payload
            store = _journal(storage)
            selectors = dict(
                connection_id=parents["connection_id"],
                registration_id=parents["registration_record"]["registration_id"],
                selection_id=parents["registration_selection_id"],
                source_id=origin["source_id"] if origin["origin_class"] == "custom_brane" else None,
            )
            combined = getattr(store, "get_catalog_source_inputs", None)
            if catalog_connection == selectors["connection_id"] and callable(combined):
                try:
                    candidate = combined(
                        **selectors,
                        authorization_profile_id=OAUTH_AUTHORIZATION_PROFILE_ID,
                        expected_authorization_id=snapshot.authorization_id,
                    )
                except Exception:
                    pass
                else:
                    if candidate is not NotImplemented:
                        current_inputs = candidate
            if current_inputs is None:
                if catalog_connection is not None:
                    _require_catalog_coordinate(store, catalog_connection, snapshot)
                acquire = getattr(store, "get_current_source_inputs", None)
                if callable(acquire):
                    # Superseded inputs may still have an inspectable historical selection.
                    with suppress(Exception):
                        current_inputs = acquire(**selectors)
        if current_inputs is None:
            source = saved_source(
                storage.registration_selection_store(require_choice_current=_inspection_only),
                approval,
            )
            _require_consumed_source_current(storage, approval, source)
            observed = {}
        else:
            source = saved_source_record(current_inputs.selection, approval)
            _require_consumed_source_current(
                storage, approval, source, current_inputs=current_inputs
            )
            observed = dict(_current_inputs=current_inputs)
    else:
        choice = resource_facts.inputs.selection
        if (
            choice.payload["selection_id"]
            != approval.payload["parents"]["registration_selection_id"]
            or choice.digest != approval.payload["parents"]["registration_selection_digest"]
            or choice.payload["consumer_class"] != "typed_capability"
            or resource_facts.inputs.connection.connection_type_id
            != resource_facts.connection_type_id
        ):
            raise ValueError("oauth_resource_authorization_unavailable")
        source = dict(
            consumer_class="typed_capability",
            source_revision=None,
            source_id=choice.payload["consumer_binding"]["provider_id"],
        )
        observed = dict(
            _current_inputs=resource_facts.inputs,
            _activation_facts=resource_facts.activations,
            _observed_history=resource_facts.history,
        )
    inputs = inspect_oauth_discovery_source(
        storage_session=storage,
        home=home,
        plugin_source_roots=roots,
        runtime=runtime,
        _source_inputs=source_inputs,
        source_id=source["source_id"],
        revision=source["source_revision"],
        consumer_class=source["consumer_class"],
        connection_id=approval.payload["parents"]["connection_id"],
        callback_uri=approval.payload["parents"]["registration_record"]["callback_uri"],
        **observed,
    )
    require_saved_ceremony_inputs(
        inputs=inputs, operation=operation, approval=approval, pending=pending
    )
    if resource_facts is not None:
        matches = (
            inputs.origin.consumer_class == "typed_capability"
            and inputs.origin.consumer_binding["provider_id"] == typed_provider_id
        )
    elif typed_origin is not None:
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
    if not matches or not ceremony_allows_granted_scopes(
        approval=approval, granted_scopes=metadata.payload["granted_scopes"]
    ):
        raise ValueError("oauth_resource_authorization_stale")
    recipient = recipient_acceptance(binding=binding, approval=approval, selection=inputs.selection)
    commitments = resource_commitments(
        binding=binding, approval=approval, selection=inputs.selection
    )
    return OAuthResourceAuthorization(snapshot, metadata, commitments, recipient, inputs.origin)


def _require_consumed_source_current(storage, approval, source, *, current_inputs=None):
    """Classify only proven MCP parent drift within the caller's canonical snapshot.

    Expired credentials, unresolved uses, disabled/missing parents, and unexpected
    join failures keep their existing unavailable result; they do not imply consent
    can be recovered by starting a new sign-in.
    """
    if source["consumer_class"] != "remote_mcp" or approval.payload["state"] != "consumed":
        return
    current = None
    if source["origin_class"] == "custom_brane":
        current = (
            storage.remote_sources.get(source["source_id"])
            if current_inputs is None
            else current_inputs.source
        )
        if current is None or current.state != "active":
            return
    parents = approval.payload["parents"]
    if current_inputs is None:
        _, revision = storage.connections.get_active_with_event_revision(parents["connection_id"])
    else:
        revision = current_inputs.connection_revision
    if revision != parents["connection_revision"]:
        raise OAuthResourceReauthorizationRequired("oauth_resource_reauthorization_required")
    if current is not None and current.revision != source["source_revision"]:
        raise OAuthResourceReauthorizationRequired("oauth_resource_reauthorization_required")


def _journal(storage):
    return storage.authorization_ceremony_store(
        require_parents_current=_inspection_only,
        require_presenter_decision=_inspection_only,
        require_coordinator_start=_inspection_only,
    )
