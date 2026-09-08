"""The finite secretless input to an explicitly selected metadata normalizer."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import ClassVar
from urllib.parse import urlsplit

from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

from ._effects import OAUTH_AUTHORIZATION_PROFILE_ID
from ._endpoints import canonical_oauth_endpoint, canonical_oauth_issuer
from ._values import (
    OAuthContractValidationError,
    bounded_value,
    digest,
    parse_protocol_json,
    record,
    text,
    value_digest,
)

_RESOURCE_REQUIRED = frozenset(("resource", "authorization_servers"))
_RESOURCE_OPTIONAL = frozenset(("bearer_methods_supported", "scopes_supported"))
_SERVER_REQUIRED = frozenset(
    ("issuer", "authorization_endpoint", "token_endpoint", "response_types_supported")
)
_SERVER_OPTIONAL = frozenset(
    (
        "grant_types_supported",
        "code_challenge_methods_supported",
        "token_endpoint_auth_methods_supported",
        "authorization_response_iss_parameter_supported",
        "scopes_supported",
    )
)
_DOCUMENT_FIELDS = frozenset(
    ("metadata_role", "source_uri", "source_document_digest", "public_document")
)
_ADAPTER_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "authorization_profile_id",
        "authorization_profile_digest",
        "connection_type_id",
        "connection_type_declaration_digest",
        "document",
    )
)


def oauth_metadata_candidate_uri(identifier: str, *, metadata_role: str) -> str:
    """One RFC 9728/8414 candidate; no hint, fallback, redirect or network effect."""
    if metadata_role == "protected_resource":
        canonical = canonical_oauth_endpoint(identifier)
        suffix = "oauth-protected-resource"
    elif metadata_role == "authorization_server":
        canonical = canonical_oauth_issuer(identifier)
        suffix = "oauth-authorization-server"
    else:
        raise OAuthContractValidationError("oauth_metadata_role_invalid")
    if identifier != canonical:
        raise OAuthContractValidationError("oauth_metadata_identity_invalid")
    parsed = urlsplit(canonical)
    candidate = "https://" + parsed.netloc + "/.well-known/" + suffix + parsed.path.rstrip("/")
    return canonical_oauth_endpoint(candidate)


def _vocabulary(metadata_role):
    if metadata_role == "protected_resource":
        return _RESOURCE_REQUIRED, _RESOURCE_OPTIONAL
    if metadata_role == "authorization_server":
        return _SERVER_REQUIRED, _SERVER_OPTIONAL
    raise OAuthContractValidationError("oauth_metadata_role_invalid")


def _strings(value, *, maximum=64, allow_space=False):
    if (
        not (type(value) is list or isinstance(value, FrozenJsonArray))
        or not 1 <= len(value) <= maximum
    ):
        raise OAuthContractValidationError("oauth_metadata_array_invalid")
    items = []
    for item in value:
        text(item, 128)
        if (
            any(
                not (32 if allow_space else 33) <= ord(char) <= 126 or char in '\\"'
                for char in item
            )
            or item != item.strip()
        ):
            raise OAuthContractValidationError("oauth_metadata_array_invalid")
        if item in items:
            raise OAuthContractValidationError("oauth_metadata_array_invalid")
        items.append(item)
    return tuple(items)


def _validate_document(value, metadata_role):
    required, optional = _vocabulary(metadata_role)
    if not isinstance(value, Mapping) or not required <= set(value) <= required | optional:
        raise OAuthContractValidationError("oauth_metadata_document_invalid")
    if metadata_role == "protected_resource":
        if canonical_oauth_endpoint(value["resource"]) != value["resource"]:
            raise OAuthContractValidationError("oauth_metadata_identity_invalid")
        servers = value["authorization_servers"]
        if not isinstance(servers, FrozenJsonArray) or not 1 <= len(servers) <= 16:
            raise OAuthContractValidationError("oauth_metadata_candidates_invalid")
        # Preserve the complete original member for adapter comparison. Only
        # the host's downstream candidate commitment uses sorted canonical URIs.
        canonical = tuple(canonical_oauth_issuer(item) for item in servers)
        if len(set(canonical)) != len(canonical):
            raise OAuthContractValidationError("oauth_metadata_candidates_invalid")
    else:
        if canonical_oauth_issuer(value["issuer"]) != value["issuer"]:
            raise OAuthContractValidationError("oauth_metadata_identity_invalid")
        for name in ("authorization_endpoint", "token_endpoint"):
            canonical_oauth_endpoint(value[name])
    for name, item in value.items():
        if name == "authorization_response_iss_parameter_supported":
            if type(item) is not bool:
                raise OAuthContractValidationError("oauth_metadata_document_invalid")
        elif name.endswith("_supported"):
            _strings(item, allow_space=name == "response_types_supported")


@dataclass(frozen=True, slots=True, repr=False)
class OAuthPublicMetadataDocument:
    """Validated public fields plus raw-document provenance; grants no trust."""

    payload: Mapping

    def __post_init__(self):
        value = record(bounded_value(self.payload), _DOCUMENT_FIELDS)
        if canonical_oauth_endpoint(value["source_uri"]) != value["source_uri"]:
            raise OAuthContractValidationError("oauth_metadata_source_invalid")
        digest(value["source_document_digest"])
        _validate_document(value["public_document"], value["metadata_role"])
        object.__setattr__(self, "payload", bounded_value(value))

    @classmethod
    def from_bytes(cls, body: bytes, *, metadata_role: str, source_uri: str):
        document = parse_protocol_json(body)
        if not isinstance(document, Mapping):
            raise OAuthContractValidationError("oauth_metadata_document_invalid")
        required, optional = _vocabulary(metadata_role)
        # Unknown remote extensions do not cross the pure adapter membrane.
        # The complete bounded source still contributes to the source digest.
        return cls(
            {
                "metadata_role": metadata_role,
                "source_uri": source_uri,
                "source_document_digest": "sha256:" + hashlib.sha256(body).hexdigest(),
                "public_document": {
                    key: document[key] for key in required | optional if key in document
                },
            }
        )

    @property
    def digest(self):
        return value_digest(
            "connection.authorization.oauth.public_metadata.document.v1", self.payload
        )


@dataclass(frozen=True, slots=True, repr=False)
class _AdapterValue:
    payload: Mapping
    SCHEMA_ID: ClassVar[str]

    def __post_init__(self):
        value = record(bounded_value(self.payload), _ADAPTER_FIELDS)
        if (
            value["schema_id"] != self.SCHEMA_ID
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
            or value["authorization_profile_id"] != OAUTH_AUTHORIZATION_PROFILE_ID
        ):
            raise OAuthContractValidationError("oauth_metadata_adapter_invalid")
        for name in ("authorization_profile_digest", "connection_type_declaration_digest"):
            digest(value[name])
        text(value["connection_type_id"], 255)
        OAuthPublicMetadataDocument(value["document"])
        object.__setattr__(self, "payload", bounded_value(value))

    @property
    def digest(self):
        return value_digest(self.SCHEMA_ID, self.payload)


class OAuthPublicMetadataRequest(_AdapterValue):
    __slots__ = ()
    SCHEMA_ID = "connection.authorization.oauth.public_metadata.request.v1"


class OAuthPublicMetadataResult(_AdapterValue):
    __slots__ = ()
    SCHEMA_ID = "connection.authorization.oauth.public_metadata.result.v1"


def validate_oauth_metadata_result(request, result):
    """Require complete supplied evidence; the adapter cannot invent or select."""
    if (
        type(request) is not OAuthPublicMetadataRequest
        or type(result) is not OAuthPublicMetadataResult
    ):
        raise OAuthContractValidationError("oauth_metadata_adapter_invalid")
    if any(request.payload[key] != result.payload[key] for key in _ADAPTER_FIELDS - {"schema_id"}):
        raise OAuthContractValidationError("oauth_metadata_adapter_mismatch")
    return OAuthPublicMetadataDocument(result.payload["document"])
