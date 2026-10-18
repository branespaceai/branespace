"""Backup after the real hosted worker retains an undelivered steering input."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.backup_archive import read_retention
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.backups.personal import create_personal_backup
from tests.integration.agents.pending_inputs import test_steering as steering_fixture


@unittest.skipUnless(os.name == "posix", "personal archives currently require POSIX")
class SQLiteSteeringBackupTests(unittest.TestCase):
    def test_completed_worker_and_held_steering_are_captured_without_replay(self):
        fixture = steering_fixture.hosted.FunctionToolHostedWebEndpointTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        helper = steering_fixture.SteeringTests()
        service = PendingInputs(fixture.h.home)
        original = PendingInputs.model_updates_in_current_transaction
        calls, late, delivered = 0, [], []

        def boundary(owner, *, store, content, run_id, invocation_id):
            nonlocal calls
            calls += 1
            if calls == 1:
                delivered.append(
                    helper.enqueue_at_boundary(service, store, run_id, "Use metric units.")
                )
            selected = original(
                owner, store=store, content=content, run_id=run_id, invocation_id=invocation_id
            )
            if calls == 2:
                late.append(helper.enqueue_at_boundary(service, store, run_id, "A held update"))
            return selected

        with patch.object(PendingInputs, "model_updates_in_current_transaction", boundary):
            fixture.exercise_hosted_tool_worker(retire=False)
        fixture.endpoint.close()
        fixture.f.hosted.close()
        self.assertEqual(calls, 2)
        before = service.snapshot(late[0].session_id)
        self.assertEqual(before["items"][0]["state"], "held")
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
        self.assertIn("Use metric units.", repr(fixture.h.requests()))
        self.assertNotIn("A held update", repr(fixture.h.requests()))
