from __future__ import annotations

import hashlib
import json
import re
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

# Consume escaped backslash pairs so literal backslash+n stays distinct from newline.
_JSON_SHORT_ESCAPE = re.compile(r"\\(?:\\|[bfnrt])")
_JSON_SHORT_ESCAPE_REPLACEMENTS = {
    "\\b": "\\u0008",
    "\\f": "\\u000c",
    "\\n": "\\u000a",
    "\\r": "\\u000d",
    "\\t": "\\u0009",
}
_UNICODE_SURROGATE = re.compile(r"[\ud800-\udfff]")


def canonical_json_bytes(value: Any) -> bytes:
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise CapabilityContractDeclarationValidationError(
            "canonical JSON input must be JSON-compatible."
        ) from exc
    _validate_canonical_json(compatible)
    # Normalization already produced an owned, acyclic tree of builtin values.
    encoded = json.dumps(
        compatible,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
        check_circular=False,
    )
    # v1 uses six-byte escapes even where JSON permits short control escapes.
    return _JSON_SHORT_ESCAPE.sub(
        lambda match: _JSON_SHORT_ESCAPE_REPLACEMENTS.get(match[0], match[0]), encoded
    ).encode("utf-8")


def is_capability_contract_unpadded(value: str) -> bool:
    snapshot = value if type(value) is str else str.__str__(value)
    return snapshot == snapshot.strip(UNPADDED_WHITESPACE)


def _validate_canonical_json(value: Any) -> None:
    if value is None or type(value) is bool:
        return
    if type(value) is int:
        if value < SIGNED_64_MIN or value > SIGNED_64_MAX:
            raise CapabilityContractDeclarationValidationError(
                "canonical JSON integers must be signed 64-bit values."
            )
        return
    if type(value) is str:
        _require_unicode_scalar_string("canonical JSON string", value, allow_empty=True)
        return
    if type(value) is dict:
        # Preserve the canonical error order: all keys before sorted values.
        for key in value:
            _require_unicode_scalar_string("canonical JSON object key", key, allow_empty=True)
        for key in sorted(value):
            _validate_canonical_json(value[key])
        return
    if type(value) is list:
        for item in value:
            _validate_canonical_json(item)
        return
    raise CapabilityContractDeclarationValidationError(
        "canonical JSON values must contain only objects, arrays, strings, integers, "
        "booleans, and null."
    )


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
    if maximum_utf8_bytes is None:
        snapshot = value if type(value) is str else str.__str__(value)
        if _UNICODE_SURROGATE.search(snapshot) is not None:
            raise CapabilityContractDeclarationValidationError(
                f"{field_name} must contain only Unicode scalar values."
            )
        return snapshot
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
