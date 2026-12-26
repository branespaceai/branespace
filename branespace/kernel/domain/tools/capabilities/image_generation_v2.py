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
from branespace.kernel.domain.substrate.json_values import freeze_json_like

from . import _image_validation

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

IMAGE_GENERATE_MAX_PROMPT_CHARACTERS = _image_validation.MAX_PROMPT_CHARACTERS
IMAGE_GENERATE_MAX_PROMPT_UTF8_BYTES = _image_validation.MAX_PROMPT_UTF8_BYTES
IMAGE_GENERATE_MAX_DISPLAY_NAME_UTF8_BYTES = 255
IMAGE_GENERATE_MAX_MODEL_ID_CHARACTERS = _image_validation.MAX_MODEL_ID_CHARACTERS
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
    return _image_validation.request_payload(
        payload,
        version=IMAGE_GENERATE_SCHEMA_VERSION,
        display_name=_display_name,
        error_type=ImageGenerationContractValidationError,
    )


def validate_image_generate_response_payload(payload: Any) -> Mapping[str, Any]:
    value = _image_validation.response_object(
        payload, IMAGE_GENERATE_SCHEMA_VERSION, ImageGenerationContractValidationError
    )
    _validate_image(value["image"])
    _image_validation.validate_provider_trace(
        value["provider_trace"],
        request_schema_id=IMAGE_GENERATE_REQUEST_SCHEMA_ID,
        response_schema_id=IMAGE_GENERATE_RESPONSE_SCHEMA_ID,
        error_type=ImageGenerationContractValidationError,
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
    image = _image_validation.exact_object(
        value,
        _IMAGE_FIELDS,
        "image generation response image",
        ImageGenerationContractValidationError,
    )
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
