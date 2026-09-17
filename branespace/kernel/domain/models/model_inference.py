from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import (
    SIGNED_64_MAX,
    SIGNED_64_MIN,
    CapabilityContractDeclarationValidationError,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

MODEL_INFER_CAPABILITY_NAME = "model.infer"
MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.models"
MODEL_INFER_CONTRACT_ID = "model.infer.v1"
MODEL_INFER_CONTRACT_DIGEST = (
    "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"
)
MODEL_INFER_REQUEST_SCHEMA_VERSION = 1
MODEL_INFER_RESPONSE_SCHEMA_VERSION = 1
MODEL_INFER_REQUEST_SCHEMA_ID = "model.infer.request.v1"
MODEL_INFER_RESPONSE_SCHEMA_ID = "model.infer.response.v1"

_REQUEST_FIELDS = frozenset(("schema_version", "input", "generation", "model", "metadata"))
_RESPONSE_FIELDS = frozenset(("schema_version", "output", "stop_reason", "usage", "provider_trace"))
_TEXT_BLOCK_FIELDS = frozenset(("type", "text"))
_GENERATION_FIELDS = frozenset(("max_output_tokens",))
_MODEL_FIELDS = frozenset(("requested_model_id",))
_PROVIDER_TRACE_FIELDS = frozenset(
    ("provider_id", "provider_plugin_id", "request_schema", "response_schema"),
)
_STOP_REASONS = frozenset(("complete", "max_output_tokens", "provider_stopped"))


class ModelInferenceContractValidationError(ValueError):
    """Raised when model.infer payload data violates contract invariants."""


@dataclass(frozen=True)
class ModelInferenceRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_model_infer_request_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> ModelInferenceRequest:
        return cls(payload)

    @property
    def text_inputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["input"])


@dataclass(frozen=True)
class ModelInferenceResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_model_infer_response_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> ModelInferenceResponse:
        return cls(payload)

    @property
    def text_outputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["output"])


def validate_model_infer_request_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "request payload")
    _require_exact_or_subset_fields(contract_payload, _REQUEST_FIELDS, "request payload")
    _require_schema_version(contract_payload, MODEL_INFER_REQUEST_SCHEMA_VERSION)

    if "input" not in contract_payload:
        raise ModelInferenceContractValidationError("request input is required.")
    _validate_text_blocks(contract_payload["input"], "request input", require_non_empty_text=True)

    if "generation" in contract_payload:
        _validate_generation(contract_payload["generation"])
    if "model" in contract_payload:
        _validate_model(contract_payload["model"])
    if "metadata" in contract_payload:
        _validate_empty_object(contract_payload["metadata"], "request metadata")

    return freeze_json_like(contract_payload)


def validate_model_infer_response_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "response payload")
    _require_exact_or_subset_fields(contract_payload, _RESPONSE_FIELDS, "response payload")
    _require_schema_version(contract_payload, MODEL_INFER_RESPONSE_SCHEMA_VERSION)

    if "output" not in contract_payload:
        raise ModelInferenceContractValidationError("response output is required.")
    _validate_text_blocks(
        contract_payload["output"], "response output", require_non_empty_text=False
    )

    if "stop_reason" in contract_payload:
        _validate_stop_reason(contract_payload["stop_reason"])
    if "usage" in contract_payload:
        _validate_empty_object(contract_payload["usage"], "response usage")
    if "provider_trace" in contract_payload:
        _validate_provider_trace(contract_payload["provider_trace"])

    return freeze_json_like(contract_payload)


def selected_model_id(payload: Any) -> str | None:
    if not isinstance(payload, Mapping):
        return None
    model = payload.get("model", {})
    if not isinstance(model, Mapping):
        return None
    model_id = model.get("requested_model_id")
    if not isinstance(model_id, str):
        return None
    if any(0xD800 <= ord(character) <= 0xDFFF for character in str.__iter__(model_id)):
        return None
    model_id = model_id if type(model_id) is str else str.__str__(model_id)
    if not model_id or model_id != model_id.strip():
        return None
    return model_id


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ModelInferenceContractValidationError(f"{field_name} must be a JSON object.")
    try:
        compatible_value = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ModelInferenceContractValidationError(
            f"{field_name} must be JSON-compatible.",
        ) from exc
    if not isinstance(compatible_value, dict):
        raise ModelInferenceContractValidationError(f"{field_name} must be a JSON object.")
    return compatible_value


def _require_exact_or_subset_fields(
    value: Mapping[str, Any],
    accepted_fields: frozenset[str],
    field_name: str,
) -> None:
    if set(value) - accepted_fields:
        raise ModelInferenceContractValidationError(f"{field_name} has unsupported fields.")


def _require_exact_fields(
    value: Mapping[str, Any],
    expected_fields: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected_fields:
        raise ModelInferenceContractValidationError(f"{field_name} fields are invalid.")


def _require_schema_version(payload: Mapping[str, Any], expected_version: int) -> None:
    if "schema_version" not in payload:
        raise ModelInferenceContractValidationError("schema_version is required.")
    schema_version = payload["schema_version"]
    if not _is_int(schema_version) or schema_version != expected_version:
        raise ModelInferenceContractValidationError("schema_version is unsupported.")


def _validate_text_blocks(
    value: Any,
    field_name: str,
    *,
    require_non_empty_text: bool,
) -> None:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        raise ModelInferenceContractValidationError(f"{field_name} must be a non-empty array.")
    if not value:
        raise ModelInferenceContractValidationError(f"{field_name} must be a non-empty array.")

    for block in value:
        if not isinstance(block, Mapping):
            raise ModelInferenceContractValidationError(f"{field_name} blocks must be objects.")
        _require_exact_fields(block, _TEXT_BLOCK_FIELDS, f"{field_name} block")
        if block["type"] != "text":
            raise ModelInferenceContractValidationError(f"{field_name} block type is unsupported.")
        text = block["text"]
        if not isinstance(text, str):
            raise ModelInferenceContractValidationError(
                f"{field_name} block text must be a string."
            )
        _require_unicode_scalar_string(text, f"{field_name} block text")
        if require_non_empty_text and not text:
            raise ModelInferenceContractValidationError(
                f"{field_name} block text must be non-empty.",
            )


def _validate_generation(value: Any) -> None:
    if not isinstance(value, Mapping):
        raise ModelInferenceContractValidationError("request generation must be an object.")
    _require_exact_or_subset_fields(value, _GENERATION_FIELDS, "request generation")
    if "max_output_tokens" not in value:
        return
    max_output_tokens = value["max_output_tokens"]
    if not _is_int(max_output_tokens) or max_output_tokens <= 0:
        raise ModelInferenceContractValidationError(
            "request generation max_output_tokens must be a positive integer.",
        )


def _validate_model(value: Any) -> None:
    if not isinstance(value, Mapping):
        raise ModelInferenceContractValidationError("request model must be an object.")
    _require_exact_or_subset_fields(value, _MODEL_FIELDS, "request model")
    if "requested_model_id" in value:
        _require_non_empty_unpadded_string(
            value["requested_model_id"],
            "request model requested_model_id",
        )


def _validate_empty_object(value: Any, field_name: str) -> None:
    if not isinstance(value, Mapping):
        raise ModelInferenceContractValidationError(f"{field_name} must be an empty object.")
    if value:
        raise ModelInferenceContractValidationError(f"{field_name} must be an empty object.")


def _validate_stop_reason(value: Any) -> None:
    if not isinstance(value, str) or value not in _STOP_REASONS:
        raise ModelInferenceContractValidationError("response stop_reason is unsupported.")


def _validate_provider_trace(value: Any) -> None:
    if not isinstance(value, Mapping):
        raise ModelInferenceContractValidationError("response provider_trace must be an object.")
    _require_exact_fields(value, _PROVIDER_TRACE_FIELDS, "response provider_trace")
    for field_value in value.values():
        _require_non_empty_unpadded_string(field_value, "response provider_trace field")


def _require_non_empty_unpadded_string(value: Any, field_name: str) -> None:
    if not isinstance(value, str):
        raise ModelInferenceContractValidationError(f"{field_name} must be a string.")
    _require_unicode_scalar_string(value, field_name)
    if not value or value != value.strip():
        raise ModelInferenceContractValidationError(
            f"{field_name} must not be empty or padded.",
        )


def _require_unicode_scalar_string(value: str, field_name: str) -> None:
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ModelInferenceContractValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


# This additive contract leaves the ordinary v1 payloads and validators above intact.
MODEL_INFER_STRUCTURED_CONTRACT_ID = "model.infer.structured.v1"
MODEL_INFER_STRUCTURED_CONTRACT_DIGEST = (
    "sha256:2c5d1b99ef9d226fbaeb719efacbc54fdc8b8e38b7f28b095417c531cd8b854d"
)
MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID = "model.infer.request.structured.v1"
MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID = "model.infer.response.structured.v1"
MODEL_RESULT_SCHEMA_LANGUAGE = "model.result_schema.v1"
MAX_MODEL_RESULT_SCHEMA_BYTES = 16_384
MAX_MODEL_RESULT_SCHEMA_DEPTH = 8
MAX_MODEL_RESULT_SCHEMA_NODES = 256
MAX_MODEL_STRUCTURED_RESULT_BYTES = 524_288
MAX_MODEL_STRUCTURED_RESULT_DEPTH = 8
MAX_MODEL_STRUCTURED_RESULT_NODES = 65_536
_STRUCTURED_OUTCOMES = frozenset(("complete", "max_output_tokens", "provider_stopped", "refused"))


class ModelInferenceStructuredContractValidationError(ModelInferenceContractValidationError):
    """A content-free rejection of the separate structured inference contract."""


@dataclass(frozen=True)
class ModelInferenceStructuredRequest:
    payload: Mapping[str, Any]
    _schema: Any = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        try:
            value = _json_object(self.payload, "structured request")
            _require_exact_or_subset_fields(value, _REQUEST_FIELDS | {"result_schema"}, "request")
            _require_schema_version(value, 1)
            _validate_text_blocks(value.get("input"), "input", require_non_empty_text=True)
            model = value.get("model")
            if not isinstance(model, Mapping) or set(model) != {"requested_model_id"}:
                raise ModelInferenceStructuredContractValidationError("structured_model_required")
            _validate_model(model)
            if "generation" in value:
                _validate_generation(value["generation"])
            if "metadata" in value:
                _validate_empty_object(value["metadata"], "metadata")
            descriptor = value.get("result_schema")
            if (
                not isinstance(descriptor, Mapping)
                or set(descriptor)
                != {"schema_language", "schema_canonical_json", "max_result_bytes"}
                or descriptor["schema_language"] != MODEL_RESULT_SCHEMA_LANGUAGE
            ):
                raise ModelInferenceStructuredContractValidationError("structured_schema_invalid")
            _structured_limit(descriptor["max_result_bytes"], 1, MAX_MODEL_STRUCTURED_RESULT_BYTES)
            schema = _parse_structured_json(
                descriptor["schema_canonical_json"],
                maximum_bytes=MAX_MODEL_RESULT_SCHEMA_BYTES,
                maximum_depth=32,
                require_canonical=True,
            )
            _validate_result_schema(schema)
        except ModelInferenceContractValidationError:
            raise ModelInferenceStructuredContractValidationError(
                "structured_request_invalid"
            ) from None
        object.__setattr__(self, "payload", freeze_json_like(value))
        object.__setattr__(self, "_schema", freeze_json_like(schema))

    @classmethod
    def from_payload(cls, payload: Any) -> ModelInferenceStructuredRequest:
        return cls(payload)

    @property
    def text_inputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["input"])

    @property
    def result_schema(self) -> Mapping[str, Any]:
        return self._schema

    @property
    def max_result_bytes(self) -> int:
        return self.payload["result_schema"]["max_result_bytes"]


@dataclass(frozen=True)
class ModelInferenceStructuredResponse:
    payload: Mapping[str, Any]
    _value: Any = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        try:
            value = _json_object(self.payload, "structured response")
            _require_exact_or_subset_fields(
                value,
                frozenset(
                    ("schema_version", "outcome", "value_canonical_json", "usage", "provider_trace")
                ),
                "response",
            )
            _require_schema_version(value, 1)
            outcome = value.get("outcome")
            if type(outcome) is not str or outcome not in _STRUCTURED_OUTCOMES:
                raise ModelInferenceStructuredContractValidationError("structured_outcome_invalid")
            if (outcome == "complete") != ("value_canonical_json" in value):
                raise ModelInferenceStructuredContractValidationError("structured_value_invalid")
            parsed = None
            if outcome == "complete":
                parsed = _parse_structured_json(
                    value["value_canonical_json"],
                    maximum_bytes=MAX_MODEL_STRUCTURED_RESULT_BYTES,
                    maximum_depth=MAX_MODEL_STRUCTURED_RESULT_DEPTH,
                    require_canonical=True,
                )
            if "usage" in value:
                _validate_empty_object(value["usage"], "usage")
            if "provider_trace" in value:
                trace = value["provider_trace"]
                _validate_provider_trace(trace)
                if trace["request_schema"] != MODEL_INFER_STRUCTURED_REQUEST_SCHEMA_ID or (
                    trace["response_schema"] != MODEL_INFER_STRUCTURED_RESPONSE_SCHEMA_ID
                ):
                    raise ModelInferenceStructuredContractValidationError(
                        "structured_trace_invalid"
                    )
        except ModelInferenceContractValidationError:
            raise ModelInferenceStructuredContractValidationError(
                "structured_response_invalid"
            ) from None
        object.__setattr__(self, "payload", freeze_json_like(value))
        object.__setattr__(self, "_value", freeze_json_like(parsed))

    @classmethod
    def from_payload(cls, payload: Any) -> ModelInferenceStructuredResponse:
        return cls(payload)

    @property
    def outcome(self) -> str:
        return self.payload["outcome"]

    @property
    def value(self) -> Any:
        if self.outcome != "complete":
            raise ModelInferenceStructuredContractValidationError("result_not_complete")
        return self._value


def validate_model_infer_structured_request_payload(payload: Any) -> Mapping[str, Any]:
    return ModelInferenceStructuredRequest(payload).payload


def validate_model_infer_structured_response_payload(payload: Any) -> Mapping[str, Any]:
    return ModelInferenceStructuredResponse(payload).payload


def validate_model_infer_structured_result(
    request: ModelInferenceStructuredRequest,
    response: ModelInferenceStructuredResponse,
) -> ModelInferenceStructuredResponse:
    """Check exact request conformance; the caller separately classifies non-completion."""
    if (
        type(request) is not ModelInferenceStructuredRequest
        or type(response) is not ModelInferenceStructuredResponse
    ):
        raise ModelInferenceStructuredContractValidationError("structured_result_invalid")
    if response.outcome == "complete":
        if len(response.payload["value_canonical_json"].encode("utf-8")) > request.max_result_bytes:
            raise ModelInferenceStructuredContractValidationError("structured_result_limit")
        if not _result_matches(request.result_schema, response.value):
            raise ModelInferenceStructuredContractValidationError(
                "structured_result_schema_mismatch"
            )
    return response


def canonicalize_model_result_json(
    source: str,
    *,
    maximum_bytes: int = MAX_MODEL_STRUCTURED_RESULT_BYTES,
) -> str:
    """Normalize native JSON spelling, preserving value meaning and strict parsing bounds."""
    _structured_limit(maximum_bytes, 1, MAX_MODEL_STRUCTURED_RESULT_BYTES)
    return canonical_json_bytes(
        _parse_structured_json(
            source,
            maximum_bytes=maximum_bytes,
            maximum_depth=MAX_MODEL_STRUCTURED_RESULT_DEPTH,
            require_canonical=False,
        )
    ).decode("utf-8")


def _structured_limit(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ModelInferenceStructuredContractValidationError("structured_limit_invalid")


def _parse_structured_json(source, *, maximum_bytes, maximum_depth, require_canonical):
    if type(source) is not str or not source or len(source) > maximum_bytes:
        raise ModelInferenceStructuredContractValidationError("structured_json_limit")
    try:
        if len(source.encode("utf-8")) > maximum_bytes:
            raise ModelInferenceStructuredContractValidationError("structured_json_limit")
        _structured_json_preflight(source, maximum_depth)

        def pairs(items):
            result = {}
            for key, value in items:
                if key in result:
                    raise ModelInferenceStructuredContractValidationError(
                        "structured_json_duplicate_key"
                    )
                result[key] = value
            return result

        def integer(text):
            if text == "-0" or len(text) > 20:
                raise ModelInferenceStructuredContractValidationError("structured_json_integer")
            value = int(text)
            _structured_limit(value, SIGNED_64_MIN, SIGNED_64_MAX)
            return value

        def reject_number(_):
            raise ModelInferenceStructuredContractValidationError("structured_json_number")

        value = json.loads(
            source,
            object_pairs_hook=pairs,
            parse_int=integer,
            parse_float=reject_number,
            parse_constant=reject_number,
        )
        canonical = canonical_json_bytes(value)
        if len(canonical) > maximum_bytes:
            raise ModelInferenceStructuredContractValidationError("structured_json_limit")
        if require_canonical and canonical.decode("utf-8") != source:
            raise ModelInferenceStructuredContractValidationError("structured_json_noncanonical")
        return value
    except ValueError, RecursionError, UnicodeError, CapabilityContractDeclarationValidationError:
        raise ModelInferenceStructuredContractValidationError("structured_json_invalid") from None


def _structured_json_preflight(source, maximum_depth):
    """Bound value tokens and nesting before the recursive JSON decoder allocates."""
    index, depth, nodes, size = 0, 0, 0, len(source)
    while index < size:
        character = source[index]
        if character in " \t\r\n,:":
            index += 1
            continue
        if character in "}]":
            depth = max(0, depth - 1)
            index += 1
            continue
        value_depth = depth + 1
        if character in "[{":
            depth += 1
            index += 1
        elif character == '"':
            index += 1
            while index < size and source[index] != '"':
                index += 2 if source[index] == "\\" else 1
            index += 1
            next_index = index
            while next_index < size and source[next_index] in " \t\r\n":
                next_index += 1
            if next_index < size and source[next_index] == ":":
                continue  # Object keys are not value nodes.
        else:
            while index < size and source[index] not in " \t\r\n,{}[]:":
                index += 1
        nodes += 1
        if nodes > MAX_MODEL_STRUCTURED_RESULT_NODES or value_depth > maximum_depth:
            raise ModelInferenceStructuredContractValidationError("structured_json_limit")


def _validate_result_schema(schema):
    nodes = 0

    def visit(node, depth):
        nonlocal nodes
        nodes += 1
        if (
            nodes > MAX_MODEL_RESULT_SCHEMA_NODES
            or depth > MAX_MODEL_RESULT_SCHEMA_DEPTH
            or type(node) is not dict
        ):
            raise ModelInferenceStructuredContractValidationError("structured_schema_limit")
        if "anyOf" in node:
            choices = node["anyOf"]
            if set(node) != {"anyOf"} or type(choices) is not list or not 2 <= len(choices) <= 8:
                raise ModelInferenceStructuredContractValidationError("structured_union_invalid")
            for choice in choices:
                visit(choice, depth + 1)
            return
        kind = node.get("type")
        optional = {
            "object": set(),
            "array": {"minItems", "maxItems"},
            "string": {"minLength", "maxLength", "const", "enum"},
            "integer": {"minimum", "maximum", "const", "enum"},
            "boolean": {"const", "enum"},
            "null": set(),
        }
        required = {"type"}
        if kind == "object":
            required |= {"properties", "required", "additionalProperties"}
        elif kind == "array":
            required.add("items")
        if (
            type(kind) is not str
            or kind not in optional
            or not required <= set(node)
            or set(node) - required - optional[kind]
        ):
            raise ModelInferenceStructuredContractValidationError("structured_schema_fields")
        if kind == "object":
            properties, names = node["properties"], node["required"]
            if type(properties) is not dict or len(properties) > 64 or type(names) is not list:
                raise ModelInferenceStructuredContractValidationError(
                    "structured_properties_invalid"
                )
            if (
                any(type(name) is not str for name in names)
                or len(names) != len(set(names))
                or not set(names) <= set(properties)
                or node["additionalProperties"] is not False
            ):
                raise ModelInferenceStructuredContractValidationError("structured_required_invalid")
            for name, child in properties.items():
                if not 1 <= len(name.encode("utf-8")) <= 255:
                    raise ModelInferenceStructuredContractValidationError(
                        "structured_property_name_invalid"
                    )
                visit(child, depth + 1)
        elif kind == "array":
            visit(node["items"], depth + 1)
        bounds = {
            "array": ("minItems", "maxItems", 0, 65536),
            "string": ("minLength", "maxLength", 0, 524288),
            "integer": ("minimum", "maximum", SIGNED_64_MIN, SIGNED_64_MAX),
        }
        if kind in bounds:
            low, high, minimum, maximum = bounds[kind]
            for key in (low, high):
                if key in node:
                    _structured_limit(node[key], minimum, maximum)
            if node.get(low, minimum) > node.get(high, maximum):
                raise ModelInferenceStructuredContractValidationError("structured_bounds_invalid")
        if "const" in node and "enum" in node:
            raise ModelInferenceStructuredContractValidationError("structured_const_enum_invalid")
        if "enum" in node:
            values = node["enum"]
            if type(values) is not list or not 1 <= len(values) <= (2 if kind == "boolean" else 64):
                raise ModelInferenceStructuredContractValidationError("structured_enum_invalid")
        else:
            values = [node["const"]] if "const" in node else []
        expected_type = {"string": str, "integer": int, "boolean": bool}.get(kind)
        if any(type(value) is not expected_type for value in values) or len(values) != len(
            set(values)
        ):
            raise ModelInferenceStructuredContractValidationError("structured_enum_invalid")
        unconstrained = {key: value for key, value in node.items() if key not in {"const", "enum"}}
        if any(not _result_matches(unconstrained, value) for value in values):
            raise ModelInferenceStructuredContractValidationError("structured_const_bounds")

    visit(schema, 1)


def _result_matches(schema, value):
    if "anyOf" in schema:
        return any(_result_matches(choice, value) for choice in schema["anyOf"])
    kind = schema["type"]
    if kind == "object":
        if (
            not isinstance(value, Mapping)
            or not set(schema["required"]) <= set(value)
            or set(value) - set(schema["properties"])
        ):
            return False
        return all(
            _result_matches(schema["properties"][name], child) for name, child in value.items()
        )
    if kind == "array":
        if not isinstance(value, Sequence) or isinstance(value, str | bytes):
            return False
        return schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", 65536) and all(
            _result_matches(schema["items"], child) for child in value
        )
    expected_type = {"string": str, "integer": int, "boolean": bool, "null": type(None)}[kind]
    if type(value) is not expected_type:
        return False
    if (
        "const" in schema
        and value != schema["const"]
        or "enum" in schema
        and value not in schema["enum"]
    ):
        return False
    if kind == "string":
        return schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 524288)
    if kind == "integer":
        return schema.get("minimum", SIGNED_64_MIN) <= value <= schema.get("maximum", SIGNED_64_MAX)
    return True
