"""The actual focus-page consumer keeps authority, cuts and scalar hook semantics."""

import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.relevance.sources.storage import RelevanceSourceStorage
from branespace.data_layer.sqlite.substrate.content.store import SQLiteStructuredContentStore
from branespace.kernel.domain.substrate.message_content import MESSAGE_CONTENT_SCHEMA_ID
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    StructuredContentReadRequest,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.relevance.custody import test_selected_sources as fixture
from tests.integration.relevance.storage.content_reads import (
    check_lookahead,
    compare_content_reads,
    no_content_reads,
)


class FocusContentBatchTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.SQLiteSelectedSourcesTests("runTest")
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.case.arrange()

    def test_second_consumer_uses_bounded_sets_and_keeps_scalar_page_results(self):
        expected = {
            self.case.message(self.case.focus, text=f"Focus content {index}")[0]
            for index in range(33)
        }
        access = self.case.access()
        page = compare_content_reads(
            self, lambda: access.read_focus_page(limit=128, include_text=True)
        )
        self.assertEqual({item["reference"]["brane_id"] for item in page["items"]}, expected)
        self.assertIsNone(page["next_cursor"])
        with no_content_reads(SQLiteStructuredContentStore):
            metadata = access.read_focus_page(include_text=False)
        self.assertEqual(len(metadata["items"]), 33)
        self.assertTrue(all("text" not in item for item in metadata["items"]))

    def test_aggregate_cut_preserves_consumed_lookahead_and_ignores_unconsumed_failure(self):
        for index in range(5):
            self.case.message(self.case.focus, text=str(index) * 32_760)
        access = self.case.access()
        selected = [item["reference"]["brane_id"] for item in access.read_focus_page()["items"]]
        clean = access.read_focus_page(include_text=True)
        self.assertEqual(len(clean["items"]), 2)
        self.assertEqual(clean["next_cursor"], selected[1])
        check_lookahead(self, lambda: access.read_focus_page(include_text=True), clean, selected, 2)

    def test_conversation_authority_precedes_any_body_probe(self):
        self.case.message(self.case.focus)
        self.case.message(self.case.focus)
        access = self.case.access()
        with (
            patch.object(
                RelevanceSourceStorage,
                "require_owned_conversation",
                side_effect=CoreStorageUnavailable("Synthetic authority refusal"),
            ),
            no_content_reads(SQLiteStructuredContentStore),
            self.assertRaises(CoreStorageUnavailable),
        ):
            access.read_focus_page(include_text=True)

    def test_selected_phase_results_cannot_reenter_a_different_read_owner(self):
        self.case.message(self.case.focus)
        self.case.message(self.case.focus)
        access = self.case.access()
        with access._storage() as owner, owner.snapshot():
            owner.require_owned_conversation(self.case.focus)
            messages = owner.messages.focus_page(self.case.focus, limit=2)
            requests = tuple(
                StructuredContentReadRequest(
                    message.message_id,
                    MESSAGE_CONTENT_SCHEMA_ID,
                    ObjectId(message.content_object_id),
                )
                for message in messages
            )
            results = owner.session.structured_content.read_batch(requests, max_bytes=65_536)
            self.assertIsNotNone(next(results).resolve())
        with access._storage() as owner, owner.snapshot(), self.assertRaises(TransactionScopeError):
            next(results)

    def test_post_cleanup_revocation_and_native_cleanup_failure_withhold_batched_page(self):
        self.case.message(self.case.focus)
        self.case.message(self.case.focus)
        allowed = True
        access = self.case.access(require_authority=lambda: allowed)
        storage = access._storage
        batches = []
        original = SQLiteStructuredContentStore.read_set

        def bounded(store, requests, *, max_bytes):
            batches.append(len(requests))
            return original(store, requests, max_bytes=max_bytes)

        for failure in (False, True):
            allowed = True

            @contextmanager
            def retire(*, failure=failure):
                nonlocal allowed
                with storage() as source:
                    yield source
                if failure:
                    raise CoreStorageUnavailable("Synthetic native cleanup failure")
                allowed = False

            with (
                self.subTest(cleanup_failure=failure),
                patch.object(access, "_storage", retire),
                patch.object(SQLiteStructuredContentStore, "read_set", bounded),
                self.assertRaises(CoreStorageUnavailable if failure else ValueError),
            ):
                access.read_focus_page(include_text=True)
        self.assertEqual(batches, [2, 2])
