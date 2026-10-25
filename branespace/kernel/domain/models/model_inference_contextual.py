from __future__ import annotations

import base64
import binascii
import hashlib
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    ModelInferenceResponse,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

MODEL_INFER_CONTEXTUAL_CONTRACT_ID = "model.infer.contextual.v1"
MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST = (
    "sha256:40b02e8518d103cf3fd3a879f8c52c6f96093ef61f065347c6bcd4f871df1147"
)
MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID = "model.infer.request.contextual.v1"
MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_VERSION = 1

MAX_CONTEXTUAL_ARTIFACTS = 8
MAX_CONTEXTUAL_ARTIFACT_BYTES = 16 * 1024 * 1024
MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES = 16 * 1024 * 1024
MAX_CONTEXTUAL_DISPLAY_NAME_BYTES = 255
MAX_CONTEXTUAL_MEDIA_TYPE_BYTES = 127

_REQUEST_FIELDS = frozenset(("schema_version", "input", "generation", "model", "metadata"))
_TEXT_BLOCK_FIELDS = frozenset(("type", "text"))
_ARTIFACT_BLOCK_FIELDS = frozenset(
    (
        "type",
        "artifact_id",
        "artifact_version_id",
        "content_object_id",
        "display_name",
        "media_type",
        "size_bytes",
        "encoding",
        "data",
    )
)
_GENERATION_FIELDS = frozenset(("max_output_tokens",))
_MODEL_FIELDS = frozenset(("requested_model_id",))


class ContextualModelInferenceContractValidationError(ValueError):
    """Raised when a contextual inference request violates its closed contract."""


@dataclass(frozen=True)
class ContextualModelInferenceRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_contextual_model_infer_request_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> ContextualModelInferenceRequest:
        return cls(payload)

    @property
    def text_inputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["input"] if block["type"] == "text")

    @property
    def artifact_inputs(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(block for block in self.payload["input"] if block["type"] == "artifact")


def validate_contextual_model_infer_request_payload(payload: Any) -> Mapping[str, Any]:
    return _validate_contextual_model_infer_request_payload(payload, require_artifact=True)


def _validate_contextual_model_infer_request_payload(
    payload: Any, *, require_artifact: bool, schema_version: int = 1
) -> Mapping[str, Any]:
    value = _json_object(payload, "request payload")
    if set(value) - _REQUEST_FIELDS:
        raise ContextualModelInferenceContractValidationError(
            "request payload has unsupported fields."
        )
    if value.get("schema_version") != schema_version:
        raise ContextualModelInferenceContractValidationError(
            "request payload schema_version is unsupported."
        )
    blocks = value.get("input")
    if not isinstance(blocks, Sequence) or isinstance(blocks, str | bytes | bytearray):
        raise ContextualModelInferenceContractValidationError(
            "request input must be a non-empty array."
        )
    if not blocks:
        raise ContextualModelInferenceContractValidationError(
            "request input must be a non-empty array."
        )

    artifact_count = 0
    aggregate_size = 0
    has_text = False
    for block in blocks:
        if not isinstance(block, Mapping):
            raise ContextualModelInferenceContractValidationError(
                "request input blocks must be objects."
            )
        block_type = block.get("type")
        if block_type == "text":
            if set(block) != _TEXT_BLOCK_FIELDS:
                raise ContextualModelInferenceContractValidationError(
                    "request text block fields are invalid."
                )
            _non_empty_free_text(block["text"], "request text block")
            has_text = True
            continue
        if block_type != "artifact" or set(block) != _ARTIFACT_BLOCK_FIELDS:
            raise ContextualModelInferenceContractValidationError(
                "request input block type or fields are unsupported."
            )
        artifact_count += 1
        if artifact_count > MAX_CONTEXTUAL_ARTIFACTS:
            raise ContextualModelInferenceContractValidationError(
                "request contains too many artifacts."
            )
        _canonical_uuid(block["artifact_id"], "artifact_id")
        _canonical_uuid(block["artifact_version_id"], "artifact_version_id")
        content_object_id = _content_object_id(block["content_object_id"])
        _bounded_text(block["display_name"], "display_name", MAX_CONTEXTUAL_DISPLAY_NAME_BYTES)
        _bounded_text(block["media_type"], "media_type", MAX_CONTEXTUAL_MEDIA_TYPE_BYTES)
        size_bytes = block["size_bytes"]
        if type(size_bytes) is not int or not 0 <= size_bytes <= MAX_CONTEXTUAL_ARTIFACT_BYTES:
            raise ContextualModelInferenceContractValidationError("artifact size_bytes is invalid.")
        if block["encoding"] != "base64":
            raise ContextualModelInferenceContractValidationError(
                "artifact encoding is unsupported."
            )
        data = block["data"]
        if not isinstance(data, str) or not data:
            raise ContextualModelInferenceContractValidationError(
                "artifact data must be non-empty base64 text."
            )
        try:
            decoded = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ContextualModelInferenceContractValidationError(
                "artifact data is not canonical base64."
            ) from exc
        if len(decoded) != size_bytes:
            raise ContextualModelInferenceContractValidationError(
                "artifact data size does not match size_bytes."
            )
        if hashlib.sha256(decoded).hexdigest() != content_object_id:
            raise ContextualModelInferenceContractValidationError(
                "artifact data does not match content_object_id."
            )
        aggregate_size += size_bytes
        if aggregate_size > MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES:
            raise ContextualModelInferenceContractValidationError(
                "request artifact bytes exceed the aggregate limit."
            )

    if not has_text or (require_artifact and artifact_count == 0):
        raise ContextualModelInferenceContractValidationError(
            "contextual request requires text and at least one artifact."
        )
    if "generation" in value:
        generation = value["generation"]
        if not isinstance(generation, Mapping) or set(generation) - _GENERATION_FIELDS:
            raise ContextualModelInferenceContractValidationError("request generation is invalid.")
        max_tokens = generation.get("max_output_tokens")
        if max_tokens is not None and (type(max_tokens) is not int or max_tokens <= 0):
            raise ContextualModelInferenceContractValidationError(
                "max_output_tokens must be a positive integer."
            )
    if "model" in value:
        model = value["model"]
        if not isinstance(model, Mapping) or set(model) - _MODEL_FIELDS:
            raise ContextualModelInferenceContractValidationError("request model is invalid.")
        if "requested_model_id" in model:
            _non_empty_text(model["requested_model_id"], "requested_model_id")
    if "metadata" in value and (not isinstance(value["metadata"], Mapping) or value["metadata"]):
        raise ContextualModelInferenceContractValidationError(
            "request metadata must be an empty object."
        )
    return freeze_json_like(value)


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ContextualModelInferenceContractValidationError(f"{field_name} must be an object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ContextualModelInferenceContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise ContextualModelInferenceContractValidationError(f"{field_name} must be an object.")
    return compatible


def _canonical_uuid(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or value != value.strip():
        raise ContextualModelInferenceContractValidationError(f"{field_name} is invalid.")
    try:
        parsed = uuid.UUID(value)
    except (AttributeError, ValueError) as exc:
        raise ContextualModelInferenceContractValidationError(f"{field_name} is invalid.") from exc
    if str(parsed) != value:
        raise ContextualModelInferenceContractValidationError(f"{field_name} is invalid.")
    return value


def _content_object_id(value: Any) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise ContextualModelInferenceContractValidationError("content_object_id is invalid.")
    return value


def _bounded_text(value: Any, field_name: str, maximum_bytes: int) -> str:
    result = _non_empty_text(value, field_name)
    if len(result.encode("utf-8")) > maximum_bytes:
        raise ContextualModelInferenceContractValidationError(f"{field_name} is too long.")
    return result


def _non_empty_free_text(value: Any, field_name: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise ContextualModelInferenceContractValidationError(f"{field_name} is invalid.")
    return value


def _non_empty_text(value: Any, field_name: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise ContextualModelInferenceContractValidationError(f"{field_name} is invalid.")
    return value


__all__ = (
    "MODEL_INFER_CAPABILITY_NAME",
    "MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID",
    "MODEL_INFER_CONTEXTUAL_CONTRACT_ID",
    "MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST",
    "MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID",
    "MODEL_INFER_RESPONSE_SCHEMA_ID",
    "ContextualModelInferenceContractValidationError",
    "ContextualModelInferenceRequest",
    "ModelInferenceResponse",
    "MAX_CONTEXTUAL_ARTIFACTS",
    "MAX_CONTEXTUAL_ARTIFACT_BYTES",
    "MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES",
)
