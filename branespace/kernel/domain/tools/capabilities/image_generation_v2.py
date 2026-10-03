from __future__ import annotations

import base64
import binascii
import hashlib
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import (
    is_capability_contract_unpadded,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

IMAGE_GENERATE_CAPABILITY_NAME = "image.generate"
IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.tools"
IMAGE_GENERATE_CONTRACT_ID = "image.generate.v2"
IMAGE_GENERATE_CONTRACT_DIGEST = (
    "sha256:1667c849d3ac0ea6fcb2088ebe2fe818fe311e809ca32ddd0b1123d0473653ad"
)
IMAGE_GENERATE_SEMANTIC_PROFILE_ID = "image.generate.semantics.v2"
IMAGE_GENERATE_REQUEST_SCHEMA_ID = "image.generate.request.v2"
IMAGE_GENERATE_RESPONSE_SCHEMA_ID = "image.generate.response.v2"
IMAGE_GENERATE_AUTHORITY_SCOPE_SCHEMA_ID = "image.generate.authority_scope.v2"
IMAGE_GENERATE_SCHEMA_VERSION = 2
IMAGE_GENERATE_REQUIRED_RISK_CLASS = RiskClass.HIGH

IMAGE_GENERATE_MAX_PROMPT_CHARACTERS = 32_768
IMAGE_GENERATE_MAX_PROMPT_UTF8_BYTES = 131_072
IMAGE_GENERATE_MAX_DISPLAY_NAME_UTF8_BYTES = 255
IMAGE_GENERATE_MAX_MODEL_ID_CHARACTERS = 255
IMAGE_GENERATE_MAX_CONTENT_CHUNK_BYTES = 786_432
IMAGE_GENERATE_MAX_BASE64_CHUNK_CHARACTERS = 1_048_576
IMAGE_GENERATE_MAX_CONTENT_CHUNKS = 11
IMAGE_GENERATE_MAX_CONTENT_BYTES = 8_388_608

IMAGE_GENERATE_MEDIA_TYPE_PNG = "image/png"
IMAGE_GENERATE_MEDIA_TYPE_JPEG = "image/jpeg"
IMAGE_GENERATE_MEDIA_TYPE_WEBP = "image/webp"
IMAGE_GENERATE_MEDIA_TYPES = frozenset(
    (
        IMAGE_GENERATE_MEDIA_TYPE_PNG,
        IMAGE_GENERATE_MEDIA_TYPE_JPEG,
        IMAGE_GENERATE_MEDIA_TYPE_WEBP,
    )
)

_REQUEST_FIELDS = frozenset(
    ("schema_version", "prompt", "display_name", "model", "generation", "metadata")
)
_REQUEST_REQUIRED_FIELDS = frozenset(("schema_version", "prompt", "display_name", "model"))
_MODEL_FIELDS = frozenset(("requested_model_id",))
_RESPONSE_FIELDS = frozenset(("schema_version", "image", "provider_trace"))
_IMAGE_FIELDS = frozenset(
    (
        "display_name",
        "media_type",
        "encoding",
        "data_base64_chunks",
        "size_bytes",
        "sha256",
    )
)
_PROVIDER_TRACE_FIELDS = frozenset(
    ("provider_id", "provider_plugin_id", "request_schema", "response_schema")
)
_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_MEDIA_TYPE_EXTENSIONS = {
    IMAGE_GENERATE_MEDIA_TYPE_PNG: (".png",),
    IMAGE_GENERATE_MEDIA_TYPE_JPEG: (".jpg", ".jpeg"),
    IMAGE_GENERATE_MEDIA_TYPE_WEBP: (".webp",),
}
_RASTER_EXTENSIONS = tuple(
    extension for extensions in _MEDIA_TYPE_EXTENSIONS.values() for extension in extensions
)
_DISPLAY_NAME_REASONS = frozenset(
    {
        "filename_type",
        "filename_empty",
        "filename_not_nfc",
        "filename_padded",
        "filename_not_basename",
        "filename_non_printable",
        "filename_raster_suffix",
        "filename_utf8_limit",
    }
)


class ImageGenerationContractValidationError(ValueError):
    """Raised when image.generate payload data violates the closed v2 contract."""

    def __init__(self, *args: object, reason_code: str | None = None) -> None:
        super().__init__(*args)
        # Diagnostic metadata only; it neither changes validation nor enters the
        # public request, result or tool-observation contracts.
        self.reason_code = (
            reason_code
            if type(reason_code) is str and reason_code in _DISPLAY_NAME_REASONS
            else None
        )


@dataclass(frozen=True, slots=True, repr=False)
class ImageGenerationRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_image_generate_request_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> ImageGenerationRequest:
        return cls(payload)

    @property
    def prompt(self) -> str:
        return self.payload["prompt"]

    @property
    def display_name(self) -> str:
        return self.payload["display_name"]

    @property
    def requested_model_id(self) -> str:
        return self.payload["model"]["requested_model_id"]


@dataclass(frozen=True, slots=True, repr=False)
class ImageGenerationResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_image_generate_response_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> ImageGenerationResponse:
        return cls(payload)

    @property
    def content(self) -> bytes:
        return b"".join(
            base64.b64decode(chunk, validate=True)
            for chunk in self.payload["image"]["data_base64_chunks"]
        )

    @property
    def display_name(self) -> str:
        return self.payload["image"]["display_name"]

    @property
    def media_type(self) -> str:
        return self.payload["image"]["media_type"]


def validate_image_generate_request_payload(payload: Any) -> Mapping[str, Any]:
    value = _json_object(payload, "image generation request")
    _require_allowed_and_required_fields(
        value,
        allowed=_REQUEST_FIELDS,
        required=_REQUEST_REQUIRED_FIELDS,
        field_name="image generation request",
    )
    _require_schema_version(value["schema_version"], "image generation request")
    _bounded_text(
        value["prompt"],
        "image generation prompt",
        maximum_characters=IMAGE_GENERATE_MAX_PROMPT_CHARACTERS,
        maximum_utf8_bytes=IMAGE_GENERATE_MAX_PROMPT_UTF8_BYTES,
    )
    _display_name(value["display_name"], "image generation display name")
    _validate_model(value["model"], "image generation request model")
    if "generation" in value:
        _require_empty_object(value["generation"], "image generation request generation")
    if "metadata" in value:
        _require_empty_object(value["metadata"], "image generation request metadata")
    return freeze_json_like(value)


def validate_image_generate_response_payload(payload: Any) -> Mapping[str, Any]:
    value = _json_object(payload, "image generation response")
    _require_exact_fields(value, _RESPONSE_FIELDS, "image generation response")
    _require_schema_version(value["schema_version"], "image generation response")
    _validate_image(value["image"])
    _validate_provider_trace(value["provider_trace"])
    return freeze_json_like(value)


def validate_image_generate_response_for_request(
    request: ImageGenerationRequest,
    response: ImageGenerationResponse,
) -> None:
    if type(request) is not ImageGenerationRequest:
        raise ImageGenerationContractValidationError("request must be an ImageGenerationRequest.")
    if type(response) is not ImageGenerationResponse:
        raise ImageGenerationContractValidationError("response must be an ImageGenerationResponse.")
    if response.display_name != request.display_name:
        raise ImageGenerationContractValidationError(
            "image response display name does not match the request."
        )


def _validate_image(value: Any) -> None:
    image = _json_object(value, "image generation response image")
    _require_exact_fields(image, _IMAGE_FIELDS, "image generation response image")
    display_name = image["display_name"]
    media_type = image["media_type"]
    if image["encoding"] != "base64_chunks":
        raise ImageGenerationContractValidationError(
            "image generation response encoding is unsupported."
        )
    chunks = image["data_base64_chunks"]
    if (
        not isinstance(chunks, Sequence)
        or isinstance(chunks, (str, bytes, bytearray))
        or not 1 <= len(chunks) <= IMAGE_GENERATE_MAX_CONTENT_CHUNKS
    ):
        raise ImageGenerationContractValidationError(
            "image generation response data chunks are invalid."
        )
    decoded_chunks = tuple(_decode_content_chunk(chunk) for chunk in chunks)
    content = b"".join(decoded_chunks)
    if not content or len(content) > IMAGE_GENERATE_MAX_CONTENT_BYTES:
        raise ImageGenerationContractValidationError(
            "image generation response content size is invalid."
        )
    validate_image_generate_content(
        display_name=display_name,
        media_type=media_type,
        content=content,
    )
    size_bytes = image["size_bytes"]
    if type(size_bytes) is not int or size_bytes != len(content):
        raise ImageGenerationContractValidationError(
            "image generation response byte count is invalid."
        )
    digest = image["sha256"]
    expected_digest = f"sha256:{hashlib.sha256(content).hexdigest()}"
    if (
        type(digest) is not str
        or _SHA256_PATTERN.fullmatch(digest) is None
        or digest != expected_digest
    ):
        raise ImageGenerationContractValidationError(
            "image generation response content digest is invalid."
        )


def validate_image_generate_content(
    *,
    display_name: Any,
    media_type: Any,
    content: Any,
) -> None:
    """Validate one complete native-image draft without provider envelope data."""

    normalized_name = _display_name(
        display_name,
        "image generation response display name",
    )
    if type(media_type) is not str or media_type not in IMAGE_GENERATE_MEDIA_TYPES:
        raise ImageGenerationContractValidationError(
            "image generation response media type is unsupported."
        )
    if not normalized_name.casefold().endswith(_MEDIA_TYPE_EXTENSIONS[media_type]):
        raise ImageGenerationContractValidationError(
            "image generation response display name does not match its media type."
        )
    if type(content) is not bytes or not content or len(content) > IMAGE_GENERATE_MAX_CONTENT_BYTES:
        raise ImageGenerationContractValidationError(
            "image generation response content size is invalid."
        )
    if not _matches_media_type_signature(content, media_type):
        raise ImageGenerationContractValidationError(
            "image generation response bytes do not match the media type."
        )


def _decode_content_chunk(value: Any) -> bytes:
    if (
        type(value) is not str
        or not value
        or len(value) > IMAGE_GENERATE_MAX_BASE64_CHUNK_CHARACTERS
        or any(ord(character) > 0x7F for character in value)
    ):
        raise ImageGenerationContractValidationError(
            "image generation response data chunk is invalid."
        )
    try:
        content = base64.b64decode(value, validate=True)
    except binascii.Error, ValueError:
        raise ImageGenerationContractValidationError(
            "image generation response data chunk is invalid."
        ) from None
    if (
        not content
        or len(content) > IMAGE_GENERATE_MAX_CONTENT_CHUNK_BYTES
        or base64.b64encode(content).decode("ascii") != value
    ):
        raise ImageGenerationContractValidationError(
            "image generation response data chunk is not canonical bounded base64."
        )
    return content


def _matches_media_type_signature(content: bytes, media_type: str) -> bool:
    if media_type == IMAGE_GENERATE_MEDIA_TYPE_PNG:
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    if media_type == IMAGE_GENERATE_MEDIA_TYPE_JPEG:
        return content.startswith(b"\xff\xd8\xff") and content.endswith(b"\xff\xd9")
    if media_type == IMAGE_GENERATE_MEDIA_TYPE_WEBP:
        return len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP"
    return False


def _validate_model(value: Any, field_name: str) -> None:
    model = _json_object(value, field_name)
    _require_exact_fields(model, _MODEL_FIELDS, field_name)
    _bounded_unpadded_text(
        model["requested_model_id"],
        f"{field_name} requested_model_id",
        maximum_characters=IMAGE_GENERATE_MAX_MODEL_ID_CHARACTERS,
        maximum_utf8_bytes=IMAGE_GENERATE_MAX_MODEL_ID_CHARACTERS * 4,
    )


def _validate_provider_trace(value: Any) -> None:
    trace = _json_object(value, "image generation provider trace")
    _require_exact_fields(trace, _PROVIDER_TRACE_FIELDS, "image generation provider trace")
    _bounded_unpadded_text(
        trace["provider_id"],
        "image generation provider trace provider_id",
        maximum_characters=255,
        maximum_utf8_bytes=1_020,
    )
    _bounded_unpadded_text(
        trace["provider_plugin_id"],
        "image generation provider trace provider_plugin_id",
        maximum_characters=255,
        maximum_utf8_bytes=1_020,
    )
    if trace["request_schema"] != IMAGE_GENERATE_REQUEST_SCHEMA_ID:
        raise ImageGenerationContractValidationError(
            "image generation provider trace request schema is invalid."
        )
    if trace["response_schema"] != IMAGE_GENERATE_RESPONSE_SCHEMA_ID:
        raise ImageGenerationContractValidationError(
            "image generation provider trace response schema is invalid."
        )


def _display_name(value: Any, field_name: str) -> str:
    if type(value) is not str:
        raise ImageGenerationContractValidationError(
            f"{field_name} must be a string.", reason_code="filename_type"
        )
    normalized = unicodedata.normalize("NFC", value)
    # Retain the existing rejection order and values. Never repair a model's
    # filename by normalizing, truncating, stripping paths or adding a suffix.
    reason = None
    if not normalized:
        reason = "filename_empty"
    elif normalized != value:
        reason = "filename_not_nfc"
    elif not is_capability_contract_unpadded(normalized):
        reason = "filename_padded"
    elif normalized in {".", ".."} or "/" in normalized or "\\" in normalized:
        reason = "filename_not_basename"
    elif any(not character.isprintable() for character in normalized):
        reason = "filename_non_printable"
    elif not normalized.casefold().endswith(_RASTER_EXTENSIONS):
        reason = "filename_raster_suffix"
    if reason is not None:
        raise ImageGenerationContractValidationError(
            f"{field_name} is invalid.", reason_code=reason
        )
    if len(normalized.encode("utf-8")) > IMAGE_GENERATE_MAX_DISPLAY_NAME_UTF8_BYTES:
        raise ImageGenerationContractValidationError(
            f"{field_name} is too long.", reason_code="filename_utf8_limit"
        )
    return normalized


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ImageGenerationContractValidationError(f"{field_name} must be an object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ImageGenerationContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise ImageGenerationContractValidationError(f"{field_name} must be an object.")
    return compatible


def _require_allowed_and_required_fields(
    value: Mapping[str, Any],
    *,
    allowed: frozenset[str],
    required: frozenset[str],
    field_name: str,
) -> None:
    fields = frozenset(value)
    if fields - allowed or required - fields:
        raise ImageGenerationContractValidationError(f"{field_name} fields are invalid.")


def _require_exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if frozenset(value) != expected:
        raise ImageGenerationContractValidationError(f"{field_name} fields are invalid.")


def _require_schema_version(value: Any, field_name: str) -> None:
    if type(value) is not int or value != IMAGE_GENERATE_SCHEMA_VERSION:
        raise ImageGenerationContractValidationError(f"{field_name} schema version is unsupported.")


def _require_empty_object(value: Any, field_name: str) -> None:
    if not isinstance(value, Mapping) or value:
        raise ImageGenerationContractValidationError(f"{field_name} must be an empty object.")


def _bounded_text(
    value: Any,
    field_name: str,
    *,
    maximum_characters: int,
    maximum_utf8_bytes: int,
) -> str:
    if type(value) is not str or not value:
        raise ImageGenerationContractValidationError(f"{field_name} must be a non-empty string.")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ImageGenerationContractValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )
    if len(value) > maximum_characters or len(value.encode("utf-8")) > maximum_utf8_bytes:
        raise ImageGenerationContractValidationError(f"{field_name} is too long.")
    return value


def _bounded_unpadded_text(
    value: Any,
    field_name: str,
    *,
    maximum_characters: int,
    maximum_utf8_bytes: int,
) -> str:
    text = _bounded_text(
        value,
        field_name,
        maximum_characters=maximum_characters,
        maximum_utf8_bytes=maximum_utf8_bytes,
    )
    if not is_capability_contract_unpadded(text):
        raise ImageGenerationContractValidationError(f"{field_name} must be unpadded.")
    return text


__all__ = (
    "IMAGE_GENERATE_AUTHORITY_SCOPE_SCHEMA_ID",
    "IMAGE_GENERATE_CAPABILITY_NAME",
    "IMAGE_GENERATE_CONTRACT_DIGEST",
    "IMAGE_GENERATE_CONTRACT_ID",
    "IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID",
    "IMAGE_GENERATE_MAX_BASE64_CHUNK_CHARACTERS",
    "IMAGE_GENERATE_MAX_CONTENT_BYTES",
    "IMAGE_GENERATE_MAX_CONTENT_CHUNK_BYTES",
    "IMAGE_GENERATE_MAX_CONTENT_CHUNKS",
    "IMAGE_GENERATE_MEDIA_TYPES",
    "IMAGE_GENERATE_REQUEST_SCHEMA_ID",
    "IMAGE_GENERATE_REQUIRED_RISK_CLASS",
    "IMAGE_GENERATE_RESPONSE_SCHEMA_ID",
    "IMAGE_GENERATE_SEMANTIC_PROFILE_ID",
    "ImageGenerationContractValidationError",
    "ImageGenerationRequest",
    "ImageGenerationResponse",
    "validate_image_generate_request_payload",
    "validate_image_generate_content",
    "validate_image_generate_response_for_request",
    "validate_image_generate_response_payload",
)
