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
