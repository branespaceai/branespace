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

    def test_message_set_preserves_order_duplicates_absence_and_exact_bound(self):
        self.message(message="first")
        self.message(message="second", role="assistant")
        first, second = self.store.get("first"), self.store.get("second")
        calls = []
        self.connection.set_trace_callback(calls.append)
        try:
            self.assertEqual(self.store.get_many(()), ())
            self.assertEqual(calls, [])
            self.assertEqual(
                self.store.get_many(("second", "missing');--", "first", "second")),
                (second, None, first, second),
            )
            self.assertEqual(len(calls), 1)
            self.assertEqual(self.store.get_many(("first",) * 256), (first,) * 256)
            for selectors in (("first",) * 257, ["first"], ("",), (1,), None):
                with (
                    self.subTest(selectors=type(selectors).__name__),
                    self.assertRaises(ValueError),
                ):
                    self.store.get_many(selectors)
            self.assertEqual(len(calls), 2)
        finally:
            self.connection.set_trace_callback(None)

    def test_message_set_observes_eligibility_change_back_and_rollback(self):
        self.message()
        original = self.store.get_many(("message-1",))[0]
        self.connection.execute("BEGIN")
        self.event("kernel.conversation.session.archived", {"session_id": "focus"})
        self.assertFalse(self.store.get_many(("message-1",))[0].eligible)
        self.connection.execute("ROLLBACK")
        self.assertEqual(self.store.get_many(("message-1",)), (original,))
        for action, eligible in (("archived", False), ("restored", True), ("deleted", False)):
            sequence = self.event("kernel.conversation.session." + action, {"session_id": "focus"})
            current = self.store.get_many(("message-1",))[0]
            self.assertEqual(
                (current.eligible, current.changed_event_sequence), (eligible, sequence)
            )

    def test_all_adapter_sets_reject_duplicate_and_foreign_native_rows(self):
        from dataclasses import asdict
        from importlib import import_module
        from types import SimpleNamespace
        from unittest.mock import patch

        self.message(message="first")
        self.message(message="second")
        first, second = self.store.get("first"), self.store.get("second")
        for dialect, name in (
            ("sqlite", "SQLite"),
            ("postgresql", "PostgreSQL"),
            ("mysql", "MySQL"),
            ("oracle", "Oracle"),
            ("sqlserver", "SQLServer"),
        ):
            path = (
                "relevance.projections.message_source"
                if dialect == "sqlite"
                else "relevance.messages"
            )
            module = import_module(f"branespace.data_layer.{dialect}.{path}")
            values = [asdict(second), asdict(first)]
            connection = SimpleNamespace(
                execute=lambda *args, values=values: SimpleNamespace(fetchall=lambda: values)
            )
            store = getattr(module, name + "MessageRelevanceSource")(connection)
            with (
                self.subTest(dialect=dialect),
                patch.object(
                    module,
                    "native_rows",
                    side_effect=lambda *args, values=values: values,
                    create=True,
                ),
            ):
                self.assertEqual(
                    store.get_many(("first", "absent", "second", "first")),
                    (first, None, second, first),
                )
                values[:] = [asdict(first), asdict(first)]
                with self.assertRaises(ValueError):
                    store.get_many(("first", "second"))
                values[:] = [asdict(second)]
                with self.assertRaises(ValueError):
                    store.get_many(("first",))

    def test_source_owner_keeps_singleton_fallback_and_rejects_misaligned_sets(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from branespace.app.services.relevance.sources.storage import RelevanceSourceStorage
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from branespace.kernel.ports.relevance.relevance_sources import RelevanceMessageSourceStore

        self.message(message="first")
        self.message(message="second")
        owner = object.__new__(RelevanceSourceStorage)
        owner.session = SimpleNamespace(require_coherent_read=Mock())
        owner.messages = SimpleNamespace(get=self.store.get)
        self.assertEqual(
            owner.current_message_rows(("second", "absent", "first", "second")),
            {"second": self.store.get("second"), "absent": None, "first": self.store.get("first")},
        )

        class LegacyStore(RelevanceMessageSourceStore):
            def get(_self, identity):
                return self.store.get(identity)

        owner.messages = LegacyStore()
        self.assertEqual(
            owner.current_message_rows(("second", "absent", "first")),
            {"second": self.store.get("second"), "absent": None, "first": self.store.get("first")},
        )
        for values in ((), (self.store.get("second"), self.store.get("first")), (None,)):
            owner.messages = SimpleNamespace(get_many=lambda _ids, values=values: values)
            with self.subTest(size=len(values)), self.assertRaises(CoreStorageUnavailable):
                owner.current_message_rows(("first", "second"))
