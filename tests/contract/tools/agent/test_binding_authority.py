from __future__ import annotations

import json
import unittest

from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_OPTIONAL_CONTEXT_FUNCTION_TOOLS_CONTRACT_DIGEST,
)
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    ModelToolsAuthorityScope,
    ToolUseAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.declarations.definitions import AgentToolDefinition
from branespace.kernel.domain.tools.agent.declarations.policy import (
    AgentToolProviderPolicy,
    combine_agent_tool_policy,
    remote_tool_policy_floor,
)
from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest
from branespace.kernel.domain.tools.remote.catalog import MCP_CATALOG_READ_CONTRACT_DIGEST
from branespace.kernel.domain.tools.remote.invocation import MCP_TOOL_INVOKE_CONTRACT_DIGEST
from tests.contract.agents.runs.contract_digest_fixture import (
    _independent_digest_vector,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

from .test_policy_and_projections import (
    contract_policy,
    projections,
    provider_policy,
)

DIGEST = "sha256:" + "1" * 64
OTHER_DIGEST = "sha256:" + "2" * 64
IDENTITY = "11111111-1111-4111-8111-111111111111"
OTHER_IDENTITY = "22222222-2222-4222-8222-222222222222"


def typed_binding_payload():
    request, response = projections()
    contract = contract_policy()
    policy = AgentToolProviderPolicy(provider_policy(contract))
    definition = AgentToolDefinition.create(
        tool_alias="tool_0001",
        public_name="Read document",
        public_description="Read one local document.",
        arguments_schema=request.arguments_schema,
    )
    return {
        "schema_id": "agent.tool.binding.v1",
        "schema_version": 1,
        "binding_id": IDENTITY,
        "ordinal": 1,
        "source_class": "typed_capability",
        "source_id": "ai.branespace.fixture.reader",
        "projection_id": "ai.branespace.fixture.reader.read",
        "remote_tool_id": None,
        "remote_source_binding_digest": None,
        "remote_client_binding_digest": None,
        "provider_id": policy.payload["provider_id"],
        "provider_plugin_id": policy.payload["provider_plugin_id"],
        "capability_name": "document.read",
        "contract_steward_plugin_id": contract.payload["contract_steward_plugin_id"],
        "contract_id": "document.read.v1",
        "contract_digest": contract.payload["contract_digest"],
        "activated_manifest_digest": DIGEST,
        "runtime_artifact_revision": DIGEST,
        "steward_activated_manifest_digest": DIGEST,
        "steward_runtime_artifact_revision": DIGEST,
        **{key: value for key, value in definition.payload.items() if key != "tool_alias"},
        "result_schema_digest": response.payload["result_schema_digest"],
        "result_schema_canonical_json": response.result_schema.canonical_json,
        "request_projection_digest": request.digest,
        "response_projection_digest": response.digest,
        "agent_tool_contract_policy_digest": contract.digest,
        "agent_tool_policy_digest": policy.digest,
        "effective_policy": dict(
            combine_agent_tool_policy(policy, active_provider_risk="low", contract=contract)
        ),
        "authentication_class": "none",
        "connection_binding_digest": None,
        "client_registration_selection_digest": None,
        "authorization_binding_digest": None,
        "protected_resource_digest": None,
        "oauth_resource_indicator_digest": None,
        "resource_endpoint_binding_digest": None,
        "oauth_protected_resource_compatibility_digest": None,
        "oauth_protected_resource_network_policy_digest": None,
        "bearer_response_guard_digest": None,
        "recipient_confidentiality_acceptance_digest": None,
        "remote_endpoint_projection_digest": None,
        "endpoint_digest": None,
        "observed_catalog_digest": None,
        "observed_catalog_revision": None,
        "observed_remote_definition_digest": None,
        "model_tool_compatibility_digest": DIGEST,
        "model_options_observation_digest": DIGEST,
        "tool_options_snapshot_id": IDENTITY,
        "remote_client_options_snapshot_id": None,
    }


def remote_binding_payload(authentication="none"):
    value = typed_binding_payload()
    for field in (
        "projection_id",
        "request_projection_digest",
        "response_projection_digest",
        "agent_tool_contract_policy_digest",
        "steward_activated_manifest_digest",
        "steward_runtime_artifact_revision",
        "result_schema_digest",
        "result_schema_canonical_json",
    ):
        value[field] = None
    value.update(
        {
            "source_class": "remote_mcp",
            "source_id": "ai.branespace.fixture.remote",
            "remote_tool_id": "read_document",
            "capability_name": "mcp.tool.invoke",
            "contract_steward_plugin_id": "ai.branespace.core.tools",
            "contract_id": "mcp.tool.invoke.v1",
            "contract_digest": MCP_TOOL_INVOKE_CONTRACT_DIGEST,
            "remote_source_binding_digest": DIGEST,
            "remote_client_binding_digest": DIGEST,
            "connection_binding_digest": DIGEST,
            "remote_endpoint_projection_digest": DIGEST,
            "endpoint_digest": DIGEST,
            "observed_catalog_digest": DIGEST,
            "observed_catalog_revision": 1,
            "remote_client_options_snapshot_id": IDENTITY,
            "authentication_class": authentication,
            "effective_policy": dict(remote_tool_policy_floor("mcp.tool.invoke")),
        }
    )
    if authentication != "none":
        value["bearer_response_guard_digest"] = DIGEST
        value["recipient_confidentiality_acceptance_digest"] = DIGEST
    if authentication == "oauth_bearer":
        for field in (
            "client_registration_selection_digest",
            "authorization_binding_digest",
            "protected_resource_digest",
            "oauth_resource_indicator_digest",
            "resource_endpoint_binding_digest",
        ):
            value[field] = DIGEST
    observed = {
        key: value[key]
        for key in (
            "remote_tool_id",
            "public_name",
            "public_description",
            "arguments_schema_digest",
            "arguments_schema_canonical_json",
        )
    }
    value["observed_remote_definition_digest"] = tool_value_digest(
        "agent.tool.remote_definition.v1", observed
    )
    return value


def model_scope(bindings, profile=FUNCTION_TOOLS_PROFILE):
    base = ModelInferenceAuthorityScope.from_parts(
        provider_id="ai.branespace.fixture.model.default",
        provider_plugin_id="ai.branespace.fixture.model",
        provider_class="deterministic_test",
        model_id="modèle-fixture",
        data_egress_class="none",
        connection_type_id=None,
    )
    return ModelToolsAuthorityScope.from_binding_set(
        execution_profile=profile, model=base, bindings=bindings
    )


def tool_scope(bindings):
    return ToolUseAuthorityScope.from_binding_set(
        execution_profile=FUNCTION_TOOLS_PROFILE,
        bindings=bindings,
        binding_id=IDENTITY,
        agent_provider={
            "provider_id": "ai.branespace.fixture.agent.default",
            "provider_plugin_id": "ai.branespace.fixture.agent",
            "runtime_artifact_revision": DIGEST,
        },
    )


def mcp_scope_payload(binding, *, invoke):
    fields = (
        "remote_client_binding_digest",
        "remote_source_binding_digest",
        "connection_binding_digest",
        "client_registration_selection_digest",
        "authorization_binding_digest",
        "protected_resource_digest",
        "oauth_resource_indicator_digest",
        "endpoint_digest",
        "resource_endpoint_binding_digest",
        "bearer_response_guard_digest",
        "recipient_confidentiality_acceptance_digest",
        "agent_tool_policy_digest",
    )
    result = {key: binding[key] for key in fields} | {
        "schema_version": 1,
        "remote_source_id": binding["source_id"],
        "network_policy_class": "remote_mcp_strict",
        "data_egress_class": "external_provider",
        "provider": {
            key: binding[key]
            for key in (
                "provider_id",
                "provider_plugin_id",
                "activated_manifest_digest",
                "runtime_artifact_revision",
                "contract_steward_plugin_id",
                "contract_id",
                "contract_digest",
            )
        },
    }
    if invoke:
        result.update(
            {
                key: binding[key]
                for key in (
                    "observed_catalog_digest",
                    "remote_tool_id",
                    "definition_digest",
                    "arguments_schema_digest",
                    "result_schema_digest",
                )
            }
        )
        result["effect_class"] = "unclassified_external"
    else:
        result["provider"].update(
            {
                "provider_id": "ai.branespace.fixture.gateway.catalog",
                "contract_id": "mcp.catalog.read.v1",
                "contract_digest": MCP_CATALOG_READ_CONTRACT_DIGEST,
            }
        )
    return result


class SavedToolBindingAuthorityTests(unittest.TestCase):
    def test_each_pinned_parent_stales_both_model_and_tool_scopes(self):
        bindings = SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
        model, tool = model_scope(bindings), tool_scope(bindings)
        for field in (
            "activated_manifest_digest",
            "runtime_artifact_revision",
            "steward_activated_manifest_digest",
            "steward_runtime_artifact_revision",
            "request_projection_digest",
            "response_projection_digest",
            "agent_tool_contract_policy_digest",
            "agent_tool_policy_digest",
            "model_tool_compatibility_digest",
            "model_options_observation_digest",
        ):
            with self.subTest(field=field):
                changed = SavedToolBindingSet(
                    (SavedToolBinding(typed_binding_payload() | {field: OTHER_DIGEST}),)
                )
                self.assertNotEqual(bindings.digest, changed.digest)
                self.assertNotEqual(model.digest, model_scope(changed).digest)
                self.assertNotEqual(tool.digest, tool_scope(changed).digest)
                self.assertEqual(
                    model_scope(changed).payload["tool_context"][
                        "saved_profile_tool_binding_set_digest"
                    ],
                    tool_scope(changed).payload["saved_profile_tool_binding_set_digest"],
                )

    def test_optional_agent_package_keeps_artifacts_host_private_and_legacy_shape(self):
        manifest = json.loads(
            (REPOSITORY_ROOT / "plugins/core.agent_runtime/plugin.json").read_text()
        )
        packages = {item["contract_id"]: item for item in manifest["capabilities"]["contracts"]}
        legacy, optional = (
            packages[profile]
            for profile in (
                CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
                OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            )
        )
        self.assertEqual(optional["request_schema"]["schema"], legacy["request_schema"]["schema"])
        self.assertEqual(optional["response_schema"], legacy["response_schema"])
        self.assertNotIn("attachments", optional["request_schema"]["schema"]["properties"])
        self.assertEqual(
            optional["request_schema"]["schema"]["properties"]["schema_version"],
            {"type": "integer", "const": 1},
        )
        self.assertEqual(
            _independent_digest_vector(steward_plugin_id=manifest["id"], package=optional)[
                "package"
            ],
            AGENT_RUN_OPTIONAL_CONTEXT_FUNCTION_TOOLS_CONTRACT_DIGEST,
        )
        self.assertEqual(
            _independent_digest_vector(steward_plugin_id=manifest["id"], package=legacy)["package"],
            "sha256:487aa5124ea0788e7cdfddb28004660504105dd9e279ec2a08ccc3e4c1726ee5",
        )
