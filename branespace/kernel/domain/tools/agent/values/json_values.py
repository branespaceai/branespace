from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import MAX_JSON_NESTING_DEPTH, FrozenJsonArray
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_ARGUMENT_BYTES,
    MAX_ARRAY_ITEMS,
    MAX_VALUE_DEPTH,
    MAX_VALUE_NODES,
    SIGNED_64_MAX,
    SIGNED_64_MIN,
    AgentToolContractValidationError,
)


def _bounded_text_size(value: str, maximum: int, minimum: int) -> int:
    length = len(value)
    if not minimum <= length <= maximum:
        raise AgentToolContractValidationError("text_limit_exceeded")
    if type(value) is str and value.isascii():
        return length
    try:
        size = len(value.encode("utf-8", errors="strict"))
    except UnicodeError:
        raise AgentToolContractValidationError("invalid_unicode") from None
    if size > maximum:
        raise AgentToolContractValidationError("text_limit_exceeded")
    return size


def bounded_text(value: object, maximum: int, *, minimum: int = 0) -> str:
    if not isinstance(value, str):
        raise AgentToolContractValidationError("text_limit_exceeded")
    _bounded_text_size(value, maximum, minimum)
    return value


def bounded_json_value(
    value: Any,
    *,
    maximum_bytes: int = MAX_ARGUMENT_BYTES,
    maximum_depth: int = MAX_VALUE_DEPTH,
) -> Any:
    """Snapshot under finite work limits before canonicalization or custody."""
    nodes = 0
    string_bytes = 0

    def text(item: object) -> str:
        nonlocal string_bytes
        if type(item) is not str:
            if not isinstance(item, str):
                raise AgentToolContractValidationError("text_limit_exceeded")
            item = str.__str__(item)
        string_bytes += _bounded_text_size(item, maximum_bytes, 0)
        if string_bytes > maximum_bytes:
            raise AgentToolContractValidationError("json_limit_exceeded")
        return item

    def visit(item: Any, depth: int) -> Any:
        nonlocal nodes
        nodes += 1
        if nodes > MAX_VALUE_NODES or depth > maximum_depth:
            raise AgentToolContractValidationError("json_limit_exceeded")
        if item is None or type(item) is bool:
            return item
        if type(item) is int:
            if not SIGNED_64_MIN <= item <= SIGNED_64_MAX:
                raise AgentToolContractValidationError("integer_out_of_range")
            return item
        if isinstance(item, str):
            return text(item)
        if type(item) is dict or type(item) is MappingProxyType or isinstance(item, Mapping):
            result = {}
            for key, child in item.items():
                key = text(key)
                if key in result:
                    raise AgentToolContractValidationError("duplicate_json_key")
                result[key] = visit(child, depth + 1)
            return MappingProxyType(result)
        if isinstance(item, list | FrozenJsonArray):
            if len(item) > MAX_ARRAY_ITEMS:
                raise AgentToolContractValidationError("json_limit_exceeded")
            return FrozenJsonArray(visit(child, depth + 1) for child in item)
        raise AgentToolContractValidationError("invalid_json_value")

    snapshot = visit(value, 1)
    # Each UTF-8 content byte takes at most six canonical bytes (a control escape).
    # Each value needs at most 20 scalar bytes plus a comma and a quoted key's
    # punctuation. Near the limit the canonical encoder decides the exact size.
    upper_bound = 6 * string_bytes + 24 * nodes
    if upper_bound <= maximum_bytes and maximum_depth <= MAX_JSON_NESTING_DEPTH:
        return snapshot
    if len(canonical_json_bytes(snapshot)) > maximum_bytes:
        raise AgentToolContractValidationError("json_limit_exceeded")
    return snapshot


def parse_bounded_json(
    value: object,
    *,
    maximum_bytes: int = MAX_ARGUMENT_BYTES,
    maximum_depth: int = MAX_VALUE_DEPTH,
    require_canonical: bool = False,
) -> Any:
    decoded = decode_bounded_json(value, maximum_bytes=maximum_bytes, maximum_depth=maximum_depth)
    frozen = bounded_json_value(decoded, maximum_bytes=maximum_bytes, maximum_depth=maximum_depth)
    if require_canonical and canonical_json_bytes(frozen).decode("utf-8") != value:
        raise AgentToolContractValidationError("noncanonical_json")
    return frozen


def decode_bounded_json(
    value: object,
    *,
    maximum_bytes: int,
    maximum_depth: int = MAX_VALUE_DEPTH,
    allow_finite_decimals: bool = False,
) -> Any:
    """Decode bounded source text before applying the caller's encoding contract."""
    source = bounded_text(value, maximum_bytes, minimum=1)
    _preflight_json(source, maximum_depth)

    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result = {}
        for key, item in items:
            if key in result:
                raise AgentToolContractValidationError("duplicate_json_key")
            result[key] = item
        return result

    def integer(source: str) -> int:
        if (source == "-0" and not allow_finite_decimals) or len(source) > 20:
            raise AgentToolContractValidationError("invalid_integer")
        result = int(source)
        if not SIGNED_64_MIN <= result <= SIGNED_64_MAX:
            raise AgentToolContractValidationError("integer_out_of_range")
        return result

    def reject_number(_: str) -> None:
        raise AgentToolContractValidationError("invalid_number")

    def finite_decimal(token: str) -> float:
        number = float(token)
        if not math.isfinite(number):
            raise AgentToolContractValidationError("invalid_number")
        return number

    try:
        return json.loads(
            source,
            object_pairs_hook=pairs,
            parse_int=integer,
            parse_float=finite_decimal if allow_finite_decimals else reject_number,
            parse_constant=reject_number,
        )
    except json.JSONDecodeError, RecursionError, UnicodeError:
        raise AgentToolContractValidationError("invalid_json") from None


def _preflight_json(source: str, maximum_depth: int) -> None:
    """Count value tokens before the JSON decoder allocates containers.

    Grammar and escape validity remain the decoder's job. This scan only limits
    allocation; it cannot make a malformed document acceptable.
    """
    index = 0
    depth = 0
    nodes = 0
    size = len(source)
    containers: list[int | None] = []

    def value_token(value_depth: int) -> None:
        nonlocal nodes
        nodes += 1
        if nodes > MAX_VALUE_NODES or value_depth > maximum_depth:
            raise AgentToolContractValidationError("json_limit_exceeded")
        if containers and containers[-1] is not None:
            containers[-1] += 1
            if containers[-1] > MAX_ARRAY_ITEMS:
                raise AgentToolContractValidationError("json_limit_exceeded")

    while index < size:
        char = source[index]
        if char in " \t\r\n,:":
            index += 1
        elif char in "{[":
            depth += 1
            value_token(depth)
            containers.append(0 if char == "[" else None)
            index += 1
        elif char in "}]":
            depth -= 1
            if depth < 0:
                raise AgentToolContractValidationError("invalid_json")
            containers.pop()
            index += 1
        elif char == '"':
            index += 1
            while index < size and source[index] != '"':
                index += 2 if source[index] == "\\" else 1
            if index >= size:
                raise AgentToolContractValidationError("invalid_json")
            index += 1
            peek = index
            while peek < size and source[peek] in " \t\r\n":
                peek += 1
            if peek == size or source[peek] != ":":
                value_token(depth + 1)
        else:
            value_token(depth + 1)
            while index < size and source[index] not in ' \t\r\n,:[{]}"':
                index += 1
    if depth != 0:
        raise AgentToolContractValidationError("invalid_json")


def tool_value_digest(protocol: str, value: Any) -> str:
    """Hash an already validated finite value with the exact protocol domain."""
    preimage = canonical_json_bytes({"protocol": protocol, "value": value})
    return "sha256:" + hashlib.sha256(preimage).hexdigest()
