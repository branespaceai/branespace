from __future__ import annotations

import unittest
from copy import copy
from unittest.mock import patch

from branespace.kernel.domain.capabilities import contract_manifests
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
    capability_contract_schema_digest,
    capability_semantic_profile_digest,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractDeclarationValidationError,
    CapabilityContractInstanceBudgetExceeded,
    CapabilityContractInstanceValidationError,
    CapabilityContractSchemaRole,
)
from branespace.kernel.domain.capabilities.contract_schema import (
    normalize_capability_contract_schema,
)
from branespace.kernel.domain.substrate.json_values import JsonValueValidationError
from tests.support.capabilities.capability_contract_fixture import valid_package_value


class CapabilityContractCanonicalJsonTests(unittest.TestCase):
    def test_control_and_literal_backslash_sequences_keep_exact_bytes_in_keys_and_values(
        self,
    ) -> None:
        vectors = (
            ("\b\f\n\r\t", rb'"\u0008\u000c\u000a\u000d\u0009"'),
            (r"\b\f\n\r\t", rb'"\\b\\f\\n\\r\\t"'),
            ("\\\n", rb'"\\\u000a"'),
            ("\\\\\n", rb'"\\\\\u000a"'),
            ("\\\\\\\n", rb'"\\\\\\\u000a"'),
            (r"\\\n", rb'"\\\\\\n"'),
            ('"\\\t/', rb'"\"\\\u0009/"'),
            ("\n\\", rb'"\u000a\\"'),
        )
        for value, expected in vectors:
            with self.subTest(value=repr(value)):
                self.assertEqual(canonical_json_bytes(value), expected)
                self.assertEqual(
                    canonical_json_bytes({value: value}),
                    b"{" + expected + b":" + expected + b"}",
                )

    def test_unicode_order_and_spelling_preserve_distinct_scalar_sequences(self) -> None:
        value = {
            "\U00010000": "é",
            "\ue000": "e\u0301",
            "é": 0,
            "e\u0301": 1,
            "\U0010ffff": "\u2028\u2029",
        }

        self.assertEqual(
            canonical_json_bytes(value),
            '{"e\u0301":1,"é":0,"\ue000":"e\u0301",'
            '"\U00010000":"é","\U0010ffff":"\u2028\u2029"}'.encode(),
        )

    def test_validation_keeps_normalization_then_keys_then_sorted_values_order(self) -> None:
        scalar_error = "canonical JSON object key must contain only Unicode scalar values."
        integer_error = "canonical JSON integers must be signed 64-bit values."
        value_error = (
            "canonical JSON values must contain only objects, arrays, strings, integers, "
            "booleans, and null."
        )
        normalization_error = "canonical JSON input must be JSON-compatible."
        cases = (
            ({"a": 1.5, "\ud800": 0}, scalar_error, None),
            ({"z": 1.5, "a": 2**63}, integer_error, None),
            ({"z": 1.5, "a": -(2**63) - 1}, integer_error, None),
            ({"z": 2**63, "a": 1.5}, value_error, None),
            (
                {"a": "\ud800", "z": object()},
                normalization_error,
                "value must be JSON-compatible.",
            ),
            (
                {"\ud800": 0, "z": float("inf")},
                normalization_error,
                "JSON numbers must be finite.",
            ),
            (0.0, value_error, None),
            (-0.0, value_error, None),
            (1.5, value_error, None),
            (float("nan"), normalization_error, "JSON numbers must be finite."),
            (float("-inf"), normalization_error, "JSON numbers must be finite."),
        )
        for value, expected, cause in cases:
            with self.subTest(value=repr(value)):
                with self.assertRaises(CapabilityContractDeclarationValidationError) as raised:
                    canonical_json_bytes(value)
                self.assertEqual(str(raised.exception), expected)
                if cause is None:
                    self.assertIsNone(raised.exception.__cause__)
                else:
                    self.assertIs(type(raised.exception.__cause__), JsonValueValidationError)
                    self.assertEqual(str(raised.exception.__cause__), cause)
                    self.assertIsNone(raised.exception.__cause__.__cause__)

    def test_all_ascii_escapes_and_unicode_scalars_preserve_exact_v1_bytes(self) -> None:
        ascii_value = "".join(chr(value) for value in range(128))
        expected_ascii = (
            "".join(f"\\u00{value:02x}" for value in range(32))
            + " !\\\"#$%&'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\\\]^_`"
            + "abcdefghijklmnopqrstuvwxyz{|}~\x7f"
        )
        unicode_value = "é中🌍\u2028\u2029\ud7ff\ue000\uffff\U0010ffff"
        self.assertEqual(
            canonical_json_bytes(ascii_value + unicode_value),
            ('"' + expected_ascii + unicode_value + '"').encode(),
        )
        # Literal backslash sequences stay distinct from control characters.
        self.assertEqual(canonical_json_bytes(r"\n\u000a"), b'"\\\\n\\\\u000a"')
        for surrogate in ("\ud800", "\udfff", "\ud83c\udf0d"):
            with (
                self.subTest(surrogate=repr(surrogate)),
                self.assertRaises(CapabilityContractDeclarationValidationError),
            ):
                canonical_json_bytes("prefix" + surrogate + "suffix")

    def test_canonical_json_has_exact_language_independent_bytes(self) -> None:
        value = {
            "z": -2,
            "a": 'quote=" slash=\\ line=\n e=\u00e9',
            "array": [True, False, None, 0],
        }

        self.assertEqual(
            canonical_json_bytes(value),
            (
                '{"a":"quote=\\" slash=\\\\ line=\\u000a e=\u00e9",'
                '"array":[true,false,null,0],"z":-2}'
            ).encode(),
        )
        self.assertEqual(
            canonical_json_bytes(value).hex(),
            "7b2261223a2271756f74653d5c2220736c6173683d5c5c206c696e653d5c7530"
            "30306120653dc3a9222c226172726179223a5b747275652c66616c73652c6e75"
            "6c6c2c305d2c227a223a2d327d",
        )

    def test_canonical_json_orders_keys_by_unicode_scalar_sequence(self) -> None:
        self.assertEqual(
            canonical_json_bytes({"\u00e4": 3, "z": 2, "a": 1}),
            '{"a":1,"z":2,"\u00e4":3}'.encode(),
        )

    def test_canonical_json_rejects_surrogates_floats_and_cycles(self) -> None:
        cyclic: list[object] = []
        cyclic.append(cyclic)
        invalid_values = ({"value": "\ud800"}, {"value": 1.5}, cyclic)

        for value in invalid_values:
            with (
                self.subTest(value=repr(value)[:80]),
                self.assertRaises(CapabilityContractDeclarationValidationError),
            ):
                canonical_json_bytes(value)

    def test_schema_normalization_sorts_only_semantically_unordered_arrays(self) -> None:
        schema = {
            "type": "object",
            "properties": {"b": {"type": "string"}, "a": {"type": "string"}},
            "required": ["b", "a"],
            "additionalProperties": False,
            "examples": ["b", "a"],
            "enum": ["b", "a"],
        }

        normalized = normalize_capability_contract_schema(schema)

        self.assertEqual(normalized["required"], ["a", "b"])
        self.assertEqual(normalized["enum"], ["a", "b"])
        self.assertEqual(normalized["examples"], ["b", "a"])


class CapabilityContractDeclarationTests(unittest.TestCase):
    def test_package_parser_returns_deeply_immutable_declaration(self) -> None:
        source = valid_package_value()

        package = parse_capability_contract_packages([source])[0]
        source["request_schema"]["schema"]["required"].append("changed")

        self.assertEqual(package.contract_id, "fixture.run.v1")
        self.assertEqual(package.semantic_profile.profile_id, "fixture.run.semantics.v1")
        self.assertEqual(tuple(package.request_schema.schema["required"]), ())
        with self.assertRaises(TypeError):
            package.request_schema.schema["type"] = "array"

    def test_package_parser_rejects_unknown_fields_and_identity_mismatch(self) -> None:
        invalid_packages = []
        extra = valid_package_value()
        extra["extra"] = True
        invalid_packages.append(extra)
        wrong_contract = valid_package_value()
        wrong_contract["contract_id"] = "other.run.v1"
        invalid_packages.append(wrong_contract)
        wrong_profile = valid_package_value()
        wrong_profile["semantic_profile"]["profile_id"] = "fixture.run.profile.v1"
        invalid_packages.append(wrong_profile)
        wrong_request = valid_package_value()
        wrong_request["request_schema"]["schema_id"] = "fixture.run.input.v1"
        invalid_packages.append(wrong_request)
        bad_version = valid_package_value()
        bad_version["contract_id"] = "fixture.run.v0"
        invalid_packages.append(bad_version)

        for package in invalid_packages:
            with (
                self.subTest(package=package),
                self.assertRaises(CapabilityContractDeclarationValidationError),
            ):
                parse_capability_contract_packages([package])

    def test_package_parser_admits_only_exact_agent_run_provider_result_response_role(
        self,
    ) -> None:
        exact = valid_package_value()
        exact["contract_id"] = "agent.run.sequential.trusted_host.v1"
        exact["capability_name"] = "agent.run"
        exact["semantic_profile"]["profile_id"] = "agent.run.semantics.sequential.trusted_host.v1"
        exact["request_schema"]["schema_id"] = "agent.run.request.v1"
        exact["response_schema"]["schema_id"] = "agent.run.provider_result.v1"

        package = parse_capability_contract_packages([exact])[0]

        self.assertEqual(package.capability_name, "agent.run")
        self.assertEqual(package.response_schema.schema_id, "agent.run.provider_result.v1")

        invalid_identities = (
            ("fixture.run", "fixture.run.provider_result.v1"),
            ("agent.run", "agent.run.provider_result.v2"),
            ("agent.run", "agent.run.provider_result.other.v1"),
        )
        for capability_name, schema_id in invalid_identities:
            invalid = valid_package_value()
            invalid["contract_id"] = capability_name + ".v1"
            invalid["capability_name"] = capability_name
            invalid["semantic_profile"]["profile_id"] = capability_name + ".semantics.v1"
            invalid["request_schema"]["schema_id"] = capability_name + ".request.v1"
            invalid["response_schema"]["schema_id"] = schema_id
            with (
                self.subTest(capability_name=capability_name, schema_id=schema_id),
                self.assertRaises(CapabilityContractDeclarationValidationError),
            ):
                parse_capability_contract_packages([invalid])

    def test_package_parser_rejects_duplicate_contract_ids_and_count_limit(self) -> None:
        with self.assertRaises(CapabilityContractDeclarationValidationError):
            parse_capability_contract_packages([valid_package_value(), valid_package_value()])

        packages = []
        for index in range(33):
            package = valid_package_value()
            package["contract_id"] = f"fixture.run.variant_{index}.v1"
            packages.append(package)
        with self.assertRaises(CapabilityContractDeclarationValidationError):
            parse_capability_contract_packages(packages)

    def test_schema_language_accepts_every_supported_node_type(self) -> None:
        package_value = valid_package_value(
            request_schema={
                "type": "object",
                "properties": {
                    "array": {
                        "type": "array",
                        "items": {"type": "string", "unpadded": True},
                        "minItems": 0,
                        "maxItems": 3,
                    },
                    "integer": {
                        "type": "integer",
                        "minimum": -2,
                        "maximum": 3,
                    },
                    "boolean": {"type": "boolean", "const": True},
                    "nothing": {"type": "null", "const": None},
                },
                "required": ["array", "integer", "boolean", "nothing"],
                "additionalProperties": False,
            }
        )

        package = parse_capability_contract_packages([package_value])[0]

        self.assertEqual(package.request_schema.schema["type"], "object")

    def test_schema_language_rejects_open_or_executable_shapes(self) -> None:
        invalid_schemas = (
            {"type": "number"},
            {"type": "string", "pattern": ".*"},
            {"type": "string", "$ref": "elsewhere"},
            {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": True,
            },
            {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 1},
            {"type": "string", "const": "a", "enum": ["a"]},
            {"type": "string", "unpadded": False},
            {"type": "integer", "minimum": 2, "maximum": 1},
            {"type": "boolean", "const": 1},
            {"type": "null", "const": False},
        )

        for schema in invalid_schemas:
            with (
                self.subTest(schema=schema),
                self.assertRaises(CapabilityContractDeclarationValidationError),
            ):
                parse_capability_contract_packages([valid_package_value(request_schema=schema)])

    def test_schema_language_rejects_depth_node_and_surrogate_limits(self) -> None:
        deep_schema: dict[str, object] = {"type": "string"}
        for _ in range(16):
            deep_schema = {"type": "array", "items": deep_schema}
        many_properties = {f"p{index}": {"type": "string"} for index in range(129)}
        invalid_schemas = (
            deep_schema,
            {
                "type": "object",
                "properties": many_properties,
                "required": [],
                "additionalProperties": False,
            },
            {"type": "string", "const": "\ud800"},
        )

        for schema in invalid_schemas:
            with (
                self.subTest(schema_type=schema.get("type")),
                self.assertRaises(CapabilityContractDeclarationValidationError),
            ):
                parse_capability_contract_packages([valid_package_value(request_schema=schema)])


class CapabilityContractInstanceTests(unittest.TestCase):
    def setUp(self) -> None:
        package_value = valid_package_value(
            request_schema={
                "type": "object",
                "properties": {
                    "items": {
                        "type": "array",
                        "items": {"type": "string", "minLength": 1, "unpadded": True},
                        "minItems": 1,
                    },
                    "count": {"type": "integer", "minimum": 1},
                },
                "required": ["items", "count"],
                "additionalProperties": False,
            }
        )
        self.schema = parse_capability_contract_packages([package_value])[0].request_schema
        self.budget = CapabilityContractInstanceValidationBudget(
            max_nodes=100,
            max_depth=10,
            max_string_utf8_bytes=1_000,
            max_array_items=100,
            max_integer_bits=128,
        )

    def test_instance_validator_accepts_exact_value_without_mutation(self) -> None:
        value = {"items": ["alpha", "beta"], "count": 2}

        validate_capability_contract_instance(self.schema, value, budget=self.budget)

        self.assertEqual(value, {"items": ["alpha", "beta"], "count": 2})

    def test_instance_validator_rejects_schema_mismatch(self) -> None:
        invalid_values = (
            {"items": [], "count": 1},
            {"items": [" padded"], "count": 1},
            {"items": ["ok"], "count": True},
            {"items": ["ok"], "count": 0},
            {"items": ["ok"], "count": 1, "extra": True},
            {"\ud800": ["ok"], "count": 1},
        )

        for value in invalid_values:
            with (
                self.subTest(value=value),
                self.assertRaises(CapabilityContractInstanceValidationError),
            ):
                validate_capability_contract_instance(self.schema, value, budget=self.budget)

    def test_instance_validator_has_distinct_exhaustion_for_every_budget(self) -> None:
        value = {"items": ["alpha", "beta"], "count": 2**64}
        budgets = (
            CapabilityContractInstanceValidationBudget(1, 10, 1_000, 100, 128),
            CapabilityContractInstanceValidationBudget(100, 1, 1_000, 100, 128),
            CapabilityContractInstanceValidationBudget(100, 10, 2, 100, 128),
            CapabilityContractInstanceValidationBudget(100, 10, 1_000, 1, 128),
            CapabilityContractInstanceValidationBudget(100, 10, 1_000, 100, 8),
        )

        for budget in budgets:
            with (
                self.subTest(budget=budget),
                self.assertRaises(CapabilityContractInstanceBudgetExceeded),
            ):
                validate_capability_contract_instance(self.schema, value, budget=budget)

    def test_fixed_unpadding_matches_accepted_control_whitespace(self) -> None:
        for padding in ("\t", "\x1c", "\u0085", "\u00a0", "\u2007", "\u3000"):
            with (
                self.subTest(padding=repr(padding)),
                self.assertRaises(CapabilityContractInstanceValidationError),
            ):
                validate_capability_contract_instance(
                    self.schema,
                    {"items": [padding + "value"], "count": 1},
                    budget=self.budget,
                )


class CapabilityContractDigestTests(unittest.TestCase):
    def test_aggregate_digest_preserves_input_and_component_validation_order(self) -> None:
        owner = "ai.branespace.fixture.contracts"
        with patch.object(
            contract_manifests,
            "capability_semantic_profile_digest",
            side_effect=AssertionError("Invalid input reached component validation"),
        ) as semantic:
            for steward, expected in (
                (" invalid", "steward_plugin_id"),
                (owner, "package must be a CapabilityContractPackage"),
            ):
                with (
                    self.subTest(steward=steward),
                    self.assertRaisesRegex(CapabilityContractDeclarationValidationError, expected),
                ):
                    capability_contract_digest(steward_plugin_id=steward, package=object())
            semantic.assert_not_called()

        for field, schema_calls in (
            ("semantic_profile", 0),
            ("request_schema", 1),
            ("response_schema", 2),
        ):
            package = copy(parse_capability_contract_packages([valid_package_value()])[0])
            object.__setattr__(package, field, object())
            with (
                self.subTest(field=field),
                patch.object(
                    contract_manifests,
                    "capability_semantic_profile_digest",
                    wraps=contract_manifests.capability_semantic_profile_digest,
                ) as semantic,
                patch.object(
                    contract_manifests,
                    "capability_contract_schema_digest",
                    wraps=contract_manifests.capability_contract_schema_digest,
                ) as schema,
                self.assertRaises(CapabilityContractDeclarationValidationError),
            ):
                capability_contract_digest(steward_plugin_id=owner, package=package)
            self.assertEqual(semantic.call_count, 1)
            self.assertEqual(schema.call_count, schema_calls)
            self.assertEqual(
                [call.kwargs["schema_role"] for call in schema.call_args_list],
                [CapabilityContractSchemaRole.REQUEST, CapabilityContractSchemaRole.RESPONSE][
                    :schema_calls
                ],
            )

    def test_aggregate_digest_revalidates_changed_component_values_without_a_cache(self) -> None:
        owner = "ai.branespace.fixture.contracts"
        package = parse_capability_contract_packages([valid_package_value()])[0]
        original = capability_contract_digest(steward_plugin_id=owner, package=package)
        request = copy(package.request_schema)
        package = copy(package)
        object.__setattr__(package, "request_schema", request)
        object.__setattr__(request, "schema", {"type": "string", "maxLength": 8})
        changed = capability_contract_digest(steward_plugin_id=owner, package=package)
        self.assertNotEqual(changed, original)
        object.__setattr__(request, "schema", {"type": "string", "minLength": 1.5})
        with self.assertRaises(CapabilityContractDeclarationValidationError):
            capability_contract_digest(steward_plugin_id=owner, package=package)

    def test_component_and_package_digests_are_stable_literal_vectors(self) -> None:
        package = parse_capability_contract_packages([valid_package_value()])[0]

        semantic_digest = capability_semantic_profile_digest(
            steward_plugin_id="ai.branespace.fixture.contracts",
            capability_name=package.capability_name,
            profile=package.semantic_profile,
        )
        request_digest = capability_contract_schema_digest(
            steward_plugin_id="ai.branespace.fixture.contracts",
            capability_name=package.capability_name,
            schema_role=CapabilityContractSchemaRole.REQUEST,
            schema=package.request_schema,
        )
        response_digest = capability_contract_schema_digest(
            steward_plugin_id="ai.branespace.fixture.contracts",
            capability_name=package.capability_name,
            schema_role=CapabilityContractSchemaRole.RESPONSE,
            schema=package.response_schema,
        )
        package_digest = capability_contract_digest(
            steward_plugin_id="ai.branespace.fixture.contracts",
            package=package,
        )

        self.assertEqual(
            semantic_digest,
            "sha256:a9f77d9445b1a899d6f624960034d0d8bbcd92948d5b4f56c03882f7c5bfb97d",
        )
        self.assertEqual(
            request_digest,
            "sha256:d07ac7d67ace9d62d0e70b122308207df324a3bfb86cbbe3a2cd594a1226aeb0",
        )
        self.assertEqual(
            response_digest,
            "sha256:2eabad047ed5de2811a68858df703b432899ded13beeebc55f141528ba9967b4",
        )
        self.assertEqual(
            package_digest,
            "sha256:c669d8c3d2d00bbe50d365505bdf73c43157aacfaa74c19b6cc7884b90154ad5",
        )
        self.assertEqual(len({semantic_digest, request_digest, response_digest, package_digest}), 4)

    def test_schema_semantic_and_package_changes_are_digest_visible(self) -> None:
        original = parse_capability_contract_packages([valid_package_value()])[0]
        changed_profile_value = valid_package_value()
        changed_profile_value["semantic_profile"]["document"] = "Different semantics."
        changed_profile = parse_capability_contract_packages([changed_profile_value])[0]
        changed_schema_value = valid_package_value()
        changed_schema_value["request_schema"]["schema"]["required"] = ["value"]
        changed_schema_value["request_schema"]["schema"]["properties"] = {
            "value": {"type": "string"}
        }
        changed_schema = parse_capability_contract_packages([changed_schema_value])[0]

        digests = {
            capability_contract_digest(
                steward_plugin_id="ai.branespace.fixture.contracts", package=package
            )
            for package in (original, changed_profile, changed_schema)
        }

        self.assertEqual(len(digests), 3)

    def test_required_and_enum_order_do_not_change_schema_digest(self) -> None:
        first_value = valid_package_value(
            request_schema={
                "type": "object",
                "properties": {
                    "a": {"type": "string", "enum": ["z", "a"]},
                    "b": {"type": "string"},
                },
                "required": ["b", "a"],
                "additionalProperties": False,
            }
        )
        second_value = valid_package_value(
            request_schema={
                "additionalProperties": False,
                "required": ["a", "b"],
                "properties": {
                    "b": {"type": "string"},
                    "a": {"enum": ["a", "z"], "type": "string"},
                },
                "type": "object",
            }
        )
        first = parse_capability_contract_packages([first_value])[0]
        second = parse_capability_contract_packages([second_value])[0]

        self.assertEqual(
            capability_contract_schema_digest(
                steward_plugin_id="ai.branespace.fixture.contracts",
                capability_name=first.capability_name,
                schema_role="request",
                schema=first.request_schema,
            ),
            capability_contract_schema_digest(
                steward_plugin_id="ai.branespace.fixture.contracts",
                capability_name=second.capability_name,
                schema_role="request",
                schema=second.request_schema,
            ),
        )


if __name__ == "__main__":
    unittest.main()
