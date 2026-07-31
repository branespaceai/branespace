from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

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
