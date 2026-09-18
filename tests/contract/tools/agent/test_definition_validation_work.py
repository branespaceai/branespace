"""Model scope construction validates each current definition once, without caching."""

from __future__ import annotations

import unittest
from unittest.mock import patch
from uuid import UUID

from branespace.kernel.domain.agent_tools.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    ModelToolsAuthorityScope,
)
from branespace.kernel.domain.agent_tools.declarations import definitions as definition_module
from branespace.kernel.domain.agent_tools.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.agent_tools.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.agent_tools.declarations.definitions import (
    AgentToolDefinition,
    tool_definition_set_digest,
)
from branespace.kernel.domain.agent_tools.values.json_values import tool_value_digest
from branespace.kernel.domain.agent_tools.values.primitives import AgentToolContractValidationError
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope

from .test_binding_authority import (
    remote_binding_payload,
    typed_binding_payload,
)


def binding_set(kinds=("remote", "remote", "remote")):
    bindings = []
    for ordinal, kind in enumerate(kinds, 1):
        value = typed_binding_payload() if kind == "typed" else remote_binding_payload()
        value.update(binding_id=str(UUID(int=ordinal)), ordinal=ordinal)
        definition = AgentToolDefinition.create(
            tool_alias=f"tool_{ordinal:04d}",
            public_name=value["public_name"],
            public_description=value["public_description"],
            arguments_schema=AgentToolArgumentsSchema.from_canonical_json(
                value["arguments_schema_canonical_json"]
            ),
        )
        value.update({key: item for key, item in definition.payload.items() if key != "tool_alias"})
        if kind == "remote":
            value["remote_tool_id"] += str(ordinal)
            value["observed_remote_definition_digest"] = tool_value_digest(
                "agent.tool.remote_definition.v1",
                {
                    key: value[key]
                    for key in (
                        "remote_tool_id",
                        "public_name",
                        "public_description",
                        "arguments_schema_digest",
                        "arguments_schema_canonical_json",
                    )
                },
            )
        bindings.append(SavedToolBinding(value))
    return SavedToolBindingSet(tuple(bindings))


def model():
    return ModelInferenceAuthorityScope.from_parts(
        provider_id="ai.branespace.fixture.model.default",
        provider_plugin_id="ai.branespace.fixture.model",
        provider_class="deterministic_test",
        model_id="fixture-model",
        data_egress_class="none",
        connection_type_id=None,
    )


def scope(bindings, profile=FUNCTION_TOOLS_PROFILE):
    return ModelToolsAuthorityScope.from_binding_set(
        execution_profile=profile,
        model=model(),
        bindings=bindings,
    )


class DefinitionValidationWorkTests(unittest.TestCase):
    def test_each_scope_operation_parses_each_definition_and_hashes_binding_set_once(self):
        bindings = binding_set()
        existing = scope(bindings)
        original_digest = SavedToolBindingSet.digest.fget
        original_definition = AgentToolDefinition.__post_init__
        for operation in (lambda: scope(bindings), lambda: existing.require_binding_set(bindings)):
            counts = {"digest": 0, "definition": 0}

            def digest(value, counts=counts):
                counts["digest"] += 1
                return original_digest(value)

            def definition(value, counts=counts):
                counts["definition"] += 1
                original_definition(value)

            with (
                patch.object(SavedToolBindingSet, "digest", property(digest)),
                patch.object(AgentToolDefinition, "__post_init__", definition),
                patch.object(
                    AgentToolArgumentsSchema,
                    "from_canonical_json",
                    wraps=AgentToolArgumentsSchema.from_canonical_json,
                ) as parse,
            ):
                operation()
            self.assertEqual(counts, {"digest": 1, "definition": 3})
            self.assertEqual(parse.call_count, 3)

    def test_scope_payload_keeps_original_definition_set_bytes_for_both_profiles(self):
        for kinds in ((), ("typed",), ("typed", "remote"), ("remote", "remote", "remote")):
            bindings = binding_set(kinds)
            expected = tool_definition_set_digest(
                bindings.digest, [item.definition.payload for item in bindings.bindings]
            )
            for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE):
                with self.subTest(kinds=kinds, profile=profile):
                    current = scope(bindings, profile)
                    self.assertEqual(
                        current.payload["tool_context"]["tool_definition_set_digest"], expected
                    )
                    self.assertEqual(
                        current.payload["tool_context"]["saved_profile_tool_binding_set_digest"],
                        bindings.digest,
                    )
                    current.require_binding_set(bindings)

    def test_replaced_current_definition_fields_are_revalidated(self):
        mutations = (
            {"public_name": ""},
            {"public_description": "x" * 2049},
            {"arguments_schema_canonical_json": '{ "type":"object"}'},
            {"arguments_schema_canonical_json": "{}"},
            {"arguments_schema_canonical_json": "x" * 65537},
            {"arguments_schema_digest": "sha256:" + "0" * 64},
            {"definition_digest": "sha256:" + "0" * 64},
            {"ordinal": 0},
        )
        for mutation in mutations:
            with self.subTest(fields=tuple(mutation)):
                bindings = binding_set(("remote",))
                current = scope(bindings)
                binding = bindings.bindings[0]
                object.__setattr__(binding, "payload", dict(binding.payload) | mutation)
                with self.assertRaises(AgentToolContractValidationError):
                    scope(bindings)
                # Pass only the changed set hash, isolating definition validation.
                context = dict(current.payload["tool_context"])
                context["saved_profile_tool_binding_set_digest"] = bindings.digest
                current = ModelToolsAuthorityScope(
                    current.schema_id, dict(current.payload) | {"tool_context": context}
                )
                with self.assertRaises(AgentToolContractValidationError):
                    current.require_binding_set(bindings)
                with self.assertRaises(AgentToolContractValidationError):
                    _ = binding.definition

    def test_duplicate_alias_order_is_still_rejected(self):
        bindings = binding_set()
        object.__setattr__(bindings, "bindings", tuple(reversed(bindings.bindings)))
        with self.assertRaisesRegex(
            AgentToolContractValidationError, "tool_definition_order_invalid"
        ):
            scope(bindings)

    def test_definition_set_byte_limit_remains_inclusive(self):
        bindings = binding_set()
        size = len(canonical_json_bytes([item.definition.payload for item in bindings.bindings]))
        with patch.object(definition_module, "MAX_DEFINITION_SET_BYTES", size):
            current = scope(bindings)
            current.require_binding_set(bindings)
        with patch.object(definition_module, "MAX_DEFINITION_SET_BYTES", size - 1):
            with self.assertRaises(AgentToolContractValidationError):
                scope(bindings)
            with self.assertRaises(AgentToolContractValidationError):
                current.require_binding_set(bindings)
