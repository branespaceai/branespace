from __future__ import annotations

import json
import re
import unittest
from unittest.mock import patch

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import encode_sorted_json_bytes
from branespace.kernel.domain.tools.agent.declarations.arguments import AgentToolArgumentsSchema
from branespace.kernel.domain.tools.agent.declarations.definitions import (
    AgentToolDefinition,
    tool_definition_set_digest,
    validate_tool_definitions,
)
from branespace.kernel.domain.tools.agent.values import json_values
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    parse_bounded_json,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    AgentToolContractValidationError,
)
from tools.repository.repository_paths import REPOSITORY_ROOT


def object_schema(properties=None, required=None):
    properties = {} if properties is None else properties
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties) if required is None else required,
        "additionalProperties": False,
    }


def definition(alias="tool_0001"):
    return AgentToolDefinition.create(
        tool_alias=alias,
        public_name="Echo",
        public_description="",
        arguments_schema=AgentToolArgumentsSchema(object_schema({"message": {"type": "string"}})),
    )


class AgentToolArgumentsTests(unittest.TestCase):
    def test_finite_display_numbers_are_separate_from_canonical_arguments(self):
        source = '{"position":[1.6,-1.25e-2,-0]}'
        display = json_values.decode_bounded_json(
            source, maximum_bytes=80, allow_finite_decimals=True
        )
        self.assertEqual(display, {"position": [1.6, -0.0125, 0]})
        self.assertEqual(json.loads(encode_sorted_json_bytes(display)), display)
        with self.assertRaises(AgentToolContractValidationError):
            parse_bounded_json(source)
        with self.assertRaises(ValueError):
            canonical_json_bytes(display)
        for token in ("NaN", "Infinity", "-Infinity", "1e999", "9223372036854775808"):
            with self.subTest(token=token), self.assertRaises(AgentToolContractValidationError):
                json_values.decode_bounded_json(token, maximum_bytes=40, allow_finite_decimals=True)
        for invalid in ('{"x":0.1,"x":2}', "[" * 17 + "0.1" + "]" * 17, " " * 81):
            with self.subTest(invalid=invalid), self.assertRaises(AgentToolContractValidationError):
                json_values.decode_bounded_json(
                    invalid, maximum_bytes=80, allow_finite_decimals=True
                )
        # Existing integer-only captures must retain their original content identity.
        historical = {"z": ["\t\n", r"\n", 42], "a": "Š"}
        self.assertEqual(encode_sorted_json_bytes(historical), canonical_json_bytes(historical))
        self.assertEqual(
            encode_sorted_json_bytes(historical),
            '{"a":"Š","z":["\\u0009\\u000a","\\\\n",42]}'.encode(),
        )

    def test_normalized_schema_and_definition_have_stable_golden_digests(self):
        schema = AgentToolArgumentsSchema(object_schema({"message": {"type": "string"}}))
        self.assertEqual(
            schema.digest, "sha256:2482e57ae75b984360f92e2d8e68ca42aacc27797d739b9e8f2e5d7636dbe0dc"
        )
        self.assertEqual(
            definition().payload["definition_digest"],
            "sha256:8368780f2aed028e0f371a71d7edc6e0bc9cb8ebae0d49ef428c848be359ce25",
        )
        self.assertEqual(schema.parse_arguments('{ "message": "hello" }')["message"], "hello")
        self.assertEqual(
            AgentToolArgumentsSchema.from_canonical_json(schema.canonical_json), schema
        )

    def test_schema_snapshot_is_immutable_and_does_not_alias_the_input(self):
        raw = object_schema({"message": {"type": "string"}})
        schema = AgentToolArgumentsSchema(raw)
        raw["properties"]["message"]["type"] = "boolean"
        self.assertEqual(schema.parse_arguments('{"message":"hello"}')["message"], "hello")
        with self.assertRaises(TypeError):
            schema.schema["properties"]["message"]["type"] = "boolean"

    def test_no_untrusted_keyword_is_stripped_or_coerced(self):
        for keyword in (
            "$schema",
            "$ref",
            "description",
            "title",
            "format",
            "pattern",
            "default",
            "oneOf",
            "anyOf",
            "allOf",
            "if",
            "then",
            "else",
        ):
            with self.subTest(keyword=keyword), self.assertRaises(AgentToolContractValidationError):
                AgentToolArgumentsSchema(object_schema({"v": {"type": "string", keyword: "x"}}))
        for kind in ("number", ["string", "null"], {}, True, None):
            with self.subTest(kind=kind), self.assertRaises(AgentToolContractValidationError):
                AgentToolArgumentsSchema(object_schema({"v": {"type": kind}}))

    def test_all_objects_are_closed_and_required_names_are_exact(self):
        cases = [
            {"type": "object"},
            object_schema({"v": {"type": "object"}}),
            object_schema({}, ["missing"]),
            object_schema({"v": {"type": "null"}}, ["v", "v"]),
            object_schema({" x": {"type": "null"}}),
            object_schema({"v": {"type": "null"}}) | {"additionalProperties": True},
        ]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(AgentToolContractValidationError):
                AgentToolArgumentsSchema(case)

    def test_arrays_scalars_optional_fields_and_integer_bounds_are_validated(self):
        schema = AgentToolArgumentsSchema(
            object_schema(
                {
                    "n": {"type": "integer"},
                    "a": {"type": "array", "items": {"type": "boolean"}, "maxItems": 2},
                    "optional": {"type": "null"},
                },
                ["n", "a"],
            )
        )
        for number in (-(2**63), 2**63 - 1):
            self.assertEqual(
                schema.validate_arguments({"n": number, "a": [True, False]})["n"], number
            )
        for value in (
            {"n": True, "a": []},
            {"n": 1.0, "a": []},
            {"n": 2**63, "a": []},
            {"n": 1, "a": [True] * 3},
            {"n": 1, "a": [], "optional": False},
            {"n": 1, "a": [], "extra": None},
            {"n": 1},
        ):
            with self.subTest(value=value), self.assertRaises(AgentToolContractValidationError):
                schema.validate_arguments(value)

    def test_enum_order_normalizes_but_duplicates_and_type_coercion_reject(self):
        first = AgentToolArgumentsSchema(
            object_schema({"v": {"type": "string", "enum": ["b", "a", ""]}})
        )
        second = AgentToolArgumentsSchema(
            object_schema({"v": {"type": "string", "enum": ["", "a", "b"]}})
        )
        self.assertEqual(first.digest, second.digest)
        for options in ([], ["a", "a"], [1], ["a"] * 33):
            with self.subTest(options=options), self.assertRaises(AgentToolContractValidationError):
                AgentToolArgumentsSchema(object_schema({"v": {"type": "string", "enum": options}}))
        for node in (
            {"type": "string", "const": "a", "enum": ["a"]},
            {"type": "integer", "const": True},
            {"type": "boolean", "const": 1},
            {"type": "null", "const": False},
            {"type": "array", "items": {"type": "null"}, "maxItems": 257},
            {"type": "string", "minLength": 2, "maxLength": 1},
        ):
            with self.subTest(node=node), self.assertRaises(AgentToolContractValidationError):
                AgentToolArgumentsSchema(object_schema({"v": node}))

    def test_schema_depth_nodes_and_properties_are_bounded(self):
        nested = {"type": "null"}
        for _ in range(7):
            nested = object_schema({"v": nested})
        AgentToolArgumentsSchema(nested)
        with self.assertRaises(AgentToolContractValidationError):
            AgentToolArgumentsSchema(object_schema({"v": nested}))
        with self.assertRaises(AgentToolContractValidationError):
            AgentToolArgumentsSchema(object_schema({f"v{i}": {"type": "null"} for i in range(65)}))
        groups = {
            f"g{i}": object_schema({f"v{j}": {"type": "boolean"} for j in range(63)})
            for i in range(4)
        }
        with self.assertRaises(AgentToolContractValidationError):
            AgentToolArgumentsSchema(object_schema(groups))

    def test_raw_json_rejects_ambiguous_numbers_keys_unicode_and_trailing_data(self):
        cases = [
            '{"a":1,"a":2}',
            '{"a":{"b":1,"b":2}}',
            '{"v":-0}',
            '{"v":1e0}',
            '{"v":1.0}',
            '{"v":NaN}',
            '{"v":Infinity}',
            '{"v":9223372036854775808}',
            '{"v":"\\ud800"}',
            "{} []",
            "\ufeff{}",
            '{"v":true,}',
        ]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(AgentToolContractValidationError):
                parse_bounded_json(case)

    def test_decoder_is_never_entered_for_excessive_node_or_depth_input(self):
        for text in (
            "[" * 17 + "]" * 17,
            "[" + ",".join("0" for _ in range(4096)) + "]",
            "[" + ",".join("0" for _ in range(257)) + "]",
            '{"items":[' + ",".join("{}" for _ in range(257)) + "]}",
        ):
            with patch(
                "branespace.kernel.domain.tools.agent.values.json_values.json.loads"
            ) as loads:
                with self.assertRaises(AgentToolContractValidationError):
                    parse_bounded_json(text)
                loads.assert_not_called()
        self.assertEqual(
            len(parse_bounded_json("[" + ",".join("0" for _ in range(256)) + "]")), 256
        )

    def test_size_limits_are_utf8_and_cycles_are_rejected(self):
        with self.assertRaises(AgentToolContractValidationError):
            parse_bounded_json(json.dumps({"v": "🙂" * 17000}, ensure_ascii=False))
        value = []
        value.append(value)
        with self.assertRaises(AgentToolContractValidationError):
            bounded_json_value(value)
        with self.assertRaises(AgentToolContractValidationError):
            bounded_json_value({"v": "\ud800"})

    def test_frozen_size_boundary_matches_canonical_encoding_for_keys_and_values(self):
        values = (
            {},
            [],
            None,
            False,
            -(1 << 63),
            (1 << 63) - 1,
            {"\0\n\t\\": ["\b\f\r", "\\n", '"', "🙂", "\x1f"]},
            {str(i): [i, True, None] for i in range(190)},
        )
        for value in values:
            encoded = canonical_json_bytes(value)
            with self.subTest(bytes=len(encoded)):
                for limit in (len(encoded), len(encoded) + 1):
                    frozen = bounded_json_value(value, maximum_bytes=limit)
                    self.assertEqual(canonical_json_bytes(frozen), encoded)
                with self.assertRaises(AgentToolContractValidationError):
                    bounded_json_value(value, maximum_bytes=len(encoded) - 1)

    def test_small_snapshot_detaches_once_and_uses_builtin_text_contents(self):
        class CustomText(str):
            def encode(self, *args, **kwargs):
                raise AssertionError("The underlying string determines its size.")

        original = {CustomText("key"): [CustomText("🙂")]}
        with patch.object(
            json_values, "canonical_json_bytes", wraps=canonical_json_bytes
        ) as encode:
            snapshot = bounded_json_value(original)
            encode.assert_not_called()
        original["key"].clear()
        self.assertEqual(snapshot, {"key": ["🙂"]})
        self.assertIs(type(next(iter(snapshot))), str)
        self.assertIs(type(snapshot["key"][0]), str)
        with self.assertRaises(TypeError):
            snapshot["key"][0] = "changed"
        with self.assertRaises(AgentToolContractValidationError):
            bounded_json_value(CustomText("\ud800"))

    def test_canonical_fields_do_not_accept_normalizable_but_noncanonical_json(self):
        for text in (' {"a":1}', '{"b":2,"a":1}', '{"s":"\\n"}'):
            with self.subTest(text=text), self.assertRaises(AgentToolContractValidationError):
                parse_bounded_json(text, require_canonical=True)
        raw = json.dumps(
            object_schema({"v": {"type": "string"}}), separators=(",", ":"), sort_keys=True
        )
        with self.assertRaises(AgentToolContractValidationError):
            AgentToolArgumentsSchema.from_canonical_json(raw)

    def test_unicode_is_not_normalized_and_diagnostics_do_not_echo_input(self):
        self.assertNotEqual(
            tool_value_digest("agent.tool.arguments.v1", {"v": "é"}),
            tool_value_digest("agent.tool.arguments.v1", {"v": "e\u0301"}),
        )
        secret = "synthetic-sensitive-value"
        with self.assertRaises(AgentToolContractValidationError) as error:
            parse_bounded_json("{" + secret)
        self.assertNotIn(secret, str(error.exception))
        self.assertNotIn(secret, repr(error.exception))

    def test_definitions_require_exact_digests_order_and_run_local_aliases(self):
        first = definition()
        third = definition("tool_0003")
        self.assertEqual(len(validate_tool_definitions([first.payload, third.payload])), 2)
        for entries in ([first.payload, first.payload], [third.payload, first.payload]):
            with self.assertRaises(AgentToolContractValidationError):
                validate_tool_definitions(entries)
        for alias in ("remote/server/tool", "tool_0000", "tool_0033", "tool_0001\n"):
            with self.assertRaises(AgentToolContractValidationError):
                definition(alias)
        for field in ("arguments_schema_digest", "definition_digest"):
            with self.assertRaises(AgentToolContractValidationError):
                AgentToolDefinition(dict(first.payload) | {field: "sha256:" + "0" * 64})
        with self.assertRaises(AgentToolContractValidationError):
            AgentToolDefinition(dict(first.payload) | {"connection_id": "hidden-routing"})
        self.assertNotEqual(
            tool_definition_set_digest("sha256:" + "1" * 64, [first.payload]),
            tool_definition_set_digest("sha256:" + "2" * 64, [first.payload]),
        )

    def test_accepted_companion_golden_vectors_match_runtime(self):
        text = (
            REPOSITORY_ROOT
            / "docs/adr/companions/2026-09-06-profile-bound-agent-tools-v1-contract.md"
        ).read_text()
        section = text.split("## Frozen conformance vectors\n", 1)[1]
        vectors = json.loads(re.search(r"```json\n(.*?)\n```", section, re.DOTALL).group(1))
        for case in vectors["accepted"]:
            parsed = parse_bounded_json(case["canonical_json"], require_canonical=True)
            self.assertEqual(
                tool_value_digest("agent.tool.arguments.v1", parsed), case["arguments_digest"]
            )
        for source in vectors["rejected_json"]:
            with self.subTest(source=source), self.assertRaises(AgentToolContractValidationError):
                parse_bounded_json(source)


if __name__ == "__main__":
    unittest.main()
