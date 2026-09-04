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
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_DISTANCE_METRIC,
    MODEL_EMBED_DOCUMENT_PURPOSE,
    MODEL_EMBED_QUERY_PURPOSE,
    MODEL_EMBED_VECTOR_ENCODING,
)
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

MODEL_EMBED_MULTIMODAL_CONTRACT_ID = "model.embed.multimodal.v1"
MODEL_EMBED_MULTIMODAL_CONTRACT_DIGEST = (
    "sha256:0d0e524be9811adab9319ec9f0f7623afc15563aca24199e486edfb12aabe0cb"
)
MODEL_EMBED_MULTIMODAL_SEMANTIC_PROFILE_ID = "model.embed.semantics.multimodal.v1"
MODEL_EMBED_MULTIMODAL_REQUEST_SCHEMA_ID = "model.embed.request.multimodal.v1"
MODEL_EMBED_MULTIMODAL_RESPONSE_SCHEMA_ID = "model.embed.response.multimodal.v1"
MODEL_EMBED_MULTIMODAL_VECTOR_SPACE_SCHEMA_ID = "model.embed.multimodal.vector_space.v1"
MODEL_EMBED_MULTIMODAL_BINDING_SCHEMA_ID = "model.embed.multimodal.binding.v1"
MODEL_EMBED_MULTIMODAL_AUTHORITY_SCOPE_SCHEMA_ID = "model.embed.multimodal.authority_scope.v1"
MODEL_EMBED_MULTIMODAL_REQUEST_SCHEMA_VERSION = 1
MODEL_EMBED_MULTIMODAL_RESPONSE_SCHEMA_VERSION = 1

MODEL_EMBED_MULTIMODAL_MAX_INPUT_COUNT = 32
MODEL_EMBED_MULTIMODAL_MAX_TEXT_CHARACTERS = 32_768
MODEL_EMBED_MULTIMODAL_MAX_TEXT_UTF8_BYTES = 4_194_304
MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_BYTES = 16_777_216
MODEL_EMBED_MULTIMODAL_MAX_RASTER_AGGREGATE_BYTES = 33_554_432
MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_CHUNK_BYTES = 786_432
MODEL_EMBED_MULTIMODAL_MAX_RASTER_DATA_CHUNK_CHARACTERS = 1_048_576
MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_CHUNKS = 22
MODEL_EMBED_MULTIMODAL_MAX_RASTER_EDGE_PIXELS = 8_192
MODEL_EMBED_MULTIMODAL_MAX_RASTER_AREA_PIXELS = 33_554_432
MODEL_EMBED_MULTIMODAL_MAX_RASTER_AGGREGATE_AREA_PIXELS = 67_108_864
MODEL_EMBED_MULTIMODAL_MAX_MODEL_ID_CHARACTERS = 255
MODEL_EMBED_MULTIMODAL_MAX_VECTOR_COUNT = 32
MODEL_EMBED_MULTIMODAL_MAX_DIMENSIONS = 8_192
MODEL_EMBED_MULTIMODAL_MAX_VECTOR_DATA_CHARACTERS = 43_692
MODEL_EMBED_MULTIMODAL_UNIT_L2_NORM_TOLERANCE = 1e-5

MODEL_EMBED_MULTIMODAL_TEXT_TYPE = "text"
MODEL_EMBED_MULTIMODAL_RASTER_IMAGE_TYPE = "raster_image"
MODEL_EMBED_MULTIMODAL_ALIGNED_MODALITIES = (
    MODEL_EMBED_MULTIMODAL_TEXT_TYPE,
    MODEL_EMBED_MULTIMODAL_RASTER_IMAGE_TYPE,
)
MODEL_EMBED_MULTIMODAL_RETRIEVAL_PAIRINGS = (
    "text:text",
    "text:raster_image",
    "raster_image:text",
    "raster_image:raster_image",
)
MODEL_EMBED_MULTIMODAL_RASTER_MEDIA_TYPES = (
    "image/avif",
    "image/bmp",
    "image/gif",
    "image/jpeg",
    "image/png",
    "image/webp",
)
MODEL_EMBED_MULTIMODAL_RASTER_ENCODING = "base64_chunks"

_REQUEST_FIELDS = frozenset(("schema_version", "input", "purpose", "model", "metadata"))
_REQUEST_REQUIRED_FIELDS = frozenset(("schema_version", "input", "purpose", "model"))
_TEXT_BLOCK_FIELDS = frozenset(("type", "text"))
_RASTER_BLOCK_FIELDS = frozenset(
    (
        "type",
        "media_type",
        "encoding",
        "data_base64_chunks",
        "size_bytes",
        "sha256",
        "width_pixels",
        "height_pixels",
    )
)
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
        "aligned_modalities",
        "retrieval_pairings",
        "text_query_preprocessing_id",
        "text_document_preprocessing_id",
        "raster_query_preprocessing_id",
        "raster_document_preprocessing_id",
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
        "aligned_modalities",
        "retrieval_pairings",
        "text_query_preprocessing_id",
        "text_document_preprocessing_id",
        "raster_query_preprocessing_id",
        "raster_document_preprocessing_id",
        "normalization",
    )
)
_PURPOSES = frozenset((MODEL_EMBED_QUERY_PURPOSE, MODEL_EMBED_DOCUMENT_PURPOSE))
_REVISION_KINDS = frozenset(("immutable", "provider_managed"))
_NORMALIZATION_RULES = frozenset(("none", "unit_l2"))
_RASTER_MEDIA_TYPE_SET = frozenset(MODEL_EMBED_MULTIMODAL_RASTER_MEDIA_TYPES)
_RETRIEVAL_PAIRING_SET = frozenset(MODEL_EMBED_MULTIMODAL_RETRIEVAL_PAIRINGS)
_LOWER_HEX = frozenset("0123456789abcdef")


class ModelMultimodalEmbeddingContractValidationError(ValueError):
    """Raised when model.embed.multimodal payload data violates its v1 contract."""


@dataclass(frozen=True, repr=False)
class ModelMultimodalEmbeddingRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_model_embed_multimodal_request_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> ModelMultimodalEmbeddingRequest:
        return cls(payload)

    @property
    def requested_model_id(self) -> str:
        return self.payload["model"]["requested_model_id"]

    @property
    def purpose(self) -> str:
        return self.payload["purpose"]

    @property
    def input_modalities(self) -> tuple[str, ...]:
        return tuple(block["type"] for block in self.payload["input"])


@dataclass(frozen=True, repr=False)
class ModelMultimodalEmbeddingResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_model_embed_multimodal_response_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> ModelMultimodalEmbeddingResponse:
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
    def vector_space(self) -> ModelMultimodalEmbeddingVectorSpace:
        return ModelMultimodalEmbeddingVectorSpace.from_payload(self.payload["vector_space"])


@dataclass(frozen=True, repr=False)
class ModelMultimodalEmbeddingVectorSpace:
    """One immutable, content-free aligned text/raster embedding-space identity."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_model_embedding_multimodal_vector_space_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> ModelMultimodalEmbeddingVectorSpace:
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
    ) -> ModelMultimodalEmbeddingVectorSpace:
        target = validate_model_embedding_multimodal_resolved_target(resolved_target)
        return cls(
            {
                "schema_id": MODEL_EMBED_MULTIMODAL_VECTOR_SPACE_SCHEMA_ID,
                "provider_id": provider_id,
                "provider_plugin_id": provider_plugin_id,
                "provider_artifact_digest": provider_artifact_digest,
                "model_id": model_id,
                **target,
                "encoding": MODEL_EMBED_VECTOR_ENCODING,
                "distance_metric": MODEL_EMBED_DISTANCE_METRIC,
            }
        )

    @property
    def digest(self) -> str:
        return model_embedding_multimodal_vector_space_digest(self)

    @property
    def model_id(self) -> str:
        return self.payload["model_id"]

    @property
    def dimensions(self) -> int:
        return self.payload["dimensions"]


def validate_model_embed_multimodal_request_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "multimodal embedding request")
    _require_allowed_and_required_fields(
        contract_payload,
        allowed=_REQUEST_FIELDS,
        required=_REQUEST_REQUIRED_FIELDS,
        field_name="multimodal embedding request",
    )
    _require_schema_version(
        contract_payload["schema_version"],
        MODEL_EMBED_MULTIMODAL_REQUEST_SCHEMA_VERSION,
        "multimodal embedding request",
    )
    _validate_input_blocks(contract_payload["input"])

    purpose = contract_payload["purpose"]
    if not isinstance(purpose, str) or purpose not in _PURPOSES:
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal embedding request purpose is unsupported."
        )

    model = _json_object(contract_payload["model"], "multimodal embedding request model")
    _require_exact_fields(model, _MODEL_FIELDS, "multimodal embedding request model")
    _require_bounded_unpadded_string(
        model["requested_model_id"],
        "multimodal embedding request model id",
        maximum=MODEL_EMBED_MULTIMODAL_MAX_MODEL_ID_CHARACTERS,
    )
    if "metadata" in contract_payload:
        _require_empty_object(
            contract_payload["metadata"],
            "multimodal embedding request metadata",
        )
    return freeze_json_like(contract_payload)


def validate_model_embed_multimodal_response_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "multimodal embedding response")
    _require_exact_fields(
        contract_payload,
        _RESPONSE_FIELDS,
        "multimodal embedding response",
    )
    _require_schema_version(
        contract_payload["schema_version"],
        MODEL_EMBED_MULTIMODAL_RESPONSE_SCHEMA_VERSION,
        "multimodal embedding response",
    )
    vector_space = contract_payload["vector_space"]
    dimensions = _validate_vector_space(vector_space)
    _validate_vectors(
        contract_payload["vectors"],
        dimensions=dimensions,
        normalization=vector_space["normalization"],
    )
    return freeze_json_like(contract_payload)


def validate_model_embedding_multimodal_resolved_target(payload: Any) -> Mapping[str, Any]:
    target = _json_object(payload, "multimodal embedding resolved target")
    _require_exact_fields(
        target,
        _RESOLVED_VECTOR_SPACE_TARGET_FIELDS,
        "multimodal embedding resolved target",
    )
    _validate_resolved_vector_space_target(
        target,
        field_name="multimodal embedding resolved target",
    )
    return freeze_json_like(target)


def validate_model_embedding_multimodal_vector_space_payload(
    payload: Any,
) -> Mapping[str, Any]:
    vector_space = _json_object(payload, "multimodal embedding vector space")
    _validate_vector_space(vector_space, field_name="multimodal embedding vector space")
    return freeze_json_like(vector_space)


def model_embedding_multimodal_vector_space_digest(
    vector_space: ModelMultimodalEmbeddingVectorSpace,
) -> str:
    if not isinstance(vector_space, ModelMultimodalEmbeddingVectorSpace):
        raise ModelMultimodalEmbeddingContractValidationError(
            "vector_space must be a ModelMultimodalEmbeddingVectorSpace."
        )
    return "sha256:" + hashlib.sha256(canonical_json_bytes(vector_space.payload)).hexdigest()


def validate_model_embed_multimodal_response_for_request(
    request: ModelMultimodalEmbeddingRequest,
    response: ModelMultimodalEmbeddingResponse,
    expected_vector_space: ModelMultimodalEmbeddingVectorSpace,
) -> ModelMultimodalEmbeddingResponse:
    if not isinstance(request, ModelMultimodalEmbeddingRequest):
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal embedding exchange request has an invalid type."
        )
    if not isinstance(response, ModelMultimodalEmbeddingResponse):
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal embedding exchange response has an invalid type."
        )
    if not isinstance(expected_vector_space, ModelMultimodalEmbeddingVectorSpace):
        raise ModelMultimodalEmbeddingContractValidationError(
            "expected_vector_space has an invalid type."
        )
    if len(request.payload["input"]) != len(response.payload["vectors"]):
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal embedding response cardinality does not match the request."
        )
    if request.requested_model_id != response.model_id:
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal embedding response model does not match the request."
        )
    if request.requested_model_id != expected_vector_space.model_id:
        raise ModelMultimodalEmbeddingContractValidationError(
            "sealed multimodal embedding vector space does not match the request."
        )
    vector_space = response.vector_space
    if vector_space.payload != expected_vector_space.payload:
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal embedding response vector space does not match the seal."
        )
    _validate_request_modalities_for_vector_space(request, expected_vector_space)
    return response


def validate_model_embed_multimodal_response_for_vector_space(
    request: ModelMultimodalEmbeddingRequest,
    response: ModelMultimodalEmbeddingResponse,
    vector_space: ModelMultimodalEmbeddingVectorSpace,
) -> ModelMultimodalEmbeddingResponse:
    return validate_model_embed_multimodal_response_for_request(
        request,
        response,
        vector_space,
    )


def _validate_input_blocks(value: Any) -> None:
    if not isinstance(value, list):
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal embedding request input must be an array."
        )
    if not 1 <= len(value) <= MODEL_EMBED_MULTIMODAL_MAX_INPUT_COUNT:
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal embedding request input cardinality is unsupported."
        )

    text_utf8_bytes = 0
    raster_bytes = 0
    raster_pixels = 0
    for block in value:
        if not isinstance(block, Mapping):
            raise ModelMultimodalEmbeddingContractValidationError(
                "multimodal embedding input blocks must be objects."
            )
        block_type = block.get("type")
        if block_type == MODEL_EMBED_MULTIMODAL_TEXT_TYPE:
            _require_exact_fields(block, _TEXT_BLOCK_FIELDS, "multimodal text input")
            text = block["text"]
            if not isinstance(text, str):
                raise ModelMultimodalEmbeddingContractValidationError(
                    "multimodal text input must contain a string."
                )
            _require_unicode_scalar_string(text, "multimodal text input")
            if not 1 <= len(text) <= MODEL_EMBED_MULTIMODAL_MAX_TEXT_CHARACTERS:
                raise ModelMultimodalEmbeddingContractValidationError(
                    "multimodal text input length is unsupported."
                )
            text_utf8_bytes += len(text.encode("utf-8"))
            if text_utf8_bytes > MODEL_EMBED_MULTIMODAL_MAX_TEXT_UTF8_BYTES:
                raise ModelMultimodalEmbeddingContractValidationError(
                    "multimodal text input exceeds the aggregate UTF-8 limit."
                )
        elif block_type == MODEL_EMBED_MULTIMODAL_RASTER_IMAGE_TYPE:
            content_bytes, pixel_area = _validate_raster_input(block)
            raster_bytes += content_bytes
            raster_pixels += pixel_area
            if raster_bytes > MODEL_EMBED_MULTIMODAL_MAX_RASTER_AGGREGATE_BYTES:
                raise ModelMultimodalEmbeddingContractValidationError(
                    "multimodal raster input exceeds the aggregate byte limit."
                )
            if raster_pixels > MODEL_EMBED_MULTIMODAL_MAX_RASTER_AGGREGATE_AREA_PIXELS:
                raise ModelMultimodalEmbeddingContractValidationError(
                    "multimodal raster input exceeds the aggregate pixel-area limit."
                )
        else:
            raise ModelMultimodalEmbeddingContractValidationError(
                "multimodal embedding input block type is unsupported."
            )


def _validate_raster_input(block: Mapping[str, Any]) -> tuple[int, int]:
    _require_exact_fields(block, _RASTER_BLOCK_FIELDS, "multimodal raster input")
    media_type = block["media_type"]
    if not isinstance(media_type, str) or media_type not in _RASTER_MEDIA_TYPE_SET:
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal raster input media type is unsupported."
        )
    if block["encoding"] != MODEL_EMBED_MULTIMODAL_RASTER_ENCODING:
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal raster input encoding is unsupported."
        )
    size_bytes = block["size_bytes"]
    if (
        not _is_int(size_bytes)
        or not 1 <= size_bytes <= MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_BYTES
    ):
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal raster input size is unsupported."
        )
    width = block["width_pixels"]
    height = block["height_pixels"]
    for value in (width, height):
        if not _is_int(value) or not 1 <= value <= MODEL_EMBED_MULTIMODAL_MAX_RASTER_EDGE_PIXELS:
            raise ModelMultimodalEmbeddingContractValidationError(
                "multimodal raster input dimensions are unsupported."
            )
    pixel_area = width * height
    if pixel_area > MODEL_EMBED_MULTIMODAL_MAX_RASTER_AREA_PIXELS:
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal raster input pixel area is unsupported."
        )

    chunks = block["data_base64_chunks"]
    if (
        not isinstance(chunks, list)
        or not 1 <= len(chunks) <= MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_CHUNKS
    ):
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal raster input data chunks are invalid."
        )
    decoded_chunks = tuple(
        _decode_canonical_base64(
            chunk,
            field_name="multimodal raster input data chunk",
            maximum_characters=MODEL_EMBED_MULTIMODAL_MAX_RASTER_DATA_CHUNK_CHARACTERS,
        )
        for chunk in chunks
    )
    if any(
        not chunk or len(chunk) > MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_CHUNK_BYTES
        for chunk in decoded_chunks
    ):
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal raster input data chunks are invalid."
        )
    if any(
        len(chunk) != MODEL_EMBED_MULTIMODAL_MAX_RASTER_CONTENT_CHUNK_BYTES
        for chunk in decoded_chunks[:-1]
    ):
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal raster input data chunks are not canonical."
        )
    content = b"".join(decoded_chunks)
    if len(content) != size_bytes:
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal raster input byte length does not match size_bytes."
        )
    _require_sha256_digest(block["sha256"], "multimodal raster input digest")
    actual_digest = "sha256:" + hashlib.sha256(content).hexdigest()
    if block["sha256"] != actual_digest:
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal raster input digest does not match its content."
        )
    return size_bytes, pixel_area


def _validate_vector_space(
    value: Any,
    *,
    field_name: str = "multimodal embedding response vector space",
) -> int:
    if not isinstance(value, Mapping):
        raise ModelMultimodalEmbeddingContractValidationError(f"{field_name} must be an object.")
    _require_exact_fields(value, _VECTOR_SPACE_FIELDS, field_name)
    if value["schema_id"] != MODEL_EMBED_MULTIMODAL_VECTOR_SPACE_SCHEMA_ID:
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} schema is unsupported."
        )
    for identity_field_name in ("provider_id", "provider_plugin_id", "model_id"):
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
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} encoding is unsupported."
        )
    if value["distance_metric"] != MODEL_EMBED_DISTANCE_METRIC:
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} distance metric is unsupported."
        )
    return _validate_resolved_vector_space_target(value, field_name=field_name)


def _validate_resolved_vector_space_target(
    value: Mapping[str, Any],
    *,
    field_name: str,
) -> int:
    revision_kind = value["revision_kind"]
    if not isinstance(revision_kind, str) or revision_kind not in _REVISION_KINDS:
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} revision kind is unsupported."
        )
    for identity_field_name in (
        "revision_id",
        "text_query_preprocessing_id",
        "text_document_preprocessing_id",
        "raster_query_preprocessing_id",
        "raster_document_preprocessing_id",
    ):
        _require_bounded_unpadded_string(
            value[identity_field_name],
            f"{field_name} {identity_field_name}",
            maximum=255,
        )
    dimensions = value["dimensions"]
    if not _is_int(dimensions) or not 1 <= dimensions <= MODEL_EMBED_MULTIMODAL_MAX_DIMENSIONS:
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} dimensions are unsupported."
        )
    normalization = value["normalization"]
    if not isinstance(normalization, str) or normalization not in _NORMALIZATION_RULES:
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} normalization is unsupported."
        )

    modalities = value["aligned_modalities"]
    if (
        not isinstance(modalities, list)
        or tuple(modalities) != MODEL_EMBED_MULTIMODAL_ALIGNED_MODALITIES
    ):
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} aligned modalities are unsupported."
        )
    pairings = value["retrieval_pairings"]
    if not isinstance(pairings, list) or not pairings:
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} retrieval pairings are invalid."
        )
    if any(not isinstance(pairing, str) for pairing in pairings):
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} retrieval pairings are invalid."
        )
    if len(pairings) != len(set(pairings)) or any(
        pairing not in _RETRIEVAL_PAIRING_SET for pairing in pairings
    ):
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} retrieval pairings are invalid."
        )
    canonical_pairings = tuple(
        pairing for pairing in MODEL_EMBED_MULTIMODAL_RETRIEVAL_PAIRINGS if pairing in pairings
    )
    if tuple(pairings) != canonical_pairings:
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} retrieval pairings are not canonical."
        )
    pairing_endpoints = tuple(tuple(pairing.split(":", 1)) for pairing in pairings)
    covered_modalities = {
        modality for query_and_document in pairing_endpoints for modality in query_and_document
    }
    if covered_modalities != set(modalities):
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} retrieval pairings do not cover the aligned modalities."
        )
    if not any(query != document for query, document in pairing_endpoints):
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} requires a cross-modal retrieval pairing."
        )
    return dimensions


def _validate_request_modalities_for_vector_space(
    request: ModelMultimodalEmbeddingRequest,
    vector_space: ModelMultimodalEmbeddingVectorSpace,
) -> None:
    pairings = tuple(vector_space.payload["retrieval_pairings"])
    if request.purpose == MODEL_EMBED_QUERY_PURPOSE:
        supported = {pairing.split(":", 1)[0] for pairing in pairings}
    else:
        supported = {pairing.split(":", 1)[1] for pairing in pairings}
    if any(modality not in supported for modality in request.input_modalities):
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal embedding request modality is not supported by the vector space."
        )


def _validate_vectors(value: Any, *, dimensions: int, normalization: str) -> None:
    if (
        not isinstance(value, list)
        or not 1 <= len(value) <= MODEL_EMBED_MULTIMODAL_MAX_VECTOR_COUNT
    ):
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal embedding response vector cardinality is unsupported."
        )
    for vector in value:
        if not isinstance(vector, Mapping):
            raise ModelMultimodalEmbeddingContractValidationError(
                "multimodal embedding response vectors must contain objects."
            )
        _require_exact_fields(vector, _VECTOR_FIELDS, "multimodal embedding response vector")
        decoded = _decode_float32_vector(vector["data"], dimensions=dimensions)
        if normalization == "unit_l2":
            norm = math.hypot(*decoded)
            if abs(norm - 1.0) > MODEL_EMBED_MULTIMODAL_UNIT_L2_NORM_TOLERANCE:
                raise ModelMultimodalEmbeddingContractValidationError(
                    "multimodal embedding vector violates its unit_l2 normalization claim."
                )


def _decode_float32_vector(value: Any, *, dimensions: int) -> tuple[float, ...]:
    content = _decode_canonical_base64(
        value,
        field_name="multimodal embedding response vector data",
        maximum_characters=MODEL_EMBED_MULTIMODAL_MAX_VECTOR_DATA_CHARACTERS,
    )
    if len(content) != dimensions * 4:
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal embedding vector byte length does not match dimensions."
        )
    vector = tuple(item[0] for item in struct.iter_unpack("<f", content))
    if any(not math.isfinite(item) for item in vector):
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal embedding vector contains a non-finite value."
        )
    if not any(item != 0.0 for item in vector):
        raise ModelMultimodalEmbeddingContractValidationError(
            "multimodal embedding vector must have non-zero norm."
        )
    return vector


def _decode_canonical_base64(
    value: Any,
    *,
    field_name: str,
    maximum_characters: int,
) -> bytes:
    if not isinstance(value, str):
        raise ModelMultimodalEmbeddingContractValidationError(f"{field_name} must be a string.")
    _require_unicode_scalar_string(value, field_name)
    if not 4 <= len(value) <= maximum_characters or value != value.strip():
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} length or padding is invalid."
        )
    try:
        decoded = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} is not canonical base64."
        ) from exc
    if base64.b64encode(decoded).decode("ascii") != value:
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} is not canonical base64."
        )
    return decoded


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} must be a JSON object."
        )
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} must be a JSON object."
        )
    return compatible


def _require_allowed_and_required_fields(
    value: Mapping[str, Any],
    *,
    allowed: frozenset[str],
    required: frozenset[str],
    field_name: str,
) -> None:
    if set(value) - allowed:
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} has unsupported fields."
        )
    if required - set(value):
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} is missing required fields."
        )


def _require_exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected:
        raise ModelMultimodalEmbeddingContractValidationError(f"{field_name} fields are invalid.")


def _require_schema_version(value: Any, expected: int, field_name: str) -> None:
    if not _is_int(value) or value != expected:
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} schema_version is unsupported."
        )


def _require_empty_object(value: Any, field_name: str) -> None:
    if not isinstance(value, Mapping) or value:
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} must be an empty object."
        )


def _require_bounded_unpadded_string(
    value: Any,
    field_name: str,
    *,
    maximum: int,
) -> None:
    if not isinstance(value, str):
        raise ModelMultimodalEmbeddingContractValidationError(f"{field_name} must be a string.")
    _require_unicode_scalar_string(value, field_name)
    if not 1 <= len(value) <= maximum or not is_capability_contract_unpadded(value):
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} length or padding is invalid."
        )


def _require_sha256_digest(value: Any, field_name: str) -> None:
    _require_bounded_unpadded_string(value, field_name, maximum=71)
    if (
        len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in _LOWER_HEX for character in value[7:])
    ):
        raise ModelMultimodalEmbeddingContractValidationError(f"{field_name} is invalid.")


def _require_unicode_scalar_string(value: str, field_name: str) -> None:
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ModelMultimodalEmbeddingContractValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
