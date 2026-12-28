from __future__ import annotations

import unittest

from branespace.plugin_api.contracts.agent_tools_v1 import (
    AgentToolArgumentsSchema,
    AgentToolContractValidationError,
)
from branespace.plugin_api.runtime.agent_tool_contributions_v1.model_arguments import (
    ToolArgumentsJSONError,
    normalize_tool_arguments_json,
)


class ToolArgumentNormalizationTests(unittest.TestCase):
    def normalize(self, raw: str, *, max_bytes: int = 65536) -> str:
        return normalize_tool_arguments_json(raw, max_bytes=max_bytes)

    def test_normalizes_only_explicit_formatting(self) -> None:
        pairs = (
            ("{x: 123}", '{"x": 123}'),
            ("{x: 123,}", '{"x": 123}'),
            ("```json\n{x: 123}\n```", '{"x": 123}'),
            ("```\n{x: 123}\n```", '{"x": 123}'),
            ("```json\r\n{x: 123}\r\n```", '{"x": 123}\r'),
            ("{nested: [{x: null,},],}", '{"nested": [{"x": null}]}'),
            ("{a_b: true, $c: false}", '{"a_b": true, "$c": false}'),
        )
        for raw, expected in pairs:
            with self.subTest(raw=raw):
                self.assertEqual(self.normalize(raw), expected)

    def test_preserves_values_lexemes_and_order(self) -> None:
        raw = '{z: -0, a: 1.2300e+10, s: "{x:1,}\\n\\u0061", unicode: "ř😊"}'
        expected = '{"z": -0, "a": 1.2300e+10, "s": "{x:1,}\\n\\u0061", "unicode": "ř😊"}'
        self.assertEqual(self.normalize(raw), expected)
        # This helper does not turn a JSON number into a contract-admissible value.
        self.assertIn("-0", self.normalize(raw))

    def test_original_schema_still_rejects_unadmitted_values(self) -> None:
        schema = AgentToolArgumentsSchema(
            {
                "type": "object",
                "properties": {"x": {"type": "integer", "minimum": 1, "maximum": 5}},
                "required": ["x"],
                "additionalProperties": False,
            }
        )
        self.assertEqual(dict(schema.parse_arguments(self.normalize("{x: 3,}"))), {"x": 3})
        for raw in ("{x: 6}", "{x: -0}", "{x: 1.0}", "{x: 1e309}", "{x: true}", "{y: 3}"):
            with self.subTest(raw=raw):
                normalized = self.normalize(raw)
                with self.assertRaises(AgentToolContractValidationError):
                    schema.parse_arguments(normalized)
        self.assertEqual(self.normalize("{x: 1e309}"), '{"x": 1e309}')

    def test_bounds_utf8_input_and_quote_expansion(self) -> None:
        self.assertEqual(self.normalize("{}", max_bytes=2), "{}")
        for raw, limit in (("{x:1}", 5), ('{"x":"ř"}', 9), (" " * 100 + "{}", 20)):
            with self.subTest(raw=raw), self.assertRaises(ToolArgumentsJSONError):
                self.normalize(raw, max_bytes=limit)

    def test_rejects_invalid_limits_and_types(self) -> None:
        for limit in (0, -1, True, 2.5, 2 * 1024 * 1024 + 1, None):
            with self.subTest(limit=limit), self.assertRaises(ToolArgumentsJSONError):
                self.normalize("{}", max_bytes=limit)
        for value in (None, b"{}", {}, ["{}"], "\ud800"):
            with self.subTest(value=repr(value)), self.assertRaises(ToolArgumentsJSONError):
                self.normalize(value)

    def test_depth_and_node_limits(self) -> None:
        bounded = '{"x":' + "[" * 63 + "0" + "]" * 63 + "}"
        self.assertEqual(self.normalize(bounded), bounded)
        with self.assertRaises(ToolArgumentsJSONError):
            self.normalize('{"x":' + "[" * 64 + "0" + "]" * 64 + "}")
        with self.assertRaises(ToolArgumentsJSONError):
            self.normalize('{"x":[' + "0," * 65536 + "0]}", max_bytes=2 * 1024 * 1024)


if __name__ == "__main__":
    unittest.main()
