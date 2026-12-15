"""Materialize the catalog's caller, client and policy from supplied runtime facts."""

from dataclasses import asdict, replace

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.agents.tools.preparation.tools import resolve_remote_tool_client
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _require_mounted_runtime_current,
)
from branespace.kernel.domain.tools.agent.declarations.policy import combine_agent_tool_policy

from .outcomes import RemoteCatalogAuthorityUnavailable, _view
from .runtime_observation import _boundary, _catalog_read_session, _CatalogRuntimeObservation


def preview_gateway_renewal(owner, options, choice):
    """Project a release-only selection change. Never register a grant selector."""
    if (
        choice is None
        or choice.payload["state"] != "selected"
        or choice.payload["revision"] >= 2**63 - 1
        or options.authentication_class not in ("none", "oauth_bearer")
    ):
        return None
    try:
        with owner._lock, _boundary(), owner._mounted.open_operation_scope() as operation:
            owner._expire()
            return operation._run_while_active(lambda: _preview(owner, options, choice))
    except RemoteCatalogAuthorityUnavailable:
        return None


def _preview(owner, options, choice):
    old = choice.payload["client_binding"]
    (match,) = (
        item
        for item in options.options
        if item.client_id == old["client_id"]
        and item.provider_plugin_id == old["provider_plugin_id"]
    )
    with _catalog_read_session(owner) as storage:
        query = dict(
            source_id=options.source_id,
            connection_id=options.connection_id,
            _storage_session=storage,
        )
        if owner._options.read_selection(**query) != choice:
            return None
        selection = owner._options.resolve(
            **query,
            remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
            option_id=match.option_id,
        )
        previous = {k: old[k] for k in ("activated_manifest_digest", "runtime_artifact_revision")}
        if all(selection.client_binding.payload[k] == v for k, v in previous.items()):
            return None
        generation = owner._mounted.loading_result_for_host(
            app_home=owner._home, source_roots=owner._roots
        )
        client = resolve_remote_tool_client(
            generation, client_id=match.client_id, connection_type_id=old["connection_type_id"]
        )
        # Reproduce the previous binding from today's full facet and policies.
        # Ignoring their release-dependent digests would also hide policy changes.
        facet = dict(client.facet.payload)
        for key in ("catalog_agent_tool_policy_digest", "invoke_agent_tool_policy_digest"):
            policy = next(item for item in client.owner.policies if item.digest == facet[key])
            facet[key] = replace(policy, payload=dict(policy.payload, **previous)).digest
        prior = client.binding.from_client(
            replace(client.facet, payload=facet),
            provider_plugin_id=match.provider_plugin_id,
            connection_type_id=old["connection_type_id"],
            **previous,
        )
        owner._options._require_selection_record(replace(selection, client_binding=prior), choice)
        derived = owner._derive_authority(
            selection, generation, maintenance=True, _storage_session=storage
        )
        requirement = owner._new_requirement(selection, generation, choice, derived)
        record, revision = storage.scoped_permissions.get_current_with_event_revision(
            **asdict(requirement.grant)
        )
        owner._require_record(requirement, record)
        view = _view(requirement, record, revision, owner._clock())
        if not view.expires_in_seconds or view.recipient_review is not None:
            return None
        return replace(view, selection_revision=view.selection_revision + 1)


def prepare_catalog_participants(
    owner,
    selection,
    generation,
    *,
    runtime_observation=None,
    source_inputs=None,
    namespace_observation=None,
    storage_session=None,
    transaction_scope=None,
):
    from .authority import CATALOG_CALLER, CATALOG_CAPABILITY, _require_catalog_caller

    if (
        runtime_observation is not None
        and type(runtime_observation) is not _CatalogRuntimeObservation
    ):
        raise ValueError
    if transaction_scope is not None and (
        storage_session is None
        or runtime_observation is not None
        or namespace_observation is not None
    ):
        raise ValueError("Catalog namespace writer is unavailable")
    published_inputs = (
        source_inputs
        if source_inputs is not None
        else (
            owner._options._published_inputs(
                generation, storage_session=storage_session, transaction_scope=transaction_scope
            )
            if runtime_observation is None
            else None
        )
    )
    published = published_inputs is not None
    discovery = published_inputs[0] if published else None
    if runtime_observation is not None and runtime_observation._fresh is not None:
        # The command's independent snapshot already includes its providerless
        # caller. Reuse that observation after revalidating its exact inputs.
        fresh = runtime_observation.fresh(
            home=owner._home,
            roots=owner._roots,
            mounted=owner._mounted,
            generation=generation,
        )
        discovery = fresh._published_source_discovery
        if discovery is None:
            discovery = discover_source_plugins(owner._roots)
        runtimes = (generation, fresh)
    elif not published:
        fresh = load_plugin_runtime_providers(
            home=owner._home,
            plugin_source_roots=owner._roots,
            included_plugin_ids=(CATALOG_CALLER,),
            storage_provider=owner._provider,
        )
        discovery = discover_source_plugins(owner._roots)
        runtimes = (generation, fresh)
    else:
        runtimes = (generation,)
    if discovery.errors or discovery.conflicts:
        raise ValueError
    callers = [
        record.manifest for record in discovery.records if record.manifest.id == CATALOG_CALLER
    ]
    if len(callers) != 1:
        raise ValueError
    for runtime in runtimes:
        _require_catalog_caller(runtime, callers[0])
    client = resolve_remote_tool_client(
        generation,
        client_id=selection.client_binding.payload["client_id"],
        connection_type_id=selection.client_binding.payload["connection_type_id"],
    )
    if client.binding != selection.client_binding:
        raise ValueError
    if published:
        # Strict namespace evidence also covers the providerless caller. A saved
        # source read supplies its own frontier; ordinary commands acquire theirs.
        current = _require_mounted_runtime_current(
            home=owner._home,
            plugin_source_roots=owner._roots,
            mounted_runtime=owner._mounted,
            selected_plugin_ids=(client.owner.plugin_id,),
            require_unchanged_activation_namespace=True,
            **(
                {}
                if namespace_observation is None
                else {"runtime_observation": namespace_observation}
            ),
            **(
                {}
                if storage_session is None or namespace_observation is not None
                else {
                    "storage_session": storage_session,
                    "transaction_scope": transaction_scope,
                }
            ),
        )
        if current is not generation:
            raise ValueError
    elif namespace_observation is not None:
        raise ValueError("Catalog namespace observation requires published source inputs")
    value = client.binding.payload
    provider = next(
        item
        for item in generation.active_capabilities.descriptors_for(CATALOG_CAPABILITY)
        if item.provider_id == value["catalog_provider_id"]
    )
    policy = next(
        item
        for item in client.owner.policies
        if item.digest == value["catalog_agent_tool_policy_digest"]
    )
    effective = combine_agent_tool_policy(
        policy, active_provider_risk=provider.risk_class, contract=None
    )
    return client, provider, policy, effective
