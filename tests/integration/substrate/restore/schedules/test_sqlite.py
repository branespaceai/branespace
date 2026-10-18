"""Real SQLite snapshot and native archive coverage for scheduled instructions."""

import os
import unittest
from contextlib import closing

from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.runtime.archive import export_core
from branespace.data_layer.sqlite.runtime.objects import capture_object_roster
from tests.integration.substrate.restore.schedules.contract import ScheduleBackupContract
from tests.integration.substrate.restore.sqlite import test_archive as archive_fixture


@unittest.skipUnless(os.name == "posix", "SQLite native snapshot currently requires POSIX custody")
class SQLiteScheduleBackupTests(ScheduleBackupContract, unittest.TestCase):
    snapshot = archive_fixture.SQLiteNativeArchiveTests.snapshot
    capture_roster = staticmethod(capture_object_roster)

    def setUp(self):
        archive_fixture.SQLiteNativeArchiveTests.setUp(self)
        self.storage = SQLiteConversationStorageProvider(
            self.path,
            expected_revision=self.revision,
            expected_history=self.history,
        )
        self.prepare_schedules()

    @staticmethod
    def fixture_execute(session, statement, values):
        session._connection.execute(statement, values)

    def test_native_archive_contains_historical_definitions_and_fields(self):
        first = self.save()
        second = self.edit(first)
        with self.snapshot() as snapshot:
            self.assertEqual(self.capture_roster(snapshot), ())
            export_core(snapshot, self.target)
        with closing(connect_readonly_database(self.target)) as copied:
            self.assertEqual(
                {
                    row["definition_id"]
                    for row in copied.execute(
                        "SELECT definition_id FROM scheduled_task_definitions"
                    )
                },
                {first["definition_id"], second["definition_id"]},
            )
            self.assertEqual(
                {
                    row["title"]
                    for row in copied.execute("SELECT title FROM scheduled_definition_metadata")
                },
                {"Morning task", "Revised scheduled task"},
            )
