"""Complete evidence, independent commitments and exact first-read ancestry."""

from __future__ import annotations

import json
import unittest

from branespace.kernel.domain.external_authorizations.effects import ExternalEffectState
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.connections.oauth._discovery.issuer_candidates import (
    OAuthAuthorizationServerCandidates,
    OAuthIssuerSelectionProof,
    metadata_document_result_digest,
)
from branespace.kernel.services.connections.oauth._discovery.metadata_effects import (
    OAuthMetadataEffect,
)
from branespace.kernel.services.connections.oauth._journals.effect_events import (
    OAuthMetadataEffectSnapshot,
    trace_record,
)
from branespace.kernel.services.connections.oauth._protocol.resource_bindings import (
    INDICATOR_SCHEMA_ID,
    OAuthResourceIndicator,
    oauth_protected_resource_digest,
    oauth_registration_issuer_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthClientRegistration,
    OAuthMetadataDiscoveryApproval,
    OAuthPublicMetadataDocument,
)
from tests.contract.authorization.registrations.test_client_registrations import (
    registration_payload,
)

from .test_ceremony_records import EPOCH, OTHER, uid
from .test_metadata_effect_records import (
    SOURCES,
    discovering_operation,
    discovery_review,
    effect_payload,
)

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
                    ISSUER,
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
            resource_document({"resource": RESOURCE, "authorization_servers": [ISSUER, ISSUER]})
