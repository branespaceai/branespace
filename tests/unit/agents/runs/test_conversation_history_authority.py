from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunBinding,
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_authority_selection import (
    SEQUENTIAL_AGENT_RUN_AUTHORITY_SELECTION_SCHEMA_ID,
    SequentialAgentRunAuthoritySelection,
    SequentialAgentRunAuthoritySelectionValidationError,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_bindings import (
    SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID,
    SequentialNativeToolBinding,
)
from branespace.kernel.domain.agents.sessions.conversation_history_authority import (
    CONVERSATION_HISTORY_DISCLOSURE_CLASS,
    CONVERSATION_HISTORY_EGRESS_AUTHORITY_SCOPE_SCHEMA_ID,
    ConversationHistoryEgressAuthorityScope,
    ConversationHistoryEgressAuthorityValidationError,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
    AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
    LEGACY_DISCLOSURE_CLASS,
    LEGACY_SELECTION_DIGEST,
    LEGACY_SELECTION_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_CONTRACT_DIGEST,
    AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
    PROVIDER_CLASS_CLOUD_API,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_AUTHORITY_SCOPE_SCHEMA_ID,
    WEB_SEARCH_CAPABILITY_NAME,
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
    WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search_authority import WebSearchAuthorityScope

AGENT_PROVIDER_ID = "ai.example.agent.default"
AGENT_PLUGIN_ID = "ai.example.agent"
MODEL_PROVIDER_ID = "ai.example.model.default"
MODEL_PLUGIN_ID = "ai.example.model"
MODEL_ID = "example-model"


class ConversationHistoryAuthorityTests(unittest.TestCase):
    def test_exact_scope_seals_profile_agent_model_binding_and_selection_contract(
        self,
    ) -> None:
        model_scope, binding = exact_parts(
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE
        )

        scope = ConversationHistoryEgressAuthorityScope.from_parts(
            execution_profile=binding.payload["execution_profile"],
            agent_provider_id=AGENT_PROVIDER_ID,
            agent_provider_plugin_id=AGENT_PLUGIN_ID,
            model_authority_scope=model_scope,
            agent_run_binding=binding,
        )

        self.assertEqual(
            scope.schema_id,
            CONVERSATION_HISTORY_EGRESS_AUTHORITY_SCOPE_SCHEMA_ID,
        )
        self.assertEqual(
            scope.schema_id,
            "agent.run.conversation_context_egress_authority_scope.v2",
        )
        self.assertEqual(
            CONVERSATION_HISTORY_DISCLOSURE_CLASS,
            "terminal_submitted_text_completed_outputs_and_selected_artifacts",
        )
        self.assertEqual(scope.payload["agent_run_binding_digest"], binding.digest)
        self.assertEqual(
            scope.payload["model_authority_scope"],
            {
                "schema_id": model_scope.schema_id,
                "scope": model_scope.payload,
                "digest": model_scope.digest,
            },
        )
        self.assertEqual(
            scope.payload["history_disclosure"],
            {"class": CONVERSATION_HISTORY_DISCLOSURE_CLASS},
        )
        self.assertEqual(
            scope.payload["selection_contract"],
            {
                "schema_id": AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
                "digest": AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
            },
        )
        self.assertEqual(
            scope.payload["artifact_selection_contract"],
            {
                "schema_id": AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_SCHEMA_ID,
                "digest": AGENT_SESSION_ARTIFACT_CONTEXT_SELECTION_CONTRACT_DIGEST,
            },
        )
        self.assertEqual(
            ConversationHistoryEgressAuthorityScope.from_payload(scope.payload),
            scope,
        )

    def test_all_and_only_conversation_context_profiles_are_supported(self) -> None:
        for profile in (
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
        ):
            model_scope, binding = exact_parts(profile)
            with self.subTest(profile=profile):
                scope = ConversationHistoryEgressAuthorityScope.from_parts(
                    execution_profile=profile,
                    agent_provider_id=AGENT_PROVIDER_ID,
                    agent_provider_plugin_id=AGENT_PLUGIN_ID,
                    model_authority_scope=model_scope,
                    agent_run_binding=binding,
                )
                self.assertEqual(scope.payload["execution_profile"], profile)

        model_scope, binding = exact_parts(AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE)
        with self.assertRaises(ConversationHistoryEgressAuthorityValidationError):
            ConversationHistoryEgressAuthorityScope.from_parts(
                execution_profile=AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
                agent_provider_id=AGENT_PROVIDER_ID,
                agent_provider_plugin_id=AGENT_PLUGIN_ID,
                model_authority_scope=model_scope,
                agent_run_binding=binding,
            )

        model_scope, binding = exact_parts(
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE
        )
        with self.assertRaises(ConversationHistoryEgressAuthorityValidationError):
            ConversationHistoryEgressAuthorityScope.from_parts(
                execution_profile=(
                    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
                ),
                agent_provider_id=AGENT_PROVIDER_ID,
                agent_provider_plugin_id=AGENT_PLUGIN_ID,
                model_authority_scope=model_scope,
                agent_run_binding=binding,
            )

    def test_historical_grant_is_inspectable_but_has_different_disclosure_identity(self):
        model, binding = exact_parts(
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE
        )
        current = ConversationHistoryEgressAuthorityScope.from_parts(
            execution_profile=binding.payload["execution_profile"],
            agent_provider_id=AGENT_PROVIDER_ID,
            agent_provider_plugin_id=AGENT_PLUGIN_ID,
            model_authority_scope=model,
            agent_run_binding=binding,
        )
        payload = to_json_compatible(current.payload)
        payload["history_disclosure"] = {"class": LEGACY_DISCLOSURE_CLASS}
        payload["selection_contract"] = {
            "schema_id": LEGACY_SELECTION_SCHEMA_ID,
            "digest": LEGACY_SELECTION_DIGEST,
        }
        old = ConversationHistoryEgressAuthorityScope.from_payload(payload)
        self.assertEqual(old.schema_id, current.schema_id)
        self.assertNotEqual(old.digest, current.digest)
        payload["selection_contract"] = to_json_compatible(current.payload["selection_contract"])
        with self.assertRaises(ConversationHistoryEgressAuthorityValidationError):
            ConversationHistoryEgressAuthorityScope.from_payload(payload)

    def test_unknown_fields_and_selection_contract_drift_are_rejected(self) -> None:
        model_scope, binding = exact_parts(
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE
        )
        scope = ConversationHistoryEgressAuthorityScope.from_parts(
            execution_profile=binding.payload["execution_profile"],
            agent_provider_id=AGENT_PROVIDER_ID,
            agent_provider_plugin_id=AGENT_PLUGIN_ID,
            model_authority_scope=model_scope,
            agent_run_binding=binding,
        )
        with_unknown = to_json_compatible(scope.payload)
        with_unknown["ambient_context"] = True
        with self.assertRaises(ConversationHistoryEgressAuthorityValidationError):
            ConversationHistoryEgressAuthorityScope.from_payload(with_unknown)

        drifted = to_json_compatible(scope.payload)
        drifted["selection_contract"]["digest"] = "sha256:" + ("f" * 64)
        with self.assertRaises(ConversationHistoryEgressAuthorityValidationError):
            ConversationHistoryEgressAuthorityScope.from_payload(drifted)

        drifted_artifact_policy = to_json_compatible(scope.payload)
        drifted_artifact_policy["artifact_selection_contract"]["digest"] = "sha256:" + ("d" * 64)
        with self.assertRaises(ConversationHistoryEgressAuthorityValidationError):
            ConversationHistoryEgressAuthorityScope.from_payload(drifted_artifact_policy)

        legacy_generated_only_scope = to_json_compatible(scope.payload)
        legacy_generated_only_scope.pop("artifact_selection_contract")
        legacy_generated_only_scope["schema_version"] = 1
        with self.assertRaises(ConversationHistoryEgressAuthorityValidationError):
            ConversationHistoryEgressAuthorityScope.from_payload(legacy_generated_only_scope)

        legacy_text_only_scope = to_json_compatible(scope.payload)
        legacy_text_only_scope["history_disclosure"]["class"] = "completed_conversation_text"
        with self.assertRaises(ConversationHistoryEgressAuthorityValidationError):
            ConversationHistoryEgressAuthorityScope.from_payload(legacy_text_only_scope)

    def test_binding_or_nested_model_scope_mismatch_is_rejected(self) -> None:
        profile = AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE
        model_scope, binding = exact_parts(profile)
        different_model_scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=MODEL_PROVIDER_ID,
            provider_plugin_id=MODEL_PLUGIN_ID,
            provider_class=PROVIDER_CLASS_CLOUD_API,
            model_id="different-model",
            data_egress_class=DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
            connection_type_id=None,
        )
        with self.assertRaises(ConversationHistoryEgressAuthorityValidationError):
            ConversationHistoryEgressAuthorityScope.from_parts(
                execution_profile=profile,
                agent_provider_id=AGENT_PROVIDER_ID,
                agent_provider_plugin_id=AGENT_PLUGIN_ID,
                model_authority_scope=different_model_scope,
                agent_run_binding=binding,
            )

        scope = ConversationHistoryEgressAuthorityScope.from_parts(
            execution_profile=profile,
            agent_provider_id=AGENT_PROVIDER_ID,
            agent_provider_plugin_id=AGENT_PLUGIN_ID,
            model_authority_scope=model_scope,
            agent_run_binding=binding,
        )
        drifted = to_json_compatible(scope.payload)
        drifted["model_authority_scope"]["digest"] = "sha256:" + ("e" * 64)
        with self.assertRaises(ConversationHistoryEgressAuthorityValidationError):
            ConversationHistoryEgressAuthorityScope.from_payload(drifted)

    def test_v2_authority_selection_is_canonical(self) -> None:
        selection = exact_sequential_selection()

        rebuilt = SequentialAgentRunAuthoritySelection(selection.payload)

        self.assertEqual(rebuilt.digest, selection.digest)

    def test_v2_authority_selection_rejects_profile_model_and_native_role_drift(self) -> None:
        selection = exact_sequential_selection()

        unsupported = to_json_compatible(selection.payload)
        unsupported["execution_profile"] = (
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE
        )
        with self.assertRaises(SequentialAgentRunAuthoritySelectionValidationError):
            SequentialAgentRunAuthoritySelection(unsupported)

        model_drift = to_json_compatible(selection.payload)
        model_drift["model_provider"]["model_id"] = "different-model"
        with self.assertRaises(SequentialAgentRunAuthoritySelectionValidationError):
            SequentialAgentRunAuthoritySelection(model_drift)

        role_drift = to_json_compatible(selection.payload)
        role_drift["image_generation_binding"] = role_drift["web_search_binding"]
        with self.assertRaises(SequentialAgentRunAuthoritySelectionValidationError):
            SequentialAgentRunAuthoritySelection(role_drift)


def exact_parts(profile: str) -> tuple[ModelInferenceAuthorityScope, AgentRunBinding]:
    model_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=MODEL_PROVIDER_ID,
        provider_plugin_id=MODEL_PLUGIN_ID,
        provider_class=PROVIDER_CLASS_CLOUD_API,
        model_id=MODEL_ID,
        data_egress_class=DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
        connection_type_id=None,
    )
    requirement = AgentRunModelRequirementDescriptor(
        provider_id=AGENT_PROVIDER_ID,
        provider_plugin_id=AGENT_PLUGIN_ID,
        execution_profile=profile,
    )
    binding = AgentRunBinding.from_parts(
        execution_profile=profile,
        agent_provider_id=AGENT_PROVIDER_ID,
        agent_provider_plugin_id=AGENT_PLUGIN_ID,
        agent_activated_manifest_digest="sha256:" + ("a" * 64),
        model_provider_id=MODEL_PROVIDER_ID,
        model_provider_plugin_id=MODEL_PLUGIN_ID,
        model_activated_manifest_digest="sha256:" + ("b" * 64),
        model_provider_class=PROVIDER_CLASS_CLOUD_API,
        model_data_egress_class=DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
        model_connection_type_id=None,
        selected_model_id=MODEL_ID,
        model_authority_scope_digest=model_scope.digest,
        runtime_requirement_digest=requirement.digest,
    )
    return model_scope, binding


def exact_sequential_selection() -> SequentialAgentRunAuthoritySelection:
    model_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=MODEL_PROVIDER_ID,
        provider_plugin_id=MODEL_PLUGIN_ID,
        provider_class=PROVIDER_CLASS_CLOUD_API,
        model_id=MODEL_ID,
        data_egress_class=DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
        connection_type_id=None,
    )
    web_scope = WebSearchAuthorityScope.from_parts(
        provider_id="ai.example.web.default",
        provider_plugin_id="ai.example.web",
        provider_class=PROVIDER_CLASS_CLOUD_API,
        model_id=MODEL_ID,
        data_egress_class=DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
        connection_type_id="provider.example.account.v1",
    )
    web_binding = SequentialNativeToolBinding(
        {
            "schema_id": SEQUENTIAL_WEB_SEARCH_BINDING_SCHEMA_ID,
            "schema_version": 1,
            "capability_name": WEB_SEARCH_CAPABILITY_NAME,
            "provider_id": "ai.example.web.default",
            "provider_plugin_id": "ai.example.web",
            "model_id": MODEL_ID,
            "activated_manifest_digest": "sha256:" + "c" * 64,
            "runtime_artifact_revision": "sha256:" + "d" * 64,
            "contract_steward_plugin_id": WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": WEB_SEARCH_CONTRACT_ID,
            "contract_digest": WEB_SEARCH_CONTRACT_DIGEST,
            "runtime_sidecar_steward_plugin_id": WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID,
            "runtime_sidecar_contract_id": WEB_SEARCH_CONTRACT_ID,
            "runtime_sidecar_contract_digest": WEB_SEARCH_CONTRACT_DIGEST,
            "provider_class": PROVIDER_CLASS_CLOUD_API,
            "data_egress_class": DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
            "connection_type_id": "provider.example.account.v1",
            "authority_scope_schema_id": WEB_SEARCH_AUTHORITY_SCOPE_SCHEMA_ID,
            "authority_scope_digest": web_scope.digest,
        }
    )
    return SequentialAgentRunAuthoritySelection(
        {
            "schema_id": SEQUENTIAL_AGENT_RUN_AUTHORITY_SELECTION_SCHEMA_ID,
            "schema_version": 1,
            "execution_profile": (
                AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE
            ),
            "agent_provider": {
                "provider_id": AGENT_PROVIDER_ID,
                "provider_plugin_id": AGENT_PLUGIN_ID,
            },
            "model_provider": {
                "provider_id": MODEL_PROVIDER_ID,
                "provider_plugin_id": MODEL_PLUGIN_ID,
                "model_id": MODEL_ID,
            },
            "model_authority_scope": {
                "schema_id": model_scope.schema_id,
                "scope": model_scope.payload,
                "digest": model_scope.digest,
            },
            "image_generation_binding": None,
            "web_search_binding": web_binding.payload,
        }
    )


if __name__ == "__main__":
    unittest.main()
