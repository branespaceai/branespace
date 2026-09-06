"""Read-only exact contribution joins. These values contain no invocation authority."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.app.services.plugin_runtime.agent_tool_facets import FunctionToolRuntimeContribution
from branespace.app.services.plugin_runtime.dtos import (
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.plugin_runtime.health import runtime_admission_unavailable_reason
from branespace.app.services.plugin_runtime.queries import PluginRuntimeLoadingResult
from branespace.kernel.domain.agent_tools.bindings import SavedToolBinding
from branespace.kernel.domain.agent_tools.definitions import AgentToolDefinition
from branespace.kernel.domain.agent_tools.facets import (
    AgentToolContractFamily,
    AgentToolProjection,
    ModelToolContractCompatibility,
)
from branespace.kernel.domain.agent_tools.policy import (
    AgentToolProviderPolicy,
    combine_agent_tool_policy,
)
from branespace.kernel.domain.agent_tools.primitives import AgentToolContractValidationError
from branespace.kernel.services.capabilities.registry import ActiveCapabilityProviderDescriptor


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
    ) -> SavedToolBinding:
        """Materialize admitted declaration metadata; the host must prove the secretless lane."""
        definition = AgentToolDefinition.create(
            tool_alias=f"tool_{ordinal:04d}",
            public_name=self.projection.payload["public_name"],
            public_description=self.projection.payload["public_description"],
            arguments_schema=self.family.request_projection.arguments_schema,
        )
        binding = SavedToolBinding(
            {
                "schema_id": "agent.tool.binding.v1",
                "schema_version": 1,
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

    def require_saved_binding(self, binding: SavedToolBinding) -> None:
        """Compare all projection evidence; connection/options/scopes remain separate checks."""
        if type(binding) is not SavedToolBinding or binding.payload["source_class"] != (
            "typed_capability"
        ):
            raise AgentToolContractValidationError("tool_projection_binding_stale")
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
            raise AgentToolContractValidationError("tool_projection_binding_stale")


def _current_contributions(
    runtime: PluginRuntimeLoadingResult,
) -> tuple[FunctionToolRuntimeContribution, ...]:
    if (
        type(runtime) is not PluginRuntimeLoadingResult
        or not runtime.active_capabilities.sealed
        or runtime_admission_unavailable_reason(runtime, caller_plugin_id=None) is not None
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
) -> tuple[FunctionToolRuntimeContribution, ModelToolContractCompatibility]:
    matches = [
        (owner, item)
        for owner in _current_contributions(runtime)
        for item in owner.model_compatibilities
        if (item.payload["provider_id"], item.payload["model_id"], item.payload["contract_id"])
        == (provider_id, model_id, contract_id)
    ]
    if len(matches) != 1:
        raise AgentToolContractValidationError("model_tool_compatibility_unavailable")
    owner, facet = matches[0]
    if not any(
        provider.provider_id == provider_id and provider.provider_plugin_id == owner.plugin_id
        for provider in runtime.active_capabilities.descriptors_for("model.infer")
    ):
        raise AgentToolContractValidationError("model_tool_compatibility_unavailable")
    return owner, facet
