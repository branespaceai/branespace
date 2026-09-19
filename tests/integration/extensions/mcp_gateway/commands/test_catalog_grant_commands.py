"""Catalog grants have exact reviewed revisions and non-replaying command keys."""

from __future__ import annotations

import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.connections.catalog.authority import (
    RemoteCatalogAuthorityConflict,
    RemoteCatalogAuthorityOutcomeUnknown,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
)
from tests.integration.extensions.mcp_gateway.catalog import test_catalog_authority as fixture
from tests.support.connections.fixtures import last_event_sequence


class CatalogGrantCommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.RemoteCatalogAuthorityTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        fixture.RemoteCatalogAuthorityTests.tearDownClass()

    def setUp(self):
        self.f = fixture.RemoteCatalogAuthorityTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def inspect(self):
        return self.f.authority.inspect_saved(**self.f.query)

    def command(self, reviewed, **changes):
        return (
            dict(
                authority_requirement_id=reviewed.authority_requirement_id,
                source_id=reviewed.source_id,
                connection_id=reviewed.connection_id,
                expected_selection_revision=reviewed.selection_revision,
                expected_grant_revision=reviewed.grant_revision,
                idempotency_key=str(uuid4()),
                command_origin="local.cli",
            )
            | changes
        )

    def test_duplicate_authorize_after_revoke_and_owner_close_cannot_restore_the_grant(self):
        before = last_event_sequence(self.f.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("grant performed DNS")):
            review = self.inspect()
            self.assertEqual(last_event_sequence(self.f.home), before)
            self.assertIsNone(review.grant_revision)
            self.assertEqual(review.selection_revision, 1)
            command = self.command(review)
            self.assertFalse(self.f.authority.authorize(**command).duplicate)
            current = self.f.authority.inspect_requirement(
                authority_requirement_id=review.authority_requirement_id
            )
            self.assertGreater(current.grant_revision, 0)
            self.f.authority.revoke(**self.command(current))
            revoked = self.f.authority.inspect_requirement(
                authority_requirement_id=review.authority_requirement_id
            )
            self.assertEqual(revoked.grant_status, "revoked")
            self.f.authority.close()
            before = last_event_sequence(self.f.home)
            self.assertTrue(self.f.authority.authorize(**command).duplicate)
            self.assertEqual(last_event_sequence(self.f.home), before)

    def test_stale_grant_revision_and_foreign_selection_refuse_without_command_reservation(self):
        review = self.inspect()
        old = self.command(review)
        self.f.authority.authorize(**old)
        current = self.f.authority.inspect_requirement(
            authority_requirement_id=review.authority_requirement_id
        )
        self.f.authority.revoke(**self.command(current))
        before = last_event_sequence(self.f.home)
        with self.assertRaises(RemoteCatalogAuthorityConflict):
            self.f.authority.authorize(**(old | {"idempotency_key": str(uuid4())}))
        with self.assertRaises(RemoteCatalogAuthorityConflict):
            self.f.authority.authorize(
                **(old | {"connection_id": "conn_" + "0" * 32, "idempotency_key": str(uuid4())})
            )
        self.assertEqual(last_event_sequence(self.f.home), before)
        fresh = self.f.authority.inspect_requirement(
            authority_requirement_id=review.authority_requirement_id
        )
        self.assertFalse(self.f.authority.authorize(**self.command(fresh)).duplicate)

    def test_lost_post_commit_acknowledgement_remains_unknown_and_same_key_is_inspection_only(self):
        review = self.inspect()
        command = self.command(review)
        original = self.f.authority._completed
        calls = []

        def lost(*arguments):
            result = original(*arguments)
            calls.append(result)
            if len(calls) == 2:
                self.assertTrue(result)
                raise RuntimeError("fixture_private_readback_failure")
            return result

        with (
            patch.object(self.f.authority, "_completed", lost),
            self.assertRaises(RemoteCatalogAuthorityOutcomeUnknown),
        ):
            self.f.authority.authorize(**command)
        self.assertEqual(
            self.f.authority.inspect_requirement(
                authority_requirement_id=review.authority_requirement_id
            ).grant_status,
            "active",
        )
        before = last_event_sequence(self.f.home)
        self.assertTrue(self.f.authority.authorize(**command).duplicate)
        self.assertEqual(last_event_sequence(self.f.home), before)

    def test_failed_grant_event_rolls_back_the_grant_and_idempotency_together(self):
        review = self.inspect()
        command = self.command(review)
        original = SQLiteEventStore.append
        before = last_event_sequence(self.f.home)

        def failed(store, **values):
            result = original(store, **values)
            if values["event_type"] == SCOPED_PERMISSION_GRANTED_EVENT_TYPE:
                raise RuntimeError("fixture_grant_event_failure")
            return result

        with (
            patch.object(SQLiteEventStore, "append", failed),
            self.assertRaises(fixture.RemoteCatalogAuthorityUnavailable),
        ):
            self.f.authority.authorize(**command)
        self.assertEqual(last_event_sequence(self.f.home), before)
        self.assertIsNone(
            self.f.authority.inspect_requirement(
                authority_requirement_id=review.authority_requirement_id
            ).grant_revision
        )
        self.assertFalse(self.f.authority.authorize(**command).duplicate)
