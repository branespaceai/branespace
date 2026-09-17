"""Immutable public registration inputs. Host provenance admission remains mandatory."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from branespace.kernel.domain.substrate.connections import (
    ConnectionValidationError,
    validate_dotted_identifier,
    validate_secret_requirement_name,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

from ._effects import OAUTH_AUTHORIZATION_PROFILE_ID
from ._endpoints import canonical_oauth_endpoint, canonical_oauth_issuer
from ._values import (
    MAX_SCOPE_COUNT,
    OAuthContractValidationError,
    bounded_value,
    digest,
    identity,
    record,
    text,
    value_digest,
)

OAUTH_CLIENT_REGISTRATION_SCHEMA_ID = "connection.authorization.oauth.client_registration.v1"
OAUTH_CLIENT_REGISTRATION_DECLARATION_SCHEMA_ID = (
    "connection.authorization.oauth.client_registration_declaration.v1"
)
OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION = (
    "connection.authorization.oauth.client_registration.source.v1"
)

_CONFIGURATION_FIELDS = frozenset(
    (
        "connection_type_id",
        "connection_type_declaration_digest",
        "authorization_profile_id",
        "authorization_profile_digest",
        "issuer",
        "protected_resource",
        "client_id",
        "client_class",
        "callback_uri",
        "token_endpoint_auth_method",
        "default_scopes",
        "allowed_scopes",
        "scope_derivation_policy",
        "audience_mechanism",
        "issuer_response_validation",
        "endpoint_setting_field",
        "client_secret_requirement",
    )
)
_DECLARATION_FIELDS = _CONFIGURATION_FIELDS | {
    "schema_id",
    "schema_version",
    "declaration_id",
    "declaring_plugin_id",
    "release_coordinate",
}
_REGISTRATION_FIELDS = _CONFIGURATION_FIELDS | {
    "schema_id",
    "schema_version",
    "registration_id",
    "slot_digest",
    "origin",
}
_PLUGIN_ORIGIN_FIELDS = frozenset(
    (
        "origin_class",
        "declaring_plugin_id",
        "release_coordinate",
        "activated_manifest_digest",
        "declaration_id",
        "declaration_digest",
    )
)
_OPERATOR_ORIGIN_FIELDS = frozenset(
    (
        "origin_class",
        "remote_source_brane_id",
        "source_revision",
        "source_content_digest",
        "source_relation_digest",
        "command_operation_id",
    )
)


def _invalid():
    raise OAuthContractValidationError("oauth_client_registration_invalid")


def _identifier(value):
    text(value, 255)
    try:
        return validate_dotted_identifier("registration_coordinate", value)
    except ConnectionValidationError:
        _invalid()


def _release(value):
    text(value, 255)
    if value != value.strip() or any(not 33 <= ord(char) <= 126 for char in value):
        _invalid()


def _scopes(value):
    if not isinstance(value, FrozenJsonArray) or len(value) > MAX_SCOPE_COUNT:
        _invalid()
    scopes = []
    for item in value:
        if type(item) is not str or re.fullmatch(r"[\x21\x23-\x5B\x5D-\x7E]{1,128}", item) is None:
            _invalid()
        scopes.append(item)
    if scopes != sorted(set(scopes)):
        _invalid()
    return set(scopes)


def _callback(value):
    text(value, 2048)
    if not value.isascii() or not re.fullmatch(
        r"http://(?:127\.0\.0\.1|\[::1\]):[1-9][0-9]{0,4}/[^?#]*", value
    ):
        _invalid()
    try:
        parsed = urlsplit(value)
        if not 1 <= parsed.port <= 65535:
            _invalid()
        # The host additionally requires its exact fixed callback. This pure
        # grammar cannot admit a caller's arbitrary loopback path as that route.
        path_uri = "https://callback.example" + parsed.path
        if canonical_oauth_endpoint(path_uri) != path_uri:
            _invalid()
    except ValueError:
        _invalid()


def _configuration(value):
    if (
        type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or value["authorization_profile_id"] != OAUTH_AUTHORIZATION_PROFILE_ID
        or value["scope_derivation_policy"] != "default"
        or value["audience_mechanism"] != "rfc8707_single_resource"
        or value["issuer_response_validation"] != "rfc9207_required"
        or value["client_class"] not in ("public", "confidential")
    ):
        _invalid()
    _identifier(value["connection_type_id"])
    for name in ("connection_type_declaration_digest", "authorization_profile_digest"):
        digest(value[name])
    if canonical_oauth_issuer(value["issuer"]) != value["issuer"]:
        _invalid()
    if canonical_oauth_endpoint(value["protected_resource"]) != value["protected_resource"]:
        _invalid()
    text(value["client_id"], 1024)
    if any(not 32 <= ord(char) <= 126 for char in value["client_id"]):
        _invalid()
    _callback(value["callback_uri"])
    if not _scopes(value["default_scopes"]) <= _scopes(value["allowed_scopes"]):
        _invalid()
    text(value["endpoint_setting_field"], 255)
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,254}", value["endpoint_setting_field"]):
        _invalid()
    if value["client_class"] == "public":
        if (
            value["token_endpoint_auth_method"] != "none"
            or value["client_secret_requirement"] is not None
        ):
            _invalid()
    else:
        if value["token_endpoint_auth_method"] not in ("client_secret_basic", "client_secret_post"):
            _invalid()
        text(value["client_secret_requirement"], 255)
        try:
            validate_secret_requirement_name(value["client_secret_requirement"])
        except ConnectionValidationError:
            _invalid()


def _slot(value):
    origin = value["origin"]
    if not isinstance(origin, Mapping):
        _invalid()
    if origin.get("origin_class") == "plugin_declaration":
        origin = record(origin, _PLUGIN_ORIGIN_FIELDS)
        _identifier(origin["declaring_plugin_id"])
        _identifier(origin["declaration_id"])
        _release(origin["release_coordinate"])
        digest(origin["activated_manifest_digest"])
        digest(origin["declaration_digest"])
        return {
            "origin_class": "plugin_declaration",
            "declaring_plugin_id": origin["declaring_plugin_id"],
            "connection_type_id": value["connection_type_id"],
            "declaration_id": origin["declaration_id"],
        }
    if origin.get("origin_class") == "local_operator":
        origin = record(origin, _OPERATOR_ORIGIN_FIELDS)
        identity(origin["remote_source_brane_id"])
        identity(origin["command_operation_id"])
        if type(origin["source_revision"]) is not int or not 1 <= origin["source_revision"] < 2**63:
            _invalid()
        digest(origin["source_content_digest"])
        digest(origin["source_relation_digest"])
        return {
            "origin_class": "local_operator",
            "remote_source_brane_id": origin["remote_source_brane_id"],
        }
    _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class OAuthClientRegistrationDeclaration:
    payload: Mapping

    def __post_init__(self):
        value = record(bounded_value(self.payload, maximum_bytes=32_768), _DECLARATION_FIELDS)
        if value["schema_id"] != OAUTH_CLIENT_REGISTRATION_DECLARATION_SCHEMA_ID:
            _invalid()
        _configuration(value)
        _identifier(value["declaration_id"])
        _identifier(value["declaring_plugin_id"])
        _release(value["release_coordinate"])
        object.__setattr__(self, "payload", bounded_value(value, maximum_bytes=32_768))

    @property
    def digest(self):
        return value_digest(OAUTH_CLIENT_REGISTRATION_DECLARATION_SCHEMA_ID, self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class OAuthClientRegistration:
    """Closed metadata value; construction is not host publication or currentness."""

    payload: Mapping

    def __post_init__(self):
        value = record(bounded_value(self.payload, maximum_bytes=32_768), _REGISTRATION_FIELDS)
        if value["schema_id"] != OAUTH_CLIENT_REGISTRATION_SCHEMA_ID:
            _invalid()
        _configuration(value)
        identity(value["registration_id"])
        expected_slot = value_digest(
            "connection.authorization.oauth.client_registration.slot.v1", _slot(value)
        )
        if value["slot_digest"] != expected_slot:
            _invalid()
        object.__setattr__(self, "payload", bounded_value(value, maximum_bytes=32_768))

    @property
    def digest(self):
        return value_digest(OAUTH_CLIENT_REGISTRATION_SCHEMA_ID, self.payload)
