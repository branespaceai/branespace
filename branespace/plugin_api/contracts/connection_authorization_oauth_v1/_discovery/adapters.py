"""Exact inert metadata adapters and their acyclic release-local commitments."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .._protocol.effects import OAUTH_AUTHORIZATION_PROFILE_ID
from .._protocol.profile import STANDARD_OAUTH_AUTHORIZATION_PROFILE
from .._protocol.registration import _identifier
from .._protocol.values import (
    OAuthContractValidationError,
    bounded_value,
    digest,
    record,
    value_digest,
)
from .metadata import (
    _ADAPTER_FIELDS,
    _DOCUMENT_FIELDS,
    _RESOURCE_OPTIONAL,
    _RESOURCE_REQUIRED,
    _SERVER_OPTIONAL,
    _SERVER_REQUIRED,
    OAuthPublicMetadataRequest,
    OAuthPublicMetadataResult,
)

OAUTH_PUBLIC_METADATA_ADAPTER_SCHEMA_ID = (
    "connection.authorization.oauth.public_metadata_adapter.v1"
)
OAUTH_PUBLIC_METADATA_RUNTIME_SCHEMA_ID = (
    "connection.authorization.oauth.public_metadata_runtime.v1"
)
OAUTH_PUBLIC_METADATA_MEMBRANE_ID = "connection.authorization.oauth.public_metadata_membrane.v1"
OAUTH_PUBLIC_METADATA_MEMBRANE_REVISION = 1


def _schema(schema_id):
    return bounded_value(
        {
            "schema_id": schema_id,
            "schema_version": 1,
            "required_fields": sorted(_ADAPTER_FIELDS),
            "constant_fields": {
                "schema_id": schema_id,
                "schema_version": 1,
                "authorization_profile_id": OAUTH_AUTHORIZATION_PROFILE_ID,
            },
            "digest_fields": ["authorization_profile_digest", "connection_type_declaration_digest"],
            "bounded_text_fields": {"connection_type_id": 255},
            "document": {
                "required_fields": sorted(_DOCUMENT_FIELDS),
                "role_fields": {
                    "protected_resource": {
                        "required": sorted(_RESOURCE_REQUIRED),
                        "optional": sorted(_RESOURCE_OPTIONAL),
                    },
                    "authorization_server": {
                        "required": sorted(_SERVER_REQUIRED),
                        "optional": sorted(_SERVER_OPTIONAL),
                    },
                },
            },
            "maximum_bytes": 131072,
            "maximum_depth": 16,
            "maximum_nodes": 4096,
        }
    )


OAUTH_PUBLIC_METADATA_REQUEST_SCHEMA = _schema(OAuthPublicMetadataRequest.SCHEMA_ID)
OAUTH_PUBLIC_METADATA_RESULT_SCHEMA = _schema(OAuthPublicMetadataResult.SCHEMA_ID)
OAUTH_PUBLIC_METADATA_REQUEST_SCHEMA_DIGEST = value_digest(
    OAuthPublicMetadataRequest.SCHEMA_ID + ".schema.v1", OAUTH_PUBLIC_METADATA_REQUEST_SCHEMA
)
OAUTH_PUBLIC_METADATA_RESULT_SCHEMA_DIGEST = value_digest(
    OAuthPublicMetadataResult.SCHEMA_ID + ".schema.v1", OAUTH_PUBLIC_METADATA_RESULT_SCHEMA
)
OAUTH_PUBLIC_METADATA_MEMBRANE = bounded_value(
    {
        "schema_id": OAUTH_PUBLIC_METADATA_MEMBRANE_ID,
        "revision": OAUTH_PUBLIC_METADATA_MEMBRANE_REVISION,
        "request_schema_digest": OAUTH_PUBLIC_METADATA_REQUEST_SCHEMA_DIGEST,
        "result_schema_digest": OAUTH_PUBLIC_METADATA_RESULT_SCHEMA_DIGEST,
        "authorization_profile_digest": STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest,
        "document_validation": "standard_public_metadata_v1",
        "result_validation": "complete_supplied_evidence_equal_v1",
    }
)
OAUTH_PUBLIC_METADATA_MEMBRANE_DIGEST = value_digest(
    OAUTH_PUBLIC_METADATA_MEMBRANE_ID, OAUTH_PUBLIC_METADATA_MEMBRANE
)
_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "adapter_id",
        "adapter_plugin_id",
        "connection_type_owner_plugin_id",
        "connection_type_id",
        "connection_type_declaration_digest",
        "authorization_profile_id",
        "authorization_profile_digest",
        "membrane_id",
        "membrane_revision",
        "request_schema_digest",
        "result_schema_digest",
        "runtime_contribution_id",
        "runtime_contribution_digest",
    )
)
_RUNTIME_FIELDS = _FIELDS - {"schema_id", "schema_version", "runtime_contribution_digest"}


def oauth_metadata_runtime_contribution_digest(fields):
    """The descriptor preimage excludes its own digest and its containing activated release."""
    value = record(bounded_value(fields, maximum_bytes=8192), _RUNTIME_FIELDS)
    return value_digest(OAUTH_PUBLIC_METADATA_RUNTIME_SCHEMA_ID, value)


@dataclass(frozen=True, slots=True, repr=False)
class OAuthPublicMetadataAdapter:
    payload: Mapping

    def __post_init__(self):
        value = record(bounded_value(self.payload, maximum_bytes=8192), _FIELDS)
        if (
            value["schema_id"] != OAUTH_PUBLIC_METADATA_ADAPTER_SCHEMA_ID
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
            or value["authorization_profile_id"] != OAUTH_AUTHORIZATION_PROFILE_ID
            or value["authorization_profile_digest"] != STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest
            or value["membrane_id"] != OAUTH_PUBLIC_METADATA_MEMBRANE_ID
            or type(value["membrane_revision"]) is not int
            or value["membrane_revision"] != OAUTH_PUBLIC_METADATA_MEMBRANE_REVISION
            or (value["request_schema_digest"], value["result_schema_digest"])
            not in (
                (
                    OAUTH_PUBLIC_METADATA_REQUEST_SCHEMA_DIGEST,
                    OAUTH_PUBLIC_METADATA_RESULT_SCHEMA_DIGEST,
                ),
                # Decode the exact descriptor pair already present in canonical events.
                (
                    "sha256:5e8167d5d65617204844bb1e3bd0964a3b517a0ac50cc58590f734849238379b",
                    "sha256:f78511f80b6b314f02b7833334bdd8640f813bb7d01abe3cbb2714e4751daac6",
                ),
            )
        ):
            raise OAuthContractValidationError("oauth_metadata_adapter_descriptor_invalid")
        for name, item in value.items():
            if name.endswith("digest"):
                digest(item)
            elif name.endswith("id"):
                _identifier(item)
        if value["runtime_contribution_digest"] != oauth_metadata_runtime_contribution_digest(
            {name: value[name] for name in _RUNTIME_FIELDS}
        ):
            raise OAuthContractValidationError("oauth_metadata_adapter_descriptor_invalid")
        object.__setattr__(self, "payload", bounded_value(value, maximum_bytes=8192))

    @property
    def digest(self):
        return value_digest(OAUTH_PUBLIC_METADATA_ADAPTER_SCHEMA_ID, self.payload)
