from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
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
    base: Any,
    *fields: tuple[str, PayloadPath, str, Any],
) -> tuple[DifferentialCase, ...]:
    """Expand each (name, path, accepted type, accepted value) across all JSON types."""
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
        for name, path, accepted_type, accepted_value in fields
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
