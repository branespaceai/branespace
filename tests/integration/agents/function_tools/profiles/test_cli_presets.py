"""Standalone CLI reads saved intent and preserves exact deletion fences."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetService,
)
from tests.integration.agents.function_tools.profiles import test_saved_presets as fixture
from tests.integration.agents.runs.composition.cli_sequential_presets_support import run_cli
from tests.integration.agents.runs.composition.sequential_preset_v5_store_support import (
    _document_v5,
)
from tests.support.substrate.home import initialized_home


class FunctionToolCliPresetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = initialized_home(Path(self.temp.name) / "home")
        self.connection = connect_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        self.store = SQLiteSequentialAgentRunCompositionPresetStore(self.connection)
        self.events = SQLiteEventStore(self.connection)
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.service = SequentialAgentRunCompositionPresetService(
            presets=self.store, events=self.events, transactions=self.transactions
        )
        self.before_events = self.events.list_events()
        self.before = len(self.before_events)

    def create(self, value=None):
        return fixture.FunctionToolSavedPresetTests.create(self, value)

    def cli(self, *arguments):
        return run_cli(
            ["agent-runs", "function-tool-presets", *arguments, "--home", str(self.home)]
        )

    def test_enrolled_profile_requires_admission_for_read_and_exact_delete(self):
        from contextlib import closing

        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.app.services.agents.sequential_presets.function_tools import (
            FunctionToolPresetService,
            FunctionToolPresetUnavailable,
        )
        from branespace.app.services.backups.personal import create_personal_backup
        from tests.support.substrate.home import sqlite_storage_provider

        created = self.create()
        bare = sqlite_storage_provider(self.home)
        with bare.session(readonly=True) as storage, storage.read_snapshot():
            initial = storage.history.require_current(None)
        root = Path(self.temp.name)
        create_personal_backup(
            home=self.home, directory=root / "backup", admission_directory=root / "anchor"
        )
        before = self.events.list_events()
        with select_core_storage(self.home) as selected:
            for provider, pin in ((bare, None), (selected.conversation_storage(), initial)):
                with (
                    self.subTest(stale=pin is not None),
                    closing(
                        FunctionToolPresetService(
                            home=self.home, storage_provider=provider, expected_history=pin
                        )
                    ) as service,
                ):
                    with self.assertRaises(FunctionToolPresetUnavailable):
                        service.get(fixture.PRESET)
                    with self.assertRaises(FunctionToolPresetUnavailable):
                        service.delete(
                            preset_id=fixture.PRESET,
                            expected_revision=created.revision,
                            **fixture.ORIGIN,
                        )

        code, output, error = self.cli("show", fixture.PRESET)
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(output)["revision"], created.revision)
        self.assertEqual(self.events.list_events(), before)
        code, _, error = self.cli("delete", fixture.PRESET, "--expected-revision", created.revision)
        self.assertEqual(code, 0, error)
        self.assertEqual(self.store.get(fixture.PRESET).status.value, "deleted")
        self.assertEqual(len(self.events.list_events()), len(before) + 1)

    def test_stale_revision_and_nonterminal_use_reject_without_mutation(self):
        created = self.create()
        code, output, error = self.cli(
            "delete", fixture.PRESET, "--expected-revision", "rev_" + "f" * 32
        )
        self.assertEqual((code, output), (1, ""))
        self.assertIn("revision", error)

        def in_use(store, **_):
            self.assertTrue(store._connection.in_transaction)
            return True

        with patch(
            "branespace.data_layer.sqlite.agents.conversation_turns.sequential_revision_use.SQLiteSequentialPresetRevisionUse.has_nonterminal_for_preset_revision",
            in_use,
        ):
            code, output, error = self.cli(
                "delete", fixture.PRESET, "--expected-revision", created.revision
            )
        self.assertEqual((code, output), (1, ""))
        self.assertIn("in use", error)
        self.assertEqual(self.store.get(fixture.PRESET), created)
        self.assertEqual(len(self.events.list_events()), self.before + 1)

    def test_family_filtered_pagination_and_legacy_isolation(self):
        self.create()
        legacy = self.service.create(
            preset_id=fixture.LEGACY,
            document=_document_v5(display_name="Old", selection_digit="b"),
            timestamp=fixture.TIME,
            **fixture.ORIGIN,
        ).record
        third_id = "preset_" + "3" * 32
        self.service.create(
            preset_id=third_id,
            document=fixture.document(empty=True),
            timestamp=fixture.TIME,
            **fixture.ORIGIN,
        )
        first = json.loads(self.cli("list", "--limit", "1")[1])
        self.assertEqual([preset["preset_id"] for preset in first["presets"]], [fixture.PRESET])
        self.assertEqual(first["next_after_preset_id"], fixture.PRESET)
        second = json.loads(
            self.cli("list", "--limit", "1", "--after-preset-id", first["next_after_preset_id"])[1]
        )
        self.assertEqual([preset["preset_id"] for preset in second["presets"]], [third_id])
        self.assertIsNone(second["next_after_preset_id"])
        self.assertEqual(self.cli("show", fixture.LEGACY)[0], 1)
        self.assertEqual(
            self.cli("delete", fixture.LEGACY, "--expected-revision", legacy.revision)[0], 1
        )
        self.assertEqual(self.cli("list", "--limit", "0")[0], 1)
        code, output, error = run_cli(
            ["agent-runs", "sequential-presets", "list", "--home", str(self.home)]
        )
        self.assertEqual(code, 0, error)
        self.assertNotIn(fixture.PRESET, output)
        self.assertNotIn(third_id, output)
