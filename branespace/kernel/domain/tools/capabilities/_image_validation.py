"""Common validation for the two image generation contracts."""

import hashlib
import re
from collections.abc import Callable, Mapping
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import is_capability_contract_unpadded
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

MAX_PROMPT_CHARACTERS = 32_768
MAX_PROMPT_UTF8_BYTES = 131_072
MAX_MODEL_ID_CHARACTERS = 255

MEDIA_TYPE_PNG = "image/png"
MEDIA_TYPE_JPEG = "image/jpeg"
MEDIA_TYPE_WEBP = "image/webp"
_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_MEDIA_TYPE_EXTENSIONS = {
    MEDIA_TYPE_PNG: (".png",),
    MEDIA_TYPE_JPEG: (".jpg", ".jpeg"),
    MEDIA_TYPE_WEBP: (".webp",),
}
RASTER_EXTENSIONS = tuple(
    extension for extensions in _MEDIA_TYPE_EXTENSIONS.values() for extension in extensions
)
MEDIA_TYPES = frozenset(_MEDIA_TYPE_EXTENSIONS)

_REQUIRED = frozenset(("schema_version", "prompt", "display_name", "model"))
_ALLOWED = _REQUIRED | {"generation", "metadata"}
_MODEL_FIELDS = frozenset(("requested_model_id",))
_RESPONSE_FIELDS = frozenset(("schema_version", "image", "provider_trace"))
_TRACE_FIELDS = frozenset(
    ("provider_id", "provider_plugin_id", "request_schema", "response_schema")
)


def request_payload(
    payload: Any,
    *,
    version: int,
    display_name: Callable[[Any, str], str],
    error_type: type[ValueError],
) -> Mapping[str, Any]:
    value = _json_object(payload, "image generation request", error_type)
    fields = frozenset(value)
    if fields - _ALLOWED or _REQUIRED - fields:
        raise error_type("image generation request fields are invalid.")
    if type(value["schema_version"]) is not int or value["schema_version"] != version:
        raise error_type("image generation request schema version is unsupported.")
    _bounded_text(
        value["prompt"],
        "image generation prompt",
        MAX_PROMPT_CHARACTERS,
        MAX_PROMPT_UTF8_BYTES,
        error_type,
    )
    display_name(value["display_name"], "image generation display name")
    model = exact_object(
        value["model"], _MODEL_FIELDS, "image generation request model", error_type
    )
    _identifier(
        model["requested_model_id"],
        "image generation request model requested_model_id",
        MAX_MODEL_ID_CHARACTERS,
        error_type,
    )
    for key in ("generation", "metadata"):
        if key in value and (not isinstance(value[key], Mapping) or value[key]):
            raise error_type(f"image generation request {key} must be an empty object.")
    return freeze_json_like(value)


def response_object(payload: Any, version: int, error_type: type[ValueError]) -> dict[str, Any]:
    value = exact_object(payload, _RESPONSE_FIELDS, "image generation response", error_type)
    if type(value["schema_version"]) is not int or value["schema_version"] != version:
        raise error_type("image generation response schema version is unsupported.")
    return value


def validate_provider_trace(
    value: Any, *, request_schema_id: str, response_schema_id: str, error_type: type[ValueError]
) -> None:
    trace = exact_object(value, _TRACE_FIELDS, "image generation provider trace", error_type)
    for key in ("provider_id", "provider_plugin_id"):
        _identifier(trace[key], f"image generation provider trace {key}", 255, error_type)
    if trace["request_schema"] != request_schema_id:
        raise error_type("image generation provider trace request schema is invalid.")
    if trace["response_schema"] != response_schema_id:
        raise error_type("image generation provider trace response schema is invalid.")


def validate_media_type(display_name: str, media_type: Any, error_type: type[ValueError]) -> None:
    if type(media_type) is not str or media_type not in MEDIA_TYPES:
        raise error_type("image generation response media type is unsupported.")
    if not display_name.casefold().endswith(_MEDIA_TYPE_EXTENSIONS[media_type]):
        raise error_type("image generation response display name does not match its media type.")


def validate_byte_metadata(
    image: Mapping[str, Any], content: bytes, error_type: type[ValueError]
) -> None:
    size_bytes = image["size_bytes"]
    if type(size_bytes) is not int or size_bytes != len(content):
        raise error_type("image generation response byte count is invalid.")
    digest = image["sha256"]
    expected_digest = f"sha256:{hashlib.sha256(content).hexdigest()}"
    if (
        type(digest) is not str
        or _SHA256_PATTERN.fullmatch(digest) is None
        or digest != expected_digest
    ):
        raise error_type("image generation response content digest is invalid.")


def validate_signature(content: bytes, media_type: str, error_type: type[ValueError]) -> None:
    if not _matches_media_type_signature(content, media_type):
        raise error_type("image generation response bytes do not match the media type.")


def _matches_media_type_signature(content: bytes, media_type: str) -> bool:
    if media_type == MEDIA_TYPE_PNG:
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    if media_type == MEDIA_TYPE_JPEG:
        return content.startswith(b"\xff\xd8\xff") and content.endswith(b"\xff\xd9")
    if media_type == MEDIA_TYPE_WEBP:
        return len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP"
    return False


def exact_object(
    value: Any, expected: frozenset[str], field_name: str, error_type: type[ValueError]
) -> dict[str, Any]:
    result = _json_object(value, field_name, error_type)
    if frozenset(result) != expected:
        raise error_type(f"{field_name} fields are invalid.")
    return result


def _json_object(value: Any, field_name: str, error_type: type[ValueError]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise error_type(f"{field_name} must be an object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise error_type(f"{field_name} must be JSON-compatible.") from exc
    if not isinstance(compatible, dict):
        raise error_type(f"{field_name} must be an object.")
    return compatible


def _bounded_text(
    value: Any,
    field_name: str,
    maximum_characters: int,
    maximum_utf8_bytes: int,
    error_type: type[ValueError],
) -> str:
    if type(value) is not str or not value:
        raise error_type(f"{field_name} must be a non-empty string.")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise error_type(f"{field_name} must contain only Unicode scalar values.")
    if len(value) > maximum_characters or len(value.encode("utf-8")) > maximum_utf8_bytes:
        raise error_type(f"{field_name} is too long.")
    return value


def _identifier(value: Any, field_name: str, limit: int, error_type: type[ValueError]) -> None:
    text = _bounded_text(value, field_name, limit, limit * 4, error_type)
    if not is_capability_contract_unpadded(text):
        raise error_type(f"{field_name} must be unpadded.")
