"""Resolve the saved ordered tools to their independently granted leaf authority."""

from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.tools.agent.authority.execution_authority import (
    TypedToolExecutionAuthorityScope,
)
from branespace.kernel.domain.tools.agent.authority.read_authority import (
    TypedToolReadAuthorityScope,
)


def typed_read_leaf_scope(binding, resolved):
    """Preserve ordinary read scopes and select the explicit context execution scope."""
    resolved.require_saved_binding(binding)
    if generic_capability_invocation_unsupported_reason(binding.payload["capability_name"]):
        raise ValueError("typed_tool_dedicated_authority_required")
    if resolved.family.execution_context is not None:
        return TypedToolExecutionAuthorityScope(binding)
    return TypedToolReadAuthorityScope(binding)


def prepared_function_tool_leaves(profile):
    """Yield binding, exact leaf scope, registered risk and review destination."""
    remote = {item.binding.digest: item for item in profile.remote_tools}
    typed = {item.projection.payload["projection_id"]: item for item in profile.projections}
    observations = {}
    for binding in profile.record.document.function_tool_bindings.bindings:
        value = binding.payload
        if value["source_class"] == "remote_mcp":
            item = remote[binding.digest]
            key = (
                item._catalog,
                value["observed_catalog_revision"],
                value["remote_client_options_snapshot_id"],
                item._readiness_revision,
            )
            if key not in observations:
                observations[key] = item._binding_observation()
            observation = observations[key]
            item._require_binding_observation_current(observation)
            item._require_route_current()
            yield (
                binding,
                item.authority_scope,
                item._route._provider.risk_class,
                observation.selection.endpoint_projection.payload["endpoint"],
            )
        else:
            resolved = typed[value["projection_id"]]
            authority = typed_read_leaf_scope(binding, resolved)
            destination = value["provider_id"]
            if value["authentication_class"] == "oauth_bearer":
                from branespace.app.services.governance.authorizations.lifecycle.readiness import (
                    resolve_oauth_typed_binding_authorization,
                )

                authorization = resolve_oauth_typed_binding_authorization(
                    home=profile.home,
                    plugin_source_roots=profile.source_roots,
                    mounted_runtime=profile.mounted_runtime,
                    binding=binding,
                    maintenance=True,
                    storage_provider=runtime_storage_provider(
                        profile.home, profile.agent.generation
                    ),
                )
                destination = authorization.origin.endpoint
            yield (
                binding,
                authority,
                RiskClass(value["effective_policy"]["risk_floor"]),
                destination,
            )
