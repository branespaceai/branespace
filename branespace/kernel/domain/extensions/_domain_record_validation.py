from __future__ import annotations

import unicodedata
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import (
    is_capability_contract_unpadded,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractDeclarationValidationError,
)
from branespace.kernel.domain.capabilities.contract_validation import (
    _validate_digest,
    _validate_identifier,
    _validate_versioned_identifier,
)
from branespace.kernel.domain.substrate.secrets import is_secret_key

MAX_DOMAIN_RECORD_SELECTOR_UTF8_BYTES = 512


class DomainRecordValidationError(ValueError):
    """Raised when a domain-record declaration or value violates its closed contract."""


def validate_domain_record_declaration_identity(value: Any) -> str:
    return _domain_versioned_identifier("record_type_id", value)


def validate_domain_record_declaration_digest(value: Any) -> str:
    try:
        return _validate_digest("declaration_digest", value)
    except CapabilityContractDeclarationValidationError as exc:
        raise DomainRecordValidationError(str(exc)) from exc


def validate_domain_record_uuid(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise DomainRecordValidationError(f"{field_name} must be a canonical RFC 4122 UUID.")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError) as exc:
        raise DomainRecordValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        ) from exc
    if parsed.variant != uuid.RFC_4122 or str(parsed) != value:
        raise DomainRecordValidationError(f"{field_name} must be a canonical RFC 4122 UUID.")
    return value


def validate_domain_record_action_id(value: Any) -> str:
    return validate_domain_record_uuid("action_id", value)


def validate_domain_record_revision(value: Any, *, field_name: str = "revision") -> int:
    if type(value) is not int or not 1 <= value <= (1 << 63) - 1:
        raise DomainRecordValidationError(f"{field_name} must be a positive signed-64-bit integer.")
    return value


def validate_domain_record_selector(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise DomainRecordValidationError(f"{field_name} must be an RFC 6901 JSON Pointer.")
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise DomainRecordValidationError(
            f"{field_name} must contain only Unicode scalar values."
        ) from exc
    if (
        not value
        or not value.startswith("/")
        or len(encoded) > MAX_DOMAIN_RECORD_SELECTOR_UTF8_BYTES
    ):
        raise DomainRecordValidationError(f"{field_name} must be an RFC 6901 JSON Pointer.")
    _json_pointer_tokens(value, field_name=field_name)
    return value


def _schema_node_for_selector(
    schema: Mapping[str, Any],
    selector: str,
) -> tuple[Mapping[str, Any], bool]:
    node: Mapping[str, Any] = schema
    required_path = True
    for token in _json_pointer_tokens(selector, field_name="domain record selector"):
        if node.get("type") != "object":
            raise DomainRecordValidationError(
                "domain record selectors may traverse only declared object properties."
            )
        properties = node.get("properties")
        required = node.get("required")
        if not isinstance(properties, Mapping) or token not in properties:
            raise DomainRecordValidationError(
                "domain record selector does not resolve in record_schema."
            )
        required_path = required_path and isinstance(required, Sequence) and token in required
        nested = properties[token]
        if not isinstance(nested, Mapping):
            raise DomainRecordValidationError(
                "domain record selector does not resolve to a schema node."
            )
        node = nested
    return node, required_path


def _json_pointer_tokens(value: str, *, field_name: str) -> tuple[str, ...]:
    if not value.startswith("/"):
        raise DomainRecordValidationError(f"{field_name} must be an RFC 6901 JSON Pointer.")
    tokens: list[str] = []
    for raw_token in value[1:].split("/"):
        token: list[str] = []
        index = 0
        while index < len(raw_token):
            character = raw_token[index]
            if character != "~":
                token.append(character)
                index += 1
                continue
            if index + 1 >= len(raw_token) or raw_token[index + 1] not in {"0", "1"}:
                raise DomainRecordValidationError(f"{field_name} must use valid RFC 6901 escaping.")
            token.append("~" if raw_token[index + 1] == "0" else "/")
            index += 2
        tokens.append("".join(token))
    return tuple(tokens)


def _projected_selector_text(
    document: Mapping[str, Any],
    selector: str,
    *,
    field_name: str,
    allow_empty: bool,
    normalize_multiline: bool = False,
) -> str:
    value: Any = document
    for token in _json_pointer_tokens(selector, field_name=field_name):
        if not isinstance(value, Mapping) or token not in value:
            if allow_empty:
                return ""
            raise DomainRecordValidationError(f"{field_name} selector value is unavailable.")
        value = value[token]
    if type(value) is not str or (not allow_empty and not value):
        raise DomainRecordValidationError(f"{field_name} must resolve to a string.")
    if unicodedata.normalize("NFC", value) != value:
        raise DomainRecordValidationError(f"{field_name} must be NFC-normalized.")
    if normalize_multiline:
        # Normalize only this derived text; the canonical document stays exact.
        value = value.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    if any(not character.isprintable() for character in value):
        raise DomainRecordValidationError(f"{field_name} must contain only printable text.")
    return value


def _validate_selector_sequence(
    field_name: str,
    value: Any,
    *,
    maximum_items: int,
) -> tuple[str, ...]:
    selectors = tuple(
        validate_domain_record_selector(f"{field_name} item", item)
        for item in _bounded_sequence(field_name, value, maximum_items=maximum_items)
    )
    _reject_duplicate_member(field_name, selectors)
    return selectors


def _string_schema_requires_non_empty(schema: Mapping[str, Any]) -> bool:
    if schema.get("minLength", 0) >= 1:
        return True
    if "const" in schema:
        return bool(schema["const"])
    enum = schema.get("enum")
    return isinstance(enum, Sequence) and bool(enum) and all(bool(value) for value in enum)


def _string_schema_is_bounded(schema: Mapping[str, Any]) -> bool:
    return any(key in schema for key in ("maxLength", "const", "enum"))


def _schema_contains_secret_like_property_name(schema: Mapping[str, Any]) -> bool:
    properties = schema.get("properties")
    if isinstance(properties, Mapping):
        for name, nested in properties.items():
            if is_secret_key(name):
                return True
            if isinstance(nested, Mapping) and _schema_contains_secret_like_property_name(nested):
                return True
    items = schema.get("items")
    return isinstance(items, Mapping) and _schema_contains_secret_like_property_name(items)


def _bounded_plain_text(field_name: str, value: Any, *, maximum_utf8_bytes: int) -> str:
    if type(value) is not str or not value or not is_capability_contract_unpadded(value):
        raise DomainRecordValidationError(f"{field_name} must be non-empty unpadded text.")
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise DomainRecordValidationError(
            f"{field_name} must contain only Unicode scalar values."
        ) from exc
    if len(encoded) > maximum_utf8_bytes:
        raise DomainRecordValidationError(f"{field_name} exceeds the byte limit.")
    if unicodedata.normalize("NFC", value) != value or any(
        not character.isprintable() for character in value
    ):
        raise DomainRecordValidationError(
            f"{field_name} must contain NFC-normalized printable text."
        )
    return value


def _bounded_schema_property_name(
    field_name: str,
    value: Any,
    *,
    maximum_utf8_bytes: int,
) -> str:
    if type(value) is not str or not value or not is_capability_contract_unpadded(value):
        raise DomainRecordValidationError(f"{field_name} must be a schema property name.")
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise DomainRecordValidationError(
            f"{field_name} must contain only Unicode scalar values."
        ) from exc
    if len(encoded) > maximum_utf8_bytes:
        raise DomainRecordValidationError(f"{field_name} exceeds the byte limit.")
    return value


def _closed_mapping(
    field_name: str,
    value: Any,
    *,
    expected: frozenset[str],
) -> Mapping[str, Any]:
    mapping = _mapping(field_name, value)
    keys: set[str] = set()
    for index, key in enumerate(mapping, start=1):
        if type(key) is not str or index > len(expected) or key not in expected:
            raise DomainRecordValidationError(f"{field_name} contains unknown fields.")
        if key in keys:
            raise DomainRecordValidationError(f"{field_name} contains duplicate fields.")
        keys.add(key)
    missing = expected - keys
    if missing:
        raise DomainRecordValidationError(
            f"{field_name} is missing fields: {', '.join(sorted(missing))}."
        )
    return mapping


def _mapping(field_name: str, value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise DomainRecordValidationError(f"{field_name} must be an object.")
    return value


def _bounded_sequence(field_name: str, value: Any, *, maximum_items: int) -> tuple[Any, ...]:
    if isinstance(value, str | bytes | bytearray) or not isinstance(value, Sequence):
        raise DomainRecordValidationError(f"{field_name} must be a list.")
    items: list[Any] = []
    for item in value:
        if len(items) >= maximum_items:
            raise DomainRecordValidationError(
                f"{field_name} must not contain more than {maximum_items} items."
            )
        items.append(item)
    return tuple(items)


def _reject_duplicate_member(field_name: str, values: tuple[str, ...]) -> None:
    if len(set(values)) != len(values):
        raise DomainRecordValidationError(f"{field_name} must not contain duplicates.")


def _domain_identifier(field_name: str, value: Any) -> str:
    try:
        return _validate_identifier(field_name, value)
    except CapabilityContractDeclarationValidationError as exc:
        raise DomainRecordValidationError(str(exc)) from exc


def _domain_versioned_identifier(field_name: str, value: Any) -> str:
    try:
        return _validate_versioned_identifier(field_name, value)
    except CapabilityContractDeclarationValidationError as exc:
        raise DomainRecordValidationError(str(exc)) from exc
