"""Bounded pure OAuth contract values; no credential or operation authority."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from uuid import UUID

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray, freeze_json_like

MAX_METADATA_BYTES = 131_072
MAX_JSON_DEPTH = 16
MAX_JSON_NODES = 4096
MAX_URI_BYTES = 2048
MAX_SCOPE_COUNT = 512
SIGNED_64_MAX = (1 << 63) - 1
_OAUTH_CANONICAL_C0 = re.compile(r"[\x00-\x1f]")


class OAuthContractValidationError(ValueError):
    """Only fixed, content-free diagnostic codes cross this boundary."""


def text(value, maximum, *, minimum=1):
    if type(value) is not str or not minimum <= len(value) <= maximum:
        raise OAuthContractValidationError("oauth_text_invalid")
    try:
        if len(value.encode("utf-8")) <= maximum:
            return value
    except UnicodeError:
        pass
    raise OAuthContractValidationError("oauth_text_invalid")


def digest(value):
    if type(value) is not str or not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
        raise OAuthContractValidationError("oauth_digest_invalid")
    return value


def identity(value):
    try:
        if type(value) is str and len(value) == 36 and str(UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise OAuthContractValidationError("oauth_identity_invalid")


def record(value, fields):
    if not isinstance(value, Mapping):
        raise OAuthContractValidationError("oauth_record_invalid")
    result = {}
    for key, item in value.items():
        if type(key) is not str or key not in fields or key in result:
            raise OAuthContractValidationError("oauth_record_invalid")
        result[key] = item
    if set(result) != set(fields):
        raise OAuthContractValidationError("oauth_record_invalid")
    return result


def value_digest(protocol, value):
    return (
        "sha256:"
        + hashlib.sha256(canonical_json_bytes({"protocol": protocol, "value": value})).hexdigest()
    )


def bounded_value(value, *, maximum_bytes=MAX_METADATA_BYTES):
    nodes, bytes_seen, canonical_bytes = 0, 0, 0

    def visit(item, depth):
        nonlocal nodes, bytes_seen, canonical_bytes
        nodes += 1
        if nodes > MAX_JSON_NODES or depth > MAX_JSON_DEPTH:
            raise OAuthContractValidationError("oauth_json_limit")
        if item is None or type(item) is bool:
            canonical_bytes += 5 if item is False else 4
            return item
        if type(item) is int and -(1 << 63) <= item <= SIGNED_64_MAX:
            canonical_bytes += len(str(item))
            return item
        if type(item) is str:
            result = text(item, maximum_bytes, minimum=0)
            utf8_bytes = len(result.encode("utf-8"))
            bytes_seen += utf8_bytes
            if bytes_seen > maximum_bytes:
                raise OAuthContractValidationError("oauth_json_limit")
            # Canonical v1 uses six-byte escapes for every C0 control character.
            canonical_bytes += (
                2
                + utf8_bytes
                + result.count('"')
                + result.count("\\")
                + 5 * len(_OAUTH_CANONICAL_C0.findall(result))
            )
            return result
        if isinstance(item, Mapping):
            result = {}
            for key, child in item.items():
                if type(key) is not str or key in result:
                    raise OAuthContractValidationError("oauth_json_invalid")
                result[visit(key, depth + 1)] = visit(child, depth + 1)
            canonical_bytes += 2 + len(result) + max(0, len(result) - 1)
            return result
        if type(item) is list or isinstance(item, FrozenJsonArray):
            if len(item) > MAX_JSON_NODES:
                raise OAuthContractValidationError("oauth_json_limit")
            result = [visit(child, depth + 1) for child in item]
            canonical_bytes += 2 + max(0, len(result) - 1)
            return result
        raise OAuthContractValidationError("oauth_json_invalid")

    result = visit(value, 1)
    # Keep this after validation so oversized encoding cannot mask invalid input.
    if canonical_bytes > maximum_bytes:
        raise OAuthContractValidationError("oauth_json_limit")
    return freeze_json_like(result)


def parse_protocol_json(value, *, maximum_bytes=MAX_METADATA_BYTES):
    if type(value) is not bytes or not 1 <= len(value) <= maximum_bytes:
        raise OAuthContractValidationError("oauth_json_limit")

    def pairs(items):
        result = {}
        for key, item in items:
            if key in result:
                raise OAuthContractValidationError("oauth_json_duplicate_key")
            result[key] = item
        return result

    def integer(source):
        if len(source) > 20 or source == "-0":
            raise OAuthContractValidationError("oauth_json_number_invalid")
        return int(source)

    def reject_number(_):
        raise OAuthContractValidationError("oauth_json_number_invalid")

    try:
        source = value.decode("utf-8", errors="strict")
        # Reject excess nesting before allocating a parsed tree. Escaped quotes
        # and braces inside strings never alter this depth.
        depth, quoted, escaped = 0, False, False
        for character in source:
            if quoted:
                if escaped:
                    escaped = False
                elif character == "\\":
                    escaped = True
                elif character == '"':
                    quoted = False
            elif character == '"':
                quoted = True
            elif character in "[{":
                depth += 1
                if depth > MAX_JSON_DEPTH:
                    raise OAuthContractValidationError("oauth_json_limit")
            elif character in "]}":
                depth -= 1
        result = json.loads(
            source,
            object_pairs_hook=pairs,
            parse_int=integer,
            parse_float=reject_number,
            parse_constant=reject_number,
        )
        return bounded_value(result, maximum_bytes=maximum_bytes)
    except OAuthContractValidationError:
        raise
    except ValueError, UnicodeError, RecursionError:
        raise OAuthContractValidationError("oauth_json_invalid") from None
