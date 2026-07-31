from __future__ import annotations

import base64
import binascii
import hashlib
import math
import struct
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import (
    canonical_json_bytes,
    is_capability_contract_unpadded,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

MODEL_EMBED_CAPABILITY_NAME = "model.embed"
MODEL_EMBED_INVOKE_COMMAND_NAME = "kernel.model_embedding.invoke"
MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.models"
MODEL_EMBED_CONTRACT_ID = "model.embed.v1"
MODEL_EMBED_CONTRACT_DIGEST = (
    "sha256:1d47e3947e2c1b0e077af3d49fd68eb038c8cfccf9ec02b948c89a9776a1cc33"
)
MODEL_EMBED_SEMANTIC_PROFILE_ID = "model.embed.semantics.v1"
MODEL_EMBED_REQUEST_SCHEMA_ID = "model.embed.request.v1"
MODEL_EMBED_RESPONSE_SCHEMA_ID = "model.embed.response.v1"
MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID = "model.embed.vector_space.v1"
MODEL_EMBED_BINDING_SCHEMA_ID = "model.embed.binding.v1"
MODEL_EMBED_BINDING_SCHEMA_VERSION = 1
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
_RESOLVED_VECTOR_SPACE_TARGET_FIELDS = frozenset(
    (
        "revision_kind",
        "revision_id",
        "dimensions",
        "query_preprocessing_id",
        "document_preprocessing_id",
        "normalization",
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

    @property
    def vector_space(self) -> ModelEmbeddingVectorSpace:
        return ModelEmbeddingVectorSpace.from_payload(self.payload["vector_space"])


@dataclass(frozen=True, repr=False)
class ModelEmbeddingVectorSpace:
    """One immutable, content-free mathematical embedding-space identity."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_model_embedding_vector_space_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> ModelEmbeddingVectorSpace:
        return cls(payload)

    @classmethod
    def from_resolved_target(
        cls,
        *,
        provider_id: str,
        provider_plugin_id: str,
        provider_artifact_digest: str,
        model_id: str,
        resolved_target: Any,
    ) -> ModelEmbeddingVectorSpace:
        target = validate_model_embedding_resolved_target(resolved_target)
        return cls(
            {
                "schema_id": MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
                "provider_id": provider_id,
                "provider_plugin_id": provider_plugin_id,
                "provider_artifact_digest": provider_artifact_digest,
                "model_id": model_id,
                "revision_kind": target["revision_kind"],
                "revision_id": target["revision_id"],
                "dimensions": target["dimensions"],
                "query_preprocessing_id": target["query_preprocessing_id"],
                "document_preprocessing_id": target["document_preprocessing_id"],
                "encoding": MODEL_EMBED_VECTOR_ENCODING,
                "normalization": target["normalization"],
                "distance_metric": MODEL_EMBED_DISTANCE_METRIC,
            }
        )

    @classmethod
    def from_parts(
        cls,
        *,
        provider_id: str,
        provider_plugin_id: str,
        provider_artifact_digest: str,
        model_id: str,
        revision_kind: str,
        revision_id: str,
        dimensions: int,
        query_preprocessing_id: str,
        document_preprocessing_id: str,
        normalization: str,
    ) -> ModelEmbeddingVectorSpace:
        return cls.from_resolved_target(
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
            provider_artifact_digest=provider_artifact_digest,
            model_id=model_id,
            resolved_target={
                "revision_kind": revision_kind,
                "revision_id": revision_id,
                "dimensions": dimensions,
                "query_preprocessing_id": query_preprocessing_id,
                "document_preprocessing_id": document_preprocessing_id,
                "normalization": normalization,
            },
        )

    @property
    def digest(self) -> str:
        return model_embedding_vector_space_digest(self)

    @property
    def model_id(self) -> str:
        return self.payload["model_id"]

    @property
    def dimensions(self) -> int:
        return self.payload["dimensions"]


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


def validate_model_embedding_resolved_target(payload: Any) -> Mapping[str, Any]:
    """Validate the six fields an embedding provider may resolve for a model."""
    target = _json_object(payload, "model embedding resolved target")
    _require_exact_fields(
        target,
        _RESOLVED_VECTOR_SPACE_TARGET_FIELDS,
        "model embedding resolved target",
    )
    _validate_resolved_vector_space_target(target, field_name="model embedding resolved target")
    return freeze_json_like(target)


def validate_model_embedding_vector_space_payload(payload: Any) -> Mapping[str, Any]:
    """Validate and freeze a complete host-sealed vector-space identity."""
    vector_space = _json_object(payload, "model embedding vector space")
    _validate_vector_space(vector_space, field_name="model embedding vector space")
    return freeze_json_like(vector_space)


def model_embedding_vector_space_digest(vector_space: ModelEmbeddingVectorSpace) -> str:
    if not isinstance(vector_space, ModelEmbeddingVectorSpace):
        raise ModelEmbeddingContractValidationError(
            "vector_space must be a ModelEmbeddingVectorSpace."
        )
    return "sha256:" + hashlib.sha256(canonical_json_bytes(vector_space.payload)).hexdigest()


def validate_model_embed_response_for_request(
    request: ModelEmbeddingRequest,
    response: ModelEmbeddingResponse,
    expected_vector_space: ModelEmbeddingVectorSpace | None = None,
) -> ModelEmbeddingResponse:
    """Validate request invariants and, when supplied, the exact host-sealed space."""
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
    if expected_vector_space is not None:
        if not isinstance(expected_vector_space, ModelEmbeddingVectorSpace):
            raise ModelEmbeddingContractValidationError(
                "expected_vector_space must be a ModelEmbeddingVectorSpace."
            )
        if request.requested_model_id != expected_vector_space.model_id:
            raise ModelEmbeddingContractValidationError(
                "sealed model embedding vector space does not match the request."
            )
        if response.payload["vector_space"] != expected_vector_space.payload:
            raise ModelEmbeddingContractValidationError(
                "model embedding response vector space does not match the sealed identity."
            )
    return response


def validate_model_embed_response_for_vector_space(
    request: ModelEmbeddingRequest,
    response: ModelEmbeddingResponse,
    vector_space: ModelEmbeddingVectorSpace,
) -> ModelEmbeddingResponse:
    """Validate one response against both its request and exact sealed vector space."""
    return validate_model_embed_response_for_request(request, response, vector_space)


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


def _validate_vector_space(
    value: Any,
    *,
    field_name: str = "model embedding response vector space",
) -> int:
    if not isinstance(value, Mapping):
        raise ModelEmbeddingContractValidationError(f"{field_name} must be an object.")
    _require_exact_fields(value, _VECTOR_SPACE_FIELDS, field_name)

    if value["schema_id"] != MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID:
        raise ModelEmbeddingContractValidationError(f"{field_name} schema is unsupported.")

    for identity_field_name in (
        "provider_id",
        "provider_plugin_id",
        "model_id",
    ):
        _require_bounded_unpadded_string(
            value[identity_field_name],
            f"{field_name} {identity_field_name}",
            maximum=255,
        )

    _require_sha256_digest(
        value["provider_artifact_digest"],
        f"{field_name} provider artifact digest",
    )

    if value["encoding"] != MODEL_EMBED_VECTOR_ENCODING:
        raise ModelEmbeddingContractValidationError(f"{field_name} encoding is unsupported.")
    if value["distance_metric"] != MODEL_EMBED_DISTANCE_METRIC:
        raise ModelEmbeddingContractValidationError(f"{field_name} distance metric is unsupported.")

    return _validate_resolved_vector_space_target(value, field_name=field_name)


def _validate_resolved_vector_space_target(
    value: Mapping[str, Any],
    *,
    field_name: str,
) -> int:
    for identity_field_name in (
        "revision_id",
        "query_preprocessing_id",
        "document_preprocessing_id",
    ):
        _require_bounded_unpadded_string(
            value[identity_field_name],
            f"{field_name} {identity_field_name}",
            maximum=255,
        )

    revision_kind = value["revision_kind"]
    if not isinstance(revision_kind, str) or revision_kind not in _REVISION_KINDS:
        raise ModelEmbeddingContractValidationError(f"{field_name} revision kind is unsupported.")
    normalization = value["normalization"]
    if not isinstance(normalization, str) or normalization not in _NORMALIZATION_RULES:
        raise ModelEmbeddingContractValidationError(
            f"{field_name} normalization rule is unsupported."
        )
    dimensions = value["dimensions"]
    if not _is_int(dimensions) or not 1 <= dimensions <= MODEL_EMBED_MAX_DIMENSIONS:
        raise ModelEmbeddingContractValidationError(
            f"{field_name} dimensions are outside the supported range."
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
