import unittest

from branespace.kernel.domain.tools.agent.authority.read_authority import (
    TypedToolReadAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBinding
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError

from .test_binding_authority import typed_binding_payload


class TypedReadAuthorityTests(unittest.TestCase):
    def test_scope_pins_provider_policy_and_resource_but_not_display_or_agent_identity(self):
        binding = SavedToolBinding(typed_binding_payload())
        scope = TypedToolReadAuthorityScope(binding)
        self.assertEqual(scope.schema_id, "agent.tool.read.authority_scope.v1")
        self.assertEqual(scope.payload["provider_id"], binding.payload["provider_id"])
        self.assertEqual(scope.payload["contract_digest"], binding.payload["contract_digest"])
        self.assertEqual(scope.payload["effective_policy"], binding.payload["effective_policy"])
        for name in (
            "binding_id",
            "ordinal",
            "public_name",
            "public_description",
            "model_tool_compatibility_digest",
            "options_snapshot_id",
            "definition_digest",
        ):
            self.assertNotIn(name, scope.payload)
        with self.assertRaises(TypeError):
            scope.payload["provider_id"] = "substitution"

    def test_write_effect_cannot_receive_a_read_scope(self):
        value = typed_binding_payload()
        value["effective_policy"] = dict(value["effective_policy"]) | {
            "effect_floor": "idempotent_write"
        }
        with self.assertRaises(AgentToolContractValidationError):
            TypedToolReadAuthorityScope(SavedToolBinding(value))
