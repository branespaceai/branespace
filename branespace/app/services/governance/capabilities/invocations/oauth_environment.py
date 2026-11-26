"""Detach fixed direct-command expectations from one already acquired observation."""

from hashlib import sha256

from branespace.app.services.governance.authorizations.ceremony.review import (
    prepare_source_environment,
)
from branespace.app.services.governance.authorizations.ceremony.sources import (
    inspect_oauth_discovery_source,
)
from branespace.app.services.governance.authorizations.lifecycle.readiness import (
    resolve_oauth_typed_authorization_from_facts,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.services.capabilities.registry import ActivePluginDescriptor
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.direct_environment import (
    OAuthDirectEnvironment,
)


def prepare_direct_environment(*, owner, facts, source_inputs):
    """No acquisition, callback, or precomputed allow decision enters the result."""
    facts.require_issued()
    envelope, runtime = owner.envelope, owner.runtime
    publication, registry = runtime._publication_metadata, runtime.active_capabilities
    if (
        owner._pre_handler_check is not None
        or publication is None
        or not registry.sealed
        or facts.history != owner.history
        or publication.history != owner.history
        or facts.connection_type_id != owner.connection_type_id
        or facts.current.disconnect_requested
    ):
        raise ValueError("oauth_direct_environment_unavailable")
    facts.require_permissions_selector(envelope.caller_plugin_id, envelope.capability_name)
    current = resolve_oauth_typed_authorization_from_facts(
        home=owner.prepared.preparation.app_home,
        plugin_source_roots=owner.prepared.plugin_source_roots,
        mounted_runtime=owner.mounted,
        provider_id=envelope.selected_provider_id,
        facts=facts,
        source_inputs=source_inputs,
    )
    if (
        current.typed_binding_commitments != owner.authorization.typed_binding_commitments
        or current.origin.consumer_binding != owner.authorization.origin.consumer_binding
        or current.metadata != owner.authorization.metadata
    ):
        raise ValueError("oauth_direct_authorization_stale")
    approval = next(
        item
        for item in facts.current.approvals
        if item.digest == facts.current.binding["ceremony_approval_digest"]
    )
    inputs = inspect_oauth_discovery_source(
        storage_session=None,
        home=owner.prepared.preparation.app_home,
        plugin_source_roots=owner.prepared.plugin_source_roots,
        runtime=runtime,
        source_id=envelope.selected_provider_id,
        revision=None,
        consumer_class="typed_capability",
        callback_uri=facts.inputs.registration.payload["callback_uri"],
        connection_id=current.origin.connection_id,
        _source_inputs=source_inputs,
        _current_inputs=facts.inputs,
        _activation_facts=facts.activations,
        _observed_history=facts.history,
    )
    provider = next(
        item
        for item in registry.descriptors_for(envelope.capability_name)
        if item.provider_id == envelope.selected_provider_id
    )
    if (provider.provider_plugin_id, provider.capability_name, provider.risk_class.value) != (
        envelope.selected_provider_plugin_id,
        envelope.selected_capability_name,
        envelope.selected_risk_class,
    ):
        raise ValueError("oauth_direct_provider_unavailable")
    return OAuthDirectEnvironment(
        source=prepare_source_environment(
            inputs=inputs,
            approval=approval,
            activation_facts=facts.activations,
            runtime_cursor=facts.runtime_cursor,
            runtime_history=facts.history,
            publication_plugin_ids=tuple(row[0] for row in publication.activation_namespace),
            caller_plugin_id=envelope.caller_plugin_id,
        ),
        caller=ActivePluginDescriptor(
            envelope.caller_plugin_id,
            registry.required_by_plugin(envelope.caller_plugin_id),
        ),
        provider=provider,
        provider_plugin=ActivePluginDescriptor(
            provider.provider_plugin_id,
            registry.required_by_plugin(provider.provider_plugin_id),
        ),
        invocation_id=envelope.invocation_id,
        command_origin=envelope.command_origin,
        request_digest="sha256:" + sha256(canonical_json_bytes(envelope.payload)).hexdigest(),
        deadline_epoch_ms=owner.deadline_epoch_ms,
        expected_authority_scope=current.typed_binding_commitments,
        expected_metadata=current.metadata,
        resource_compatibility=current.origin.source.facet,
    )
