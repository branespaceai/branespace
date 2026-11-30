"""Read-only exact contribution joins. These values contain no invocation authority."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import FunctionType

from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    FunctionToolRuntimeContribution,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.loading.health import (
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ResolvedConnectionType,
    validate_connection_settings_against_schema,
)
from branespace.kernel.domain.substrate.connections import (
    ConnectionRecord,
    ConnectionStatus,
    connection_binding_digest,
    validate_secret_ref_map,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBinding
from branespace.kernel.domain.tools.agent.declarations.definitions import AgentToolDefinition
from branespace.kernel.domain.tools.agent.declarations.facets import (
    AgentToolContractFamily,
    AgentToolProjection,
    AgentToolRemoteClient,
    AgentToolRemoteClientBinding,
    AgentToolRemoteEndpointProjection,
    AgentToolRemoteSource,
    AgentToolRemoteSourceBinding,
)
from branespace.kernel.domain.tools.agent.declarations.policy import (
    AgentToolProviderPolicy,
    combine_agent_tool_policy,
)
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from branespace.kernel.domain.tools.remote.sources import (
    CustomRemoteSource,
    CustomRemoteSourceContent,
)
from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor


@dataclass(frozen=True, slots=True, repr=False)
class ResolvedRemoteToolSource:
    facet: AgentToolRemoteSource | CustomRemoteSourceContent
    owner: FunctionToolRuntimeContribution | None
    binding: AgentToolRemoteSourceBinding
    endpoint_projection: AgentToolRemoteEndpointProjection
    connection_id: str
    connection_binding_digest: str


@dataclass(frozen=True, slots=True, repr=False)
class ResolvedRemoteToolClient:
    facet: AgentToolRemoteClient
    owner: FunctionToolRuntimeContribution
    binding: AgentToolRemoteClientBinding
    catalog_handler: ProviderHandlerReference
    invoke_handler: ProviderHandlerReference


def resolve_remote_tool_source(
    runtime: PluginRuntimeLoadingResult,
    *,
    source_id: str,
    connection: ConnectionRecord,
    declaration: ResolvedConnectionType,
    custom_source: CustomRemoteSource | None = None,
) -> ResolvedRemoteToolSource:
    """Read-only exact joins. Never consult a connection default or resolve a credential."""
    if custom_source is not None:
        _current_contributions(runtime)
        if (
            type(custom_source) is not CustomRemoteSource
            or custom_source.state != "active"
            or custom_source.source_brane_id != source_id
            or custom_source.connection_id != connection.connection_id
            or not runtime.active_capabilities.has_plugin(declaration.plugin_id)
            or runtime_admission_unavailable_reason(runtime, caller_plugin_id=declaration.plugin_id)
            is not None
        ):
            raise AgentToolContractValidationError("remote_source_unavailable")
        projection = validate_custom_remote_source_connection(
            custom_source.content,
            connection=connection,
            declaration=declaration,
            binding=custom_source.binding,
        )
        return ResolvedRemoteToolSource(
            custom_source.content,
            None,
            custom_source.binding,
            projection,
            connection.connection_id,
            connection_binding_digest(connection),
        )
    matches = [
        (owner, facet)
        for owner in _current_contributions(runtime)
        for facet in owner.remote_sources
        if facet.payload["source_id"] == source_id
    ]
    if (
        len(matches) != 1
        or type(connection) is not ConnectionRecord
        or type(declaration) is not ResolvedConnectionType
    ):
        raise AgentToolContractValidationError("remote_source_unavailable")
    owner, facet = matches[0]
    value = facet.payload
    if (
        connection.status is not ConnectionStatus.ACTIVE
        or (
            connection.connection_type_id,
            connection.declaring_plugin_id,
            connection.connection_type_digest,
        )
        != (
            value["connection_type_id"],
            owner.plugin_id,
            value["connection_type_declaration_digest"],
        )
        or (declaration.connection_type_id, declaration.plugin_id, declaration.digest)
        != (
            value["connection_type_id"],
            owner.plugin_id,
            value["connection_type_declaration_digest"],
        )
    ):
        raise AgentToolContractValidationError("remote_source_unavailable")
    settings = validate_connection_settings_against_schema(
        connection.settings, declaration.settings_schema
    )
    validate_secret_ref_map(
        connection.secret_refs,
        required_names=declaration.required_secret_names,
        allowed_names=declaration.allowed_secret_names,
    )
    binding = AgentToolRemoteSourceBinding.from_plugin(
        facet,
        owner_plugin_id=owner.plugin_id,
        activated_manifest_digest=owner.activated_manifest_digest,
        runtime_artifact_revision=owner.runtime_artifact_revision,
    )
    projection = AgentToolRemoteEndpointProjection(
        {
            "schema_version": 1,
            **{
                name: value[name]
                for name in (
                    "connection_type_id",
                    "connection_type_declaration_digest",
                    "transport_class",
                    "authentication_class",
                )
            },
            "endpoint_field_projection_digest": binding.payload["endpoint_field_projection_digest"],
            "endpoint": settings[value["endpoint_setting_field"]],
        }
    )
    return ResolvedRemoteToolSource(
        facet,
        owner,
        binding,
        projection,
        connection.connection_id,
        connection_binding_digest(connection),
    )


def validate_custom_remote_source_connection(
    content: CustomRemoteSourceContent,
    *,
    connection: ConnectionRecord,
    declaration: ResolvedConnectionType,
    binding: AgentToolRemoteSourceBinding,
) -> AgentToolRemoteEndpointProjection:
    """Join an explicit custom source to its exact declared endpoint and secret shape."""
    if (
        type(content) is not CustomRemoteSourceContent
        or type(connection) is not ConnectionRecord
        or type(declaration) is not ResolvedConnectionType
    ):
        raise AgentToolContractValidationError("remote_source_unavailable")
    value = content.payload
    if (
        connection.status is not ConnectionStatus.ACTIVE
        or (
            connection.connection_type_id,
            connection.connection_type_digest,
            connection.declaring_plugin_id,
        )
        != (declaration.connection_type_id, declaration.digest, declaration.plugin_id)
        or (value["connection_type_id"], value["connection_type_declaration_digest"])
        != (declaration.connection_type_id, declaration.digest)
    ):
        raise AgentToolContractValidationError("remote_source_unavailable")
    schema, field = declaration.settings_schema, value["endpoint_setting_field"]
    properties, required = schema.get("properties", {}), schema.get("required", ())
    if (
        not isinstance(properties, Mapping)
        or not isinstance(required, Sequence)
        or isinstance(required, str | bytes)
    ):
        raise AgentToolContractValidationError("remote_source_unavailable")
    endpoint_schema = properties.get(field, {})
    if (
        field not in required
        or field in declaration.allowed_secret_names
        or not isinstance(endpoint_schema, Mapping)
        or endpoint_schema.get("type") != "string"
        or type(endpoint_schema.get("maxLength")) is not int
        or not 1 <= endpoint_schema["maxLength"] <= 2048
    ):
        raise AgentToolContractValidationError("remote_source_unavailable")
    authentication = value["authentication_class"]
    if (authentication == "none" and declaration.allowed_secret_names) or (
        authentication == "static_bearer"
        and (
            declaration.required_secret_names != {"bearer_token"}
            or declaration.allowed_secret_names != {"bearer_token"}
        )
    ):
        raise AgentToolContractValidationError("remote_source_authentication_unavailable")
    # OAuth source metadata can be selected before sign-in. Resource admission
    # separately requires the current ADR-160 generation, recipient and use fence.
    settings = validate_connection_settings_against_schema(connection.settings, schema)
    validate_secret_ref_map(
        connection.secret_refs,
        required_names=declaration.required_secret_names,
        allowed_names=declaration.allowed_secret_names,
    )
    return AgentToolRemoteEndpointProjection(
        {
            "schema_version": 1,
            **{
                name: value[name]
                for name in (
                    "connection_type_id",
                    "connection_type_declaration_digest",
                    "transport_class",
                    "authentication_class",
                )
            },
            "endpoint_field_projection_digest": binding.payload["endpoint_field_projection_digest"],
            "endpoint": settings[field],
        }
    )


def resolve_remote_tool_client(
    runtime: PluginRuntimeLoadingResult,
    *,
    client_id: str,
    connection_type_id: str,
    _binding_metadata=None,
) -> ResolvedRemoteToolClient:
    matches = [
        (owner, facet)
        for owner in _current_contributions(runtime)
        for facet in owner.remote_clients
        if facet.payload["client_id"] == client_id
        and connection_type_id in facet.payload["connection_type_ids"]
    ]
    if len(matches) != 1:
        raise AgentToolContractValidationError("remote_client_unavailable")
    owner, facet = matches[0]
    value = facet.payload
    handlers = []
    for role, capability in (("catalog", "mcp.catalog.read"), ("invoke", "mcp.tool.invoke")):
        identity = (value[f"{role}_provider_id"], owner.plugin_id, capability)
        providers = [
            item
            for item in runtime.active_capabilities.descriptors_for(capability)
            if (item.provider_id, item.provider_plugin_id, item.capability_name) == identity
        ]
        matching_handlers = [
            item
            for item in runtime.provider_handlers
            if (item.provider_id, item.provider_plugin_id, item.capability_name) == identity
        ]
        sidecars = [
            item
            for item in runtime.provider_contract_sidecars
            if (item.provider_id, item.provider_plugin_id, item.capability_name, item.contract_id)
            == (*identity, value[f"{role}_contract_id"])
        ]
        policies = [
            item
            for item in owner.policies
            if item.digest == value[f"{role}_agent_tool_policy_digest"]
        ]
        if (
            len(providers) != 1
            or len(matching_handlers) != 1
            or len(sidecars) != 1
            or len(policies) != 1
        ):
            raise AgentToolContractValidationError("remote_client_unavailable")
        sidecar, policy = sidecars[0], policies[0].payload
        if (
            (
                sidecar.activated_manifest_digest,
                sidecar.runtime_artifact_revision,
                sidecar.steward_plugin_id,
                sidecar.contract_digest,
            )
            != (
                owner.activated_manifest_digest,
                owner.runtime_artifact_revision,
                "ai.branespace.core.tools",
                value[f"{role}_contract_digest"],
            )
            or (
                policy["provider_id"],
                policy["provider_plugin_id"],
                policy["capability_name"],
                policy["activated_manifest_digest"],
                policy["runtime_artifact_revision"],
                policy["contract_steward_plugin_id"],
                policy["contract_id"],
                policy["contract_digest"],
                policy["source_class"],
            )
            != (
                *identity,
                owner.activated_manifest_digest,
                owner.runtime_artifact_revision,
                "ai.branespace.core.tools",
                value[f"{role}_contract_id"],
                value[f"{role}_contract_digest"],
                "remote_mcp",
            )
            or not callable(matching_handlers[0].handler)
            or not matching_handlers[0].accepts_context
        ):
            raise AgentToolContractValidationError("remote_client_unavailable")
        combine_agent_tool_policy(
            policies[0], active_provider_risk=providers[0].risk_class, contract=None
        )
        handlers.append(matching_handlers[0])
    # Route/handler checks above always run. Only the inert binding declaration
    # may be reused by an explicitly supplied publication/catalog owner.
    from branespace.app.services.extensions.runtime.mounted.publication_metadata import (
        _copy_validated_metadata,
        capture_validated_metadata,
        matches_validated_metadata,
    )

    key = (
        owner.plugin_id,
        owner.activated_manifest_digest,
        owner.runtime_artifact_revision,
        connection_type_id,
        capture_validated_metadata(facet),
    )
    saved = None if _binding_metadata is None else _binding_metadata.get(key)
    if saved is not None:
        if not matches_validated_metadata(saved[1], saved[0]):
            raise AgentToolContractValidationError("remote_client_binding_changed")
        binding = _copy_validated_metadata(saved[0])
    else:
        binding = AgentToolRemoteClientBinding.from_client(
            facet,
            provider_plugin_id=owner.plugin_id,
            activated_manifest_digest=owner.activated_manifest_digest,
            runtime_artifact_revision=owner.runtime_artifact_revision,
            connection_type_id=connection_type_id,
        )
        if _binding_metadata is not None:
            if len(_binding_metadata) >= 64:
                _binding_metadata.clear()
            _binding_metadata[key] = (
                _copy_validated_metadata(binding),
                capture_validated_metadata(binding),
            )
    return ResolvedRemoteToolClient(facet, owner, binding, *handlers)


def selected_typed_release_issue(bindings, activated_releases):
    """Compare selected local tools with an already observed runtime, without discovery."""
    selected = [
        row.payload for row in bindings if row.payload["source_class"] == "typed_capability"
    ]
    if not selected:
        return None
    releases = {
        row.plugin_id: (row.manifest_digest, row.runtime_artifact_revision)
        for row in activated_releases
    }
    for tool in selected:
        for plugin, manifest, artifact in (
            ("provider_plugin_id", "activated_manifest_digest", "runtime_artifact_revision"),
            (
                "contract_steward_plugin_id",
                "steward_activated_manifest_digest",
                "steward_runtime_artifact_revision",
            ),
        ):
            current = releases.get(tool[plugin])
            if current is None:
                return "unavailable", tool[plugin]
            if current != (tool[manifest], tool[artifact]):
                return "tools_changed", tool[plugin]
    return None


class TypedToolBindingChanged(AgentToolContractValidationError):
    """An available typed tool differs from the valid binding the profile saved."""

    def __init__(self):
        super().__init__("tool_projection_binding_stale")


@dataclass(frozen=True, slots=True, repr=False)
class ResolvedTypedToolProjection:
    projection: AgentToolProjection
    family: AgentToolContractFamily
    policy: AgentToolProviderPolicy
    effective_policy: Mapping[str, str]
    provider_contribution: FunctionToolRuntimeContribution
    steward_contribution: FunctionToolRuntimeContribution
    provider: ActiveCapabilityProviderDescriptor
    handler: ProviderHandlerReference
    sidecar: ProviderContractSidecarResult

    def saved_secretless_binding(
        self,
        *,
        binding_id: str,
        snapshot_id: str,
        ordinal: int,
        model_compatibility_digest: str,
        model_options_observation_digest: str,
        _execution_bindings=None,
    ) -> SavedToolBinding:
        """Materialize declaration evidence; the host independently proves lane eligibility."""
        definition = AgentToolDefinition.create(
            tool_alias=f"tool_{ordinal:04d}",
            public_name=self.projection.payload["public_name"],
            public_description=self.projection.payload["public_description"],
            arguments_schema=self.family.request_projection.arguments_schema,
        )
        binding = SavedToolBinding(
            {
                "schema_id": "agent.tool.binding.v1"
                if _execution_bindings is None
                else "agent.tool.binding.v2",
                "schema_version": 1 if _execution_bindings is None else 2,
                **(
                    {}
                    if _execution_bindings is None
                    else {
                        "execution_context_digest": self.family.execution_context_digest,
                        "host_service_bindings": list(_execution_bindings),
                    }
                ),
                "binding_id": binding_id,
                "ordinal": ordinal,
                "source_class": "typed_capability",
                "source_id": self.provider.provider_plugin_id,
                **self.projection.payload,
                "provider_plugin_id": self.provider.provider_plugin_id,
                "activated_manifest_digest": self.provider_contribution.activated_manifest_digest,
                "runtime_artifact_revision": self.provider_contribution.runtime_artifact_revision,
                "steward_activated_manifest_digest": self.steward_contribution.activated_manifest_digest,
                "steward_runtime_artifact_revision": self.steward_contribution.runtime_artifact_revision,
                **{key: value for key, value in definition.payload.items() if key != "tool_alias"},
                "result_schema_digest": self.family.response_projection.payload[
                    "result_schema_digest"
                ],
                "result_schema_canonical_json": self.family.response_projection.result_schema.canonical_json,
                "effective_policy": self.effective_policy,
                "authentication_class": "none",
                "model_tool_compatibility_digest": model_compatibility_digest,
                "model_options_observation_digest": model_options_observation_digest,
                "tool_options_snapshot_id": snapshot_id,
                **dict.fromkeys(
                    (
                        "remote_tool_id",
                        "remote_source_binding_digest",
                        "remote_client_binding_digest",
                        "connection_binding_digest",
                        "client_registration_selection_digest",
                        "authorization_binding_digest",
                        "protected_resource_digest",
                        "oauth_resource_indicator_digest",
                        "resource_endpoint_binding_digest",
                        "oauth_protected_resource_compatibility_digest",
                        "oauth_protected_resource_network_policy_digest",
                        "bearer_response_guard_digest",
                        "recipient_confidentiality_acceptance_digest",
                        "remote_endpoint_projection_digest",
                        "endpoint_digest",
                        "observed_catalog_digest",
                        "observed_catalog_revision",
                        "observed_remote_definition_digest",
                        "remote_client_options_snapshot_id",
                    )
                ),
            }
        )
        self.require_saved_binding(binding)
        return binding

    def saved_execution_binding(self, *, host_service_bindings, **coordinates) -> SavedToolBinding:
        """Save exact host-prepared service coordinates; this grants no authority."""
        if self.family.execution_context is None or not self.handler.accepts_context:
            raise AgentToolContractValidationError("tool_execution_context_invalid")
        return self.saved_secretless_binding(
            _execution_bindings=host_service_bindings, **coordinates
        )

    def require_saved_binding(self, binding: SavedToolBinding) -> None:
        """Compare all projection evidence; connection/options/scopes remain separate checks."""
        if type(binding) is not SavedToolBinding or binding.payload["source_class"] != (
            "typed_capability"
        ):
            raise AgentToolContractValidationError("tool_projection_binding_stale")
        execution = self.family.execution_context
        if execution is None:
            if binding.payload["schema_version"] != 1:
                raise TypedToolBindingChanged()
        elif (
            binding.payload["schema_version"] != 2
            or binding.payload["execution_context_digest"] != self.family.execution_context_digest
            or tuple(item["service_id"] for item in binding.payload["host_service_bindings"])
            != tuple(item["service_id"] for item in execution["host_services"])
        ):
            raise TypedToolBindingChanged()
        expected = dict(self.projection.payload) | {
            "provider_plugin_id": self.provider.provider_plugin_id,
            "activated_manifest_digest": self.provider_contribution.activated_manifest_digest,
            "runtime_artifact_revision": self.provider_contribution.runtime_artifact_revision,
            "steward_activated_manifest_digest": (
                self.steward_contribution.activated_manifest_digest
            ),
            "steward_runtime_artifact_revision": self.steward_contribution.runtime_artifact_revision,
            "arguments_schema_digest": self.family.request_projection.arguments_schema.digest,
            "arguments_schema_canonical_json": (
                self.family.request_projection.arguments_schema.canonical_json
            ),
            "result_schema_digest": self.family.response_projection.payload["result_schema_digest"],
            "result_schema_canonical_json": self.family.response_projection.result_schema.canonical_json,
            "effective_policy": self.effective_policy,
        }
        if any(binding.payload[key] != value for key, value in expected.items()):
            raise TypedToolBindingChanged()

    def saved_oauth_binding(self, *, authorization, **coordinates) -> SavedToolBinding:
        """Project one explicitly selected current OAuth connection; no grant or token access."""
        from branespace.app.services.governance.authorizations.lifecycle.readiness import (
            OAuthResourceAuthorization,
        )

        if (
            type(authorization) is not OAuthResourceAuthorization
            or not self.handler.accepts_context
        ):
            raise AgentToolContractValidationError("tool_projection_binding_stale")
        metadata = self.saved_secretless_binding(**coordinates)
        binding = SavedToolBinding(
            metadata.payload
            | {
                "authentication_class": "oauth_bearer",
                **authorization.typed_binding_commitments,
            }
        )
        self.require_saved_binding(binding)
        authorization.require_typed_binding(binding)
        return binding


def _current_contributions(
    runtime: PluginRuntimeLoadingResult,
) -> tuple[FunctionToolRuntimeContribution, ...]:
    if (
        type(runtime) is not PluginRuntimeLoadingResult
        or not runtime.active_capabilities.sealed
        or runtime_admission_unavailable_reason(runtime, caller_plugin_id=None) is not None
    ):
        raise AgentToolContractValidationError("tool_runtime_unavailable")
    if len({item.plugin_id for item in runtime.activated_manifest_digests}) != len(
        runtime.activated_manifest_digests
    ):
        raise AgentToolContractValidationError("tool_runtime_unavailable")
    identities = {
        (item.plugin_id, item.manifest_digest, item.runtime_artifact_revision)
        for item in runtime.activated_manifest_digests
    }
    contributions = tuple(
        item
        for item in runtime.function_tool_contributions
        if (item.plugin_id, item.activated_manifest_digest, item.runtime_artifact_revision)
        in identities
        and runtime.active_capabilities.has_plugin(item.plugin_id)
        and runtime_admission_unavailable_reason(runtime, caller_plugin_id=item.plugin_id) is None
    )
    if len({item.plugin_id for item in contributions}) != len(contributions):
        raise AgentToolContractValidationError("tool_runtime_unavailable")
    return contributions


def resolve_typed_tool_projection(
    runtime: PluginRuntimeLoadingResult,
    *,
    projection_id: str,
) -> ResolvedTypedToolProjection:
    contributions = _current_contributions(runtime)
    matches = [
        (owner, item)
        for owner in contributions
        for item in owner.projections
        if item.payload["projection_id"] == projection_id
    ]
    if len(matches) != 1:
        raise AgentToolContractValidationError("tool_projection_unavailable")
    provider_owner, projection = matches[0]
    value = projection.payload
    families = [
        (owner, family)
        for owner in contributions
        if owner.plugin_id == value["contract_steward_plugin_id"]
        for family in owner.contract_families
        if (
            family.policy.payload["contract_id"],
            family.policy.payload["contract_digest"],
            family.policy.digest,
            family.request_projection.digest,
            family.response_projection.digest,
        )
        == (
            value["contract_id"],
            value["contract_digest"],
            value["agent_tool_contract_policy_digest"],
            value["request_projection_digest"],
            value["response_projection_digest"],
        )
    ]
    policies = [
        policy
        for policy in provider_owner.policies
        if policy.digest == value["agent_tool_policy_digest"]
    ]
    providers = [
        provider
        for provider in runtime.active_capabilities.descriptors_for(value["capability_name"])
        if (provider.provider_id, provider.provider_plugin_id)
        == (value["provider_id"], provider_owner.plugin_id)
    ]
    if len(families) != 1 or len(policies) != 1 or len(providers) != 1:
        raise AgentToolContractValidationError("tool_projection_unavailable")
    steward_owner, family = families[0]
    handlers = tuple(
        item
        for item in runtime.provider_handlers
        if (item.provider_id, item.provider_plugin_id, item.capability_name)
        == (value["provider_id"], provider_owner.plugin_id, value["capability_name"])
    )
    sidecars = tuple(
        item
        for item in runtime.provider_contract_sidecars
        if (item.provider_id, item.provider_plugin_id, item.capability_name, item.contract_id)
        == (
            value["provider_id"],
            provider_owner.plugin_id,
            value["capability_name"],
            value["contract_id"],
        )
    )
    if (
        len(handlers) != 1
        or len(sidecars) != 1
        or not callable(handlers[0].handler)
        or (
            sidecars[0].activated_manifest_digest,
            sidecars[0].runtime_artifact_revision,
            sidecars[0].steward_plugin_id,
            sidecars[0].contract_digest,
        )
        != (
            provider_owner.activated_manifest_digest,
            provider_owner.runtime_artifact_revision,
            value["contract_steward_plugin_id"],
            value["contract_digest"],
        )
    ):
        raise AgentToolContractValidationError("tool_projection_unavailable")
    effective = combine_agent_tool_policy(
        policies[0], active_provider_risk=providers[0].risk_class, contract=family.policy
    )
    return ResolvedTypedToolProjection(
        projection,
        family,
        policies[0],
        effective,
        provider_owner,
        steward_owner,
        providers[0],
        handlers[0],
        sidecars[0],
    )


def resolve_model_tool_contract_compatibility(
    runtime: PluginRuntimeLoadingResult,
    *,
    provider_id: str,
    model_id: str,
    contract_id: str,
    session=None,
    detached=False,
    reviewed_scope=None,
):
    matches = [
        (owner, item)
        for owner in _current_contributions(runtime)
        for item in owner.model_compatibilities
        if (item.payload["provider_id"], item.payload["model_id"], item.payload["contract_id"])
        == (provider_id, model_id, contract_id)
    ]
    if not matches:
        from branespace.app.services.agents.tools.native.model_checks import (
            reviewed_model_compatibility,
        )

        if detached:
            from branespace.app.services.agents.tools.native.model_checks import (
                model_check_route,
                model_compatibility_from_scope,
            )

            if reviewed_scope is None:
                raise AgentToolContractValidationError("model_tool_compatibility_unavailable")
            route = model_check_route(runtime, provider_id, contract_id)
            return model_compatibility_from_scope(route, model_id, reviewed_scope)
        return reviewed_model_compatibility(
            runtime, provider_id, model_id, contract_id, session=session
        )
    if len(matches) != 1:
        raise AgentToolContractValidationError("model_tool_compatibility_unavailable")
    owner, facet = matches[0]
    if not any(
        provider.provider_id == provider_id and provider.provider_plugin_id == owner.plugin_id
        for provider in runtime.active_capabilities.descriptors_for("model.infer")
    ):
        raise AgentToolContractValidationError("model_tool_compatibility_unavailable")
    return owner, facet


_PROJECTION_DISPATCH = tuple(
    (name, value)
    for name, value in vars(ResolvedTypedToolProjection).items()
    if isinstance(value, (FunctionType, staticmethod, classmethod, property))
)
