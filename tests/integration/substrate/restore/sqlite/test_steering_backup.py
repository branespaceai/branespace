"""Backup after the real hosted worker retains an undelivered steering input."""

import os
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.storage.backup_archive import read_retention
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.backups.personal import create_personal_backup
from tests.integration.agents.pending_inputs import test_steering as steering_fixture


@unittest.skipUnless(os.name == "posix", "personal archives currently require POSIX")
class SQLiteSteeringBackupTests(unittest.TestCase):
    def test_completed_worker_and_held_steering_are_captured_without_replay(self):
        helper = steering_fixture.SteeringTests()
        self.addCleanup(helper.doCleanups)
        fixture = helper.hosted_fixture()
        service = PendingInputs(fixture.h.home)
        self.addCleanup(service.close)
        late, delivered = [], []

        def before(ordinal, run_id):
            if ordinal == 1:
                delivered.append(helper.enqueue_at_boundary(service, run_id, "Use metric units."))

        def after(ordinal, run_id):
            if ordinal == 2:
                late.append(helper.enqueue_at_boundary(service, run_id, "A held update"))

        helper.exercise_model_rounds(fixture, before=before, after=after)
        fixture.endpoint.close()
        fixture.f.hosted.close()
        snapshot = service.snapshot(late[0].session_id)
        self.assertEqual(snapshot["items"][0]["state"], "held")
        requests = fixture.h.requests()
        self.assertEqual(len(requests), 2)
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        directory = root / "archive"
        manifest = create_personal_backup(
            home=fixture.h.home, directory=directory, admission_directory=root / "admission"
        )
        retained = read_retention(directory, manifest.retention)
        self.assertTrue(
            any(
                item.kind == "input" and item.record_id == late[0].input_id and item.state == "held"
                for item in retained.review
            )
        )
        selected = select_core_storage(fixture.h.home)
        with (
            selected.conversation_storage().session(readonly=True) as session,
            session.read_snapshot(),
        ):
            row = session._connection.execute(
                "SELECT state FROM conversation_pending_inputs WHERE input_id=?",
                (late[0].input_id,),
            ).fetchone()
            self.assertEqual(row[0], "held")
            row = session._connection.execute(
                "SELECT state FROM conversation_pending_inputs WHERE input_id=?",
                (delivered[0].input_id,),
            ).fetchone()
            self.assertEqual(row[0], "completed")
        self.assertEqual(fixture.h.requests(), requests)
        self.assertIn("Use metric units.", repr(requests))
        self.assertNotIn("A held update", repr(requests))
