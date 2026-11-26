"""The actual focus-page consumer keeps authority, cuts and scalar hook semantics."""

import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.relevance.sources.storage import RelevanceSourceStorage
from branespace.data_layer.sqlite.substrate.content.store import SQLiteStructuredContentStore
from branespace.kernel.domain.substrate.message_content import MESSAGE_CONTENT_SCHEMA_ID
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectStoreIntegrityError,
    StructuredContentReadRequest,
    StructuredContentReadResult,
    StructuredContentReadState,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.relevance.custody import test_selected_sources as fixture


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
        access, calls = self.case.access(), []
        original = SQLiteStructuredContentStore.read_batch

        def bounded(store, requests, *, max_bytes):
            calls.append((len(requests), max_bytes))
            return original(store, requests, max_bytes=max_bytes)

        with patch.object(SQLiteStructuredContentStore, "read_batch", bounded):
            page = access.read_focus_page(limit=128, include_text=True)
        self.assertEqual({item["reference"]["brane_id"] for item in page["items"]}, expected)
        self.assertIsNone(page["next_cursor"])
        self.assertEqual(calls, [(16, 65_536), (16, 65_536)])
        with patch.object(SQLiteStructuredContentStore, "read_batch", None):
            self.assertEqual(access.read_focus_page(limit=128, include_text=True), page)
        with patch.object(
            SQLiteStructuredContentStore, "read_batch", side_effect=AssertionError("body access")
        ):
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
        original, scalar = (
            SQLiteStructuredContentStore.read_batch,
            SQLiteStructuredContentStore.read,
        )
        for position in (3, 2):
            failed = selected[position]

            def fail_batch(store, requests, *, max_bytes, failed=failed):
                for result in original(store, requests, max_bytes=max_bytes):
                    yield (
                        StructuredContentReadResult(
                            result.request, StructuredContentReadState.INVALID
                        )
                        if result.request.brane_id == failed
                        else result
                    )

            def fail_scalar(store, *, brane_id, failed=failed, **values):
                if brane_id == failed:
                    raise ObjectStoreIntegrityError("Synthetic canonical payload mismatch")
                return scalar(store, brane_id=brane_id, **values)

            for batched in (True, False):
                with (
                    self.subTest(position=position, batched=batched),
                    patch.object(
                        SQLiteStructuredContentStore,
                        "read_batch",
                        fail_batch if batched else None,
                    ),
                    patch.object(
                        SQLiteStructuredContentStore, "read", scalar if batched else fail_scalar
                    ),
                ):
                    if position == 2:
                        with self.assertRaises(ObjectStoreIntegrityError):
                            access.read_focus_page(include_text=True)
                    else:
                        self.assertEqual(access.read_focus_page(include_text=True), clean)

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
            patch.object(
                SQLiteStructuredContentStore,
                "read_batch",
                side_effect=AssertionError("body access"),
            ),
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
        original = SQLiteStructuredContentStore.read_batch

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
                patch.object(SQLiteStructuredContentStore, "read_batch", bounded),
                self.assertRaises(CoreStorageUnavailable if failure else ValueError),
            ):
                access.read_focus_page(include_text=True)
        self.assertEqual(batches, [2, 2])
