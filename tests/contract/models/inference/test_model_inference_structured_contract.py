from __future__ import annotations

import json
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.domain.models import model_inference as domain
from branespace.plugin_api.contracts.models.infer_structured_v1 import (
    MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    MODEL_INFER_STRUCTURED_CONTRACT_ID,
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
    def test_request_and_result_keep_input_order_and_detach_mutable_inputs(self):
        schema = object_schema(
            {
                "decision": {"type": "string", "enum": ["retain", "decline"]},
                "propositions": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1},
                    "maxItems": 8,
                },
            },
            ("decision", "propositions"),
        )
        payload = request(schema)
        captured = Request.from_payload(payload)
        payload["input"][0]["text"] = "changed"
        payload["result_schema"]["max_result_bytes"] = 1
        self.assertEqual(captured.text_inputs, (" first ", "second"))
        self.assertEqual(captured.max_result_bytes, 524288)
        self.assertEqual(captured.result_schema, schema)
        with self.assertRaises(TypeError):
            captured.payload["metadata"]["unexpected"] = True
        result_payload = response({"decision": "decline", "propositions": []})
        result = Response(result_payload)
        result_payload["value_canonical_json"] = "null"
        self.assertIs(validate_model_infer_structured_result(captured, result), result)
        self.assertEqual(result.outcome, "complete")
        self.assertEqual(result.value["decision"], "decline")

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

    def test_noncomplete_has_no_value_and_complete_null_is_unambiguous(self):
        captured = Request(request({"type": "null"}))
        self.assertIsNone(
            validate_model_infer_structured_result(captured, Response(response(None))).value
        )
        for outcome in ("max_output_tokens", "provider_stopped", "refused"):
            value = Response({"schema_version": 1, "outcome": outcome})
            self.assertIs(validate_model_infer_structured_result(captured, value), value)
            with self.assertRaisesRegex(Invalid, "result_not_complete"):
                _ = value.value
            for raw in ("null", "", None):
                with self.subTest(outcome=outcome, raw=raw), self.assertRaises(Invalid):
                    Response({"schema_version": 1, "outcome": outcome, "value_canonical_json": raw})
        for value in (
            {"schema_version": 1},
            {"schema_version": 1, "outcome": "complete"},
            {"schema_version": 1, "outcome": "unknown"},
        ):
            with self.assertRaises(Invalid):
                Response(value)

    def test_complete_requires_exact_schema_and_requested_utf8_limit(self):
        captured = Request(
            request(object_schema({"name": {"type": "string", "maxLength": 2}}, ("name",)))
        )
        for value in ({}, {"name": "abc"}, {"name": "a", "extra": True}, {"name": False}):
            with self.subTest(value=value), self.assertRaises(Invalid):
                validate_model_infer_structured_result(captured, Response(response(value)))
        self.assertEqual(
            validate_model_infer_structured_result(
                captured, Response(response({"name": "😀"}))
            ).value["name"],
            "😀",
        )
        narrow = Request(request({"type": "string"}, maximum=5))
        with self.assertRaises(Invalid):
            validate_model_infer_structured_result(narrow, Response(response("😀")))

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

    def test_strict_canonical_json_and_native_normalization(self):
        invalid = (
            '{"a":1,"a":2}',
            '{"a":1,"\\u0061":2}',
            "1.0",
            "1e0",
            "NaN",
            "Infinity",
            "-0",
            str(2**63),
            str(-(2**63) - 1),
            '"\\ud800"',
            '"\\udfff"',
            "true false",
            "\ufeffnull",
        )
        noncanonical = (
            " null ",
            '{"b":1,"a":2}',
            '"\\u0061"',
            '"\\/"',
            '"\\n"',
            '"\\ud83d\\ude00"',
        )
        for source in invalid + noncanonical:
            with self.subTest(source=source), self.assertRaises(Invalid):
                Response(
                    {"schema_version": 1, "outcome": "complete", "value_canonical_json": source}
                )
        for source in invalid:
            with self.subTest(source=source), self.assertRaises(Invalid):
                canonicalize_model_result_json(source)
        self.assertEqual(
            canonicalize_model_result_json(' {"b":1,"a":"\\n"} '), '{"a":"\\u000a","b":1}'
        )
        self.assertEqual(canonicalize_model_result_json('"\\\\n"'), '"\\\\n"')
        self.assertNotEqual(
            canonicalize_model_result_json('"é"'), canonicalize_model_result_json('"é"')
        )
        for boundary in (-(2**63), 2**63 - 1):
            self.assertEqual(Response(response(boundary)).value, boundary)
        with self.assertRaises(Invalid):
            canonicalize_model_result_json('"\\n"', maximum_bytes=4)

    def test_result_depth_and_node_limits_are_checked_before_decoder(self):
        self.assertEqual(
            canonicalize_model_result_json("[" * 7 + "0" + "]" * 7), "[" * 7 + "0" + "]" * 7
        )
        canonicalize_model_result_json("[" + ",".join(["0"] * 65535) + "]")
        for source in ("[" * 8 + "0" + "]" * 8, "[" + ",".join(["0"] * 65536) + "]"):
            with (
                self.subTest(size=len(source)),
                patch.object(domain.json, "loads") as decode,
                self.assertRaises(Invalid),
            ):
                canonicalize_model_result_json(source)
            decode.assert_not_called()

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

    def test_exact_schema_size_depth_property_and_node_limits(self):
        schema = {"type": "null"}
        for _ in range(7):
            schema = object_schema({"child": schema})
        Request(request(schema))
        with self.assertRaises(Invalid):
            Request(request(object_schema({"child": schema})))
        for count in (64, 65):
            schema = object_schema({f"p{i}": {"type": "null"} for i in range(count)})
            if count == 64:
                Request(request(schema))
            else:
                with self.assertRaises(Invalid):
                    Request(request(schema))
        schema = {
            "anyOf": [
                object_schema({f"p{i}": {"type": "null"} for i in range(count)})
                for count in (63, 63, 63, 62)
            ]
        }
        Request(request(schema))  # One union, four objects, 251 primitive nodes = 256.
        schema["anyOf"][-1]["properties"]["last"] = {"type": "null"}
        with self.assertRaises(Invalid):
            Request(request(schema))
        schema = {"type": "string", "const": ""}
        schema["const"] = "x" * (16384 - len(canonical(schema).encode("utf-8")))
        Request(request(schema))
        schema["const"] += "x"
        with self.assertRaises(Invalid):
            Request(request(schema))
        for name in ("x" * 255, "😀" * 63 + "abc"):
            Request(request(object_schema({name: {"type": "null"}})))
        with self.assertRaises(Invalid):
            Request(request(object_schema({"😀" * 64: {"type": "null"}})))

    def test_schema_requires_canonical_spelling_and_result_bytes_are_bounded(self):
        payload = request({"type": "null"})
        payload["result_schema"]["schema_canonical_json"] = '{ "type": "null" }'
        with self.assertRaises(Invalid):
            Request(payload)
        self.assertEqual(len(canonicalize_model_result_json('"' + "x" * 524286 + '"')), 524288)
        with self.assertRaises(Invalid):
            canonicalize_model_result_json('"' + "x" * 524287 + '"')


class StructuredInferencePackageTests(unittest.TestCase):
    def test_package_is_additive_and_uses_the_frozen_digest(self):
        manifest = json.loads(
            (Path(__file__).resolve().parents[4] / "plugins/core.models/plugin.json").read_text()
        )
        packages = parse_capability_contract_packages(manifest["capabilities"]["contracts"])
        new = next(
            item for item in packages if item.contract_id == MODEL_INFER_STRUCTURED_CONTRACT_ID
        )
        self.assertEqual(
            capability_contract_digest(steward_plugin_id=manifest["id"], package=new),
            MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
        )
        self.assertEqual(new.request_schema.schema_id, MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID)
        self.assertEqual(new.response_schema.schema_id, MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID)
        old = next(item for item in packages if item.contract_id == "model.infer.v1")
        self.assertEqual(
            capability_contract_digest(steward_plugin_id=manifest["id"], package=old),
            domain.MODEL_INFER_CONTRACT_DIGEST,
        )


if __name__ == "__main__":
    unittest.main()
