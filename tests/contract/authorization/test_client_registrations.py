"""Registration lineage is independent of release/source revisions and remote observations."""

from __future__ import annotations

import unittest
from uuid import uuid4

from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
    OAUTH_CLIENT_REGISTRATION_DECLARATION_SCHEMA_ID,
    OAUTH_CLIENT_REGISTRATION_SCHEMA_ID,
    OAuthClientRegistration,
    OAuthClientRegistrationDeclaration,
    OAuthContractValidationError,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._values import value_digest
from tests.contract.authorization.test_oauth_contracts import frozen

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
    def test_record_and_declaration_configuration_fields_match_the_exact_companion(self):
        expected = frozen("Frozen registration records and slot revisions")
        self.assertEqual(sorted(configuration()), expected)
        declaration = OAuthClientRegistrationDeclaration(declaration_payload())
        registration = OAuthClientRegistration(registration_payload())
        self.assertEqual(
            set(declaration.payload),
            set(expected)
            | {
                "schema_id",
                "schema_version",
                "declaration_id",
                "declaring_plugin_id",
                "release_coordinate",
            },
        )
        self.assertEqual(
            set(registration.payload),
            set(expected)
            | {
                "schema_id",
                "schema_version",
                "registration_id",
                "slot_digest",
                "origin",
            },
        )

    def test_plugin_activation_provenance_is_downstream_of_the_inert_declaration(self):
        source = OAuthClientRegistrationDeclaration(declaration_payload())
        first = OAuthClientRegistration(registration_payload())
        origin = dict(first.payload["origin"], activated_manifest_digest=OTHER_DIGEST)
        changed = OAuthClientRegistration(dict(first.payload, origin=origin))
        self.assertEqual(first.payload["origin"]["declaration_digest"], source.digest)
        self.assertEqual(changed.payload["origin"]["declaration_digest"], source.digest)
        self.assertNotEqual(first.digest, changed.digest)
        self.assertEqual(first.payload["slot_digest"], changed.payload["slot_digest"])
        for field in (
            "activated_manifest_digest",
            "registration_id",
            "registration_digest",
            "issuer_selection_digest",
        ):
            with self.assertRaises(OAuthContractValidationError):
                OAuthClientRegistrationDeclaration(dict(source.payload, **{field: DIGEST}))

    def test_release_replacement_keeps_slot_and_changes_the_full_commitment(self):
        value = registration_payload()
        first = OAuthClientRegistration(value)
        changed = OAuthClientRegistration(
            value
            | {
                "origin": dict(
                    value["origin"], release_coordinate="0.2.0", declaration_digest=OTHER_DIGEST
                )
            }
        )
        self.assertEqual(first.payload["slot_digest"], changed.payload["slot_digest"])
        self.assertNotEqual(first.digest, changed.digest)
        other = registration_payload(
            dict(plugin_origin(), declaration_id=PLUGIN + ".second_client")
        )
        self.assertNotEqual(
            first.payload["slot_digest"], OAuthClientRegistration(other).payload["slot_digest"]
        )

    def test_source_revision_and_command_change_keep_the_operator_slot(self):
        value = registration_payload(operator_origin())
        first = OAuthClientRegistration(value)
        changed_origin = dict(
            value["origin"],
            source_revision=2,
            source_content_digest=OTHER_DIGEST,
            command_operation_id=str(uuid4()),
        )
        changed = OAuthClientRegistration(value | {"origin": changed_origin})
        self.assertEqual(first.payload["slot_digest"], changed.payload["slot_digest"])
        self.assertNotEqual(first.digest, changed.digest)
        other = OAuthClientRegistration(registration_payload(operator_origin()))
        self.assertNotEqual(first.payload["slot_digest"], other.payload["slot_digest"])

    def test_provenance_variants_cannot_mix_or_fabricate_the_slot(self):
        for origin in (plugin_origin(), operator_origin()):
            value = registration_payload(origin)
            other = (
                operator_origin()
                if origin["origin_class"] == "plugin_declaration"
                else plugin_origin()
            )
            for key, item in other.items():
                if key == "origin_class":
                    continue
                with self.subTest(key=key), self.assertRaises(OAuthContractValidationError):
                    OAuthClientRegistration(value | {"origin": origin | {key: item}})
            with self.assertRaises(OAuthContractValidationError):
                OAuthClientRegistration(value | {"slot_digest": OTHER_DIGEST})
        for revision in (True, 0, -1, 2**63, "1"):
            value = registration_payload(dict(operator_origin(), source_revision=revision))
            with self.assertRaises(OAuthContractValidationError):
                OAuthClientRegistration(value)

    def test_public_and_confidential_client_requirements_are_closed(self):
        value = registration_payload()
        for changes in (
            {"client_secret_requirement": "client_secret"},
            {"token_endpoint_auth_method": "client_secret_post"},
            {"client_class": "confidential"},
            {
                "client_class": "confidential",
                "token_endpoint_auth_method": "private_key_jwt",
                "client_secret_requirement": "secret",
            },
            {
                "client_class": "confidential",
                "token_endpoint_auth_method": "client_secret_basic",
                "client_secret_requirement": "os:arbitrary-coordinate",
            },
            {"client_secret": "synthetic-secret-must-not-be-recorded"},
        ):
            with (
                self.subTest(changes=changes),
                self.assertRaises(OAuthContractValidationError) as caught,
            ):
                OAuthClientRegistration(value | changes)
            self.assertNotIn("synthetic-secret", str(caught.exception))
        for method in ("client_secret_basic", "client_secret_post"):
            record = OAuthClientRegistration(
                value
                | {
                    "client_class": "confidential",
                    "token_endpoint_auth_method": method,
                    "client_secret_requirement": "client_secret",
                }
            )
            self.assertEqual(record.payload["client_secret_requirement"], "client_secret")

    def test_canonical_scope_ceiling_and_fixed_audience_policy_cannot_be_widened(self):
        value = registration_payload()
        for changes in (
            {"default_scopes": ["admin"]},
            {"default_scopes": ["read", "read"]},
            {"allowed_scopes": ["write", "read"]},
            {"default_scopes": ["read write"]},
            {"default_scopes": ["a\\b"]},
            {"allowed_scopes": ["a" * 129]},
            {"allowed_scopes": ["scope" + str(i).zfill(3) for i in range(65)]},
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
            ("issuer", "https://ISSUER.example/tenant"),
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

    def test_values_snapshot_the_inputs_and_hash_every_registration_parent(self):
        value = registration_payload()
        original = OAuthClientRegistration(value)
        for field, changed in (
            ("connection_type_declaration_digest", OTHER_DIGEST),
            ("authorization_profile_digest", OTHER_DIGEST),
            ("issuer", "https://other.example"),
            ("protected_resource", "https://other.example/"),
            ("client_id", "different-client"),
            ("default_scopes", ["write"]),
            ("callback_uri", "http://127.0.0.1:8282/v1/connections/oauth/callback"),
        ):
            self.assertNotEqual(
                original.digest,
                OAuthClientRegistration(dict(original.payload, **{field: changed})).digest,
            )
        value["default_scopes"].append("write")
        value["origin"]["release_coordinate"] = "99.0.0"
        self.assertEqual(list(original.payload["default_scopes"]), ["read"])
        self.assertEqual(original.payload["origin"]["release_coordinate"], "0.1.0")
