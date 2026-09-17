"""Public metadata stays bounded and complete before the host can select an issuer."""

from __future__ import annotations

import hashlib
import json
import unittest

from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
    OAuthContractValidationError,
    OAuthPublicMetadataDocument,
    OAuthPublicMetadataRequest,
    OAuthPublicMetadataResult,
    oauth_metadata_candidate_uri,
    validate_oauth_metadata_result,
)
from tests.contract.authorization.test_oauth_contracts import frozen

RESOURCE = "https://resource.example/workspace"
ISSUER = "https://issuer.example/tenant"
SOURCE = "https://resource.example/.well-known/oauth-protected-resource/workspace"


def resource_document(**changes):
    return {"resource": RESOURCE, "authorization_servers": [ISSUER]} | changes


def document(value=None, *, role="protected_resource", source_uri=SOURCE):
    return OAuthPublicMetadataDocument.from_bytes(
        json.dumps(resource_document() if value is None else value).encode(),
        metadata_role=role,
        source_uri=source_uri,
    )


def adapter_request(value):
    return OAuthPublicMetadataRequest(
        {
            "schema_id": OAuthPublicMetadataRequest.SCHEMA_ID,
            "schema_version": 1,
            "authorization_profile_id": OAUTH_AUTHORIZATION_PROFILE_ID,
            "authorization_profile_digest": "sha256:" + "1" * 64,
            "connection_type_id": "ai.branespace.fixture.oauth.connection",
            "connection_type_declaration_digest": "sha256:" + "2" * 64,
            "document": value.payload,
        }
    )


class OAuthPublicMetadataTests(unittest.TestCase):
    def test_large_public_scope_catalogs_keep_the_same_bounded_vocabulary(self):
        scopes = [f"resource{i:03}:read" for i in range(512)]
        observed = document(resource_document(scopes_supported=scopes))
        self.assertEqual(list(observed.payload["public_document"]["scopes_supported"]), scopes)
        with self.assertRaises(OAuthContractValidationError):
            document(resource_document(scopes_supported=scopes + ["overflow"]))

    def test_exact_public_projection_and_adapter_fields_match_the_companion(self):
        observed = document()
        sent = adapter_request(observed)
        result = OAuthPublicMetadataResult(
            dict(sent.payload, schema_id=OAuthPublicMetadataResult.SCHEMA_ID)
        )
        fields = frozen("Frozen public metadata normalization")
        self.assertEqual(
            fields["connection.authorization.oauth.public_metadata.document.v1"],
            sorted(observed.payload),
        )
        for value in (sent, result):
            self.assertEqual(fields[value.SCHEMA_ID], sorted(value.payload))

    def test_primary_well_known_locations_are_derived_from_the_identifier(self):
        for role, suffix in (
            ("protected_resource", "oauth-protected-resource"),
            ("authorization_server", "oauth-authorization-server"),
        ):
            for path, expected_path in (("/", ""), ("/tenant/", "/tenant"), ("/a/b", "/a/b")):
                self.assertEqual(
                    oauth_metadata_candidate_uri("https://example.com" + path, metadata_role=role),
                    "https://example.com/.well-known/" + suffix + expected_path,
                )
        for value, role in (
            ("https://example.com/resource?next=evil", "protected_resource"),
            ("https://example.com/" + "a" * 2020, "protected_resource"),
            (ISSUER, "browser_launch"),
        ):
            with self.assertRaises(OAuthContractValidationError):
                oauth_metadata_candidate_uri(value, metadata_role=role)

    def test_complete_original_server_order_is_preserved_and_private_extensions_are_absent(self):
        servers = ["https://z.example/", "HTTPS://A.EXAMPLE:443/tenant", ISSUER]
        raw = json.dumps(
            resource_document(
                authorization_servers=servers,
                client_secret="synthetic-remote-extension",
                registration_endpoint="https://irrelevant.example/register",
            )
        ).encode()
        observed = OAuthPublicMetadataDocument.from_bytes(
            raw, metadata_role="protected_resource", source_uri=SOURCE
        )
        self.assertEqual(
            list(observed.payload["public_document"]["authorization_servers"]), servers
        )
        self.assertEqual(
            set(observed.payload["public_document"]), {"resource", "authorization_servers"}
        )
        self.assertEqual(
            observed.payload["source_document_digest"], "sha256:" + hashlib.sha256(raw).hexdigest()
        )
        with self.assertRaises(TypeError):
            observed.payload["public_document"]["authorization_servers"][0] = (
                "https://changed.example"
            )

    def test_missing_malformed_or_literal_duplicate_server_lists_reject(self):
        for servers in (
            [],
            None,
            ISSUER,
            [ISSUER] * 2,
            ["https://" + str(index) + ".example" for index in range(17)],
            ["http://issuer.example"],
            ["https://127.0.0.1/issuer"],
            [5],
        ):
            with self.subTest(servers=servers), self.assertRaises(OAuthContractValidationError):
                document(resource_document(authorization_servers=servers))
        with self.assertRaises(OAuthContractValidationError):
            document({"resource": RESOURCE})

    def test_adapter_cannot_filter_reorder_replace_or_invent_provenance(self):
        original = document(resource_document(authorization_servers=["https://z.example", ISSUER]))
        sent = adapter_request(original)
        exact = dict(sent.payload, schema_id=OAuthPublicMetadataResult.SCHEMA_ID)
        self.assertEqual(
            validate_oauth_metadata_result(sent, OAuthPublicMetadataResult(exact)), original
        )
        for servers in (
            [ISSUER],
            [ISSUER, "https://z.example"],
            ["https://invented.example", ISSUER],
        ):
            proposed = document(resource_document(authorization_servers=servers))
            # Even a copied raw-document commitment cannot vouch for changed fields.
            proposed = OAuthPublicMetadataDocument(
                dict(
                    proposed.payload,
                    source_document_digest=original.payload["source_document_digest"],
                )
            )
            with self.assertRaises(OAuthContractValidationError):
                validate_oauth_metadata_result(
                    sent, OAuthPublicMetadataResult(exact | {"document": proposed.payload})
                )
        for field in ("authorization_profile_digest", "connection_type_declaration_digest"):
            with self.assertRaises(OAuthContractValidationError):
                validate_oauth_metadata_result(
                    sent, OAuthPublicMetadataResult(exact | {field: "sha256:" + "3" * 64})
                )

    def test_server_document_keeps_exact_issuer_and_rejects_coerced_support(self):
        value = {
            "issuer": ISSUER,
            "authorization_endpoint": "https://issuer.example/authorize",
            "token_endpoint": "https://issuer.example/token",
            "response_types_supported": ["code", "code token"],
            "code_challenge_methods_supported": ["S256"],
            "authorization_response_iss_parameter_supported": True,
        }
        source = oauth_metadata_candidate_uri(ISSUER, metadata_role="authorization_server")
        self.assertEqual(
            document(value, role="authorization_server", source_uri=source).payload[
                "public_document"
            ],
            value,
        )
        for field, invalid in (
            ("authorization_response_iss_parameter_supported", 1),
            ("authorization_response_iss_parameter_supported", "true"),
            ("code_challenge_methods_supported", ["S256", "S256"]),
            ("token_endpoint", "https://issuer.example/token?client_secret=synthetic"),
            ("scopes_supported", ["read write"]),
        ):
            with self.subTest(field=field), self.assertRaises(OAuthContractValidationError):
                document(value | {field: invalid}, role="authorization_server", source_uri=source)

    def test_extra_adapter_fields_and_unbounded_or_duplicate_raw_json_never_enter_membrane(self):
        sent = adapter_request(document())
        for field in ("code", "token", "callback", "headers", "vault", "network"):
            with self.assertRaises(OAuthContractValidationError):
                OAuthPublicMetadataRequest(dict(sent.payload, **{field: "synthetic"}))
        for raw in (
            b'{"resource":"https://a.example/","resource":"https://b.example/"}',
            b" " * 131_073,
            b'{"unknown":NaN}',
            b'{"unknown":' + b"[" * 17 + b"0" + b"]" * 17 + b"}",
        ):
            with self.assertRaises(OAuthContractValidationError):
                OAuthPublicMetadataDocument.from_bytes(
                    raw, metadata_role="protected_resource", source_uri=SOURCE
                )
