from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.relevance.projections.message_source import (
    SQLiteMessageRelevanceSource,
)


class MessageRelevanceSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.directory = tempfile.TemporaryDirectory()
        cls.baseline = connect_database(Path(cls.directory.name) / "baseline.sqlite3")
        run_migrations(cls.baseline, load_migrations())

    @classmethod
    def tearDownClass(cls) -> None:
        cls.baseline.close()
        cls.directory.cleanup()

    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:", isolation_level=None)
        self.connection.row_factory = sqlite3.Row
        self.baseline.backup(self.connection)
        self.addCleanup(self.connection.close)
        self.store = SQLiteMessageRelevanceSource(self.connection)

    def event(self, event_type: str, payload: dict) -> int:
        return self.connection.execute(
            "INSERT INTO events(id,event_type,source,payload_json) VALUES(?,?,?,?)",
            (str(uuid.uuid4()), event_type, "kernel.conversation.runtime", json.dumps(payload)),
        ).lastrowid

    def message(self, conversation="focus", message="message-1", role="user") -> int:
        prefix, event = ("submitted", "accepted") if role == "user" else ("output", "completed")
        return self.event(
            "kernel.conversation.turn." + event,
            {
                "conversation_id": conversation,
                "turn_id": "turn-" + message,
                prefix + "_message_id": message,
                prefix + "_content_object_id": "sha256:" + "a" * 64,
            },
        )

    def test_pending_input_and_output_are_independent_immutable_messages(self) -> None:
        first = self.message()
        self.assertEqual(self.store.focus_revision("focus"), (1, first))
        self.message(message="message-2", role="assistant")
        self.assertEqual(
            [item.role for item in self.store.focus_page("focus")], ["user", "assistant"]
        )
        self.assertEqual(self.store.get("message-1").reference["version_brane_id"], "message-1")

    def test_all_conversations_and_all_focus_pages_remain_discoverable(self) -> None:
        for index in range(300):
            self.message(conversation="focus", message=f"focus-{index:04d}")
            self.message(conversation=f"other-{index:04d}", message=f"other-{index:04d}")
        first = self.store.focus_page("focus")
        second = self.store.focus_page("focus", after=first[-1].message_id)
        self.assertEqual(len(first) + len(second), 300)
        self.assertEqual(self.store.count(), 600)
        changes = self.store.list_changes(after_revision=256, through_revision=600, limit=256)
        self.assertEqual((changes[0].corpus_revision, changes[-1].corpus_revision), (257, 512))

    def test_archive_restore_and_delete_emit_contiguous_tombstone_changes(self) -> None:
        self.message()
        for action, eligible in (("archived", False), ("restored", True), ("deleted", False)):
            sequence = self.event("kernel.conversation.session." + action, {"session_id": "focus"})
            self.assertEqual(self.store.get("message-1").eligible, eligible)
            self.assertEqual(self.store.get("message-1").changed_event_sequence, sequence)
        self.assertEqual(self.store.current_revision()[0], 4)
        self.assertEqual(self.store.focus_page("focus"), ())
        self.assertEqual(
            len(self.store.list_changes(after_revision=0, through_revision=4, limit=4)), 4
        )

    def test_unrelated_events_and_rolled_back_messages_do_not_move_the_feed(self) -> None:
        self.event("kernel.conversation.turn.failed", {"turn_id": "a"})
        self.assertEqual(self.store.current_revision(), (0, 0))
        self.connection.execute("BEGIN")
        self.message()
        self.connection.execute("ROLLBACK")
        self.assertEqual(self.store.current_revision(), (0, 0))
        self.assertIsNone(self.store.get("message-1"))

    def test_append_only_proof_rejects_lifecycle_change_back_and_missing_growth(self) -> None:
        self.message()
        self.assertFalse(self.store.growth_preserves_messages(after_revision=1, minimum_revision=2))
        self.message(message="message-2", role="assistant")
        self.assertTrue(self.store.growth_preserves_messages(after_revision=1, minimum_revision=2))
        self.assertFalse(self.store.growth_preserves_messages(after_revision=1, minimum_revision=3))
        for action in ("archived", "restored", "deleted"):
            self.event("kernel.conversation.session." + action, {"session_id": "focus"})
            self.assertFalse(
                self.store.growth_preserves_messages(after_revision=1, minimum_revision=2)
            )

    def test_append_only_proof_is_bounded_and_rejects_feed_gaps(self) -> None:
        self.message()
        for index in range(257):
            self.message(message=f"additional-{index}")
        self.assertFalse(self.store.growth_preserves_messages(after_revision=1, minimum_revision=2))
        self.assertTrue(
            self.store.growth_preserves_messages(after_revision=2, minimum_revision=258)
        )
        self.connection.execute(
            "DELETE FROM conversation_relevance_changes WHERE corpus_revision=3"
        )
        self.assertFalse(
            self.store.growth_preserves_messages(after_revision=2, minimum_revision=258)
        )
