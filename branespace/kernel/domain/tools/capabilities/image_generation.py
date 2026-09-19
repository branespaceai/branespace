from __future__ import annotations

import base64
import binascii
import hashlib
import re
import unicodedata
from collections.abc import Mapping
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
IMAGE_GENERATE_CONTRACT_ID = "image.generate.v1"
IMAGE_GENERATE_CONTRACT_DIGEST = (
    "sha256:3d2a6587bc4aeb7fe3f65a79be3e21cc64f875a9282a9803f6aa04d3f67ecbbd"
)
IMAGE_GENERATE_SEMANTIC_PROFILE_ID = "image.generate.semantics.v1"
IMAGE_GENERATE_REQUEST_SCHEMA_ID = "image.generate.request.v1"
IMAGE_GENERATE_RESPONSE_SCHEMA_ID = "image.generate.response.v1"
IMAGE_GENERATE_AUTHORITY_SCOPE_SCHEMA_ID = "image.generate.authority_scope.v1"
IMAGE_GENERATE_SCHEMA_VERSION = 1
IMAGE_GENERATE_REQUIRED_RISK_CLASS = RiskClass.HIGH

IMAGE_GENERATE_MAX_PROMPT_CHARACTERS = 32_768
IMAGE_GENERATE_MAX_PROMPT_UTF8_BYTES = 131_072
IMAGE_GENERATE_MAX_DISPLAY_NAME_UTF8_BYTES = 255
IMAGE_GENERATE_MAX_MODEL_ID_CHARACTERS = 255
IMAGE_GENERATE_MAX_CONTENT_BYTES = 786_432
IMAGE_GENERATE_MAX_BASE64_CHARACTERS = 1_048_576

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
    ("display_name", "media_type", "encoding", "data_base64", "size_bytes", "sha256")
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


class ImageGenerationContractValidationError(ValueError):
    """Raised when image.generate payload data violates the closed v1 contract."""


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
        return base64.b64decode(self.payload["image"]["data_base64"], validate=True)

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
    _validate_provider_trace(
        value["provider_trace"],
        request_schema_id=IMAGE_GENERATE_REQUEST_SCHEMA_ID,
        response_schema_id=IMAGE_GENERATE_RESPONSE_SCHEMA_ID,
    )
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
    display_name = _display_name(
        image["display_name"],
        "image generation response display name",
    )
    media_type = image["media_type"]
    if type(media_type) is not str or media_type not in IMAGE_GENERATE_MEDIA_TYPES:
        raise ImageGenerationContractValidationError(
            "image generation response media type is unsupported."
        )
    if not display_name.casefold().endswith(_MEDIA_TYPE_EXTENSIONS[media_type]):
        raise ImageGenerationContractValidationError(
            "image generation response display name does not match its media type."
        )
    if image["encoding"] != "base64":
        raise ImageGenerationContractValidationError(
            "image generation response encoding is unsupported."
        )
    encoded = image["data_base64"]
    if (
        type(encoded) is not str
        or not encoded
        or len(encoded) > IMAGE_GENERATE_MAX_BASE64_CHARACTERS
        or any(ord(character) > 0x7F for character in encoded)
    ):
        raise ImageGenerationContractValidationError("image generation response data is invalid.")
    try:
        content = base64.b64decode(encoded, validate=True)
    except binascii.Error, ValueError:
        raise ImageGenerationContractValidationError(
            "image generation response data is invalid."
        ) from None
    if base64.b64encode(content).decode("ascii") != encoded:
        raise ImageGenerationContractValidationError(
            "image generation response data is not canonical base64."
        )
    if not content or len(content) > IMAGE_GENERATE_MAX_CONTENT_BYTES:
        raise ImageGenerationContractValidationError(
            "image generation response content size is invalid."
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
    if not _matches_media_type_signature(content, media_type):
        raise ImageGenerationContractValidationError(
            "image generation response bytes do not match the media type."
        )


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


def _validate_provider_trace(
    value: Any,
    *,
    request_schema_id: str,
    response_schema_id: str,
) -> None:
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
    if trace["request_schema"] != request_schema_id:
        raise ImageGenerationContractValidationError(
            "image generation provider trace request schema is invalid."
        )
    if trace["response_schema"] != response_schema_id:
        raise ImageGenerationContractValidationError(
            "image generation provider trace response schema is invalid."
        )


def _display_name(value: Any, field_name: str) -> str:
    if type(value) is not str:
        raise ImageGenerationContractValidationError(f"{field_name} must be a string.")
    normalized = unicodedata.normalize("NFC", value)
    if (
        not normalized
        or normalized != value
        or not is_capability_contract_unpadded(normalized)
        or normalized in {".", ".."}
        or "/" in normalized
        or "\\" in normalized
        or any(not character.isprintable() for character in normalized)
        or not normalized.casefold().endswith(_RASTER_EXTENSIONS)
    ):
        raise ImageGenerationContractValidationError(f"{field_name} is invalid.")
    if len(normalized.encode("utf-8")) > IMAGE_GENERATE_MAX_DISPLAY_NAME_UTF8_BYTES:
        raise ImageGenerationContractValidationError(f"{field_name} is too long.")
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
    "IMAGE_GENERATE_MAX_BASE64_CHARACTERS",
    "IMAGE_GENERATE_MAX_CONTENT_BYTES",
    "IMAGE_GENERATE_MEDIA_TYPES",
    "IMAGE_GENERATE_REQUEST_SCHEMA_ID",
    "IMAGE_GENERATE_REQUIRED_RISK_CLASS",
    "IMAGE_GENERATE_RESPONSE_SCHEMA_ID",
    "IMAGE_GENERATE_SEMANTIC_PROFILE_ID",
    "ImageGenerationContractValidationError",
    "ImageGenerationRequest",
    "ImageGenerationResponse",
    "validate_image_generate_request_payload",
    "validate_image_generate_response_for_request",
    "validate_image_generate_response_payload",
)
