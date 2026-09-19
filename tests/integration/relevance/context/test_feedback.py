from __future__ import annotations

import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.feedback.store import SQLiteFeedbackStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.feedback import (
    CONTEXT_USEFULNESS,
    FeedbackCommand,
    FeedbackReference,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.kernel.services.feedback import FeedbackConflict, FeedbackService


class ContextualFeedbackTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.connection = connect_database(Path(directory.name) / "feedback.sqlite3")
        self.addCleanup(self.connection.close)
        run_migrations(self.connection, load_migrations())
        self.events = SQLiteEventStore(self.connection)
        self.store = SQLiteFeedbackStore(self.connection)
        self.branes = SQLiteBraneStore(self.connection)
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.service = FeedbackService(self.store, self.events, self.branes, self.transactions)
        self.command = FeedbackCommand(
            command_id=str(uuid.uuid4()),
            actor_id="local-user",
            context=FeedbackReference("conversations/local", "conversation-a", "watermark-1"),
            target=FeedbackReference("example.remote/team", "target-a", "version-1"),
            kind=CONTEXT_USEFULNESS,
            direction=1,
            strength=2,
            expected_revision=0,
        )

    def record(self, command: FeedbackCommand):
        with self.transactions.transaction() as scope:
            return self.service.record(command, scope=scope)

    def test_replace_clear_and_retry_preserve_one_current_assessment_and_history(self) -> None:
        first = self.record(self.command)
        second_command = replace(
            self.command,
            command_id=str(uuid.uuid4()),
            direction=-1,
            strength=3,
            expected_revision=1,
            context=replace(self.command.context, version_id="watermark-2"),
        )
        second = self.record(second_command)
        self.assertEqual(first.assessment_id, second.assessment_id)
        self.assertEqual(self.record(self.command), first)
        self.assertEqual(self.store.get(first.assessment_id), second)
        cleared = self.record(
            replace(
                second_command,
                command_id=str(uuid.uuid4()),
                direction=0,
                strength=0,
                expected_revision=2,
            )
        )
        self.assertEqual(cleared.revision, 3)
        self.assertEqual(len(self.events.list_events()), 3)
        self.assertIsNotNone(self.branes.get_brane(first.assessment_id))

    def test_conflicting_commands_and_stale_updates_do_not_change_truth(self) -> None:
        first = self.record(self.command)
        for command in (
            replace(self.command, direction=-1),
            replace(self.command, command_id=str(uuid.uuid4()), direction=-1),
        ):
            with self.assertRaises(FeedbackConflict):
                self.record(command)
        self.assertEqual(self.store.get(first.assessment_id), first)
        self.assertEqual(len(self.events.list_events()), 1)

    def test_actor_context_target_authority_and_kind_are_independent(self) -> None:
        commands = [self.command]
        for changes in (
            {"actor_id": "another-user"},
            {"context": replace(self.command.context, brane_id="conversation-b")},
            {"target": replace(self.command.target, authority_id="example.remote/other-team")},
            {"kind": "accuracy"},
        ):
            commands.append(replace(self.command, command_id=str(uuid.uuid4()), **changes))
        assessments = [self.record(command) for command in commands]
        self.assertEqual(len({item.assessment_id for item in assessments}), len(commands))
        self.assertEqual(
            len(
                self.store.for_context(
                    actor_id="local-user",
                    authority_id="conversations/local",
                    brane_id="conversation-a",
                    kind=CONTEXT_USEFULNESS,
                )
            ),
            2,
        )

    def test_rebuild_reconstructs_projection_brane_and_idempotency_receipts(self) -> None:
        first = self.record(self.command)
        second = self.record(
            replace(
                self.command,
                command_id=str(uuid.uuid4()),
                expected_revision=1,
                direction=-1,
            )
        )
        history = self.events.list_events()
        with self.transactions.transaction():
            self.connection.execute("DELETE FROM feedback_command_receipts")
            self.connection.execute("DELETE FROM feedback_assessments")
            self.connection.execute("DELETE FROM branes WHERE id=?", (first.assessment_id,))
            self.store.rebuild(history)
        self.assertEqual(self.store.get(first.assessment_id), second)
        self.assertEqual(self.record(self.command), first)
        self.assertEqual(self.branes.get_brane(first.assessment_id).source_event_id, first.event_id)

    def test_rollback_and_active_transaction_are_required(self) -> None:
        with self.assertRaises(TransactionScopeError):
            self.service.record(self.command, scope=TransactionScope())
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.transactions.transaction() as scope,
        ):
            self.service.record(self.command, scope=scope)
            raise RuntimeError("rollback")
        self.assertIsNone(self.store.get(self.command.assessment_id))
        self.assertEqual(self.events.list_events(), ())

    def test_invalid_numeric_choices_are_rejected(self) -> None:
        for changes in (
            {"direction": True},
            {"direction": 2},
            {"strength": 4},
            {"strength": True},
            {"direction": 0},
            {"expected_revision": -1},
            {"command_id": None},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(self.command, **changes)
