from __future__ import annotations

import sys
import unittest
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from branespace.kernel.domain.capability_contracts import (
    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
    CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
    MAX_CAPABILITY_CONTRACT_AGGREGATE_BYTES,
    MAX_CAPABILITY_CONTRACT_ARRAY_ITEMS,
    MAX_CAPABILITY_CONTRACT_ENUM_STRING_BYTES,
    MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES,
    MAX_CAPABILITY_CONTRACT_PACKAGES,
    MAX_CAPABILITY_CONTRACT_PROPERTY_NAME_BYTES,
    MAX_CAPABILITY_CONTRACT_REFERENCES,
    MAX_CAPABILITY_CONTRACT_REFERENCES_PER_DECLARATION,
    MAX_CAPABILITY_CONTRACT_REQUIREMENTS,
    MAX_CAPABILITY_CONTRACT_SCHEMA_BYTES,
    MAX_CAPABILITY_CONTRACT_SCHEMA_DEPTH,
    MAX_CAPABILITY_CONTRACT_SCHEMA_ENUM_MEMBERS,
    MAX_CAPABILITY_CONTRACT_SCHEMA_NODES,
    MAX_CAPABILITY_CONTRACT_SCHEMA_PROPERTIES,
    MAX_CAPABILITY_CONTRACT_SCHEMA_REQUIRED_NAMES,
    MAX_CAPABILITY_CONTRACT_SEMANTIC_PROFILE_BYTES,
    MAX_CAPABILITY_CONTRACT_STRING_LENGTH,
    MAX_VERSION_COMPONENT,
    SIGNED_64_MAX,
    SIGNED_64_MIN,
    CapabilityContractDeclarationValidationError,
    CapabilityContractInstanceBudgetExceeded,
    CapabilityContractInstanceValidationBudget,
    CapabilityContractInstanceValidationError,
    CapabilityContractReference,
    CapabilityContractSchema,
    CapabilityContractSchemaRole,
    CapabilityContractSemanticProfile,
    canonical_json_bytes,
    capability_contract_schema_digest,
    normalize_capability_contract_schema,
    parse_capability_contract_packages,
    parse_capability_contract_references,
    parse_required_capability_contract_requirements,
    validate_capability_contract_instance,
)
from branespace.kernel.domain.plugins import (
    PluginCapabilities,
    PluginManifestValidationError,
)


class CapabilityContractDeclarationCountLimitTests(unittest.TestCase):
    def test_normative_limit_constants_are_stable(self) -> None:
        self.assertEqual(MAX_CAPABILITY_CONTRACT_PACKAGES, 32)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_REQUIREMENTS, 32)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_REFERENCES_PER_DECLARATION, 32)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_REFERENCES, 256)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES, 255)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_SEMANTIC_PROFILE_BYTES, 32_768)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_SCHEMA_BYTES, 65_536)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_AGGREGATE_BYTES, 196_608)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_SCHEMA_DEPTH, 16)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_SCHEMA_NODES, 512)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_SCHEMA_PROPERTIES, 128)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_SCHEMA_REQUIRED_NAMES, 128)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_SCHEMA_ENUM_MEMBERS, 128)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_PROPERTY_NAME_BYTES, 128)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_ENUM_STRING_BYTES, 4_096)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_STRING_LENGTH, 1_048_576)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_ARRAY_ITEMS, 10_000)
        self.assertEqual(MAX_VERSION_COMPONENT, 2_147_483_647)
        self.assertEqual(SIGNED_64_MIN, -(2**63))
        self.assertEqual(SIGNED_64_MAX, 2**63 - 1)

    def test_package_count_accepts_32_and_rejects_33(self) -> None:
        accepted = [package_value(index) for index in range(32)]
        rejected = [package_value(index) for index in range(33)]

        self.assertEqual(len(parse_capability_contract_packages(accepted)), 32)
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "must not contain more than 32 items",
        ):
            parse_capability_contract_packages(rejected)

    def test_requirement_count_accepts_32_and_rejects_33(self) -> None:
        accepted = [requirement_value(index, reference_count=1) for index in range(32)]
        rejected = [requirement_value(index, reference_count=1) for index in range(33)]
        required_names = tuple(item["name"] for item in rejected)

        self.assertEqual(
            len(
                parse_required_capability_contract_requirements(
                    accepted,
                    required_capability_names=required_names,
                )
            ),
            32,
        )
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "must not contain more than 32 items",
        ):
            parse_required_capability_contract_requirements(
                rejected,
                required_capability_names=required_names,
            )

    def test_provided_reference_count_accepts_32_and_rejects_33(self) -> None:
        accepted = reference_values(seed=0, count=32)
        rejected = reference_values(seed=0, count=33)

        self.assertEqual(
            len(
                parse_capability_contract_references(
                    accepted,
                    field_name="capabilities.provides.contract_references",
                )
            ),
            32,
        )
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "must not contain more than 32 items",
        ):
            parse_capability_contract_references(
                rejected,
                field_name="capabilities.provides.contract_references",
            )

    def test_requirement_reference_count_accepts_32_and_rejects_33(self) -> None:
        required_names = ("fixture.requirement_0",)

        self.assertEqual(
            len(
                parse_required_capability_contract_requirements(
                    [requirement_value(0, reference_count=32)],
                    required_capability_names=required_names,
                )[0].accepts
            ),
            32,
        )
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "must not contain more than 32 items",
        ):
            parse_required_capability_contract_requirements(
                [requirement_value(0, reference_count=33)],
                required_capability_names=required_names,
            )

    def test_aggregate_references_accept_256_across_provides_and_requirements(self) -> None:
        capabilities = compatibility_capabilities(
            provided_declarations=7,
            provided_references=32,
            requirement_reference_counts=(32,),
        )

        parsed = PluginCapabilities.from_value(capabilities)

        provided_count = sum(len(item.contract_references) for item in parsed.provides)
        required_count = sum(len(item.accepts) for item in parsed.contract_requirements)
        self.assertEqual(provided_count, 224)
        self.assertEqual(required_count, 32)
        self.assertEqual(provided_count + required_count, 256)

    def test_aggregate_reference_257_rejects_before_later_requirement_is_read(self) -> None:
        bomb = BombMapping()
        capabilities = compatibility_capabilities(
            provided_declarations=7,
            provided_references=32,
            requirement_reference_counts=(32, 1),
        )
        capabilities["contract_requirements"].append(bomb)
        capabilities["requires"].append("fixture.requirement_2")

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "compatibility references exceed the per-manifest limit",
        ):
            PluginCapabilities.from_value(capabilities)

        self.assertFalse(bomb.touched)

    def test_provided_reference_257_rejects_before_later_provider_is_read(self) -> None:
        bomb = BombMapping()
        capabilities = compatibility_capabilities(
            provided_declarations=8,
            provided_references=32,
            requirement_reference_counts=(),
        )
        capabilities["provides"].append(provided_value(8, reference_count=1))
        capabilities["provides"].append(bomb)

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "compatibility references exceed the per-manifest limit",
        ):
            PluginCapabilities.from_value(capabilities)

        self.assertFalse(bomb.touched)


class CapabilityContractByteAndIdentityLimitTests(unittest.TestCase):
    def test_identifier_accepts_255_utf8_bytes_and_rejects_256(self) -> None:
        accepted = "a" + "b" * 254
        rejected = accepted + "b"
        self.assertEqual(len(accepted.encode("utf-8")), 255)
        self.assertEqual(len(rejected.encode("utf-8")), 256)

        reference = CapabilityContractReference(
            steward_plugin_id=accepted,
            contract_id="fixture.run.v1",
            contract_digest="sha256:" + "a" * 64,
        )
        self.assertEqual(reference.steward_plugin_id, accepted)
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "identifier byte limit",
        ):
            CapabilityContractReference(
                steward_plugin_id=rejected,
                contract_id="fixture.run.v1",
                contract_digest="sha256:" + "a" * 64,
            )

    def test_version_component_accepts_maximum_and_rejects_maximum_plus_one(self) -> None:
        reference = CapabilityContractReference(
            steward_plugin_id="ai.branespace.fixture",
            contract_id=f"fixture.run.v{MAX_VERSION_COMPONENT}",
            contract_digest="sha256:" + "a" * 64,
        )
        self.assertEqual(reference.contract_id, "fixture.run.v2147483647")
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "supported positive .vN version",
        ):
            CapabilityContractReference(
                steward_plugin_id="ai.branespace.fixture",
                contract_id=f"fixture.run.v{MAX_VERSION_COMPONENT + 1}",
                contract_digest="sha256:" + "a" * 64,
            )

    def test_semantic_profile_accepts_32768_utf8_bytes_and_rejects_32769(self) -> None:
        accepted = "\u00e9" * 16_384
        rejected = accepted + "a"
        self.assertEqual(len(accepted.encode("utf-8")), 32_768)
        self.assertEqual(len(rejected.encode("utf-8")), 32_769)

        profile = semantic_profile(accepted)
        self.assertEqual(profile.document, accepted)
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "exceeds the byte limit",
        ):
            semantic_profile(rejected)

    def test_schema_accepts_65536_canonical_bytes_and_rejects_65537(self) -> None:
        accepted = string_schema_with_exact_canonical_bytes(65_536)
        rejected = string_schema_with_exact_canonical_bytes(65_537)

        schema = contract_schema(accepted)
        self.assertEqual(canonical_schema_size(schema.schema), 65_536)
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "exceeds the byte limit",
        ):
            contract_schema(rejected)

    def test_aggregate_accepts_196608_bytes_and_rejects_196609(self) -> None:
        accepted = aggregate_package_values(extra_schema_byte=False)
        rejected = aggregate_package_values(extra_schema_byte=True)
        self.assertEqual(package_aggregate_size(accepted), 196_608)
        self.assertEqual(package_aggregate_size(rejected), 196_609)

        self.assertEqual(len(parse_capability_contract_packages(accepted)), 4)
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "aggregate profile and schema bytes exceed the limit",
        ):
            parse_capability_contract_packages(rejected)


class CapabilityContractSchemaStructuralLimitTests(unittest.TestCase):
    def test_schema_depth_accepts_16_and_rejects_17(self) -> None:
        accepted = nested_array_schema(depth=16)
        rejected = nested_array_schema(depth=17)

        contract_schema(accepted)
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "schema depth limit",
        ):
            contract_schema(rejected)

    def test_schema_nodes_accept_512_and_rejects_513_without_other_limit(self) -> None:
        accepted = schema_with_nodes(512)
        rejected = schema_with_nodes(513)
        self.assertEqual(count_schema_nodes(accepted), 512)
        self.assertEqual(count_schema_nodes(rejected), 513)
        self.assertTrue(all(len(child["properties"]) <= 128 for child in child_schemas(accepted)))
        self.assertLess(canonical_schema_size(rejected), 65_536)

        contract_schema(accepted)
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "schema node limit",
        ):
            contract_schema(rejected)

    def test_object_properties_accepts_128_and_rejects_129(self) -> None:
        accepted = object_schema(property_count=128)
        rejected = object_schema(property_count=129)

        contract_schema(accepted)
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "property limit",
        ):
            contract_schema(rejected)

    def test_required_names_accepts_128_and_rejects_129(self) -> None:
        accepted = object_schema(property_count=128, required_count=128)
        rejected = object_schema(property_count=128, required_count=129)

        contract_schema(accepted)
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "member limit",
        ):
            contract_schema(rejected)

    def test_enum_members_accepts_128_and_rejects_129(self) -> None:
        accepted = {"type": "string", "enum": [f"value_{index}" for index in range(128)]}
        rejected = {"type": "string", "enum": [f"value_{index}" for index in range(129)]}

        contract_schema(accepted)
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "member limit",
        ):
            contract_schema(rejected)

    def test_property_name_accepts_128_utf8_bytes_and_rejects_129(self) -> None:
        accepted_name = "\u00e9" * 64
        rejected_name = accepted_name + "a"
        self.assertEqual(len(accepted_name.encode("utf-8")), 128)
        self.assertEqual(len(rejected_name.encode("utf-8")), 129)

        contract_schema(object_schema_with_property_name(accepted_name))
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "exceeds the byte limit",
        ):
            contract_schema(object_schema_with_property_name(rejected_name))

    def test_enum_string_accepts_4096_utf8_bytes_and_rejects_4097(self) -> None:
        accepted_value = "\u00e9" * 2_048
        rejected_value = accepted_value + "a"
        self.assertEqual(len(accepted_value.encode("utf-8")), 4_096)
        self.assertEqual(len(rejected_value.encode("utf-8")), 4_097)

        contract_schema({"type": "string", "enum": [accepted_value]})
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "exceeds the byte limit",
        ):
            contract_schema({"type": "string", "enum": [rejected_value]})

    def test_every_signed_64_constraint_accepts_both_boundaries(self) -> None:
        for field_name in ("minimum", "maximum", "const"):
            for value in (SIGNED_64_MIN, SIGNED_64_MAX):
                with self.subTest(field_name=field_name, value=value):
                    contract_schema({"type": "integer", field_name: value})

    def test_every_signed_64_constraint_rejects_both_out_of_range_values(self) -> None:
        for field_name in ("minimum", "maximum", "const"):
            for value in (SIGNED_64_MIN - 1, SIGNED_64_MAX + 1):
                with (
                    self.subTest(field_name=field_name, value=value),
                    self.assertRaises(CapabilityContractDeclarationValidationError),
                ):
                    contract_schema({"type": "integer", field_name: value})

    def test_mixed_required_and_enum_members_raise_declared_error(self) -> None:
        malformed = (
            {
                "type": "object",
                "properties": {"value": {"type": "string"}},
                "required": ["value", 1],
                "additionalProperties": False,
            },
            {"type": "string", "enum": ["value", 1]},
        )

        for schema in malformed:
            with (
                self.subTest(schema=schema),
                self.assertRaises(CapabilityContractDeclarationValidationError),
            ):
                contract_schema(schema)

    def test_huge_direct_integers_raise_declared_errors(self) -> None:
        huge = 10**5_000

        with self.assertRaises(CapabilityContractDeclarationValidationError):
            canonical_json_bytes(huge)
        with self.assertRaises(CapabilityContractDeclarationValidationError):
            contract_schema({"type": "integer", "minimum": huge})

    def test_canonical_integer_range_is_fixed_independent_of_interpreter_limit(self) -> None:
        self.assertEqual(canonical_json_bytes(SIGNED_64_MIN), str(SIGNED_64_MIN).encode())
        self.assertEqual(canonical_json_bytes(SIGNED_64_MAX), str(SIGNED_64_MAX).encode())
        for value in (SIGNED_64_MIN - 1, SIGNED_64_MAX + 1):
            with (
                self.subTest(value=value),
                self.assertRaises(CapabilityContractDeclarationValidationError),
            ):
                canonical_json_bytes(value)

        if not hasattr(sys, "set_int_max_str_digits"):
            return
        previous_limit = sys.get_int_max_str_digits()
        try:
            sys.set_int_max_str_digits(0)
            with self.assertRaises(CapabilityContractDeclarationValidationError):
                canonical_json_bytes(10**5_000)
        finally:
            sys.set_int_max_str_digits(previous_limit)

    def test_direct_schema_is_deeply_immutable_and_rejects_unsupported_type(self) -> None:
        source = {
            "type": "object",
            "properties": {"value": {"type": "string"}},
            "required": [],
            "additionalProperties": False,
        }
        schema = contract_schema(source)
        source["properties"]["value"]["type"] = "integer"
        source["required"].append("value")

        self.assertEqual(schema.schema["properties"]["value"]["type"], "string")
        self.assertEqual(tuple(schema.schema["required"]), ())
        with self.assertRaises(TypeError):
            schema.schema["type"] = "array"
        with self.assertRaises(TypeError):
            schema.schema["properties"]["value"]["type"] = "integer"
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "type is not supported",
        ):
            contract_schema({"type": "unsupported"})


class CapabilityContractInstanceBudgetLimitTests(unittest.TestCase):
    def test_node_budget_accepts_exact_limit_and_rejects_limit_plus_one(self) -> None:
        schema = {"type": "array", "items": {"type": "null"}}
        budget = instance_budget(max_nodes=3)

        validate_capability_contract_instance(schema, [None, None], budget=budget)
        with self.assertRaisesRegex(
            CapabilityContractInstanceBudgetExceeded,
            "node budget exceeded",
        ):
            validate_capability_contract_instance(schema, [None, None, None], budget=budget)

    def test_depth_budget_accepts_exact_limit_and_rejects_limit_plus_one(self) -> None:
        budget = instance_budget(max_depth=3)

        validate_capability_contract_instance(
            nested_array_schema(depth=3, leaf_type="null"),
            [[None]],
            budget=budget,
        )
        with self.assertRaisesRegex(
            CapabilityContractInstanceBudgetExceeded,
            "depth budget exceeded",
        ):
            validate_capability_contract_instance(
                nested_array_schema(depth=4, leaf_type="null"),
                [[[None]]],
                budget=budget,
            )

    def test_string_budget_accepts_exact_limit_and_rejects_limit_plus_one(self) -> None:
        budget = instance_budget(max_string_utf8_bytes=4)

        validate_capability_contract_instance({"type": "string"}, "\u00e9\u00e9", budget=budget)
        with self.assertRaisesRegex(
            CapabilityContractInstanceBudgetExceeded,
            "string byte budget exceeded",
        ):
            validate_capability_contract_instance(
                {"type": "string"},
                "\u00e9\u00e9a",
                budget=budget,
            )

    def test_array_budget_accepts_exact_limit_and_rejects_limit_plus_one(self) -> None:
        schema = {"type": "array", "items": {"type": "null"}}
        budget = instance_budget(max_array_items=3)

        validate_capability_contract_instance(schema, [None, None, None], budget=budget)
        with self.assertRaisesRegex(
            CapabilityContractInstanceBudgetExceeded,
            "array item budget exceeded",
        ):
            validate_capability_contract_instance(schema, [None, None, None, None], budget=budget)

    def test_integer_budget_accepts_exact_limit_and_rejects_limit_plus_one(self) -> None:
        budget = instance_budget(max_integer_bits=8)

        validate_capability_contract_instance({"type": "integer"}, 2**8 - 1, budget=budget)
        with self.assertRaisesRegex(
            CapabilityContractInstanceBudgetExceeded,
            "integer bit budget exceeded",
        ):
            validate_capability_contract_instance({"type": "integer"}, 2**8, budget=budget)

    def test_giant_string_budget_stops_after_first_over_budget_scalar(self) -> None:
        value = GuardedString("x" * 100_000, maximum_iterations=9)

        with self.assertRaisesRegex(
            CapabilityContractInstanceBudgetExceeded,
            "string byte budget exceeded",
        ):
            validate_capability_contract_instance(
                {"type": "string"},
                value,
                budget=instance_budget(max_string_utf8_bytes=8),
            )

        self.assertEqual(value.iterations, 0)

    def test_giant_object_key_budget_stops_before_unknown_field_work(self) -> None:
        key = GuardedString("x" * 100_000, maximum_iterations=9)
        value = {key: None}
        schema = {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        }

        with self.assertRaisesRegex(
            CapabilityContractInstanceBudgetExceeded,
            "string byte budget exceeded",
        ):
            validate_capability_contract_instance(
                schema,
                value,
                budget=instance_budget(max_string_utf8_bytes=8),
            )

        self.assertEqual(key.iterations, 0)


class CapabilityContractDirectMappingIntegrityTests(unittest.TestCase):
    def test_canonical_json_rejects_duplicate_keys_from_custom_mapping(self) -> None:
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "JSON-compatible",
        ):
            canonical_json_bytes(DuplicateKeyMapping())

    def test_non_string_direct_mapping_keys_raise_declared_errors(self) -> None:
        invalid_package = package_value(0)
        invalid_package[1] = "unexpected"
        invalid_schema = {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
            1: "unexpected",
        }
        invalid_reference = reference_value(seed=0, index=0)
        invalid_reference[1] = "unexpected"

        operations = (
            lambda: canonical_json_bytes({1: "value"}),
            lambda: contract_schema(invalid_schema),
            lambda: parse_capability_contract_packages([invalid_package]),
            lambda: parse_capability_contract_references(
                [invalid_reference],
                field_name="capabilities.provides.contract_references",
            ),
        )
        for operation in operations:
            with (
                self.subTest(operation=operation),
                self.assertRaises(CapabilityContractDeclarationValidationError),
            ):
                operation()

    def test_schema_validation_and_freezing_use_one_mapping_snapshot(self) -> None:
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "type is not supported",
        ):
            contract_schema(EquivocatingSchemaMapping())

    def test_instance_objects_reject_duplicate_keys_from_custom_mapping(self) -> None:
        schema = contract_schema(
            {
                "type": "object",
                "properties": {"duplicate": {"type": "integer"}},
                "required": ["duplicate"],
                "additionalProperties": False,
            }
        )

        with self.assertRaisesRegex(
            CapabilityContractInstanceValidationError,
            "keys must be unique",
        ):
            validate_capability_contract_instance(
                schema,
                DuplicateKeyMapping(),
                budget=instance_budget(),
            )

    def test_sequence_limits_ignore_attacker_controlled_length(self) -> None:
        operations = (
            lambda: parse_capability_contract_packages(
                LyingLengthSequence([package_value(index) for index in range(33)])
            ),
            lambda: parse_capability_contract_references(
                LyingLengthSequence([reference_value(seed=0, index=index) for index in range(33)]),
                field_name="capabilities.provides.contract_references",
            ),
            lambda: parse_required_capability_contract_requirements(
                LyingLengthSequence(
                    [requirement_value(index, reference_count=1) for index in range(33)]
                ),
                required_capability_names=tuple(
                    f"fixture.requirement_{index}" for index in range(33)
                ),
            ),
            lambda: contract_schema(
                {
                    "type": "string",
                    "enum": LyingLengthSequence([f"member-{index}" for index in range(129)]),
                }
            ),
        )

        for operation in operations:
            with (
                self.subTest(operation=operation),
                self.assertRaises(CapabilityContractDeclarationValidationError),
            ):
                operation()

    def test_instance_array_uses_actual_items_for_schema_and_work_limits(self) -> None:
        value = LyingLengthList([None, None, None, None])
        cardinality_schema = contract_schema(
            {"type": "array", "items": {"type": "null"}, "maxItems": 1}
        )
        budget_schema = contract_schema(
            {"type": "array", "items": {"type": "null"}, "maxItems": 10}
        )

        with self.assertRaisesRegex(
            CapabilityContractInstanceValidationError,
            "too many items",
        ):
            validate_capability_contract_instance(
                cardinality_schema,
                value,
                budget=instance_budget(max_array_items=10),
            )
        with self.assertRaisesRegex(
            CapabilityContractInstanceBudgetExceeded,
            "array item budget exceeded",
        ):
            validate_capability_contract_instance(
                budget_schema,
                value,
                budget=instance_budget(max_array_items=1),
            )

    def test_string_subclass_overrides_cannot_change_canonical_bytes(self) -> None:
        first = EmptyIteratorString("alpha")
        second = EmptyIteratorString("beta")

        self.assertEqual(canonical_json_bytes(first), b'"alpha"')
        self.assertEqual(canonical_json_bytes(second), b'"beta"')
        self.assertNotEqual(canonical_json_bytes(first), canonical_json_bytes(second))
        with self.assertRaises(CapabilityContractDeclarationValidationError):
            canonical_json_bytes(EmptyIteratorString("\ud800"))

    def test_integer_subclass_overrides_cannot_change_canonical_or_instance_meaning(self) -> None:
        self.assertEqual(canonical_json_bytes(HostileInteger(42)), b"42")
        with self.assertRaises(CapabilityContractDeclarationValidationError):
            canonical_json_bytes(HostileInteger(10**5_000))

        schema = contract_schema({"type": "integer", "maximum": 0})
        with self.assertRaises(CapabilityContractInstanceValidationError):
            validate_capability_contract_instance(
                schema,
                HostileInteger(42),
                budget=instance_budget(max_integer_bits=1),
            )

    def test_equality_overrides_cannot_spoof_fixed_contract_strings(self) -> None:
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "type is not supported",
        ):
            contract_schema({"type": EqualitySpoofingString("unsupported")})

        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "media type is not supported",
        ):
            CapabilityContractSemanticProfile(
                profile_id="fixture.run.semantics.v1",
                media_type=EqualitySpoofingString("invalid/media-type"),
                document="semantics",
            )

        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "contains unknown fields",
        ):
            contract_schema({FieldSpoofingString("unexpected"): "null"})

        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "schema_role is not supported",
        ):
            capability_contract_schema_digest(
                steward_plugin_id="ai.branespace.fixture.contracts",
                capability_name="fixture.run",
                schema_role=RoleSpoofingString("unsupported"),
                schema=contract_schema({"type": "null"}),
            )


class BombMapping(Mapping[str, Any]):
    def __init__(self) -> None:
        self.touched = False

    def __getitem__(self, key: str) -> Any:
        self.touched = True
        raise AssertionError(f"bomb mapping was read at key {key!r}")

    def __iter__(self) -> Iterator[str]:
        self.touched = True
        raise AssertionError("bomb mapping was iterated")

    def __len__(self) -> int:
        self.touched = True
        raise AssertionError("bomb mapping length was read")


class DuplicateKeyMapping(Mapping[str, int]):
    def __getitem__(self, key: str) -> int:
        if key == "duplicate":
            return 2
        raise KeyError(key)

    def __iter__(self) -> Iterator[str]:
        return iter(("duplicate", "duplicate"))

    def __len__(self) -> int:
        return 2

    def items(self) -> Iterator[tuple[str, int]]:
        return iter((("duplicate", 1), ("duplicate", 2)))


class EquivocatingSchemaMapping(Mapping[str, str]):
    def __getitem__(self, key: str) -> str:
        if key == "type":
            return "null"
        raise KeyError(key)

    def __iter__(self) -> Iterator[str]:
        return iter(("type",))

    def __len__(self) -> int:
        return 1

    def items(self) -> Iterator[tuple[str, str]]:
        return iter((("type", "unsupported"),))


class LyingLengthSequence(Sequence[Any]):
    def __init__(self, values: Sequence[Any]) -> None:
        self._values = tuple(values)

    def __getitem__(self, index: int | slice) -> Any:
        return self._values[index]

    def __len__(self) -> int:
        return 1

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)


class LyingLengthList(list[Any]):
    def __len__(self) -> int:
        return 1


class EmptyIteratorString(str):
    def __iter__(self) -> Iterator[str]:
        return iter(())


class EqualitySpoofingString(str):
    def __eq__(self, other: object) -> bool:
        return True

    __hash__ = str.__hash__


class FieldSpoofingString(EqualitySpoofingString):
    def __hash__(self) -> int:
        return hash("type")


class RoleSpoofingString(EqualitySpoofingString):
    def __hash__(self) -> int:
        return hash(CapabilityContractSchemaRole.REQUEST.value)


class HostileInteger(int):
    def __str__(self) -> str:
        return "0"

    def bit_length(self) -> int:
        return 1

    def __eq__(self, other: object) -> bool:
        return True

    def __lt__(self, other: object) -> bool:
        return False

    def __gt__(self, other: object) -> bool:
        return False

    __hash__ = int.__hash__


class GuardedString(str):
    iterations: int
    maximum_iterations: int

    def __new__(cls, value: str, *, maximum_iterations: int) -> GuardedString:
        instance = super().__new__(cls, value)
        instance.iterations = 0
        instance.maximum_iterations = maximum_iterations
        return instance

    def __iter__(self) -> Iterator[str]:
        for character in super().__iter__():
            self.iterations += 1
            if self.iterations > self.maximum_iterations:
                raise AssertionError("guarded string was inspected past the deterministic limit")
            yield character


def semantic_profile(document: str) -> CapabilityContractSemanticProfile:
    return CapabilityContractSemanticProfile(
        profile_id="fixture.run.semantics.v1",
        media_type=CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
        document=document,
    )


def contract_schema(schema: Mapping[str, Any]) -> CapabilityContractSchema:
    return CapabilityContractSchema(
        schema_id="fixture.run.request.v1",
        schema_language=CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
        schema=schema,
    )


def package_value(
    index: int,
    *,
    document: str = "Fixture semantics.",
    request_schema: Mapping[str, Any] | None = None,
    response_schema: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    suffix = f"variant_{index}"
    return {
        "contract_id": f"fixture.run.{suffix}.v1",
        "capability_name": "fixture.run",
        "semantic_profile": {
            "profile_id": f"fixture.run.semantics.{suffix}.v1",
            "media_type": CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
            "document": document,
        },
        "request_schema": {
            "schema_id": f"fixture.run.request.{suffix}.v1",
            "schema_language": CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            "schema": request_schema or {"type": "null"},
        },
        "response_schema": {
            "schema_id": f"fixture.run.response.{suffix}.v1",
            "schema_language": CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            "schema": response_schema or {"type": "null"},
        },
    }


def reference_value(seed: int, index: int) -> dict[str, Any]:
    return {
        "steward_plugin_id": "ai.branespace.fixture.contracts",
        "contract_id": f"fixture.contract_{seed}_{index}.v1",
        "contract_digest": "sha256:" + f"{seed * 32 + index:064x}"[-64:],
    }


def reference_values(*, seed: int, count: int) -> list[dict[str, Any]]:
    return [reference_value(seed, index) for index in range(count)]


def provided_value(index: int, *, reference_count: int) -> dict[str, Any]:
    return {
        "name": f"fixture.provider_{index}",
        "risk_class": "high",
        "contract_references": reference_values(seed=index, count=reference_count),
    }


def requirement_value(index: int, *, reference_count: int) -> dict[str, Any]:
    return {
        "name": f"fixture.requirement_{index}",
        "accepts": reference_values(seed=100 + index, count=reference_count),
    }


def compatibility_capabilities(
    *,
    provided_declarations: int,
    provided_references: int,
    requirement_reference_counts: tuple[int, ...],
) -> dict[str, Any]:
    requirements = [
        requirement_value(index, reference_count=count)
        for index, count in enumerate(requirement_reference_counts)
    ]
    return {
        "provides": [
            provided_value(index, reference_count=provided_references)
            for index in range(provided_declarations)
        ],
        "requires": [item["name"] for item in requirements],
        "contract_requirements": requirements,
    }


def string_schema_with_exact_canonical_bytes(size: int) -> dict[str, Any]:
    base = {"type": "string", "const": ""}
    base_size = canonical_schema_size(base)
    if size < base_size:
        raise AssertionError("requested schema size is smaller than the fixture base")
    schema = {"type": "string", "const": "x" * (size - base_size)}
    if canonical_schema_size(schema) != size:
        raise AssertionError("schema fixture did not reach the requested canonical size")
    return schema


def canonical_schema_size(schema: Mapping[str, Any]) -> int:
    return len(canonical_json_bytes(normalize_capability_contract_schema(schema)))


def aggregate_package_values(*, extra_schema_byte: bool) -> list[dict[str, Any]]:
    packages = []
    for index in range(4):
        request_size = 8_193 if extra_schema_byte and index == 0 else 8_192
        packages.append(
            package_value(
                index,
                document="x" * 32_768,
                request_schema=string_schema_with_exact_canonical_bytes(request_size),
                response_schema=string_schema_with_exact_canonical_bytes(8_192),
            )
        )
    return packages


def package_aggregate_size(packages: list[dict[str, Any]]) -> int:
    return sum(
        len(package["semantic_profile"]["document"].encode("utf-8"))
        + canonical_schema_size(package["request_schema"]["schema"])
        + canonical_schema_size(package["response_schema"]["schema"])
        for package in packages
    )


def nested_array_schema(*, depth: int, leaf_type: str = "string") -> dict[str, Any]:
    if depth < 1:
        raise AssertionError("schema depth must be positive")
    schema: dict[str, Any] = {"type": leaf_type}
    for _ in range(depth - 1):
        schema = {"type": "array", "items": schema}
    return schema


def leaf_properties(count: int, *, prefix: str) -> dict[str, Any]:
    return {f"{prefix}_{index}": {"type": "null"} for index in range(count)}


def schema_with_nodes(nodes: int) -> dict[str, Any]:
    if nodes not in (512, 513):
        raise AssertionError("this exact fixture supports only 512 or 513 nodes")
    final_leaf_count = 123 if nodes == 512 else 124
    properties = {
        "branch_0": object_schema_from_properties(leaf_properties(128, prefix="a")),
        "branch_1": object_schema_from_properties(leaf_properties(128, prefix="b")),
        "branch_2": object_schema_from_properties(leaf_properties(128, prefix="c")),
        "branch_3": object_schema_from_properties(leaf_properties(final_leaf_count, prefix="d")),
    }
    return object_schema_from_properties(properties)


def child_schemas(schema: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    return tuple(schema["properties"].values())


def count_schema_nodes(schema: Mapping[str, Any]) -> int:
    schema_type = schema["type"]
    if schema_type == "object":
        return 1 + sum(count_schema_nodes(item) for item in schema["properties"].values())
    if schema_type == "array":
        return 1 + count_schema_nodes(schema["items"])
    return 1


def object_schema(*, property_count: int, required_count: int = 0) -> dict[str, Any]:
    properties = leaf_properties(property_count, prefix="property")
    required = list(properties)[:required_count]
    if required_count > property_count:
        required.extend(f"missing_{index}" for index in range(required_count - property_count))
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def object_schema_from_properties(properties: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": dict(properties),
        "required": [],
        "additionalProperties": False,
    }


def object_schema_with_property_name(name: str) -> dict[str, Any]:
    return object_schema_from_properties({name: {"type": "null"}})


def instance_budget(
    *,
    max_nodes: int = 100,
    max_depth: int = 16,
    max_string_utf8_bytes: int = 1_024,
    max_array_items: int = 100,
    max_integer_bits: int = 128,
) -> CapabilityContractInstanceValidationBudget:
    return CapabilityContractInstanceValidationBudget(
        max_nodes=max_nodes,
        max_depth=max_depth,
        max_string_utf8_bytes=max_string_utf8_bytes,
        max_array_items=max_array_items,
        max_integer_bits=max_integer_bits,
    )


if __name__ == "__main__":
    unittest.main()
