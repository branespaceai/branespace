"""The exact supported URI subset from ADR-160. This performs no DNS or I/O."""

from __future__ import annotations

import ipaddress
import re

from ._values import MAX_URI_BYTES, OAuthContractValidationError, text

_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_PATH_ASCII = _UNRESERVED | frozenset("!$&'()*+,;=:@/")


def _invalid():
    raise OAuthContractValidationError("oauth_endpoint_invalid")


def _canonical(value, *, issuer=False):
    value = text(value, MAX_URI_BYTES)
    if not value.isascii() or any(ord(char) <= 32 or ord(char) == 127 for char in value):
        _invalid()
    match = re.fullmatch(r"https://([^/?#]+)(/[^?#]*)?", value, re.IGNORECASE)
    if match is None:
        _invalid()
    authority, path = match[1], match[2] or ""
    host, separator, port = authority.partition(":")
    host = host.lower()
    labels = host.split(".")
    if len(host) > 253 or any(
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels
    ):
        _invalid()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        _invalid()
    if all(re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]+)", label) for label in labels):
        _invalid()
    if separator:
        if not re.fullmatch(r"[1-9][0-9]{0,4}", port) or int(port) > 65535:
            _invalid()
        if port != "443":
            host += ":" + port
    encoded, decoded, index = [], bytearray(), 0
    while index < len(path):
        char = path[index]
        if char == "%":
            pair = path[index + 1 : index + 3]
            if len(pair) != 2 or not re.fullmatch(r"[0-9A-Fa-f]{2}", pair):
                _invalid()
            byte = int(pair, 16)
            if byte < 32 or byte == 127 or chr(byte) in "/\\%":
                _invalid()
            decoded.append(byte)
            encoded.append(chr(byte) if chr(byte) in _UNRESERVED else "%" + pair.upper())
            index += 3
        else:
            if char not in _PATH_ASCII:
                _invalid()
            encoded.append(char)
            decoded.append(ord(char))
            index += 1
    try:
        decoded.decode("utf-8", errors="strict")
    except UnicodeError:
        _invalid()
    path = "".join(encoded)
    if "//" in path or any(segment in {".", ".."} for segment in path.split("/")):
        _invalid()
    # Issuers are identifiers: RFC 9207 requires literal comparison, even when
    # host case, a default port or percent encoding would normalize identically.
    return value if issuer else "https://" + host + path


def canonical_oauth_endpoint(value: str) -> str:
    return _canonical(value)


def canonical_oauth_issuer(value: str) -> str:
    return _canonical(value, issuer=True)


def oauth_resource_matches_endpoint(resource: str, endpoint: str) -> bool:
    resource = canonical_oauth_endpoint(resource)
    endpoint = canonical_oauth_endpoint(endpoint)
    return resource == endpoint or endpoint.startswith(resource.rstrip("/") + "/")
