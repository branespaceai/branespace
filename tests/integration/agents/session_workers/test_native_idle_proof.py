"""Settled no-work reuse on real selected native sessions, never cached authority."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.postgresql.database import connection as pg_connection
from tests.integration.substrate.persistence import test_personal_turn_storage as native
from tests.integration.substrate.restore.native import fixture as restore_fixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture


class IdleProofContract:
    initialize = native.PersonalTurnContract.initialize
    args = native.PersonalTurnContract.args
    create = native.PersonalTurnContract.create
    _cancel_for_history = native.PersonalTurnContract._cancel_for_history

    def closed_turn(self, *, deleted=True):
        turn = self._cancel_for_history(self.create())
        if deleted:
            self.delete_projection(turn)
        return turn

    def delete_projection(self, turn):
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id = " + self.placeholder,
                (turn.turn_id,),
            )

    def idle(self, storage=None):
        provider = self.storage if storage is None else storage
        with provider.session(readonly=True) as session, session.read_snapshot():
            return session.personal_turns.next_queued(**self.args())

    def slot(self):
        return self.storage._no_work_proof._slot

    def test_positive_selection_never_publishes_and_new_work_is_not_hidden(self):
        self.closed_turn()
        self.assertIsNone(self.idle())
        work = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.personal_turns.next_queued(**self.args()), work)
        self.assertIsNone(self.slot().witness)

    def test_new_malformed_suffix_invalidates_settled_negative_proof(self):
        turn = self.closed_turn()
        self.assertIsNone(self.idle())
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type="kernel.conversation.turn.cancelled",
                source="invalid.test.source",
                actor_id="local.node.operator",
                payload=native.turn_event_payload(
                    {
                        "turn_id": turn.turn_id,
                        "conversation_id": turn.conversation_id,
                        "previous_revision": 2,
                        "reason_code": "operator_cancelled",
                    }
                ),
            )
        with self.assertRaises(native.AgentSessionTurnValidationError):
            self.idle()
        self.assertIsNone(self.slot().witness)

    def test_same_ledger_missing_projection_invalidates_candidate_signature(self):
        other = self.create(native.DIRECT)
        self.closed_turn()
        self.assertIsNone(self.idle())
        self.delete_projection(other)
        with self.assertRaises(native.AgentSessionTurnValidationError):
            self.idle()
        self.assertIsNone(self.slot().witness)

    def test_legitimate_terminal_projection_deletion_requires_fresh_closure(self):
        turn = self.closed_turn(deleted=False)
        self.assertIsNone(self.idle())
        before = self.slot().witness
        self.delete_projection(turn)
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(
                session.personal_turns,
                "_require_terminal_closure",
                wraps=session.personal_turns._require_terminal_closure,
            ) as closure,
        ):
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
            self.assertEqual(closure.call_count, 1)
        self.assertNotEqual(self.slot().witness.candidate_digest, before.candidate_digest)
        self.assertEqual(self.slot().witness.head_id, before.head_id)

    def test_older_snapshot_cannot_replace_newer_slot_or_resurrect_after_failure(self):
        self.closed_turn()
        with self.storage.session(readonly=True) as older:
            with older.read_snapshot():
                self.assertIsNone(older.personal_turns.next_queued(**self.args()))
            self.assertIsNone(self.idle())
            newest = self.slot()
        self.assertIs(self.slot(), newest)
        with (
            self.assertRaisesRegex(RuntimeError, "old failed"),
            self.storage.session(readonly=True) as older,
        ):
            with older.read_snapshot():
                self.assertIsNone(older.personal_turns.next_queued(**self.args()))
            # New canonical work closes under another actual session; its
            # settled negative proof supersedes this older observation.
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(self.closed_turn).result()
                self.assertIsNone(executor.submit(self.idle).result())
            latest = self.slot()
            raise RuntimeError("old failed")
        self.assertIs(self.slot(), latest)


class SQLiteIdleProofTests(IdleProofContract, unittest.TestCase):
    placeholder = "?"
    setUp = native.SQLitePersonalTurnTests.setUp


class PostgreSQLIdleProofTests(IdleProofContract, restore_fixture.PostgreSQLRestoreFixture):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "unselected-home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            initial = session.history.current()
        self.storage = self.provider(initial)
        self.initialize()

    def test_logged_connection_close_failure_cannot_publish(self):
        self.closed_turn()
        original = pg_connection.Connection.close

        def failed_close(connection):
            original(connection)
            raise RuntimeError("synthetic close failure")

        with (
            patch.object(pg_connection.Connection, "close", failed_close),
            self.assertLogs(pg_connection.__name__, level="WARNING"),
        ):
            self.assertIsNone(self.idle())
        self.assertIsNone(self.slot().witness)

    def test_logged_custody_close_failure_cannot_publish(self):
        self.closed_turn()
        original = pg_connection.ExitStack

        class FailedCustody(original):
            def close(self):
                super().close()
                raise RuntimeError("synthetic custody failure")

        with (
            patch.object(pg_connection, "ExitStack", FailedCustody),
            self.assertLogs(pg_connection.__name__, level="WARNING"),
        ):
            self.assertIsNone(self.idle())
        self.assertIsNone(self.slot().witness)


class OracleIncrementalWorkerTests(OracleRestoreFixture):
    def delete_projection(self, turn):
        from branespace.data_layer.oracle.database.statements import execute

        with self.storage.session() as session, session.transaction():
            execute(
                session._connection,
                "DELETE FROM conversation_agent_turns WHERE turn_id=:turn_id",
                {"turn_id": turn.turn_id},
            )

    placeholder = ":1"
    initialize = native.PersonalTurnContract.initialize
    args = native.PersonalTurnContract.args
    create = native.PersonalTurnContract.create
    _cancel_for_history = native.PersonalTurnContract._cancel_for_history
    closed_turn = IdleProofContract.closed_turn
    idle = IdleProofContract.idle
    slot = IdleProofContract.slot
    test_new_work = (
        IdleProofContract.test_positive_selection_never_publishes_and_new_work_is_not_hidden
    )
    test_malformed_suffix = (
        IdleProofContract.test_new_malformed_suffix_invalidates_settled_negative_proof
    )
    test_missing_projection = (
        IdleProofContract.test_same_ledger_missing_projection_invalidates_candidate_signature
    )

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "unselected-home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            initial = session.history.current()
        self.storage = self.provider(initial)
        self.initialize()
