"""Complete evidence, independent commitments and exact first-read ancestry."""

from __future__ import annotations

import hashlib
import json
import unittest

from branespace.kernel.domain.external_authorizations.effects import ExternalEffectState
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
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
    OAuthAuthorizationServerCandidates,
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
from tests.contract.authorization.test_ceremony_records import OTHER, uid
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


def candidate_fixture(document=None):
    operation = discovering_operation()
    approval = OAuthMetadataDiscoveryApproval(candidate_review())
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


class OAuthIssuerCandidateTests(unittest.TestCase):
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
