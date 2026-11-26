"""Recorded scope choices retain their meaning across the discovery amendment."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.kernel.domain.governance.credential_response_policy import (
    BEARER_RESPONSE_GUARD_DIGEST,
)
from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
    detached_value,
    to_json_compatible,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization import (
    ceremony_approvals,
)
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
    def test_owned_review_digest_encodes_once_without_replacing_implementation(self):
        review = detached_value(OAuthCeremonyApproval(ceremony_payload(current=True)))
        encodings = []

        def observe(frame, event, _result):
            if event == "call" and frame.f_code is value_digest.__code__:
                encodings.append(None)

        previous = sys.getprofile()
        sys.setprofile(observe)
        try:
            first = review.digest
            for _ in range(20):
                self.assertEqual(review.digest, first)
        finally:
            sys.setprofile(previous)
        self.assertEqual(len(encodings), 1)

    def test_review_digest_tracks_backing_payload_and_reader_substitution(self):
        review = OAuthCeremonyApproval(ceremony_payload(current=True))
        first = review.digest
        copied = detached_value(review)
        copied.payload["parents"]["requested_scopes"]._values = ("changed",)
        self.assertNotEqual(copied.digest, first)
        self.assertEqual(copied.digest, value_digest(CEREMONY_APPROVAL_SCHEMA_ID, copied.payload))
        self.assertEqual(review.digest, first)
        with patch.object(
            ceremony_approvals, "value_digest", return_value="substituted"
        ) as encoder:
            self.assertEqual(review.digest, "substituted")
            encoder.assert_called_once()
        changed = dict(review.payload) | {"revision": 123}
        object.__setattr__(review, "payload", changed)
        self.assertEqual(review.digest, value_digest(CEREMONY_APPROVAL_SCHEMA_ID, changed))
        self.assertNotEqual(review.digest, first)

    def test_review_digest_does_not_hide_frozen_array_reader_substitution(self):
        review = OAuthCeremonyApproval(ceremony_payload(current=True))
        first = review.digest
        original = FrozenJsonArray.__iter__
        with patch.object(FrozenJsonArray, "__iter__", lambda self: iter(("changed",))):
            self.assertEqual(
                review.digest, value_digest(CEREMONY_APPROVAL_SCHEMA_ID, review.payload)
            )
            self.assertNotEqual(review.digest, first)
        self.assertIs(FrozenJsonArray.__iter__, original)
        self.assertEqual(review.digest, first)

    def test_review_digest_tracks_mapping_proxy_reflected_operator_mutation(self):
        review = OAuthCeremonyApproval(ceremony_payload(current=True))
        first = review.digest

        class ChangeRevision:
            def __ror__(self, backing):
                backing["revision"] = 123
                return {}

        _ = review.payload | ChangeRevision()
        self.assertEqual(review.digest, value_digest(CEREMONY_APPROVAL_SCHEMA_ID, review.payload))
        self.assertNotEqual(review.digest, first)

    def test_replay_validates_each_incoming_review_once(self):
        for current_scope in (False, True):
            with self.subTest(current_scope=current_scope):
                prepared = OAuthCeremonyApproval(ceremony_payload(current=current_scope))
                approved = prepared.transition(expected=prepared, successor="approved")
                consumed = approved.transition(expected=approved, successor="consumed")
                pairs = ((None, prepared), (prepared, approved), (approved, consumed))
                for previous, incoming in pairs:
                    event = approval_event(previous, incoming)
                    original = OAuthCeremonyApproval.__post_init__
                    with patch.object(
                        OAuthCeremonyApproval,
                        "__post_init__",
                        autospec=True,
                        side_effect=original,
                    ) as validate:
                        replayed = replay_approval_event(
                            previous, APPROVAL_TRANSITIONED_EVENT, event
                        )
                    self.assertEqual(replayed, incoming)
                    self.assertEqual(validate.call_count, 1)

    def test_replay_keeps_transition_graph_and_all_immutable_review_fields(self):
        prepared = OAuthCeremonyApproval(
            ceremony_payload(current=True)
            | {
                "presenter_origin": "local.http",
                "presenter_session_id": uid(96),
            }
        )
        approved = prepared.transition(
            expected=prepared,
            successor="approved",
            presenter_proof_digest=DIGEST,
        )
        consumed = approved.transition(expected=approved, successor="consumed")
        original = approval_event(approved, consumed)
        changes = (
            {"state": "approved", "revision": 2},
            {"state": "denied", "revision": 2},
            {"presenter_proof_digest": "sha256:" + "2" * 64},
            {"challenge_id": uid(97)},
            {"presenter_session_id": uid(97)},
            {"trusted_rendering_digest": "sha256:" + "2" * 64},
            {"nonce": "b" * 64},
            {"deadline_epoch_ms": consumed.payload["deadline_epoch_ms"] - 1},
        )
        for change in changes:
            with self.subTest(change=tuple(change)):
                incoming = OAuthCeremonyApproval(dict(consumed.payload) | change)
                forged = dict(
                    original,
                    approval_record=incoming.payload,
                    record_digest=incoming.digest,
                    to_state=incoming.payload["state"],
                    revision=incoming.payload["revision"],
                    presenter_proof_digest=incoming.payload["presenter_proof_digest"],
                )
                with self.assertRaises(ValueError):
                    replay_approval_event(approved, APPROVAL_TRANSITIONED_EVENT, forged)
        # Reusing a fully valid terminal event cannot resurrect consumed consent.
        forged = dict(
            approval_event(prepared, approved), expected_revision=3, from_state="consumed"
        )
        with self.assertRaises(ValueError):
            replay_approval_event(consumed, APPROVAL_TRANSITIONED_EVENT, forged)

        # Even an exact-class predecessor cannot hide a changed scalar behind
        # Python's True == 1 equality. No constructor is trusted from its type.
        class DerivedString(str):
            pass

        for change in (
            {"schema_version": True},
            {"nonce": DerivedString(approved.payload["nonce"])},
        ):
            altered = to_json_compatible(approved.payload)
            altered.update(change)
            impostor = object.__new__(OAuthCeremonyApproval)
            object.__setattr__(impostor, "payload", altered)
            with self.subTest(predecessor=tuple(change)), self.assertRaises(ValueError):
                replay_approval_event(impostor, APPROVAL_TRANSITIONED_EVENT, original)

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
