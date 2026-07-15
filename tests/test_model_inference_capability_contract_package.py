from __future__ import annotations

import unittest
from collections.abc import Callable, Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.kernel.domain.capability_contracts import (
    CapabilityContractInstanceBudgetExceeded,
    CapabilityContractInstanceValidationBudget,
    CapabilityContractInstanceValidationError,
    validate_capability_contract_instance,
)
from branespace.kernel.domain.model_inference import (
    ModelInferenceContractValidationError,
    validate_model_infer_request_payload,
    validate_model_infer_response_payload,
)
from branespace.kernel.services.capabilities.catalog import CapabilityCatalog
from branespace.kernel.services.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_ROOT = PROJECT_ROOT / "plugins"
CORE_MODELS_PLUGIN_ID = "ai.branespace.core.models"
MODEL_CONTRACT_DIGEST = "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"
MODEL_SEMANTIC_DIGEST = "sha256:e35a43b3169490b5a38d1834dd03a24ec7453d3eeece9cb5a8542e1875b9dc0c"
MODEL_REQUEST_SCHEMA_DIGEST = (
    "sha256:0c58f9f7df27fb096118021673394e2628ecf80fdb371dd0cd25a508cec02884"
)
MODEL_RESPONSE_SCHEMA_DIGEST = (
    "sha256:2a75c16b1500d986c14e1a3b74e444f76241989e25571d389437f5c75c468d33"
)

GENEROUS_VALIDATION_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=100_000,
    max_depth=64,
    max_string_utf8_bytes=2_097_152,
    max_array_items=100_000,
    max_integer_bits=16_384,
)

JSON_TYPE_SAMPLES: tuple[tuple[str, Any], ...] = (
    ("null", None),
    ("boolean", True),
    ("integer", 7),
    ("number", 1.5),
    ("string", "sample"),
    ("array", []),
    ("object", {}),
)

FIXED_UNPADDED_WHITESPACE_CODE_POINTS = (
    *range(0x0009, 0x000E),
    *range(0x001C, 0x0021),
    0x0085,
    0x00A0,
    0x1680,
    *range(0x2000, 0x200B),
    0x2028,
    0x2029,
    0x202F,
    0x205F,
    0x3000,
)

VALID_UNICODE_SCALAR_BOUNDARIES = (
    0x0000,
    0x007F,
    0x0080,
    0x07FF,
    0x0800,
    0xD7FF,
    0xE000,
    0xFFFF,
    0x10000,
    0x10FFFF,
)
INVALID_SURROGATE_BOUNDARIES = (0xD800, 0xDBFF, 0xDC00, 0xDFFF)

PathSegment = str | int
PayloadPath = tuple[PathSegment, ...]


@dataclass(frozen=True)
class DifferentialCase:
    name: str
    payload: Any
    accepted: bool


@dataclass(frozen=True)
class InstanceCost:
    nodes: int
    depth: int
    string_utf8_bytes: int
    array_items: int
    integer_bits: int


def _text_block(text: str = "hello") -> dict[str, Any]:
    return {"type": "text", "text": text}


def _request_payload(*, full: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": 1,
        "input": [_text_block()],
    }
    if full:
        payload.update(
            {
                "generation": {"max_output_tokens": 64},
                "model": {"requested_model_id": "model.one"},
                "metadata": {},
            }
        )
    return payload


def _provider_trace() -> dict[str, Any]:
    return {
        "provider_id": "provider.one",
        "provider_plugin_id": "plugin.one",
        "request_schema": "model.infer.request.v1",
        "response_schema": "model.infer.response.v1",
    }


def _response_payload(*, full: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": 1,
        "output": [_text_block("done")],
    }
    if full:
        payload.update(
            {
                "stop_reason": "complete",
                "usage": {},
                "provider_trace": _provider_trace(),
            }
        )
    return payload


def _replace_path(payload: Any, path: PayloadPath, value: Any) -> Any:
    clone = deepcopy(payload)
    cursor = clone
    for segment in path[:-1]:
        cursor = cursor[segment]
    cursor[path[-1]] = deepcopy(value)
    return clone


def _remove_path(payload: Any, path: PayloadPath) -> Any:
    clone = deepcopy(payload)
    cursor = clone
    for segment in path[:-1]:
        cursor = cursor[segment]
    del cursor[path[-1]]
    return clone


def _json_type_matrix(
    *,
    name: str,
    base: Any,
    path: PayloadPath,
    accepted_type: str,
    accepted_value: Any,
) -> tuple[DifferentialCase, ...]:
    return tuple(
        DifferentialCase(
            name=f"{name}.type={type_name}",
            payload=_replace_path(
                base,
                path,
                accepted_value if type_name == accepted_type else sample,
            ),
            accepted=type_name == accepted_type,
        )
        for type_name, sample in JSON_TYPE_SAMPLES
    )


def _root_json_type_matrix(
    *,
    name: str,
    accepted_object: Mapping[str, Any],
) -> tuple[DifferentialCase, ...]:
    return tuple(
        DifferentialCase(
            name=f"{name}.type={type_name}",
            payload=deepcopy(accepted_object if type_name == "object" else sample),
            accepted=type_name == "object",
        )
        for type_name, sample in JSON_TYPE_SAMPLES
    )


def _measure_instance_cost(value: Any, *, depth: int = 1) -> InstanceCost:
    string_bytes = 0
    array_items = 0
    integer_bits = 0
    nodes = 1
    maximum_depth = depth

    if isinstance(value, Mapping):
        string_bytes += sum(len(key.encode("utf-8")) for key in value)
        nested_values = value.values()
    elif isinstance(value, list):
        array_items += len(value)
        nested_values = value
    else:
        nested_values = ()
        if isinstance(value, str):
            string_bytes += len(value.encode("utf-8"))
        elif isinstance(value, int) and not isinstance(value, bool):
            integer_bits = value.bit_length()

    for nested_value in nested_values:
        nested = _measure_instance_cost(nested_value, depth=depth + 1)
        nodes += nested.nodes
        maximum_depth = max(maximum_depth, nested.depth)
        string_bytes += nested.string_utf8_bytes
        array_items += nested.array_items
        integer_bits = max(integer_bits, nested.integer_bits)

    return InstanceCost(
        nodes=nodes,
        depth=maximum_depth,
        string_utf8_bytes=string_bytes,
        array_items=array_items,
        integer_bits=integer_bits,
    )


class ModelInferenceCapabilityContractPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.discovery = discover_source_plugins([PLUGIN_ROOT])
        cls.catalog = DeclaredCapabilityContractCatalog.from_source_records(cls.discovery.records)
        cls.package = next(
            package
            for package in cls.catalog.packages()
            if package.declared_steward_plugin_id == CORE_MODELS_PLUGIN_ID
            and package.contract_id == "model.infer.v1"
        )

    def test_repository_package_and_provider_references_use_literal_digests(self) -> None:
        self.assertEqual(self.discovery.errors, ())
        self.assertEqual(self.discovery.conflicts, ())
        self.assertEqual(self.package.semantic_profile_digest, MODEL_SEMANTIC_DIGEST)
        self.assertEqual(self.package.request_schema_digest, MODEL_REQUEST_SCHEMA_DIGEST)
        self.assertEqual(self.package.response_schema_digest, MODEL_RESPONSE_SCHEMA_DIGEST)
        self.assertEqual(self.package.contract_digest, MODEL_CONTRACT_DIGEST)
        references = tuple(
            reference
            for reference in self.catalog.references()
            if reference.contract_id == "model.infer.v1"
        )
        self.assertEqual(
            [reference.declaring_plugin_id for reference in references],
            ["ai.branespace.provider.ollama", "ai.branespace.provider.openai"],
        )
        self.assertTrue(all(reference.reference_resolved for reference in references))
        self.assertTrue(
            all(
                reference.declared_contract_digest == MODEL_CONTRACT_DIGEST
                for reference in references
            )
        )
        manifests_by_id = {record.manifest.id: record.manifest for record in self.discovery.records}
        self.assertEqual(manifests_by_id["ai.branespace.provider.ollama"].version, "0.1.4")
        self.assertEqual(manifests_by_id["ai.branespace.provider.openai"].version, "0.1.3")
        self.assertEqual(
            manifests_by_id["ai.branespace.provider.ollama"].runtime_artifacts,
            ("ollama_provider.py",),
        )
        self.assertEqual(
            manifests_by_id["ai.branespace.provider.openai"].runtime_artifacts,
            ("openai_provider.py",),
        )

    def test_core_models_is_a_steward_and_not_a_source_provider(self) -> None:
        core_models = next(
            record.manifest
            for record in self.discovery.records
            if record.manifest.id == CORE_MODELS_PLUGIN_ID
        )
        capability_catalog = CapabilityCatalog.from_manifests([core_models])

        self.assertEqual(core_models.version, "0.1.1")
        self.assertEqual(core_models.entrypoints, {})
        self.assertEqual(core_models.capabilities.provides, ())
        self.assertEqual(capability_catalog.providers_for("model.infer"), ())

    def test_request_root_and_top_level_field_mutation_matrix(self) -> None:
        full = _request_payload(full=True)
        cases = [
            *_root_json_type_matrix(name="request", accepted_object=full),
            *_json_type_matrix(
                name="request.schema_version",
                base=full,
                path=("schema_version",),
                accepted_type="integer",
                accepted_value=1,
            ),
            *_json_type_matrix(
                name="request.input",
                base=full,
                path=("input",),
                accepted_type="array",
                accepted_value=[_text_block()],
            ),
            *_json_type_matrix(
                name="request.generation",
                base=full,
                path=("generation",),
                accepted_type="object",
                accepted_value={},
            ),
            *_json_type_matrix(
                name="request.model",
                base=full,
                path=("model",),
                accepted_type="object",
                accepted_value={},
            ),
            *_json_type_matrix(
                name="request.metadata",
                base=full,
                path=("metadata",),
                accepted_type="object",
                accepted_value={},
            ),
            DifferentialCase("request.minimal", _request_payload(), True),
            DifferentialCase("request.full", full, True),
            DifferentialCase(
                "request.missing.schema_version",
                _remove_path(full, ("schema_version",)),
                False,
            ),
            DifferentialCase("request.missing.input", _remove_path(full, ("input",)), False),
            DifferentialCase(
                "request.missing.generation",
                _remove_path(full, ("generation",)),
                True,
            ),
            DifferentialCase("request.missing.model", _remove_path(full, ("model",)), True),
            DifferentialCase(
                "request.missing.metadata",
                _remove_path(full, ("metadata",)),
                True,
            ),
            DifferentialCase(
                "request.extra",
                {**full, "extra": None},
                False,
            ),
            DifferentialCase(
                "request.schema_version.wrong_integer",
                _replace_path(full, ("schema_version",), 2),
                False,
            ),
        ]

        self._assert_differential_cases(
            schema=self.package.request_schema,
            validator=validate_model_infer_request_payload,
            cases=cases,
        )

    def test_request_block_shape_type_and_cardinality_mutation_matrix(self) -> None:
        base = _request_payload()
        cases = [
            *_json_type_matrix(
                name="request.input.block",
                base=base,
                path=("input", 0),
                accepted_type="object",
                accepted_value=_text_block(),
            ),
            *_json_type_matrix(
                name="request.input.block.type",
                base=base,
                path=("input", 0, "type"),
                accepted_type="string",
                accepted_value="text",
            ),
            *_json_type_matrix(
                name="request.input.block.text",
                base=base,
                path=("input", 0, "text"),
                accepted_type="string",
                accepted_value="hello",
            ),
            DifferentialCase("request.input.cardinality=0", {**base, "input": []}, False),
            DifferentialCase(
                "request.input.cardinality=1",
                {**base, "input": [_text_block("one")]},
                True,
            ),
            DifferentialCase(
                "request.input.cardinality=2",
                {**base, "input": [_text_block("one"), _text_block("two")]},
                True,
            ),
            DifferentialCase(
                "request.input.cardinality=17",
                {**base, "input": [_text_block(str(index)) for index in range(17)]},
                True,
            ),
            DifferentialCase(
                "request.input.block.missing.type",
                _remove_path(base, ("input", 0, "type")),
                False,
            ),
            DifferentialCase(
                "request.input.block.missing.text",
                _remove_path(base, ("input", 0, "text")),
                False,
            ),
            DifferentialCase(
                "request.input.block.extra",
                _replace_path(base, ("input", 0), {**_text_block(), "extra": None}),
                False,
            ),
            DifferentialCase(
                "request.input.block.type.empty",
                _replace_path(base, ("input", 0, "type"), ""),
                False,
            ),
            DifferentialCase(
                "request.input.block.type.wrong",
                _replace_path(base, ("input", 0, "type"), "image"),
                False,
            ),
            DifferentialCase(
                "request.input.block.type.case_changed",
                _replace_path(base, ("input", 0, "type"), "Text"),
                False,
            ),
            DifferentialCase(
                "request.input.block.text.empty",
                _replace_path(base, ("input", 0, "text"), ""),
                False,
            ),
        ]

        self._assert_differential_cases(
            schema=self.package.request_schema,
            validator=validate_model_infer_request_payload,
            cases=cases,
        )

    def test_request_generation_model_and_metadata_mutation_matrix(self) -> None:
        base = _request_payload(full=True)
        cases = [
            *_json_type_matrix(
                name="request.generation.max_output_tokens",
                base=base,
                path=("generation", "max_output_tokens"),
                accepted_type="integer",
                accepted_value=1,
            ),
            *_json_type_matrix(
                name="request.model.requested_model_id",
                base=base,
                path=("model", "requested_model_id"),
                accepted_type="string",
                accepted_value="model.one",
            ),
            DifferentialCase(
                "request.generation.empty",
                _replace_path(base, ("generation",), {}),
                True,
            ),
            DifferentialCase(
                "request.generation.extra",
                _replace_path(
                    base,
                    ("generation",),
                    {"max_output_tokens": 64, "temperature": 0},
                ),
                False,
            ),
            DifferentialCase(
                "request.model.empty",
                _replace_path(base, ("model",), {}),
                True,
            ),
            DifferentialCase(
                "request.model.extra",
                _replace_path(
                    base,
                    ("model",),
                    {
                        "requested_model_id": "model.one",
                        "provider_id": "provider.one",
                    },
                ),
                False,
            ),
            DifferentialCase("request.metadata.empty", base, True),
            DifferentialCase(
                "request.metadata.extra",
                _replace_path(base, ("metadata",), {"correlation_id": "one"}),
                False,
            ),
        ]

        self._assert_differential_cases(
            schema=self.package.request_schema,
            validator=validate_model_infer_request_payload,
            cases=cases,
        )

    def test_response_root_and_top_level_field_mutation_matrix(self) -> None:
        full = _response_payload(full=True)
        cases = [
            *_root_json_type_matrix(name="response", accepted_object=full),
            *_json_type_matrix(
                name="response.schema_version",
                base=full,
                path=("schema_version",),
                accepted_type="integer",
                accepted_value=1,
            ),
            *_json_type_matrix(
                name="response.output",
                base=full,
                path=("output",),
                accepted_type="array",
                accepted_value=[_text_block("done")],
            ),
            *_json_type_matrix(
                name="response.stop_reason",
                base=full,
                path=("stop_reason",),
                accepted_type="string",
                accepted_value="complete",
            ),
            *_json_type_matrix(
                name="response.usage",
                base=full,
                path=("usage",),
                accepted_type="object",
                accepted_value={},
            ),
            *_json_type_matrix(
                name="response.provider_trace",
                base=full,
                path=("provider_trace",),
                accepted_type="object",
                accepted_value=_provider_trace(),
            ),
            DifferentialCase("response.minimal", _response_payload(), True),
            DifferentialCase("response.full", full, True),
            DifferentialCase(
                "response.missing.schema_version",
                _remove_path(full, ("schema_version",)),
                False,
            ),
            DifferentialCase("response.missing.output", _remove_path(full, ("output",)), False),
            DifferentialCase(
                "response.missing.stop_reason",
                _remove_path(full, ("stop_reason",)),
                True,
            ),
            DifferentialCase("response.missing.usage", _remove_path(full, ("usage",)), True),
            DifferentialCase(
                "response.missing.provider_trace",
                _remove_path(full, ("provider_trace",)),
                True,
            ),
            DifferentialCase("response.extra", {**full, "extra": None}, False),
            DifferentialCase(
                "response.schema_version.wrong_integer",
                _replace_path(full, ("schema_version",), 2),
                False,
            ),
        ]

        self._assert_differential_cases(
            schema=self.package.response_schema,
            validator=validate_model_infer_response_payload,
            cases=cases,
        )

    def test_response_block_shape_type_and_cardinality_mutation_matrix(self) -> None:
        base = _response_payload()
        cases = [
            *_json_type_matrix(
                name="response.output.block",
                base=base,
                path=("output", 0),
                accepted_type="object",
                accepted_value=_text_block("done"),
            ),
            *_json_type_matrix(
                name="response.output.block.type",
                base=base,
                path=("output", 0, "type"),
                accepted_type="string",
                accepted_value="text",
            ),
            *_json_type_matrix(
                name="response.output.block.text",
                base=base,
                path=("output", 0, "text"),
                accepted_type="string",
                accepted_value="",
            ),
            DifferentialCase("response.output.cardinality=0", {**base, "output": []}, False),
            DifferentialCase(
                "response.output.cardinality=1",
                {**base, "output": [_text_block("")]},
                True,
            ),
            DifferentialCase(
                "response.output.cardinality=2",
                {**base, "output": [_text_block("text"), _text_block("")]},
                True,
            ),
            DifferentialCase(
                "response.output.cardinality=17",
                {**base, "output": [_text_block(str(index)) for index in range(17)]},
                True,
            ),
            DifferentialCase(
                "response.output.block.missing.type",
                _remove_path(base, ("output", 0, "type")),
                False,
            ),
            DifferentialCase(
                "response.output.block.missing.text",
                _remove_path(base, ("output", 0, "text")),
                False,
            ),
            DifferentialCase(
                "response.output.block.extra",
                _replace_path(base, ("output", 0), {**_text_block("done"), "extra": None}),
                False,
            ),
            DifferentialCase(
                "response.output.block.type.empty",
                _replace_path(base, ("output", 0, "type"), ""),
                False,
            ),
            DifferentialCase(
                "response.output.block.type.wrong",
                _replace_path(base, ("output", 0, "type"), "image"),
                False,
            ),
            DifferentialCase(
                "response.output.block.type.case_changed",
                _replace_path(base, ("output", 0, "type"), "Text"),
                False,
            ),
            DifferentialCase(
                "response.output.block.text.empty",
                _replace_path(base, ("output", 0, "text"), ""),
                True,
            ),
        ]

        self._assert_differential_cases(
            schema=self.package.response_schema,
            validator=validate_model_infer_response_payload,
            cases=cases,
        )

    def test_response_stop_reason_usage_and_provider_trace_mutation_matrix(self) -> None:
        base = _response_payload(full=True)
        cases = [
            DifferentialCase(
                f"response.stop_reason.{reason}",
                _replace_path(base, ("stop_reason",), reason),
                True,
            )
            for reason in ("complete", "max_output_tokens", "provider_stopped")
        ]
        cases.extend(
            (
                DifferentialCase(
                    "response.stop_reason.empty",
                    _replace_path(base, ("stop_reason",), ""),
                    False,
                ),
                DifferentialCase(
                    "response.stop_reason.unknown",
                    _replace_path(base, ("stop_reason",), "tool_call"),
                    False,
                ),
                DifferentialCase(
                    "response.usage.empty",
                    _replace_path(base, ("usage",), {}),
                    True,
                ),
                DifferentialCase(
                    "response.usage.extra",
                    _replace_path(base, ("usage",), {"tokens": 1}),
                    False,
                ),
                DifferentialCase("response.provider_trace.complete", base, True),
                DifferentialCase(
                    "response.provider_trace.empty",
                    _replace_path(base, ("provider_trace",), {}),
                    False,
                ),
                DifferentialCase(
                    "response.provider_trace.extra",
                    _replace_path(
                        base,
                        ("provider_trace",),
                        {**_provider_trace(), "model_id": "model.one"},
                    ),
                    False,
                ),
            )
        )

        for field_name in _provider_trace():
            cases.extend(
                _json_type_matrix(
                    name=f"response.provider_trace.{field_name}",
                    base=base,
                    path=("provider_trace", field_name),
                    accepted_type="string",
                    accepted_value=f"valid.{field_name}",
                )
            )
            cases.append(
                DifferentialCase(
                    f"response.provider_trace.missing.{field_name}",
                    _remove_path(base, ("provider_trace", field_name)),
                    False,
                )
            )

        self._assert_differential_cases(
            schema=self.package.response_schema,
            validator=validate_model_infer_response_payload,
            cases=cases,
        )

    def test_empty_and_full_fixed_unpadded_whitespace_mutation_matrix(self) -> None:
        self.assertEqual(len(FIXED_UNPADDED_WHITESPACE_CODE_POINTS), 29)
        request_base = _request_payload(full=True)
        response_base = _response_payload(full=True)
        request_cases = [
            DifferentialCase(
                "request.model.requested_model_id.empty",
                _replace_path(request_base, ("model", "requested_model_id"), ""),
                False,
            ),
            DifferentialCase(
                "request.input.text.empty",
                _replace_path(request_base, ("input", 0, "text"), ""),
                False,
            ),
        ]
        response_cases = [
            DifferentialCase(
                "response.output.text.empty",
                _replace_path(response_base, ("output", 0, "text"), ""),
                True,
            )
        ]

        identity_fields = (
            ("request.model.requested_model_id", request_base, ("model", "requested_model_id")),
            *(
                (
                    f"response.provider_trace.{field_name}",
                    response_base,
                    ("provider_trace", field_name),
                )
                for field_name in _provider_trace()
            ),
        )
        for label, payload, path in identity_fields:
            target_cases = request_cases if label.startswith("request.") else response_cases
            target_cases.append(
                DifferentialCase(f"{label}.empty", _replace_path(payload, path, ""), False)
            )
            for code_point in FIXED_UNPADDED_WHITESPACE_CODE_POINTS:
                character = chr(code_point)
                code_label = f"U+{code_point:04X}"
                target_cases.extend(
                    (
                        DifferentialCase(
                            f"{label}.{code_label}.prefix",
                            _replace_path(payload, path, character + "value"),
                            False,
                        ),
                        DifferentialCase(
                            f"{label}.{code_label}.suffix",
                            _replace_path(payload, path, "value" + character),
                            False,
                        ),
                        DifferentialCase(
                            f"{label}.{code_label}.only",
                            _replace_path(payload, path, character),
                            False,
                        ),
                        DifferentialCase(
                            f"{label}.{code_label}.internal",
                            _replace_path(payload, path, "left" + character + "right"),
                            True,
                        ),
                    )
                )

        for code_point in FIXED_UNPADDED_WHITESPACE_CODE_POINTS:
            character = chr(code_point)
            code_label = f"U+{code_point:04X}"
            request_cases.append(
                DifferentialCase(
                    f"request.input.text.{code_label}",
                    _replace_path(request_base, ("input", 0, "text"), character),
                    True,
                )
            )
            response_cases.append(
                DifferentialCase(
                    f"response.output.text.{code_label}",
                    _replace_path(response_base, ("output", 0, "text"), character),
                    True,
                )
            )

        for label, payload, path in identity_fields:
            target_cases = request_cases if label.startswith("request.") else response_cases
            for position, value in (
                ("only", "\u200b"),
                ("prefix", "\u200bvalue"),
                ("suffix", "value\u200b"),
            ):
                target_cases.append(
                    DifferentialCase(
                        f"{label}.U+200B.{position}",
                        _replace_path(payload, path, value),
                        True,
                    )
                )

        self._assert_differential_cases(
            schema=self.package.request_schema,
            validator=validate_model_infer_request_payload,
            cases=request_cases,
        )
        self._assert_differential_cases(
            schema=self.package.response_schema,
            validator=validate_model_infer_response_payload,
            cases=response_cases,
        )

    def test_unicode_scalar_and_surrogate_boundary_mutation_matrix(self) -> None:
        request_base = _request_payload(full=True)
        response_base = _response_payload(full=True)
        request_free_form_fields = (
            ("request.input.text", ("input", 0, "text")),
            ("request.model.requested_model_id", ("model", "requested_model_id")),
        )
        request_constant_fields = (("request.input.type", ("input", 0, "type")),)
        response_free_form_fields = (
            ("response.output.text", ("output", 0, "text")),
            *(
                (f"response.provider_trace.{field_name}", ("provider_trace", field_name))
                for field_name in _provider_trace()
            ),
        )
        response_constant_fields = (
            ("response.output.type", ("output", 0, "type")),
            ("response.stop_reason", ("stop_reason",)),
        )
        request_cases: list[DifferentialCase] = []
        response_cases: list[DifferentialCase] = []

        for code_point in VALID_UNICODE_SCALAR_BOUNDARIES:
            scalar = chr(code_point)
            code_label = f"U+{code_point:04X}"
            request_cases.extend(
                DifferentialCase(
                    f"{label}.{code_label}",
                    _replace_path(request_base, path, scalar),
                    True,
                )
                for label, path in request_free_form_fields
            )
            request_cases.extend(
                DifferentialCase(
                    f"{label}.{code_label}",
                    _replace_path(request_base, path, scalar),
                    False,
                )
                for label, path in request_constant_fields
            )
            response_cases.extend(
                DifferentialCase(
                    f"{label}.{code_label}",
                    _replace_path(response_base, path, scalar),
                    True,
                )
                for label, path in response_free_form_fields
            )
            response_cases.extend(
                DifferentialCase(
                    f"{label}.{code_label}",
                    _replace_path(response_base, path, scalar),
                    False,
                )
                for label, path in response_constant_fields
            )

        for code_point in INVALID_SURROGATE_BOUNDARIES:
            surrogate = "left" + chr(code_point) + "right"
            code_label = f"U+{code_point:04X}"
            request_cases.extend(
                DifferentialCase(
                    f"{label}.{code_label}",
                    _replace_path(request_base, path, surrogate),
                    False,
                )
                for label, path in (*request_free_form_fields, *request_constant_fields)
            )
            response_cases.extend(
                DifferentialCase(
                    f"{label}.{code_label}",
                    _replace_path(response_base, path, surrogate),
                    False,
                )
                for label, path in (*response_free_form_fields, *response_constant_fields)
            )

        self._assert_differential_cases(
            schema=self.package.request_schema,
            validator=validate_model_infer_request_payload,
            cases=request_cases,
        )
        self._assert_differential_cases(
            schema=self.package.response_schema,
            validator=validate_model_infer_response_payload,
            cases=response_cases,
        )

    def test_boolean_integer_and_large_integer_mutation_matrix(self) -> None:
        request_base = _request_payload(full=True)
        response_base = _response_payload(full=True)
        request_cases = [
            DifferentialCase(
                f"request.schema_version.{name}",
                _replace_path(request_base, ("schema_version",), value),
                accepted,
            )
            for name, value, accepted in (
                ("false", False, False),
                ("true", True, False),
                ("zero", 0, False),
                ("one", 1, True),
                ("two", 2, False),
                ("large", 2**4096, False),
            )
        ]
        request_cases.extend(
            DifferentialCase(
                f"request.generation.max_output_tokens.{name}",
                _replace_path(request_base, ("generation", "max_output_tokens"), value),
                accepted,
            )
            for name, value, accepted in (
                ("false", False, False),
                ("true", True, False),
                ("negative_large", -(2**4096), False),
                ("negative_one", -1, False),
                ("zero", 0, False),
                ("one", 1, True),
                ("signed_64_max", 2**63 - 1, True),
                ("above_signed_64", 2**63, True),
                ("large", 2**4096, True),
            )
        )
        response_cases = [
            DifferentialCase(
                f"response.schema_version.{name}",
                _replace_path(response_base, ("schema_version",), value),
                accepted,
            )
            for name, value, accepted in (
                ("false", False, False),
                ("true", True, False),
                ("zero", 0, False),
                ("one", 1, True),
                ("two", 2, False),
                ("large", 2**4096, False),
            )
        ]

        self._assert_differential_cases(
            schema=self.package.request_schema,
            validator=validate_model_infer_request_payload,
            cases=request_cases,
        )
        self._assert_differential_cases(
            schema=self.package.response_schema,
            validator=validate_model_infer_response_payload,
            cases=response_cases,
        )

    def test_all_instance_budget_dimensions_are_orthogonal_at_exact_boundaries(self) -> None:
        payload = {
            "schema_version": 1,
            "input": [_text_block("alpha"), _text_block("beta")],
            "generation": {"max_output_tokens": 1 << 64},
            "model": {"requested_model_id": "model.one"},
            "metadata": {},
        }
        cost = _measure_instance_cost(payload)
        self.assertEqual(
            cost,
            InstanceCost(
                nodes=14,
                depth=4,
                string_utf8_bytes=119,
                array_items=2,
                integer_bits=65,
            ),
        )
        validate_model_infer_request_payload(payload)

        dimensions = (
            ("max_nodes", cost.nodes, "instance node budget exceeded"),
            ("max_depth", cost.depth, "instance depth budget exceeded"),
            (
                "max_string_utf8_bytes",
                cost.string_utf8_bytes,
                "instance string byte budget exceeded",
            ),
            ("max_array_items", cost.array_items, "instance array item budget exceeded"),
            ("max_integer_bits", cost.integer_bits, "instance integer bit budget exceeded"),
        )
        for field_name, exact_boundary, message in dimensions:
            with self.subTest(dimension=field_name, boundary="exact"):
                exact_budget = replace(
                    GENEROUS_VALIDATION_BUDGET,
                    **{field_name: exact_boundary},
                )
                validate_model_infer_request_payload(payload)
                validate_capability_contract_instance(
                    self.package.request_schema,
                    payload,
                    budget=exact_budget,
                )

            with self.subTest(dimension=field_name, boundary="one_below"):
                one_below_budget = replace(
                    GENEROUS_VALIDATION_BUDGET,
                    **{field_name: exact_boundary - 1},
                )
                validate_model_infer_request_payload(payload)
                with self.assertRaisesRegex(CapabilityContractInstanceBudgetExceeded, message):
                    validate_capability_contract_instance(
                        self.package.request_schema,
                        payload,
                        budget=one_below_budget,
                    )

    def _assert_differential_cases(
        self,
        *,
        schema: Any,
        validator: Callable[[Any], Any],
        cases: Iterable[DifferentialCase],
    ) -> None:
        for case in cases:
            with self.subTest(case=case.name):
                model_accepted = self._model_validator_accepts(validator, case.payload)
                package_accepted = self._package_schema_accepts(schema, case.payload)
                self.assertEqual(
                    model_accepted,
                    case.accepted,
                    f"{case.name}: model validator acceptance differed from expectation",
                )
                self.assertEqual(
                    package_accepted,
                    case.accepted,
                    f"{case.name}: package schema acceptance differed from expectation",
                )
                self.assertEqual(
                    package_accepted,
                    model_accepted,
                    f"{case.name}: package schema and model validator diverged",
                )

    def _model_validator_accepts(
        self,
        validator: Callable[[Any], Any],
        payload: Any,
    ) -> bool:
        try:
            validator(deepcopy(payload))
        except ModelInferenceContractValidationError:
            return False
        return True

    def _package_schema_accepts(self, schema: Any, payload: Any) -> bool:
        try:
            validate_capability_contract_instance(
                schema,
                deepcopy(payload),
                budget=GENEROUS_VALIDATION_BUDGET,
            )
        except CapabilityContractInstanceValidationError:
            return False
        return True


if __name__ == "__main__":
    unittest.main()
