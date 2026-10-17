"""Real stopped-node SQLite snapshot carries the whole selected Memory corpus."""

import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.backups.commands import create_node_snapshot, restore_node_snapshot
from branespace.app.services.backups.queries import verify_node_snapshot

from .selected_restore_facts import MemoryRestoreFacts


class SQLiteMemorySnapshotTests(MemoryRestoreFacts, unittest.TestCase):
    def test_exact_corpus_and_unfinished_rebuild_survive_one_database_snapshot(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = directory / "home"
        initialize_selected_core(home)
        provider = select_core_storage(home).conversation_storage()
        cases = self.seed(provider)
        expected = self.read_facts(provider, cases)
        destination = directory / "snapshot"
        create_node_snapshot(app_home=home, destination=destination, node_is_stopped=True)
        inspection = verify_node_snapshot(destination)
        self.assertEqual(
            [value.path for value in inspection.databases], ["data/branespace.sqlite3"]
        )
        self.advance_after_backup(provider, cases)
        target = directory / "restored"
        restore_node_snapshot(snapshot_path=destination, app_home=target)
        restored = select_core_storage(target).conversation_storage()
        self.assertEqual(self.read_facts(restored, cases), expected)
        self.assertFalse((target / "data/plugins").exists())
        self.resume_restored_build(restored, cases)
