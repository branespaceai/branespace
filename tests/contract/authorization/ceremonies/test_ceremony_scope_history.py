"""Recorded scope choices retain their meaning across the discovery amendment."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.kernel.domain.governance.credential_response_policy import (
    BEARER_RESPONSE_GUARD_DIGEST,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_approvals import (
    CEREMONY_APPROVAL_SCHEMA_ID,
    NETWORK_BINDING_SCHEMA_ID,
    REGISTRATION_SCOPE_POLICY,
    OAuthCeremonyApproval,
    ceremony_requested_scopes,
    network_binding,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.approval_events import (
    APPROVAL_TRANSITIONED_EVENT,
    approval_event,
    replay_approval_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)

from . import test_issuer_candidates as fixture
from .test_ceremony_records import DIGEST, EPOCH, uid


def issuer_inputs():
    original = fixture.compatible_server_fixture

    def offline_server():
        registration, candidates, public = original()
        public["scopes_supported"] = ["offline_access", "read", "write"]
        return registration, candidates, public

    with patch.object(fixture, "compatible_server_fixture", side_effect=offline_server):
        return fixture.issuer_proof_fixture()


def ceremony_payload(*, current):
    args, proof = issuer_inputs()
    first, registration = args["approval"], args["registration"]
    resource = args["candidates"].payload["protected_resource_metadata_record"]
    binding = network_binding(
        proof=proof,
        registration=registration,
        resource_source_digest=resource["source_document_digest"],
        token_policy_digest=DIGEST,
    )
    payload = to_json_compatible(first.payload)
    payload.update(
        schema_id=CEREMONY_APPROVAL_SCHEMA_ID,
        phase="browser_ceremony",
        approval_id=uid(95),
        state="prepared",
        revision=1,
        issued_at_epoch_ms=EPOCH + 1000,
        deadline_epoch_ms=proof.payload["expires_at_epoch_ms"],
    )
    payload["parents"].update(
        discovery_approval_digest=first.digest,
        registration_record=registration.payload,
        issuer_selection_record=proof.payload,
        issuer_selection_digest=proof.digest,
        network_binding=binding,
        network_binding_digest=value_digest(NETWORK_BINDING_SCHEMA_ID, binding),
        requested_scopes=registration.payload["default_scopes"],
        allow_refresh=True,
        bearer_response_guard_digest=BEARER_RESPONSE_GUARD_DIGEST,
    )
    if current:
        payload["parents"].update(
            protected_resource_metadata_record=resource,
            previously_granted_scopes=[],
            requested_scopes=ceremony_requested_scopes(
                registration=registration,
                proof=proof,
                resource=resource,
                allow_refresh=True,
                scope_request_policy=None,
            ),
        )
    return to_json_compatible(payload)


class CeremonyScopeHistoryTests(unittest.TestCase):
    def test_empty_choice_does_not_reinterpret_historical_discovery_or_allow_policy_stripping(self):
        original = fixture.registration_payload

        def unnamed(*args, **kwargs):
            return original(*args, **kwargs) | {"default_scopes": [], "allowed_scopes": []}

        with patch.object(fixture, "registration_payload", side_effect=unnamed):
            old_payload = ceremony_payload(current=True)
        old = OAuthCeremonyApproval(old_payload)
        self.assertEqual(list(old.payload["parents"]["requested_scopes"]), ["offline_access"])
        payload = to_json_compatible(old_payload)
        payload["parents"].update(
            scope_request_policy=REGISTRATION_SCOPE_POLICY, requested_scopes=[]
        )
        current = OAuthCeremonyApproval(payload)
        self.assertNotEqual(old.digest, current.digest)
        self.assertEqual(OAuthCeremonyApproval(old_payload), old)
        for policy in (None, "unknown", ""):
            altered = to_json_compatible(payload)
            if policy is None:
                del altered["parents"]["scope_request_policy"]
            else:
                altered["parents"]["scope_request_policy"] = policy
            with self.subTest(policy=policy), self.assertRaises(ValueError):
                OAuthCeremonyApproval(altered)
        replayed = replay_approval_event(
            None, APPROVAL_TRANSITIONED_EVENT, approval_event(None, current)
        )
        self.assertEqual(replayed, current)

    def test_pre_amendment_offline_server_review_replays_without_changing_scope_or_digest(self):
        payload = ceremony_payload(current=False)
        review = OAuthCeremonyApproval(payload)
        # Independently validated with the pre-amendment parser. Its scope was
        # exactly the configured defaults, even when offline_access was offered.
        self.assertEqual(
            review.digest,
            "sha256:8b7b27922322860fd90e11c3588e62060fbd86bc38c8f1f8dac3b9e7bcd685b9",
        )
        self.assertEqual(list(review.payload["parents"]["requested_scopes"]), ["read"])
        replayed = replay_approval_event(
            None, APPROVAL_TRANSITIONED_EVENT, approval_event(None, review)
        )
        for successor in ("approved", "consumed"):
            next_review = review.transition(expected=review, successor=successor)
            replayed = replay_approval_event(
                replayed, APPROVAL_TRANSITIONED_EVENT, approval_event(review, next_review)
            )
            self.assertEqual(replayed, next_review)
            review = next_review
        self.assertEqual(list(replayed.payload["parents"]["requested_scopes"]), ["read"])
        with self.assertRaises(ValueError):
            replayed.transition(expected=replayed, successor="approved")

    def test_current_review_still_requires_the_exact_derived_scope_set(self):
        payload = ceremony_payload(current=True)
        review = OAuthCeremonyApproval(payload)
        self.assertEqual(
            list(review.payload["parents"]["requested_scopes"]), ["offline_access", "read"]
        )
        for scopes in (["read"], ["offline_access", "read", "write"]):
            with self.subTest(scopes=scopes), self.assertRaises(ValueError):
                changed = to_json_compatible(payload)
                changed["parents"]["requested_scopes"] = scopes
                OAuthCeremonyApproval(changed)

    def test_partial_scope_evidence_and_stripped_current_records_cannot_use_legacy_rules(self):
        payload = ceremony_payload(current=True)
        evidence_fields = ("protected_resource_metadata_record", "previously_granted_scopes")
        for removed in ((*evidence_fields,), (evidence_fields[0],), (evidence_fields[1],)):
            with self.subTest(removed=removed), self.assertRaises(ValueError):
                changed = to_json_compatible(payload)
                for field in removed:
                    del changed["parents"][field]
                OAuthCeremonyApproval(changed)

    def test_historical_shape_cannot_expand_the_original_default_scope(self):
        payload = ceremony_payload(current=False)
        payload["parents"]["requested_scopes"] = ["offline_access", "read"]
        with self.assertRaises(ValueError):
            OAuthCeremonyApproval(payload)

    def test_decoded_history_cannot_replace_a_current_review_or_renew_an_expired_one(self):
        from branespace.app.services.governance.authorizations.ceremony.review import (
            OAuthCeremonyReview,
            OAuthDiscoveryReviewUnavailable,
        )

        args, proof = issuer_inputs()
        discovery = SimpleNamespace(
            operation=args["operation"].record,
            options=SimpleNamespace(
                inputs=SimpleNamespace(
                    registration=args["registration"],
                    origin=SimpleNamespace(source_metadata={"public_name": "Fixture service"}),
                )
            ),
        )
        with (
            patch("time.time_ns", return_value=(EPOCH + 1000) * 1_000_000),
            patch("time.monotonic", return_value=100),
        ):
            review = OAuthCeremonyReview.prepare(
                discovery=discovery,
                first_approval=args["approval"],
                proof=proof,
                candidates=args["candidates"],
                allow_refresh=True,
                monotonic_end=110,
            )
            review.require_records(discovery.operation, review.approval)
            old_shape = to_json_compatible(review.approval.payload)
            del old_shape["parents"]["protected_resource_metadata_record"]
            del old_shape["parents"]["previously_granted_scopes"]
            del old_shape["parents"]["scope_request_policy"]
            old_shape["parents"]["requested_scopes"] = ["read"]
            decoded = OAuthCeremonyApproval(old_shape)
            with self.assertRaises(OAuthDiscoveryReviewUnavailable):
                review.require_records(discovery.operation, decoded)
            with (
                patch("time.monotonic", return_value=110),
                self.assertRaises(OAuthDiscoveryReviewUnavailable),
            ):
                review.require_records(discovery.operation, review.approval)
