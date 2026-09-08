"""Every event prefix has one current record; omitted replay metadata cannot be repaired."""

from __future__ import annotations

import unittest

from branespace.kernel.domain.external_authorizations.registrations import ExternalRegistrationSlot
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthClientRegistration,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._registration_events import (
    REGISTRATION_PUBLISHED_EVENT,
    REGISTRATION_RETIRED_EVENT,
    publication_event,
    replay_registration_event,
    retirement_event,
)
from tests.contract.authorization.test_client_registrations import (
    OTHER_DIGEST,
    operator_origin,
    registration_payload,
)


class OAuthRegistrationEventTests(unittest.TestCase):
    def test_publication_contains_every_record_field_and_supersedes_in_one_event(self):
        first = OAuthClientRegistration(registration_payload(operator_origin()))
        empty = ExternalRegistrationSlot(first.payload["slot_digest"])
        first_event = publication_event(empty, first)
        current, observed = replay_registration_event(
            empty, REGISTRATION_PUBLISHED_EVENT, first_event
        )
        self.assertEqual(first_event["registration_record"], first.payload)
        self.assertEqual(observed, first)
        self.assertIsNone(first_event["supersedes_registration_id_and_digest"])
        second = OAuthClientRegistration(
            registration_payload(dict(first.payload["origin"], source_revision=2))
        )
        replacement = publication_event(current, second)
        final, observed = replay_registration_event(
            current, REGISTRATION_PUBLISHED_EVENT, replacement
        )
        self.assertEqual(
            replacement["supersedes_registration_id_and_digest"]["registration_id"],
            first.payload["registration_id"],
        )
        self.assertEqual(final.current.registration_id, second.payload["registration_id"])
        self.assertEqual(final.revision, 2)
        self.assertEqual(observed, second)

    def test_missing_record_wrong_digest_or_repeated_coordinate_rejects(self):
        saved = OAuthClientRegistration(registration_payload())
        empty = ExternalRegistrationSlot(saved.payload["slot_digest"])
        good = publication_event(empty, saved)
        omitted = dict(good)
        del omitted["registration_record"]
        altered_record = dict(saved.payload, client_id="other-client")
        for changed in (
            omitted,
            dict(good, record_digest=OTHER_DIGEST),
            dict(good, registration_record=altered_record),
            dict(good, subject_id=registration_payload()["registration_id"]),
            dict(good, revision=True),
            dict(good, expected_revision=True),
            dict(good, ignored="arbitrary"),
        ):
            with self.assertRaises(ValueError):
                replay_registration_event(empty, REGISTRATION_PUBLISHED_EVENT, changed)

    def test_retired_slot_replay_prevents_empty_slot_aba_and_does_not_reactivate_history(self):
        saved = OAuthClientRegistration(registration_payload())
        empty = ExternalRegistrationSlot(saved.payload["slot_digest"])
        published = publication_event(empty, saved)
        current, _ = replay_registration_event(empty, REGISTRATION_PUBLISHED_EVENT, published)
        retired, record = replay_registration_event(
            current, REGISTRATION_RETIRED_EVENT, retirement_event(current)
        )
        self.assertIsNone(record)
        self.assertIsNone(retired.current)
        self.assertEqual(retired.revision, 2)
        with self.assertRaises(ValueError):
            replay_registration_event(retired, REGISTRATION_PUBLISHED_EVENT, published)
        replacement = OAuthClientRegistration(registration_payload())
        event = publication_event(retired, replacement)
        self.assertEqual(event["expected_catalog_current"]["revision"], 2)
        self.assertIsNone(event["supersedes_registration_id_and_digest"])
        self.assertEqual(
            replay_registration_event(retired, REGISTRATION_PUBLISHED_EVENT, event)[0].revision, 3
        )

    def test_noncurrent_or_cross_slot_retirement_and_changed_expected_current_reject(self):
        first = OAuthClientRegistration(registration_payload(operator_origin()))
        empty = ExternalRegistrationSlot(first.payload["slot_digest"])
        current, _ = replay_registration_event(
            empty, REGISTRATION_PUBLISHED_EVENT, publication_event(empty, first)
        )
        second = OAuthClientRegistration(registration_payload(first.payload["origin"]))
        next_slot, _ = replay_registration_event(
            current, REGISTRATION_PUBLISHED_EVENT, publication_event(current, second)
        )
        old_retirement = retirement_event(current)
        with self.assertRaises(ValueError):
            replay_registration_event(next_slot, REGISTRATION_RETIRED_EVENT, old_retirement)
        other = ExternalRegistrationSlot(OTHER_DIGEST, current.revision, current.current)
        with self.assertRaises(ValueError):
            replay_registration_event(other, REGISTRATION_RETIRED_EVENT, old_retirement)
        event = publication_event(current, second)
        for expected in (
            {"revision": 0, "current": event["expected_catalog_current"]["current"]},
            {"revision": 1, "current": None},
            {"revision": 1, "current": event["expected_catalog_current"]["current"], "extra": True},
        ):
            with self.assertRaises(ValueError):
                replay_registration_event(
                    current,
                    REGISTRATION_PUBLISHED_EVENT,
                    dict(event, expected_catalog_current=expected),
                )
