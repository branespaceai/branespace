"""Protocol-neutral, finite credential-reflection comparisons owned by host policy.

This check cannot authorize disclosure or replace recipient trust. A provider
cannot supply this defense for its own return path: Core must check both raw
and normalized material before admitting either into custody. No state, vault,
transport, OAuth protocol, or private comparison material is exported here.
"""

from __future__ import annotations

import base64
import hashlib
import re

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

_JSON_BYTE = re.compile(rb"\\u00([0-9a-fA-F]{2})")
_PERCENT_BYTE = re.compile(rb"%([0-9a-fA-F]{2})")
_HTML_SCALAR = re.compile(rb"&#([xX][0-9a-fA-F]+|[0-9]+);")
MAX_PRIVATE_COMPARISON_BYTES = 8192
BEARER_RESPONSE_GUARD_PROTOCOL = "connection.bearer_response_guard.v1"
BEARER_RESPONSE_GUARD_DIGEST = (
    "sha256:"
    + hashlib.sha256(
        canonical_json_bytes(
            {
                "protocol": BEARER_RESPONSE_GUARD_PROTOCOL,
                "value": {
                    "schema_version": 1,
                    "comparison_policy": "exact_fixed_wrappers_independent_single_pass",
                    "private_comparison_limit_bytes": MAX_PRIVATE_COMPARISON_BYTES,
                    "raw_mcp_limit_bytes": 1_048_576,
                },
            }
        )
    ).hexdigest()
)


class CredentialResponseUnavailable(ValueError):
    def __init__(self):
        super().__init__("credential_response_unavailable")


class CredentialReflectionBlocked(ValueError):
    def __init__(self):
        super().__init__("credential_reflection_blocked")


def require_unreflected_credential_response(
    *, private_value: bytes, response: bytes, maximum_bytes: int
) -> None:
    """Reject only with fixed diagnostics. Success supplies no admission handle.

    Each transformed candidate comes directly from the original bytes. This is
    deliberately not recursive decoding, content sanitization or secrecy proof.
    The host must additionally check currentness and persist reflection fencing.
    """
    if (
        type(private_value) is not bytes
        or not 1 <= len(private_value) <= MAX_PRIVATE_COMPARISON_BYTES
        or type(response) is not bytes
        or type(maximum_bytes) is not int
        or maximum_bytes < 1
        or len(response) > maximum_bytes
    ):
        raise CredentialResponseUnavailable
    standard, urlsafe = base64.b64encode(private_value), base64.urlsafe_b64encode(private_value)
    hex_value = private_value.hex().encode("ascii")
    patterns = frozenset(
        (
            private_value,
            standard,
            standard.rstrip(b"="),
            urlsafe,
            urlsafe.rstrip(b"="),
            hex_value,
            hex_value.upper(),
        )
    )

    def check(candidate):
        if len(candidate) > maximum_bytes:
            raise CredentialResponseUnavailable
        if any(pattern in candidate for pattern in patterns):
            raise CredentialReflectionBlocked

    check(response)
    for pattern, decode in (
        (_JSON_BYTE, _decode_byte),
        (_PERCENT_BYTE, _decode_byte),
        (_HTML_SCALAR, _decode_scalar),
    ):
        check(_decode_once(response, pattern, decode, maximum_bytes))


def _decode_byte(match):
    return bytes((int(match.group(1), 16),))


def _decode_scalar(match):
    digits = match.group(1)
    radix = 16 if digits[:1] in (b"x", b"X") else 10
    if radix == 16:
        digits = digits[1:]
    # Leading zeros never build an unbounded integer or encounter Python's
    # implementation-dependent decimal-string conversion limit.
    scalar = 0
    for digit in digits:
        scalar = scalar * radix + (digit - 48 if digit <= 57 else (digit | 32) - 87)
        if scalar > 0x10FFFF:
            raise CredentialResponseUnavailable
    if 0xD800 <= scalar <= 0xDFFF:
        raise CredentialResponseUnavailable
    return chr(scalar).encode("utf-8")


def _decode_once(original, pattern, decode, maximum_bytes):
    result = bytearray()
    cursor = 0
    for match in pattern.finditer(original):
        replacement = decode(match)
        if len(result) + match.start() - cursor + len(replacement) > maximum_bytes:
            raise CredentialResponseUnavailable
        result.extend(original[cursor : match.start()])
        result.extend(replacement)
        cursor = match.end()
    if len(result) + len(original) - cursor > maximum_bytes:
        raise CredentialResponseUnavailable
    result.extend(original[cursor:])
    return bytes(result)
