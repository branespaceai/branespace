"""Registration lineage is independent of release/source revisions and remote observations."""

from __future__ import annotations

import unittest
from uuid import uuid4

from branespace.kernel.services.connections.oauth._protocol.values import (
    value_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
    OAUTH_CLIENT_REGISTRATION_DECLARATION_SCHEMA_ID,
    OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
    OAuthClientRegistration,
    OAuthClientRegistrationDeclaration,
    OAuthContractValidationError,
)

DIGEST = "sha256:" + "1" * 64
OTHER_DIGEST = "sha256:" + "2" * 64
PLUGIN = "ai.branespace.fixture.remote"


def configuration():
    return {
        "connection_type_id": PLUGIN + ".connection",
        "connection_type_declaration_digest": DIGEST,
        "authorization_profile_id": OAUTH_AUTHORIZATION_PROFILE_ID,
        "authorization_profile_digest": DIGEST,
        "issuer": "https://issuer.example/tenant",
        "protected_resource": "https://resource.example/workspace",
        "client_id": "fixture-public-client",
        "client_class": "public",
        "callback_uri": "http://127.0.0.1:8181/v1/connections/oauth/callback",
        "token_endpoint_auth_method": "none",
        "default_scopes": ["read"],
        "allowed_scopes": ["read", "write"],
        "scope_derivation_policy": "default",
        "audience_mechanism": "rfc8707_single_resource",
        "issuer_response_validation": "rfc9207_required",
        "endpoint_setting_field": "endpoint_url",
        "client_secret_requirement": None,
    }


def declaration_payload():
    return configuration() | {
        "schema_id": OAUTH_CLIENT_REGISTRATION_DECLARATION_SCHEMA_ID,
        "schema_version": 1,
        "declaration_id": PLUGIN + ".oauth_client",
        "declaring_plugin_id": PLUGIN,
        "release_coordinate": "0.1.0",
    }


def plugin_origin():
    return {
        "origin_class": "plugin_declaration",
        "declaring_plugin_id": PLUGIN,
        "release_coordinate": "0.1.0",
        "activated_manifest_digest": DIGEST,
        "declaration_id": PLUGIN + ".oauth_client",
        "declaration_digest": OAuthClientRegistrationDeclaration(declaration_payload()).digest,
    }


def operator_origin():
    return {
        "origin_class": "local_operator",
        "remote_source_brane_id": str(uuid4()),
        "source_revision": 1,
        "source_content_digest": DIGEST,
        "source_relation_digest": DIGEST,
        "command_operation_id": str(uuid4()),
    }


def registration_payload(origin=None, *, registration_id=None):
    origin = plugin_origin() if origin is None else origin
    value = configuration() | {
        "schema_id": OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
        "schema_version": 1,
        "registration_id": str(uuid4()) if registration_id is None else registration_id,
        "origin": origin,
    }
    slot = (
        {
            "origin_class": "plugin_declaration",
            "declaring_plugin_id": origin["declaring_plugin_id"],
            "connection_type_id": value["connection_type_id"],
            "declaration_id": origin["declaration_id"],
        }
        if origin["origin_class"] == "plugin_declaration"
        else {
            "origin_class": "local_operator",
            "remote_source_brane_id": origin["remote_source_brane_id"],
        }
    )
    value["slot_digest"] = value_digest(
        "connection.authorization.oauth.client_registration.slot.v1", slot
    )
    return value


class OAuthClientRegistrationTests(unittest.TestCase):
    def test_canonical_scope_ceiling_and_fixed_audience_policy_cannot_be_widened(self):
        value = registration_payload()
        for changes in (
            {"default_scopes": ["admin"]},
            {"default_scopes": ["read", "read"]},
            {"allowed_scopes": ["write", "read"]},
            {"default_scopes": ["read write"]},
            {"default_scopes": ["a\\b"]},
            {"allowed_scopes": ["a" * 129]},
            {"allowed_scopes": ["scope" + str(i).zfill(3) for i in range(513)]},
            {"scope_derivation_policy": "remote"},
            {"audience_mechanism": "none"},
            {"issuer_response_validation": "optional"},
            {"schema_version": True},
        ):
            with self.subTest(changes=changes), self.assertRaises(OAuthContractValidationError):
                OAuthClientRegistration(value | changes)
        self.assertEqual(
            list(
                OAuthClientRegistration(
                    value | {"default_scopes": [], "allowed_scopes": []}
                ).payload["allowed_scopes"]
            ),
            [],
        )

    def test_destination_callback_and_client_identifier_grammar_is_bounded(self):
        value = registration_payload()
        for field, invalid in (
            ("protected_resource", "https://resource.example/workspace?audience=other"),
            ("client_id", "x" * 1025),
            ("client_id", "synthetic\nheader"),
            ("callback_uri", "http://localhost:8181/v1/connections/oauth/callback"),
            ("callback_uri", "http://127.0.0.1:08181/v1/connections/oauth/callback"),
            ("callback_uri", "http://127.0.0.1:8181/v1/%2Fcallback"),
            ("callback_uri", "http://127.0.0.1:8181/v1/callback?state=synthetic"),
            ("callback_uri", "https://remote.example/callback"),
            ("callback_uri", "http://127.0.0.1:65536/callback"),
            ("endpoint_setting_field", "settings.endpoint"),
        ):
            with (
                self.subTest(field=field, invalid=invalid),
                self.assertRaises(OAuthContractValidationError),
            ):
                OAuthClientRegistration(value | {field: invalid})
        self.assertIsInstance(
            OAuthClientRegistration(
                value | {"callback_uri": "http://[::1]:8181/v1/connections/oauth/callback"}
            ),
            OAuthClientRegistration,
        )
