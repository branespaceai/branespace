from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.agent_run_contracts import (
    AgentRunBinding,
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.agents.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.conversation_history_authority import (
    CONVERSATION_HISTORY_DISCLOSURE_CLASS,
    CONVERSATION_HISTORY_EGRESS_AUTHORITY_SCOPE_SCHEMA_ID,
    ConversationHistoryEgressAuthorityScope,
    ConversationHistoryEgressAuthorityValidationError,
)
from branespace.kernel.domain.agents.session_turns import (
    AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID,
    AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
)
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_EXTERNAL_PROVIDER,
    PROVIDER_CLASS_CLOUD_API,
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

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
            ConversationHistoryEgressAuthorityScope.from_payload(scope.payload),
            scope,
        )

    def test_both_and_only_history_profiles_are_supported(self) -> None:
        for profile in (
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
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


if __name__ == "__main__":
    unittest.main()
