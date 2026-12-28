from __future__ import annotations

import unittest
from copy import deepcopy

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.plugin_api.contracts.models.infer_structured_v1 import (
    MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID,
    MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID,
    canonicalize_model_result_json,
    validate_model_infer_structured_result,
)
from branespace.plugin_api.contracts.models.infer_structured_v1 import (
    ModelInferenceStructuredContractValidationError as Invalid,
)
from branespace.plugin_api.contracts.models.infer_structured_v1 import (
    ModelInferenceStructuredRequest as Request,
)
from branespace.plugin_api.contracts.models.infer_structured_v1 import (
    ModelInferenceStructuredResponse as Response,
)


def canonical(value):
    return canonical_json_bytes(value).decode("utf-8")


def request(schema, *, maximum=524288):
    return {
        "schema_version": 1,
        "input": [{"type": "text", "text": " first "}, {"type": "text", "text": "second"}],
        "model": {"requested_model_id": "fixture.structured"},
        "generation": {"max_output_tokens": 768},
        "metadata": {},
        "result_schema": {
            "schema_language": "model.result_schema.v1",
            "schema_canonical_json": canonical(schema),
            "max_result_bytes": maximum,
        },
    }


def response(value, **extra):
    return {
        "schema_version": 1,
        "outcome": "complete",
        "value_canonical_json": canonical(value),
        **extra,
    }


def object_schema(properties, required=()):
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


class StructuredInferenceContractTests(unittest.TestCase):
    def test_required_exact_selection_and_closed_envelopes(self):
        valid = request({"type": "null"})
        mutations = (
            lambda value: value.pop("model"),
            lambda value: value["model"].clear(),
            lambda value: value["model"].update(provider_id="caller.override"),
            lambda value: value.update(provider="caller.override"),
            lambda value: value.update(schema_version=True),
            lambda value: value["generation"].update(max_output_tokens=False),
            lambda value: value["metadata"].update(arbitrary=True),
            lambda value: value["result_schema"].update(max_result_bytes=True),
            lambda value: value["result_schema"].update(max_result_bytes=0),
            lambda value: value["result_schema"].update(max_result_bytes=524289),
            lambda value: value["result_schema"].update(schema_language="other.v1"),
            lambda value: value["result_schema"].update(extra="forbidden"),
        )
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index), self.assertRaises(Invalid):
                changed = deepcopy(valid)
                mutate(changed)
                Request(changed)
        with self.assertRaises(Invalid):
            Response(response(None, partial_text="private"))

    def test_trace_identifies_new_schemas(self):
        trace = {
            "provider_id": "fixture.provider",
            "provider_plugin_id": "fixture.plugin",
            "request_schema": MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID,
            "response_schema": MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID,
        }
        Response(response(None, usage={}, provider_trace=trace))
        for key in ("request_schema", "response_schema"):
            with self.subTest(key=key), self.assertRaises(Invalid):
                Response(response(None, provider_trace=trace | {key: "model.infer.response.v1"}))

    def test_schema_language_closed_keywords_bounds_and_types(self):
        invalid = (
            {"type": "number"},
            {"type": "integer", "minimum": True},
            {"type": "integer", "minimum": 2, "maximum": 1},
            {"type": "integer", "const": True},
            {"type": "integer", "const": 2, "maximum": 1},
            {"type": "integer", "enum": [1, 1]},
            {"type": "string", "enum": []},
            {"type": "string", "enum": [False]},
            {"type": "string", "const": "a", "enum": ["a"]},
            {"type": "string", "minLength": 2, "const": "a"},
            {"type": "string", "maxLength": 524289},
            {"type": "boolean", "enum": [0, 1]},
            {"type": "null", "const": None},
            {"type": "array", "items": {"type": "null"}, "maxItems": 65537},
            {"type": "string", "pattern": "x"},
            {"$ref": "https://example.invalid"},
            {"type": "null", "description": "forbidden"},
            {"type": "null", "default": None},
            object_schema({"": {"type": "null"}}),
            object_schema({"a": {"type": "null"}}, ("a", "a")),
            object_schema({}, ("unknown",)),
            object_schema({}) | {"additionalProperties": True},
            {"anyOf": [{"type": "null"}]},
            {"anyOf": [{"type": "null"}] * 9},
            {"anyOf": [{"type": "null"}, {"type": "null"}], "type": "null"},
            {"anyOf": [{"type": "null"}, {"type": "string", "pattern": "ignored?"}]},
        )
        for index, schema in enumerate(invalid):
            with self.subTest(index=index), self.assertRaises(Invalid):
                Request(request(schema))

    def test_union_overlap_optional_properties_and_all_scalar_types(self):
        schema = {"anyOf": [{"type": "integer", "minimum": 0}, {"type": "integer", "maximum": 10}]}
        captured = Request(request(schema))
        for value in (-1, 5, 100):
            self.assertEqual(
                validate_model_infer_structured_result(captured, Response(response(value))).value,
                value,
            )
        with self.assertRaises(Invalid):
            validate_model_infer_structured_result(captured, Response(response(True)))
        for schema, values in (
            (
                object_schema({" x ": {"type": "boolean", "enum": [False, True]}}),
                ({}, {" x ": True}),
            ),
            (
                {"type": "array", "items": {"type": "null"}, "minItems": 0, "maxItems": 2},
                ([], [None]),
            ),
            ({"type": "boolean", "const": False}, (False,)),
            ({"type": "string", "enum": ["😀", "a"], "maxLength": 1}, ("😀", "a")),
        ):
            captured = Request(request(schema))
            for value in values:
                self.assertEqual(
                    validate_model_infer_structured_result(
                        captured, Response(response(value))
                    ).value,
                    value,
                )

    def test_schema_requires_canonical_spelling_and_result_bytes_are_bounded(self):
        payload = request({"type": "null"})
        payload["result_schema"]["schema_canonical_json"] = '{ "type": "null" }'
        with self.assertRaises(Invalid):
            Request(payload)
        self.assertEqual(len(canonicalize_model_result_json('"' + "x" * 524286 + '"')), 524288)
        with self.assertRaises(Invalid):
            canonicalize_model_result_json('"' + "x" * 524287 + '"')


if __name__ == "__main__":
    unittest.main()
