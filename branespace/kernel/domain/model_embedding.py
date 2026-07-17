from __future__ import annotations

import base64
import binascii
import math
import struct
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capability_contracts import is_capability_contract_unpadded
from branespace.kernel.domain.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.permissions import RiskClass

MODEL_EMBED_CAPABILITY_NAME = "model.embed"
MODEL_EMBED_CONTRACT_ID = "model.embed.v1"
MODEL_EMBED_SEMANTIC_PROFILE_ID = "model.embed.semantics.v1"
MODEL_EMBED_REQUEST_SCHEMA_ID = "model.embed.request.v1"
MODEL_EMBED_RESPONSE_SCHEMA_ID = "model.embed.response.v1"
MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID = "model.embed.vector_space.v1"
# A provider declaration/descriptor must match this invariant; it grants no authority.
MODEL_EMBED_REQUIRED_RISK_CLASS = RiskClass.HIGH
MODEL_EMBED_REQUEST_SCHEMA_VERSION = 1
MODEL_EMBED_RESPONSE_SCHEMA_VERSION = 1

MODEL_EMBED_MAX_INPUT_COUNT = 64
MODEL_EMBED_MAX_TEXT_CHARACTERS = 32_768
MODEL_EMBED_MAX_INPUT_UTF8_BYTES = 8_388_608
MODEL_EMBED_MAX_MODEL_ID_CHARACTERS = 255
MODEL_EMBED_MAX_VECTOR_COUNT = 64
MODEL_EMBED_MAX_DIMENSIONS = 8_192
MODEL_EMBED_MAX_VECTOR_DATA_CHARACTERS = 43_692

MODEL_EMBED_QUERY_PURPOSE = "retrieval_query"
MODEL_EMBED_DOCUMENT_PURPOSE = "retrieval_document"
MODEL_EMBED_VECTOR_ENCODING = "base64-f32le"
MODEL_EMBED_DISTANCE_METRIC = "cosine"

_REQUEST_FIELDS = frozenset(("schema_version", "input", "purpose", "model", "metadata"))
_REQUEST_REQUIRED_FIELDS = frozenset(("schema_version", "input", "purpose", "model"))
_TEXT_BLOCK_FIELDS = frozenset(("type", "text"))
_MODEL_FIELDS = frozenset(("requested_model_id",))
_RESPONSE_FIELDS = frozenset(("schema_version", "vectors", "vector_space"))
_VECTOR_FIELDS = frozenset(("data",))
_VECTOR_SPACE_FIELDS = frozenset(
    (
        "schema_id",
        "provider_id",
        "provider_plugin_id",
        "provider_artifact_digest",
        "model_id",
        "revision_kind",
        "revision_id",
        "dimensions",
        "query_preprocessing_id",
        "document_preprocessing_id",
        "encoding",
        "normalization",
        "distance_metric",
    )
)
_PURPOSES = frozenset((MODEL_EMBED_QUERY_PURPOSE, MODEL_EMBED_DOCUMENT_PURPOSE))
_REVISION_KINDS = frozenset(("immutable", "provider_managed"))
_NORMALIZATION_RULES = frozenset(("none", "unit_l2"))
_LOWER_HEX = frozenset("0123456789abcdef")


class ModelEmbeddingContractValidationError(ValueError):
    """Raised when model.embed payload data violates its closed v1 contract."""


@dataclass(frozen=True, repr=False)
class ModelEmbeddingRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_model_embed_request_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> ModelEmbeddingRequest:
        return cls(payload)

    @property
    def text_inputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["input"])

    @property
    def requested_model_id(self) -> str:
        return self.payload["model"]["requested_model_id"]

    @property
    def purpose(self) -> str:
        return self.payload["purpose"]


@dataclass(frozen=True, repr=False)
class ModelEmbeddingResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_model_embed_response_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> ModelEmbeddingResponse:
        return cls(payload)

    @property
    def dimensions(self) -> int:
        return self.payload["vector_space"]["dimensions"]

    @property
    def model_id(self) -> str:
        return self.payload["vector_space"]["model_id"]

    @property
    def float_vectors(self) -> tuple[tuple[float, ...], ...]:
        dimensions = self.dimensions
        return tuple(
            _decode_float32_vector(vector["data"], dimensions=dimensions)
            for vector in self.payload["vectors"]
        )


def validate_model_embed_request_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "model embedding request")
    _require_allowed_and_required_fields(
        contract_payload,
        allowed=_REQUEST_FIELDS,
        required=_REQUEST_REQUIRED_FIELDS,
        field_name="model embedding request",
    )
    _require_schema_version(
        contract_payload["schema_version"],
        MODEL_EMBED_REQUEST_SCHEMA_VERSION,
        "model embedding request",
    )
    _validate_text_blocks(contract_payload["input"], "model embedding request input")

    purpose = contract_payload["purpose"]
    if not isinstance(purpose, str) or purpose not in _PURPOSES:
        raise ModelEmbeddingContractValidationError(
            "model embedding request purpose is unsupported."
        )

    model = contract_payload["model"]
    if not isinstance(model, Mapping):
        raise ModelEmbeddingContractValidationError(
            "model embedding request model must be an object."
        )
    _require_exact_fields(model, _MODEL_FIELDS, "model embedding request model")
    _require_bounded_unpadded_string(
        model["requested_model_id"],
        "model embedding request model id",
        maximum=MODEL_EMBED_MAX_MODEL_ID_CHARACTERS,
    )

    if "metadata" in contract_payload:
        _require_empty_object(contract_payload["metadata"], "model embedding request metadata")

    return freeze_json_like(contract_payload)


def validate_model_embed_response_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "model embedding response")
    _require_exact_fields(contract_payload, _RESPONSE_FIELDS, "model embedding response")
    _require_schema_version(
        contract_payload["schema_version"],
        MODEL_EMBED_RESPONSE_SCHEMA_VERSION,
        "model embedding response",
    )

    vector_space = contract_payload["vector_space"]
    dimensions = _validate_vector_space(vector_space)
    _validate_vectors(contract_payload["vectors"], dimensions=dimensions)
    return freeze_json_like(contract_payload)


def validate_model_embed_response_for_request(
    request: ModelEmbeddingRequest,
    response: ModelEmbeddingResponse,
) -> ModelEmbeddingResponse:
    """Validate request-derived invariants; sealed vector-space equality is host context."""
    if not isinstance(request, ModelEmbeddingRequest):
        raise ModelEmbeddingContractValidationError(
            "model embedding exchange request must be a ModelEmbeddingRequest."
        )
    if not isinstance(response, ModelEmbeddingResponse):
        raise ModelEmbeddingContractValidationError(
            "model embedding exchange response must be a ModelEmbeddingResponse."
        )
    if len(request.payload["input"]) != len(response.payload["vectors"]):
        raise ModelEmbeddingContractValidationError(
            "model embedding response cardinality does not match the request."
        )
    if request.requested_model_id != response.model_id:
        raise ModelEmbeddingContractValidationError(
            "model embedding response model does not match the request."
        )
    return response


def _validate_text_blocks(value: Any, field_name: str) -> None:
    if not isinstance(value, list):
        raise ModelEmbeddingContractValidationError(f"{field_name} must be an array.")
    if not 1 <= len(value) <= MODEL_EMBED_MAX_INPUT_COUNT:
        raise ModelEmbeddingContractValidationError(
            f"{field_name} cardinality is outside the supported range."
        )

    aggregate_utf8_bytes = 0
    for block in value:
        if not isinstance(block, Mapping):
            raise ModelEmbeddingContractValidationError(f"{field_name} blocks must be objects.")
        _require_exact_fields(block, _TEXT_BLOCK_FIELDS, f"{field_name} block")
        if block["type"] != "text":
            raise ModelEmbeddingContractValidationError(f"{field_name} block type is unsupported.")
        text = block["text"]
        if not isinstance(text, str):
            raise ModelEmbeddingContractValidationError(
                f"{field_name} block text must be a string."
            )
        _require_unicode_scalar_string(text, f"{field_name} block text")
        if not 1 <= len(text) <= MODEL_EMBED_MAX_TEXT_CHARACTERS:
            raise ModelEmbeddingContractValidationError(
                f"{field_name} block text length is outside the supported range."
            )
        aggregate_utf8_bytes += len(text.encode("utf-8"))
        if aggregate_utf8_bytes > MODEL_EMBED_MAX_INPUT_UTF8_BYTES:
            raise ModelEmbeddingContractValidationError(
                f"{field_name} exceeds the aggregate UTF-8 byte limit."
            )


def _validate_vector_space(value: Any) -> int:
    if not isinstance(value, Mapping):
        raise ModelEmbeddingContractValidationError(
            "model embedding response vector space must be an object."
        )
    _require_exact_fields(value, _VECTOR_SPACE_FIELDS, "model embedding response vector space")

    if value["schema_id"] != MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID:
        raise ModelEmbeddingContractValidationError(
            "model embedding response vector-space schema is unsupported."
        )

    for field_name in (
        "provider_id",
        "provider_plugin_id",
        "model_id",
        "revision_id",
        "query_preprocessing_id",
        "document_preprocessing_id",
    ):
        _require_bounded_unpadded_string(
            value[field_name],
            f"model embedding response vector space {field_name}",
            maximum=255,
        )

    _require_sha256_digest(
        value["provider_artifact_digest"],
        "model embedding response provider artifact digest",
    )

    revision_kind = value["revision_kind"]
    if not isinstance(revision_kind, str) or revision_kind not in _REVISION_KINDS:
        raise ModelEmbeddingContractValidationError(
            "model embedding response revision kind is unsupported."
        )
    if value["encoding"] != MODEL_EMBED_VECTOR_ENCODING:
        raise ModelEmbeddingContractValidationError(
            "model embedding response vector encoding is unsupported."
        )
    normalization = value["normalization"]
    if not isinstance(normalization, str) or normalization not in _NORMALIZATION_RULES:
        raise ModelEmbeddingContractValidationError(
            "model embedding response normalization rule is unsupported."
        )
    if value["distance_metric"] != MODEL_EMBED_DISTANCE_METRIC:
        raise ModelEmbeddingContractValidationError(
            "model embedding response distance metric is unsupported."
        )

    dimensions = value["dimensions"]
    if not _is_int(dimensions) or not 1 <= dimensions <= MODEL_EMBED_MAX_DIMENSIONS:
        raise ModelEmbeddingContractValidationError(
            "model embedding response dimensions are outside the supported range."
        )
    return dimensions


def _validate_vectors(value: Any, *, dimensions: int) -> None:
    if not isinstance(value, list):
        raise ModelEmbeddingContractValidationError(
            "model embedding response vectors must be an array."
        )
    if not 1 <= len(value) <= MODEL_EMBED_MAX_VECTOR_COUNT:
        raise ModelEmbeddingContractValidationError(
            "model embedding response vector cardinality is outside the supported range."
        )
    for vector in value:
        if not isinstance(vector, Mapping):
            raise ModelEmbeddingContractValidationError(
                "model embedding response vectors must contain objects."
            )
        _require_exact_fields(vector, _VECTOR_FIELDS, "model embedding response vector")
        _decode_float32_vector(vector["data"], dimensions=dimensions)


def _decode_float32_vector(value: Any, *, dimensions: int) -> tuple[float, ...]:
    if not isinstance(value, str):
        raise ModelEmbeddingContractValidationError(
            "model embedding response vector data must be a string."
        )
    _require_unicode_scalar_string(value, "model embedding response vector data")
    if not 8 <= len(value) <= MODEL_EMBED_MAX_VECTOR_DATA_CHARACTERS:
        raise ModelEmbeddingContractValidationError(
            "model embedding response vector data length is outside the supported range."
        )
    if value != value.strip():
        raise ModelEmbeddingContractValidationError(
            "model embedding response vector data must not be padded with whitespace."
        )
    try:
        decoded = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ModelEmbeddingContractValidationError(
            "model embedding response vector data is not canonical base64."
        ) from exc
    if base64.b64encode(decoded).decode("ascii") != value:
        raise ModelEmbeddingContractValidationError(
            "model embedding response vector data is not canonical base64."
        )
    if len(decoded) != dimensions * 4:
        raise ModelEmbeddingContractValidationError(
            "model embedding response vector byte length does not match dimensions."
        )

    vector = tuple(item[0] for item in struct.iter_unpack("<f", decoded))
    if any(not math.isfinite(item) for item in vector):
        raise ModelEmbeddingContractValidationError(
            "model embedding response vector contains a non-finite value."
        )
    if not any(item != 0.0 for item in vector):
        raise ModelEmbeddingContractValidationError(
            "model embedding response vector must have non-zero norm."
        )
    return vector


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ModelEmbeddingContractValidationError(f"{field_name} must be a JSON object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ModelEmbeddingContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise ModelEmbeddingContractValidationError(f"{field_name} must be a JSON object.")
    return compatible


def _require_allowed_and_required_fields(
    value: Mapping[str, Any],
    *,
    allowed: frozenset[str],
    required: frozenset[str],
    field_name: str,
) -> None:
    if set(value) - allowed:
        raise ModelEmbeddingContractValidationError(f"{field_name} has unsupported fields.")
    if required - set(value):
        raise ModelEmbeddingContractValidationError(f"{field_name} is missing required fields.")


def _require_exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected:
        raise ModelEmbeddingContractValidationError(f"{field_name} fields are invalid.")


def _require_schema_version(value: Any, expected: int, field_name: str) -> None:
    if not _is_int(value) or value != expected:
        raise ModelEmbeddingContractValidationError(f"{field_name} schema_version is unsupported.")


def _require_empty_object(value: Any, field_name: str) -> None:
    if not isinstance(value, Mapping) or value:
        raise ModelEmbeddingContractValidationError(f"{field_name} must be an empty object.")


def _require_bounded_unpadded_string(value: Any, field_name: str, *, maximum: int) -> None:
    if not isinstance(value, str):
        raise ModelEmbeddingContractValidationError(f"{field_name} must be a string.")
    _require_unicode_scalar_string(value, field_name)
    if not 1 <= len(value) <= maximum or not is_capability_contract_unpadded(value):
        raise ModelEmbeddingContractValidationError(f"{field_name} length or padding is invalid.")


def _require_sha256_digest(value: Any, field_name: str) -> None:
    _require_bounded_unpadded_string(value, field_name, maximum=71)
    if (
        len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in _LOWER_HEX for character in value[7:])
    ):
        raise ModelEmbeddingContractValidationError(f"{field_name} is invalid.")


def _require_unicode_scalar_string(value: str, field_name: str) -> None:
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ModelEmbeddingContractValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
