from __future__ import annotations

import base64
import binascii
import unicodedata
from collections.abc import Mapping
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

IMAGE_GENERATE_MAX_PROMPT_CHARACTERS = _image_validation.MAX_PROMPT_CHARACTERS
IMAGE_GENERATE_MAX_PROMPT_UTF8_BYTES = _image_validation.MAX_PROMPT_UTF8_BYTES
IMAGE_GENERATE_MAX_DISPLAY_NAME_UTF8_BYTES = 255
IMAGE_GENERATE_MAX_MODEL_ID_CHARACTERS = _image_validation.MAX_MODEL_ID_CHARACTERS
IMAGE_GENERATE_MAX_CONTENT_BYTES = 786_432
IMAGE_GENERATE_MAX_BASE64_CHARACTERS = 1_048_576

IMAGE_GENERATE_MEDIA_TYPE_PNG = _image_validation.MEDIA_TYPE_PNG
IMAGE_GENERATE_MEDIA_TYPE_JPEG = _image_validation.MEDIA_TYPE_JPEG
IMAGE_GENERATE_MEDIA_TYPE_WEBP = _image_validation.MEDIA_TYPE_WEBP
IMAGE_GENERATE_MEDIA_TYPES = _image_validation.MEDIA_TYPES

_IMAGE_FIELDS = frozenset(
    ("display_name", "media_type", "encoding", "data_base64", "size_bytes", "sha256")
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
    display_name = _display_name(
        image["display_name"],
        "image generation response display name",
    )
    media_type = image["media_type"]
    _image_validation.validate_media_type(
        display_name, media_type, ImageGenerationContractValidationError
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
    _image_validation.validate_byte_metadata(image, content, ImageGenerationContractValidationError)
    _image_validation.validate_signature(
        content, media_type, ImageGenerationContractValidationError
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
        or not normalized.casefold().endswith(_image_validation.RASTER_EXTENSIONS)
    ):
        raise ImageGenerationContractValidationError(f"{field_name} is invalid.")
    if len(normalized.encode("utf-8")) > IMAGE_GENERATE_MAX_DISPLAY_NAME_UTF8_BYTES:
        raise ImageGenerationContractValidationError(f"{field_name} is too long.")
    return normalized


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
