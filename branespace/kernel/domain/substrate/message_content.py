from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    json_object_without_duplicate_keys,
    to_json_compatible,
)

MESSAGE_CONTENT_SCHEMA_ID = "core.message.content.v1"
MESSAGE_CONTENT_TEXT_BLOCK_TYPE = "text"

_MESSAGE_CONTENT_FIELDS = frozenset(("schema_id", "blocks"))
_TEXT_BLOCK_FIELDS = frozenset(("type", "text"))


class MessageContentValidationError(ValueError):
    """Raised when message content object bytes violate the v1 envelope."""


def message_content_payload_from_text(text: str) -> Mapping[str, Any]:
    return message_content_payload_from_text_blocks((text,))


def message_content_payload_from_text_blocks(text_blocks: Sequence[str]) -> Mapping[str, Any]:
    if not isinstance(text_blocks, Sequence) or isinstance(
        text_blocks,
        str | bytes | bytearray,
    ):
        raise MessageContentValidationError("text blocks must be a non-empty array.")
    if not text_blocks:
        raise MessageContentValidationError("text blocks must be a non-empty array.")

    return validate_message_content_payload(
        {
            "schema_id": MESSAGE_CONTENT_SCHEMA_ID,
            "blocks": [
                {
                    "type": MESSAGE_CONTENT_TEXT_BLOCK_TYPE,
                    "text": text,
                }
                for text in text_blocks
            ],
        }
    )


def message_content_bytes_from_text(text: str) -> bytes:
    return message_content_bytes_from_text_blocks((text,))


def message_content_bytes_from_text_blocks(text_blocks: Sequence[str]) -> bytes:
    return encode_message_content_payload(
        message_content_payload_from_text_blocks(text_blocks),
    )


def message_content_payload_from_bytes(content: bytes) -> Mapping[str, Any]:
    if not isinstance(content, bytes):
        raise TypeError("message content bytes must be bytes.")
    try:
        payload = json.loads(
            content.decode("utf-8"),
            object_pairs_hook=json_object_without_duplicate_keys,
        )
    except UnicodeDecodeError, ValueError, RecursionError:
        raise MessageContentValidationError("message content bytes are invalid.") from None
    return validate_message_content_payload(payload)


def encode_message_content_payload(payload: Any) -> bytes:
    validated = validate_message_content_payload(payload)
    compatible = to_json_compatible(validated)
    return json.dumps(
        compatible,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def validate_message_content_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "message content")
    if contract_payload.get("schema_id") != MESSAGE_CONTENT_SCHEMA_ID:
        raise MessageContentValidationError("schema_id is unsupported.")
    _require_exact_fields(
        contract_payload,
        _MESSAGE_CONTENT_FIELDS,
        "message content",
    )
    _validate_blocks(contract_payload["blocks"])
    return freeze_json_like(contract_payload)


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise MessageContentValidationError(f"{field_name} must be a JSON object.")
    try:
        compatible_value = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise MessageContentValidationError(
            f"{field_name} must be JSON-compatible.",
        ) from exc
    if not isinstance(compatible_value, dict):
        raise MessageContentValidationError(f"{field_name} must be a JSON object.")
    return compatible_value


def _require_exact_fields(
    value: Mapping[str, Any],
    expected_fields: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected_fields:
        raise MessageContentValidationError(f"{field_name} fields are invalid.")


def _validate_blocks(value: Any) -> None:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        raise MessageContentValidationError("blocks must be a non-empty array.")
    if not value:
        raise MessageContentValidationError("blocks must be a non-empty array.")

    for block in value:
        if not isinstance(block, Mapping):
            raise MessageContentValidationError("blocks must contain objects.")
        _require_exact_fields(block, _TEXT_BLOCK_FIELDS, "block")
        if block["type"] != MESSAGE_CONTENT_TEXT_BLOCK_TYPE:
            raise MessageContentValidationError("block type is unsupported.")
        text = block["text"]
        if not isinstance(text, str):
            raise MessageContentValidationError("block text must be a string.")
        if text == "":
            raise MessageContentValidationError("block text must be non-empty.")
