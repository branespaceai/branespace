from __future__ import annotations

import hashlib
import json
import unittest

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SequentialRunChallengeValidationError,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_OPTIONAL_CONTEXT_FUNCTION_TOOLS_CONTRACT_DIGEST,
    AgentRunSequentialRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.sessions import history_contracts
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrantRecord
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    function_tool_request_schema_id,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    CONTEXTUAL_MODEL_TOOLS_SCOPE_ID,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    MODEL_TOOLS_SCOPE_ID,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
    UNIFIED_MODEL_TOOLS_SCOPE_ID,
    FunctionToolContextEgressAuthorityScope,
    McpAuthorityScope,
    ModelToolsAuthorityScope,
    ToolUseAuthorityScope,
    function_tool_profile_accepts_artifacts,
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
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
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
    def test_saved_root_excludes_descendant_authority_and_is_immutable(self):
        value = typed_binding_payload()
        binding = SavedToolBinding(value)
        bindings = SavedToolBindingSet((binding,))
        digest = bindings.digest
        value["effective_policy"]["risk_floor"] = "critical"
        self.assertEqual(bindings.digest, digest)
        for field in (
            "authority_scope",
            "grant",
            "job_id",
            "run_id",
            "worker_generation",
            "operation_approval",
            "invocation_seal",
            "request_commitment",
        ):
            with self.subTest(field=field), self.assertRaises(AgentToolContractValidationError):
                SavedToolBinding(to_json_compatible(binding.payload) | {field: DIGEST})
        with self.assertRaises(TypeError):
            binding.payload["source_id"] = "replacement"
        self.assertNotIn("Read document", repr(binding))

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

    def test_order_duplicates_and_snapshot_mixing_are_rejected(self):
        first = SavedToolBinding(typed_binding_payload())
        second_payload = typed_binding_payload() | {
            "binding_id": OTHER_IDENTITY,
            "ordinal": 2,
            "projection_id": "ai.branespace.fixture.reader.read_other",
        }
        second_payload["definition_digest"] = AgentToolDefinition.create(
            tool_alias="tool_0002",
            public_name=second_payload["public_name"],
            public_description=second_payload["public_description"],
            arguments_schema=projections()[0].arguments_schema,
        ).payload["definition_digest"]
        second = SavedToolBinding(second_payload)
        self.assertEqual(len(SavedToolBindingSet((first, second)).bindings), 2)
        for items in (
            (first, first),
            (second, first),
            (second,),
            (
                first,
                SavedToolBinding(second_payload | {"tool_options_snapshot_id": OTHER_IDENTITY}),
            ),
            (
                first,
                SavedToolBinding(
                    second_payload | {"projection_id": first.payload["projection_id"]}
                ),
            ),
        ):
            with (
                self.subTest(items=len(items)),
                self.assertRaises(AgentToolContractValidationError),
            ):
                SavedToolBindingSet(items)
        self.assertIsInstance(SavedToolBindingSet(()).digest, str)

    def test_request_commitment_is_exact_and_does_not_create_missing_arguments(self):
        binding = SavedToolBinding(typed_binding_payload())
        omitted = binding.request_commitment({"document_id": "one"})
        supplied = binding.request_commitment({"document_id": "one", "include_title": False})
        self.assertNotEqual(omitted, supplied)
        self.assertEqual(
            supplied, binding.request_commitment({"include_title": False, "document_id": "one"})
        )
        for value in (
            {},
            {"document_id": "one", "provider_id": "another"},
            {"document_id": "one", "include_title": 0},
        ):
            with self.subTest(value=value), self.assertRaises(AgentToolContractValidationError):
                binding.request_commitment(value)

    def test_authentication_presence_matrix_and_remote_floors(self):
        for authentication in ("none", "static_bearer", "oauth_bearer"):
            payload = remote_binding_payload(authentication)
            binding = SavedToolBinding(payload)
            tool_scope(SavedToolBindingSet((binding,)))
            for field in (
                "connection_binding_digest",
                "remote_client_binding_digest",
                "remote_source_binding_digest",
                "observed_catalog_digest",
                "remote_endpoint_projection_digest",
                "endpoint_digest",
                "remote_client_options_snapshot_id",
            ):
                with (
                    self.subTest(authentication=authentication, field=field),
                    self.assertRaises(AgentToolContractValidationError),
                ):
                    SavedToolBinding(payload | {field: None})
            if authentication != "none":
                with self.assertRaises(AgentToolContractValidationError):
                    SavedToolBinding(
                        payload | {"recipient_confidentiality_acceptance_digest": None}
                    )
        for mutation in (
            {"authentication_class": "static_bearer"},
            {"authorization_binding_digest": DIGEST},
            {"bearer_response_guard_digest": DIGEST},
            {"remote_tool_id": "hidden"},
            {"ordinal": True},
            {"result_schema_canonical_json": None},
        ):
            with (
                self.subTest(mutation=mutation),
                self.assertRaises(AgentToolContractValidationError),
            ):
                SavedToolBinding(typed_binding_payload() | mutation)
        payload = remote_binding_payload()
        for field, lowered in (
            ("risk_floor", "high"),
            ("effect_floor", "read_only"),
            ("operation_approval_class", "run_delegated"),
        ):
            with self.subTest(field=field), self.assertRaises(AgentToolContractValidationError):
                SavedToolBinding(
                    payload
                    | {"effective_policy": dict(payload["effective_policy"]) | {field: lowered}}
                )

    def test_optional_artifact_profile_has_fixed_mode_and_request_contract(self):
        for profile, allowed, request in (
            (FUNCTION_TOOLS_PROFILE, (True, False), "agent.run.request.sequential_conversation.v2"),
            (
                CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
                (False, True),
                "agent.run.request.sequential_conversation_contextual.v3",
            ),
            (
                OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
                (True, True),
                "agent.run.request.sequential_conversation_contextual.v4",
            ),
            (
                INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
                (True, True),
                "agent.run.request.sequential_conversation_contextual.v4",
            ),
            (
                UNIFIED_FUNCTION_TOOLS_PROFILE,
                (True, True),
                "agent.run.request.sequential_conversation_contextual.v4",
            ),
        ):
            with self.subTest(profile=profile):
                self.assertEqual(function_tool_request_schema_id(profile), request)
                for artifacts in (False, True):
                    self.assertEqual(
                        function_tool_profile_accepts_artifacts(profile, artifacts),
                        allowed[int(artifacts)],
                    )
                with self.assertRaises(AgentToolContractValidationError):
                    function_tool_profile_accepts_artifacts(profile, 1)
        with self.assertRaises(AgentToolContractValidationError):
            function_tool_profile_accepts_artifacts("agent.run.unknown.v1", False)
        with self.assertRaises(SequentialRunChallengeValidationError):
            function_tool_request_schema_id("agent.run.unknown.v1")

    def test_optional_artifact_model_scope_cannot_borrow_legacy_grants(self):
        bindings = SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
        optional = model_scope(bindings, OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE)
        self.assertEqual(optional.schema_id, OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID)
        self.assertEqual(
            optional.payload["tool_context"]["model_contract_id"], "model.infer.contextual_tools.v2"
        )
        for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE):
            legacy = model_scope(bindings, profile)
            with self.subTest(profile=profile):
                self.assertNotEqual(optional.digest, legacy.digest)
                with self.assertRaises(AgentToolContractValidationError):
                    ModelToolsAuthorityScope(legacy.schema_id, optional.payload)
                with self.assertRaises(AgentToolContractValidationError):
                    ModelToolsAuthorityScope(optional.schema_id, legacy.payload)

    def test_instruction_profile_requires_new_scope_without_borrowing_any_legacy_grant(self):
        bindings = SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
        current = model_scope(bindings, INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE)
        self.assertEqual(current.schema_id, INSTRUCTION_CONTEXT_MODEL_TOOLS_SCOPE_ID)
        self.assertEqual(
            current.payload["tool_context"]["model_contract_id"], "model.infer.contextual_tools.v3"
        )
        for profile in (
            FUNCTION_TOOLS_PROFILE,
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        ):
            with self.subTest(profile=profile):
                old = model_scope(bindings, profile)
                self.assertNotEqual(current.digest, old.digest)
                with self.assertRaises(AgentToolContractValidationError):
                    ModelToolsAuthorityScope(old.schema_id, current.payload)
                with self.assertRaises(AgentToolContractValidationError):
                    ModelToolsAuthorityScope(current.schema_id, old.payload)
        requirement = AgentRunSequentialRuntimeRequirementDescriptor(
            provider_id="ai.example.agent",
            provider_plugin_id="ai.example",
            execution_profile=INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        )
        self.assertEqual(
            requirement.payload["model_contract_id"], "model.infer.contextual_tools.v3"
        )
        self.assertEqual(
            requirement.digest,
            "sha256:3c1fdf23c50d95d891691f1a9ad36cf708bfbbd24d5bf6840a2d6befdf562aad",
        )

    def test_unified_profile_requires_exact_new_model_scope_and_preserves_saved_context(self):
        bindings = SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
        current = model_scope(bindings, UNIFIED_FUNCTION_TOOLS_PROFILE)
        self.assertEqual(current.schema_id, UNIFIED_MODEL_TOOLS_SCOPE_ID)
        self.assertEqual(
            current.payload["tool_context"]["model_contract_id"], "model.infer.contextual_tools.v4"
        )
        for profile in (
            FUNCTION_TOOLS_PROFILE,
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        ):
            with self.subTest(profile=profile):
                old = model_scope(bindings, profile)
                self.assertNotEqual(current.digest, old.digest)
                for key in ("saved_profile_tool_binding_set_digest", "tool_definition_set_digest"):
                    self.assertEqual(
                        current.payload["tool_context"][key], old.payload["tool_context"][key]
                    )
                with self.assertRaises(AgentToolContractValidationError):
                    ModelToolsAuthorityScope(old.schema_id, current.payload)
                with self.assertRaises(AgentToolContractValidationError):
                    ModelToolsAuthorityScope(current.schema_id, old.payload)
        requirement = AgentRunSequentialRuntimeRequirementDescriptor(
            provider_id="ai.example.agent",
            provider_plugin_id="ai.example",
            execution_profile=UNIFIED_FUNCTION_TOOLS_PROFILE,
        )
        self.assertEqual(
            requirement.payload["model_contract_id"], "model.infer.contextual_tools.v4"
        )
        previous = AgentRunSequentialRuntimeRequirementDescriptor(
            provider_id="ai.example.agent",
            provider_plugin_id="ai.example",
            execution_profile=INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
        )
        ignored = {"execution_profile", "model_contract_id", "model_contract_digest"}
        self.assertEqual(
            {key: value for key, value in requirement.payload.items() if key not in ignored},
            {key: value for key, value in previous.payload.items() if key not in ignored},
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

    def test_model_scopes_preserve_existing_grant_hash_encoding_and_do_not_substitute(self):
        bindings = SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
        text = model_scope(bindings)
        contextual = model_scope(bindings, CONTEXTUAL_FUNCTION_TOOLS_PROFILE)
        self.assertEqual(text.schema_id, MODEL_TOOLS_SCOPE_ID)
        self.assertEqual(contextual.schema_id, CONTEXTUAL_MODEL_TOOLS_SCOPE_ID)
        self.assertNotEqual(text.digest, contextual.digest)
        encoded = json.dumps(
            to_json_compatible(text.payload), sort_keys=True, separators=(",", ":")
        ).encode()
        self.assertIn(b"\\u00e8", encoded)
        self.assertEqual(text.digest, "sha256:" + hashlib.sha256(encoded).hexdigest())
        grant = ScopedPermissionGrantRecord(
            caller_plugin_id="ai.branespace.fixture.agent",
            capability_name="model.infer",
            risk_class="high",
            authority_scope_schema_id=text.schema_id,
            authority_scope=text.payload,
            authority_scope_digest=text.digest,
            granted_by="local.node.operator",
            granted_at="2026-09-06T00:00:00Z",
        )
        self.assertEqual(grant.to_grant().authority_scope_digest, text.digest)
        for schema_id in ("model.infer.authority_scope.v1", CONTEXTUAL_MODEL_TOOLS_SCOPE_ID):
            with (
                self.subTest(schema_id=schema_id),
                self.assertRaises(AgentToolContractValidationError),
            ):
                ModelToolsAuthorityScope(schema_id, text.payload)
        with self.assertRaises(AgentToolContractValidationError):
            model_scope(bindings, "agent.run.sequential.conversation_trusted_host.v1")
        for model_id in ("*", "a" * 256):
            with (
                self.subTest(model_id_length=len(model_id)),
                self.assertRaises(AgentToolContractValidationError),
            ):
                ModelToolsAuthorityScope(
                    text.schema_id, dict(text.payload) | {"model": {"model_id": model_id}}
                )

    def test_context_scope_requires_exact_model_root_profile_and_v3(self):
        bindings = SavedToolBindingSet((SavedToolBinding(typed_binding_payload()),))
        model = model_scope(bindings)
        payload = {
            "schema_version": 3,
            "execution_profile": FUNCTION_TOOLS_PROFILE,
            "agent_provider": {
                "provider_id": "ai.branespace.fixture.agent.default",
                "provider_plugin_id": "ai.branespace.fixture.agent",
            },
            "model_tools_authority_scope": {
                "schema_id": model.schema_id,
                "canonical_scope": to_json_compatible(model.payload),
                "digest": model.digest,
            },
            "agent_run_binding_v2_digest": DIGEST,
            "saved_profile_tool_binding_set_digest": bindings.digest,
            "history_disclosure": {
                "class": history_contracts.CONVERSATION_HISTORY_DISCLOSURE_CLASS
            },
            "selection_contract": {
                "schema_id": history_contracts.AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
                "digest": history_contracts.CONVERSATION_HISTORY_SELECTION_DIGEST,
            },
            "artifact_selection_contract": {
                "schema_id": "conversation.turn.artifact_context_selection.v1",
                "digest": DIGEST,
            },
        }
        self.assertTrue(FunctionToolContextEgressAuthorityScope(payload).digest)
        for mutation in (
            {"schema_version": 2},
            {"execution_profile": CONTEXTUAL_FUNCTION_TOOLS_PROFILE},
            {"saved_profile_tool_binding_set_digest": OTHER_DIGEST},
            {
                "model_tools_authority_scope": payload["model_tools_authority_scope"]
                | {"digest": OTHER_DIGEST}
            },
        ):
            with (
                self.subTest(mutation=mutation),
                self.assertRaises(AgentToolContractValidationError),
            ):
                FunctionToolContextEgressAuthorityScope(payload | mutation)

    def test_mcp_catalog_and_invoke_authority_are_independent(self):
        for authentication in ("none", "static_bearer", "oauth_bearer"):
            binding = remote_binding_payload(authentication)
            for invoke, family in ((False, "mcp.catalog.read"), (True, "mcp.tool.invoke")):
                payload = mcp_scope_payload(binding, invoke=invoke)
                scope = McpAuthorityScope(family + ".authority_scope.v1", payload)
                self.assertTrue(scope.digest)
                for mutation in (
                    {"network_policy_class": "none"},
                    {"connection_binding_digest": None},
                    {"data_egress_class": "none"},
                    {"remote_client_binding_digest": None},
                    {"schema_version": True},
                ):
                    with (
                        self.subTest(
                            authentication=authentication, family=family, mutation=mutation
                        ),
                        self.assertRaises(AgentToolContractValidationError),
                    ):
                        McpAuthorityScope(scope.schema_id, payload | mutation)
                with self.assertRaises(AgentToolContractValidationError):
                    McpAuthorityScope(
                        ("mcp.catalog.read" if invoke else "mcp.tool.invoke")
                        + ".authority_scope.v1",
                        payload,
                    )


class ExecutionBindingCompatibilityTests(unittest.TestCase):
    def test_v1_digest_is_unchanged_and_v2_scope_pins_service_authority(self):
        from branespace.kernel.domain.tools.agent.authority.execution_authority import (
            TypedToolExecutionAuthorityScope,
        )

        legacy = typed_binding_payload()
        self.assertEqual(
            SavedToolBinding(legacy).digest,
            "sha256:5c3ec7267514dc561b09da9c16f7b31e97f20db3d02c0cc25261f53e947a579f",
        )
        payload = legacy | {
            "schema_id": "agent.tool.binding.v2",
            "schema_version": 2,
            "execution_context_digest": DIGEST,
            "host_service_bindings": [
                {"service_id": "fixture.service.v1", "binding_fingerprint": DIGEST}
            ],
        }
        binding = SavedToolBinding(payload)
        changed = SavedToolBinding(
            payload
            | {
                "host_service_bindings": [
                    {"service_id": "fixture.service.v1", "binding_fingerprint": OTHER_DIGEST}
                ]
            }
        )
        self.assertNotEqual(binding.digest, changed.digest)
        self.assertNotEqual(
            TypedToolExecutionAuthorityScope(binding).digest,
            TypedToolExecutionAuthorityScope(changed).digest,
        )
        self.assertNotEqual(
            model_scope(SavedToolBindingSet((binding,))).digest,
            model_scope(SavedToolBindingSet((changed,))).digest,
        )
        for update in (
            {"schema_id": "agent.tool.binding.v1", "schema_version": 1},
            {"execution_context_digest": None},
            {
                "host_service_bindings": [
                    {
                        "service_id": "fixture.service.v1",
                        "binding_fingerprint": DIGEST,
                        "risk": "low",
                    }
                ]
            },
        ):
            with self.assertRaises(AgentToolContractValidationError):
                SavedToolBinding(payload | update)
