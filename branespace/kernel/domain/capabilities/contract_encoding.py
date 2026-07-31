from __future__ import annotations

import hashlib
from collections.abc import (
    Iterator,
    Mapping,
)
from typing import Any

from branespace.kernel.domain.capabilities.contract_primitives import (
    SIGNED_64_MAX,
    SIGNED_64_MIN,
    UNPADDED_WHITESPACE,
    CapabilityContractDeclarationValidationError,
    _CanonicalByteLimitState,
)
from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
    JsonValueValidationError,
    to_json_compatible,
)


def canonical_json_bytes(value: Any) -> bytes:
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise CapabilityContractDeclarationValidationError(
            "canonical JSON input must be JSON-compatible."
        ) from exc
    return _canonical_json_text(compatible).encode("utf-8")


def is_capability_contract_unpadded(value: str) -> bool:
    snapshot = value if type(value) is str else str.__str__(value)
    return snapshot == snapshot.strip(UNPADDED_WHITESPACE)


def _canonical_json_text(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if _is_integer(value):
        return _canonical_integer_text(value)
    if isinstance(value, str):
        return _canonical_json_string(value)
    if isinstance(value, Mapping):
        keys = tuple(value.keys())
        for key in keys:
            if not isinstance(key, str):
                raise CapabilityContractDeclarationValidationError(
                    "canonical JSON object keys must be strings."
                )
            _require_unicode_scalar_string("canonical JSON object key", key, allow_empty=True)
        return (
            "{"
            + ",".join(
                _canonical_json_string(key) + ":" + _canonical_json_text(value[key])
                for key in sorted(keys)
            )
            + "}"
        )
    if isinstance(value, list | FrozenJsonArray):
        return "[" + ",".join(_canonical_json_text(item) for item in value) + "]"
    raise CapabilityContractDeclarationValidationError(
        "canonical JSON values must contain only objects, arrays, strings, integers, "
        "booleans, and null."
    )


def _canonical_json_string(value: str) -> str:
    value = _require_unicode_scalar_string("canonical JSON string", value, allow_empty=True)
    output = ['"']
    for character in value:
        code_point = ord(character)
        if character == '"':
            output.append('\\"')
        elif character == "\\":
            output.append("\\\\")
        elif code_point <= 0x1F:
            output.append(f"\\u00{code_point:02x}")
        else:
            output.append(character)
    output.append('"')
    return "".join(output)


def _require_canonical_json_byte_limit(
    value: Any,
    *,
    maximum: int,
    field_name: str,
) -> None:
    state = _CanonicalByteLimitState(maximum=maximum, field_name=field_name)
    _count_canonical_json_bytes(value, state=state)


def _count_canonical_json_bytes(value: Any, *, state: _CanonicalByteLimitState) -> None:
    if value is None:
        state.consume(4)
        return
    if value is True:
        state.consume(4)
        return
    if value is False:
        state.consume(5)
        return
    if _is_integer(value):
        state.consume(len(_canonical_integer_text(value)))
        return
    if isinstance(value, str):
        state.consume(2)
        for character in value:
            code_point = ord(character)
            if character in {'"', "\\"}:
                state.consume(2)
            elif code_point <= 0x1F:
                state.consume(6)
            else:
                state.consume(_unicode_scalar_utf8_width(code_point))
        return
    if isinstance(value, Mapping):
        keys = tuple(sorted(value))
        state.consume(2)
        for index, key in enumerate(keys):
            if index:
                state.consume(1)
            _count_canonical_json_bytes(key, state=state)
            state.consume(1)
            _count_canonical_json_bytes(value[key], state=state)
        return
    if isinstance(value, list | FrozenJsonArray):
        state.consume(2)
        for index, item in enumerate(value):
            if index:
                state.consume(1)
            _count_canonical_json_bytes(item, state=state)
        return
    raise CapabilityContractDeclarationValidationError(
        "canonical JSON values must contain only objects, arrays, strings, integers, "
        "booleans, and null."
    )


def _sha256_digest(envelope: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def _require_unicode_scalar_string(
    field_name: str,
    value: Any,
    *,
    allow_empty: bool,
    maximum_utf8_bytes: int | None = None,
) -> str:
    if not isinstance(value, str):
        raise CapabilityContractDeclarationValidationError(f"{field_name} must be a string.")
    if not allow_empty and str.__len__(value) == 0:
        raise CapabilityContractDeclarationValidationError(f"{field_name} must not be empty.")
    utf8_bytes = 0
    for character in str.__iter__(value):
        code_point = ord(character)
        if 0xD800 <= code_point <= 0xDFFF:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} must contain only Unicode scalar values."
            )
        if maximum_utf8_bytes is not None:
            utf8_bytes += _unicode_scalar_utf8_width(code_point)
            if utf8_bytes > maximum_utf8_bytes:
                raise CapabilityContractDeclarationValidationError(
                    f"{field_name} exceeds the byte limit."
                )
    return value if type(value) is str else str.__str__(value)


def _is_integer(value: Any) -> bool:
    return type(value) is int


def _canonical_integer_text(value: int) -> str:
    if value < SIGNED_64_MIN or value > SIGNED_64_MAX:
        raise CapabilityContractDeclarationValidationError(
            "canonical JSON integers must be signed 64-bit values."
        )
    return str(value)


def _iter_json_array(value: list[Any] | FrozenJsonArray) -> Iterator[Any]:
    if isinstance(value, list):
        return list.__iter__(value)
    return FrozenJsonArray.__iter__(value)


def _unicode_scalar_utf8_width(code_point: int) -> int:
    if code_point <= 0x7F:
        return 1
    if code_point <= 0x7FF:
        return 2
    if code_point <= 0xFFFF:
        return 3
    return 4
