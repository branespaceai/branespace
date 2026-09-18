"""Bounded MCP OAuth discovery rules; effects are supplied by a sealed host wire."""

from __future__ import annotations

import re

from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.metadata import (
    OAuthPublicMetadataDocument,
    oauth_metadata_candidate_uri,
    oauth_metadata_candidate_uris,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.endpoints import (
    canonical_oauth_endpoint,
    canonical_oauth_issuer,
    oauth_resource_matches_endpoint,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    bounded_value,
)

from .token import canonical_scopes

_TOKEN = r"[!#$%&'*+.^_`|~0-9A-Za-z-]+"
_PARAM = re.compile(rf'^({_TOKEN})\s*=\s*("(?:[^"\\\r\n]|\\[\x20-\x7e])*"|{_TOKEN})$')
MCP_DISCOVERY_BODY = b'{"jsonrpc":"2.0","id":"oauth-discovery","method":"tools/list","params":{}}'


def parse_bearer_challenge(header):
    """Parse quoted commas, escaped quotes and multiple HTTP authentication schemes."""
    if header is None:
        return None
    if (
        type(header) is not str
        or len(header) > 16384
        or any(ord(c) < 32 and c != "\t" or ord(c) > 126 for c in header)
    ):
        raise ValueError("oauth_challenge_invalid")
    pieces, start, quoted, escaped = [], 0, False, False
    for i, char in enumerate(header):
        if escaped:
            escaped = False
        elif quoted and char == "\\":
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif char == "," and not quoted:
            pieces.append(header[start:i].strip())
            start = i + 1
    if quoted or escaped:
        raise ValueError("oauth_challenge_invalid")
    pieces.append(header[start:].strip())
    challenges, active = [], None
    for piece in pieces:
        if not piece:
            raise ValueError("oauth_challenge_invalid")
        parameter = _PARAM.fullmatch(piece)
        if parameter is None:
            scheme = re.match(rf"^({_TOKEN})(?:\s+(.*))?$", piece)
            if scheme is None:
                raise ValueError("oauth_challenge_invalid")
            active = {} if scheme[1].lower() == "bearer" else None
            if active is not None:
                challenges.append(active)
            parameter = _PARAM.fullmatch(scheme[2] or "")
            if active is not None and scheme[2] and parameter is None:
                raise ValueError("oauth_challenge_invalid")
        if parameter is not None and active is not None:
            key, value = parameter[1].lower(), parameter[2]
            if key in active:
                raise ValueError("oauth_challenge_invalid")
            if value.startswith('"'):
                value = re.sub(r"\\(.)", r"\1", value[1:-1])
            active[key] = value
    if len(challenges) > 1:
        raise ValueError("oauth_challenge_ambiguous")
    if not challenges:
        return None
    raw, result = challenges[0], {}
    if "resource_metadata" in raw:
        uri = canonical_oauth_endpoint(raw["resource_metadata"])
        if uri != raw["resource_metadata"]:
            raise ValueError("oauth_challenge_invalid")
        result["resource_metadata"] = uri
    if "scope" in raw:
        result["scopes"] = canonical_scopes(raw["scope"])
    if raw.get("error") in ("invalid_token", "insufficient_scope", "invalid_request"):
        result["error"] = raw["error"]
    return bounded_value(result)


def metadata_candidates(identifier, *, metadata_role):
    return oauth_metadata_candidate_uris(identifier, metadata_role=metadata_role)


def discover_metadata(*, metadata_role, identifier, endpoint, exchange):
    """One bounded discovery effect, with exact retrieval provenance and no retries.

    ``exchange`` accepts only a method, public URL and fixed optional probe body.
    The host owns authorization, per-dispatch fencing, DNS, TLS and all limits.
    """
    candidates = metadata_candidates(identifier, metadata_role=metadata_role)
    attempts, challenge = [], None

    def read(method, uri, body=None):
        if len(attempts) >= 4:
            raise ValueError("oauth_discovery_limit")
        status, received, authenticate = exchange(method, uri, body)
        attempts.append({"uri": uri, "method": method, "status": status})
        return status, received, authenticate

    if metadata_role == "protected_resource":
        status, _, authenticate = read("POST", endpoint, MCP_DISCOVERY_BODY)
        if status in (401, 403):
            challenge = parse_bearer_challenge(authenticate)
        if challenge and "resource_metadata" in challenge:
            candidates = (challenge["resource_metadata"],)
    for uri in candidates:
        status, body, _ = read("GET", uri)
        if status == 404:
            continue
        if status != 200:
            raise ValueError("oauth_metadata_unavailable")
        document = OAuthPublicMetadataDocument.from_bytes(
            body, metadata_role=metadata_role, source_uri=uri
        )
        public = document.payload["public_document"]
        if metadata_role == "authorization_server":
            if public["issuer"] != canonical_oauth_issuer(identifier):
                raise ValueError("oauth_metadata_issuer_mismatch")
        elif not oauth_resource_matches_endpoint(public["resource"], endpoint):
            raise ValueError("oauth_metadata_resource_mismatch")
        return (
            status,
            body,
            bounded_value(
                {
                    "identifier": identifier,
                    "initial_uri": candidates[0]
                    if metadata_role == "authorization_server"
                    else oauth_metadata_candidate_uri(identifier, metadata_role=metadata_role),
                    "endpoint": endpoint,
                    "attempts": attempts,
                    "challenge": challenge,
                }
            ),
        )
    return 404, b"", None
