"""Complete evidence, independent commitments and exact first-read ancestry."""

from __future__ import annotations

import hashlib
import json
import unittest

from branespace.kernel.domain.external_authorizations.effects import ExternalEffectState
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthClientRegistration,
    OAuthMetadataDiscoveryApproval,
    OAuthPublicMetadataDocument,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._effect_events import (
    SERVER_RESERVED_FIELDS,
    OAuthMetadataEffectSnapshot,
    effect_event,
    replay_effect_event,
    trace_record,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._issuer_candidates import (
    CANDIDATES_FIELDS,
    CANDIDATES_MAX_BYTES,
    CANDIDATES_SCHEMA_ID,
    ISSUER_SELECTION_FIELDS,
    ISSUER_SELECTION_MAX_BYTES,
    ISSUER_SELECTION_SCHEMA_ID,
    OAuthAuthorizationServerCandidates,
    OAuthIssuerSelectionProof,
    metadata_document_result_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._metadata_effects import (
    SERVER_SCOPE_FIELDS,
    OAuthMetadataEffect,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._resource_bindings import (
    INDICATOR_SCHEMA_ID,
    OAuthResourceIndicator,
    oauth_protected_resource_digest,
    oauth_registration_issuer_digest,
)
from tests.contract.authorization.test_ceremony_records import EPOCH, OTHER, uid
from tests.contract.authorization.test_client_registrations import registration_payload
from tests.contract.authorization.test_metadata_effect_records import (
    SOURCES,
    discovering_operation,
    discovery_review,
    effect_payload,
)
from tests.contract.authorization.test_oauth_contracts import frozen

RESOURCE = "https://resource.example/workspace"
ISSUER = "https://issuer.example"


def candidate_review(value=None):
    value = discovery_review() if value is None else to_json_compatible(value)
    p = value["parents"]
    p["protected_resource_digest"] = oauth_protected_resource_digest(RESOURCE)
    p["registration_issuer_digest"] = oauth_registration_issuer_digest(ISSUER)
    p["resource_indicator_digest"] = OAuthResourceIndicator(
        {
            "schema_id": INDICATOR_SCHEMA_ID,
            "schema_version": 1,
            "audience_mechanism": "rfc8707_single_resource",
            "protected_resource": RESOURCE,
            **{
                k: p[k]
                for k in (
                    "authorization_profile_id",
                    "authorization_profile_digest",
                    "registration_record_digest",
                    "registration_selection_digest",
                    "protected_resource_digest",
                )
            },
        }
    ).digest
    return value


def resource_document(public=None):
    return OAuthPublicMetadataDocument.from_bytes(
        json.dumps(
            public
            or {
                "resource": RESOURCE,
                "authorization_servers": [
                    "https://z.example",
                    "https://ISSUER.example",
                    "https://issuer.example/",
                ],
                "unknown_extension": "private-raw-marker",
            },
            separators=(",", ":"),
        ).encode(),
        metadata_role="protected_resource",
        source_uri=SOURCES["protected_resource"],
    )


def candidate_fixture(document=None, *, review=None):
    operation = discovering_operation()
    approval = OAuthMetadataDiscoveryApproval(candidate_review() if review is None else review)
    approval = approval.transition(expected=approval, successor="approved")
    approval = approval.transition(expected=approval, successor="consumed")
    first = OAuthMetadataEffect(effect_payload(operation=operation, approval=approval))
    document = document or resource_document()
    trace = trace_record(
        OAuthMetadataEffectSnapshot(first, ExternalEffectState("dispatched", 2)),
        result_commitment_digest=metadata_document_result_digest(first.request.digest, document),
    )
    args = dict(operation=operation, approval=approval, first_effect=first, trace=trace)
    candidates = OAuthAuthorizationServerCandidates.from_parents(
        **args,
        document=document,
        registered_issuer=ISSUER,
    )
    second = OAuthMetadataEffect(
        effect_payload(operation=operation, approval=approval, read_number=2, candidates=candidates)
    )
    return args, candidates, second


def compatible_server_fixture(method="none", *, resource=None):
    review = candidate_review()
    p = review["parents"]
    registration = OAuthClientRegistration(
        registration_payload(
            {
                "origin_class": "local_operator",
                "remote_source_brane_id": uid(81),
                "source_revision": 1,
                "source_content_digest": OTHER,
                "source_relation_digest": OTHER,
                "command_operation_id": uid(82),
            },
            registration_id=uid(83),
        )
        | {
            "issuer": ISSUER,
            "protected_resource": RESOURCE,
            "authorization_profile_digest": p["authorization_profile_digest"],
            "client_class": "public" if method == "none" else "confidential",
            "token_endpoint_auth_method": method,
            "client_secret_requirement": None if method == "none" else "oauth_client_secret",
        }
    )
    p["registration_record_digest"] = registration.digest
    _, candidates, _ = candidate_fixture(resource, review=candidate_review(review))
    public = {
        "issuer": ISSUER,
        "authorization_endpoint": ISSUER + "/authorize",
        "token_endpoint": ISSUER + "/token",
        "response_types_supported": ["code"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": [method],
        "authorization_response_iss_parameter_supported": True,
    }
    return registration, candidates, public


def server_document(public):
    return OAuthPublicMetadataDocument.from_bytes(
        json.dumps(public).encode(),
        metadata_role="authorization_server",
        source_uri=SOURCES["authorization_server"],
    )


def issuer_proof_fixture():
    registration, candidates, public = compatible_server_fixture()
    review = candidate_review()
    review["parents"]["registration_record_digest"] = registration.digest
    first_args, expected, server_effect = candidate_fixture(review=candidate_review(review))
    assert expected == candidates
    document = server_document(public)
    trace = trace_record(
        OAuthMetadataEffectSnapshot(
            server_effect, ExternalEffectState("dispatched", 2), candidates=candidates
        ),
        result_commitment_digest=metadata_document_result_digest(
            server_effect.request.digest, document
        ),
    )
    args = dict(
        operation=first_args["operation"],
        approval=first_args["approval"],
        registration=registration,
        candidates=candidates,
        server_effect=server_effect,
        trace=trace,
    )
    return args, OAuthIssuerSelectionProof.from_parents(
        **args, document=document, issued_at_epoch_ms=EPOCH + 1000
    )


class OAuthIssuerCandidateTests(unittest.TestCase):
    def test_issuer_proof_fields_and_independent_golden_encoding(self):
        args, proof = issuer_proof_fixture()
        expected = frozen("Frozen issuer selection proof")
        self.assertEqual(sorted(ISSUER_SELECTION_FIELDS), expected["proof_fields"])
        self.assertEqual(ISSUER_SELECTION_MAX_BYTES, expected["proof_maximum_bytes"])
        encoded = json.dumps(
            {"protocol": ISSUER_SELECTION_SCHEMA_ID, "value": to_json_compatible(proof.payload)},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
        self.assertEqual(proof.digest, "sha256:" + hashlib.sha256(encoded).hexdigest())
        self.assertEqual(proof.digest, expected["example_proof_digest"])
        self.assertEqual(
            proof.payload["authorization_server_candidates_digest"], args["candidates"].digest
        )
        proof.require_parents(**args)

    def test_issuer_proof_rejects_rehashed_server_document_or_substituted_ancestry(self):
        args, proof = issuer_proof_fixture()
        for field, value in (
            ("metadata_effect_id", uid(99)),
            ("metadata_trace_digest", OTHER),
            ("authorization_server_candidates_digest", OTHER),
            ("adapter_currentness_digest", OTHER),
        ):
            altered = OAuthIssuerSelectionProof(to_json_compatible(proof.payload) | {field: value})
            with self.subTest(field=field), self.assertRaises(ValueError):
                altered.require_parents(**args)
        public = to_json_compatible(
            proof.payload["authorization_server_metadata_record"]["public_document"]
        )
        public["authorization_endpoint"] = ISSUER + "/different-authorize"
        document = server_document(public)
        altered = OAuthIssuerSelectionProof(
            to_json_compatible(proof.payload)
            | {
                "authorization_server_metadata_record": document.payload,
                "authorization_server_metadata_digest": document.digest,
                "metadata_result_commitment_digest": metadata_document_result_digest(
                    args["server_effect"].request.digest, document
                ),
            }
        )
        with self.assertRaises(ValueError):
            altered.require_parents(**args)

    def test_proof_admission_expiry_never_rewrites_historical_evidence(self):
        args, proof = issuer_proof_fixture()
        issued, expires = proof.payload["issued_at_epoch_ms"], proof.payload["expires_at_epoch_ms"]
        self.assertEqual(expires, args["operation"].record.payload["deadline_epoch_ms"])
        for epoch in (issued, expires - 1):
            proof.require_admission_window(epoch_ms=epoch)
        for epoch in (True, issued - 1, expires, expires + 1):
            with self.subTest(epoch=epoch), self.assertRaises(ValueError):
                proof.require_admission_window(epoch_ms=epoch)
        historical = OAuthIssuerSelectionProof(to_json_compatible(proof.payload))
        self.assertEqual(historical, proof)
        historical.require_parents(**args)  # Structural history does not read a wall clock.
        document = OAuthPublicMetadataDocument(
            proof.payload["authorization_server_metadata_record"]
        )
        for epoch in (True, EPOCH - 1, args["server_effect"].payload["deadline_epoch_ms"], expires):
            with self.subTest(reissue=epoch), self.assertRaises(ValueError):
                OAuthIssuerSelectionProof.from_parents(
                    **args, document=document, issued_at_epoch_ms=epoch
                )
        for field, value in (
            ("proof_revision", True),
            ("issued_at_epoch_ms", True),
            ("expires_at_epoch_ms", issued),
            ("expires_at_epoch_ms", issued + 120001),
            ("issuer_response_validation", "optional"),
            ("raw_response", "forbidden"),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                OAuthIssuerSelectionProof(to_json_compatible(proof.payload) | {field: value})

    def test_standard_server_defaults_do_not_invent_public_or_post_secret_support(self):
        for method in ("none", "client_secret_basic", "client_secret_post"):
            registration, candidates, public = compatible_server_fixture(method)
            with self.subTest(method=method):
                self.assertIsNone(
                    candidates.require_server_document(
                        registration=registration, document=server_document(public)
                    )
                )
                del public["token_endpoint_auth_methods_supported"]
                if method == "client_secret_basic":
                    self.assertIsNone(
                        candidates.require_server_document(
                            registration=registration, document=server_document(public)
                        )
                    )
                else:
                    with self.assertRaises(ValueError):
                        candidates.require_server_document(
                            registration=registration, document=server_document(public)
                        )

    def test_incompatible_server_metadata_rejects_without_pkce_or_authentication_downgrade(self):
        registration, candidates, public = compatible_server_fixture()
        for field, value in (
            ("issuer", ISSUER + "/"),
            ("response_types_supported", ["code token"]),
            ("grant_types_supported", ["refresh_token"]),
            ("code_challenge_methods_supported", ["plain"]),
            ("code_challenge_methods_supported", None),
            ("authorization_response_iss_parameter_supported", False),
            ("authorization_response_iss_parameter_supported", None),
            ("token_endpoint_auth_methods_supported", ["client_secret_post"]),
        ):
            altered = public | {field: value}
            if value is None:
                del altered[field]
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                candidates.require_server_document(
                    registration=registration, document=server_document(altered)
                )

    def test_resource_header_and_non_exhaustive_scope_advertisements_preserve_local_request(self):
        resource = to_json_compatible(resource_document().payload["public_document"])
        resource |= {
            "bearer_methods_supported": ["header"],
            "scopes_supported": ["undisclosed-alternative"],
        }
        registration, candidates, public = compatible_server_fixture(
            resource=resource_document(resource)
        )
        public["scopes_supported"] = ["another-scope"]
        self.assertIsNone(
            candidates.require_server_document(
                registration=registration, document=server_document(public)
            )
        )
        self.assertEqual(tuple(registration.payload["default_scopes"]), ("read",))
        resource["bearer_methods_supported"] = ["query", "body"]
        with self.assertRaises(ValueError):
            compatible_server_fixture(resource=resource_document(resource))

    def test_server_validation_requires_exact_registration_source_and_role(self):
        registration, candidates, public = compatible_server_fixture()
        changed = OAuthClientRegistration(
            to_json_compatible(registration.payload) | {"client_id": "another-client"}
        )
        with self.assertRaises(ValueError):
            candidates.require_server_document(
                registration=changed, document=server_document(public)
            )
        document = server_document(public)
        changed = OAuthPublicMetadataDocument(
            to_json_compatible(document.payload)
            | {"source_uri": "https://another.example/metadata"}
        )
        for invalid in (changed, resource_document()):
            with self.assertRaises(ValueError):
                candidates.require_server_document(registration=registration, document=invalid)

    def test_frozen_fields_and_independently_encoded_complete_record(self):
        _, candidates, second = candidate_fixture()
        expected = frozen("Frozen issuer candidate evidence")
        self.assertEqual(expected["candidate_fields"], sorted(CANDIDATES_FIELDS))
        self.assertEqual(expected["server_scope_fields"], sorted(SERVER_SCOPE_FIELDS))
        self.assertEqual(expected["server_reservation_fields"], sorted(SERVER_RESERVED_FIELDS))
        self.assertEqual(expected["candidate_maximum_bytes"], CANDIDATES_MAX_BYTES)
        encoded = json.dumps(
            {"protocol": CANDIDATES_SCHEMA_ID, "value": to_json_compatible(candidates.payload)},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
        self.assertEqual(candidates.digest, "sha256:" + hashlib.sha256(encoded).hexdigest())
        self.assertEqual(expected["example_candidate_digest"], candidates.digest)
        self.assertEqual(expected["example_server_invocation_digest"], second.digest)
        self.assertEqual(
            expected["example_server_scope_digest"], second.payload["authority_scope_digest"]
        )
        self.assertEqual(
            expected["example_server_seal_digest"], second.payload["operation_seal_digest"]
        )

    def test_complete_canonical_set_preserves_root_identity_and_original_projection(self):
        args, candidates, second = candidate_fixture()
        self.assertEqual(
            tuple(candidates.payload["authorization_servers"]),
            (ISSUER, ISSUER + "/", "https://z.example"),
        )
        self.assertEqual(
            tuple(
                candidates.payload["protected_resource_metadata_record"]["public_document"][
                    "authorization_servers"
                ]
            ),
            ("https://z.example", "https://ISSUER.example", ISSUER + "/"),
        )
        self.assertNotIn("private-raw-marker", repr(to_json_compatible(candidates.payload)))
        candidates.require_parents(**args)
        candidates.require_invocation(second)
        with self.assertRaises(TypeError):
            candidates.payload["registered_issuer"] = ISSUER + "/"

    def test_omitted_reordered_duplicate_or_non_array_candidates_are_rejected(self):
        _, candidates, _ = candidate_fixture()
        for field, value in (
            ("authorization_servers", [ISSUER]),
            ("authorization_servers", ["https://z.example", ISSUER + "/", ISSUER]),
            (
                "authorization_servers",
                {s: None for s in candidates.payload["authorization_servers"]},
            ),
            ("registered_issuer", "https://missing.example"),
            ("observation_revision", True),
            ("observation_revision", 2),
            ("protected_resource_metadata_digest", OTHER),
            ("metadata_result_commitment_digest", OTHER),
            ("raw_response", "not allowed"),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                OAuthAuthorizationServerCandidates(
                    to_json_compatible(candidates.payload) | {field: value}
                )
        with self.assertRaises(ValueError):
            resource_document(
                {"resource": RESOURCE, "authorization_servers": [ISSUER, "https://ISSUER.example"]}
            )

    def test_rehashed_document_and_other_effect_or_trace_cannot_replace_prior_evidence(self):
        args, candidates, _ = candidate_fixture()
        for field, value in (
            ("metadata_effect_id", uid(99)),
            ("metadata_invocation_digest", OTHER),
            ("metadata_trace_digest", OTHER),
            ("adapter_currentness_digest", OTHER),
            ("discovery_approval_digest", OTHER),
        ):
            forged = OAuthAuthorizationServerCandidates(
                to_json_compatible(candidates.payload) | {field: value}
            )
            with self.subTest(field=field), self.assertRaises(ValueError):
                forged.require_parents(**args)
        other = resource_document({"resource": RESOURCE, "authorization_servers": [ISSUER]})
        forged = OAuthAuthorizationServerCandidates(
            to_json_compatible(candidates.payload)
            | {
                "authorization_servers": [ISSUER],
                "protected_resource_metadata_record": other.payload,
                "protected_resource_metadata_digest": other.digest,
                "metadata_result_commitment_digest": metadata_document_result_digest(
                    args["first_effect"].request.digest, other
                ),
            }
        )
        with self.assertRaises(ValueError):
            forged.require_parents(**args)

    def test_second_scope_and_reservation_require_full_matching_evidence(self):
        _, candidates, second = candidate_fixture()
        kind, event = effect_event(second, candidates=candidates)
        replayed = replay_effect_event(None, kind, event)
        self.assertEqual(replayed.candidates, candidates)
        with self.assertRaises(ValueError):
            effect_event(second)
        for field in (
            "authorization_server_candidates_record",
            "authorization_server_candidates_digest",
        ):
            value = to_json_compatible(event)
            del value[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                replay_effect_event(None, kind, value)
        with self.assertRaises(ValueError):
            OAuthMetadataEffect(effect_payload(read_number=2))
        with self.assertRaises(ValueError):
            effect_event(OAuthMetadataEffect(effect_payload()), candidates=candidates)

    def test_large_complete_set_fits_second_reservation_without_truncation(self):
        servers = [ISSUER] + [f"https://s{i}.example/" + "a" * 2000 for i in range(15)]
        document = resource_document(
            {
                "resource": RESOURCE,
                "authorization_servers": servers,
                "scopes_supported": ["s" + str(i) + "x" * 120 for i in range(64)],
            }
        )
        _, candidates, second = candidate_fixture(document)
        kind, event = effect_event(second, candidates=candidates)
        self.assertGreater(len(json.dumps(to_json_compatible(event)).encode()), 32768)
        self.assertEqual(replay_effect_event(None, kind, event).candidates, candidates)
        self.assertEqual(len(candidates.payload["authorization_servers"]), 16)
        value = to_json_compatible(candidates.payload)
        value["protected_resource_metadata_record"]["public_document"]["unknown"] = (
            "x" * CANDIDATES_MAX_BYTES
        )
        with self.assertRaises(ValueError):
            OAuthAuthorizationServerCandidates(value)
