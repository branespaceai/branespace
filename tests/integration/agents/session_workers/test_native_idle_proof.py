"""Settled no-work reuse on real selected native sessions, never cached authority."""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.postgresql.agents.composition import session as pg_composition
from branespace.data_layer.postgresql.database import connection as pg_connection
from branespace.data_layer.sqlite.agents.conversation_turns import composition as sqlite_composition
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError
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

    def test_publication_waits_for_snapshot_and_session_then_warm_read_skips_closed_facts(self):
        self.closed_turn()
        with self.storage.session(readonly=True) as session:
            with session.read_snapshot():
                self.assertIsNone(session.personal_turns.next_queued(**self.args()))
                self.assertIsNone(self.slot().witness)
            self.assertIsNone(self.slot().witness)
        self.assertIsNotNone(self.slot().witness)
        before = self.slot()
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(
                session.personal_turns,
                "_require_terminal_closure",
                side_effect=AssertionError("settled closed facts replayed"),
            ),
        ):
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
        self.assertIs(self.slot(), before)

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

    def test_projection_only_damage_and_active_authority_are_checked_on_warm_path(self):
        # A different admitted execution profile cannot become invisible evidence.
        other = self.create(native.DIRECT)
        self.closed_turn()
        self.assertIsNone(self.idle())
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE conversation_agent_turns SET model_id = "
                + self.placeholder
                + " WHERE turn_id = "
                + self.placeholder,
                ("forged-model", other.turn_id),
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

    def test_terminal_projection_state_change_invalidates_settled_closure(self):
        turn = self.closed_turn(deleted=False)
        self.assertIsNone(self.idle())
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE conversation_agent_turns SET state = 'failed', claimed_generation_id = "
                + self.placeholder
                + ", started_at = "
                + self.placeholder
                + " WHERE turn_id = "
                + self.placeholder,
                (str(uuid4()), native.LATER, turn.turn_id),
            )
        with self.assertRaises(native.AgentSessionTurnValidationError):
            self.idle()
        self.assertIsNone(self.slot().witness)

    def test_other_profile_cannot_be_hidden_by_changing_only_projection_state(self):
        other = self.create(native.DIRECT)
        self.closed_turn()
        self.assertIsNone(self.idle())
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE conversation_agent_turns SET state = 'cancelled', terminal_at = "
                + self.placeholder
                + " WHERE turn_id = "
                + self.placeholder,
                (native.LATER, other.turn_id),
            )
        with self.assertRaises(native.AgentSessionTurnValidationError):
            self.idle()
        self.assertIsNone(self.slot().witness)

    def test_exact_scope_remains_fresh_and_separate_provider_has_no_proof(self):
        self.closed_turn()
        self.assertIsNone(self.idle())
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(native.AgentSessionTurnValidationError),
        ):
            session.personal_turns.next_queued(
                principal_scope=native.PrincipalScope(str(uuid4()), str(uuid4())),
                allowed_profiles=(native.PROFILE,),
            )
        restarted = replace(self.storage)
        self.assertIsNone(restarted._no_work_proof._slot.witness)
        self.assertIsNone(self.idle(restarted))
        self.assertIsNotNone(restarted._no_work_proof._slot.witness)

    def test_writer_can_reuse_but_never_publish_or_retain_failed_scope_proof(self):
        self.closed_turn()
        cold = replace(self.storage)
        with cold.session() as session, session.transaction() as scope:
            self.assertIsNone(session.personal_turns.next_queued(**self.args(scope)))
        self.assertIsNone(cold._no_work_proof._slot.witness)
        self.assertIsNone(self.idle())
        before = self.slot()
        with (
            self.storage.session() as session,
            session.transaction() as scope,
            patch.object(
                session.personal_turns,
                "_require_terminal_closure",
                side_effect=AssertionError("settled writer proof was not reused"),
            ),
        ):
            self.assertIsNone(session.personal_turns.next_queued(**self.args(scope)))
        self.assertIs(self.slot(), before)
        with (
            self.assertRaisesRegex(RuntimeError, "writer failed"),
            self.storage.session() as session,
            session.transaction() as scope,
        ):
            self.assertIsNone(session.personal_turns.next_queued(**self.args(scope)))
            raise RuntimeError("writer failed")
        self.assertIsNone(self.slot().witness)

    def test_implicit_or_writable_read_snapshot_cannot_publish(self):
        self.closed_turn()
        with self.storage.session(readonly=True) as session:
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
        self.assertIsNone(self.slot().witness)
        with self.storage.session() as session, session.read_snapshot():
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
        self.assertIsNone(self.slot().witness)

    def test_regressed_or_replaced_turn_head_cannot_republish_a_witness(self):
        self.closed_turn()
        for changed in ("regressed", "replaced"):
            with self.subTest(head=changed):
                self.assertIsNone(self.idle())
                with self.storage.session(readonly=True) as session, session.read_snapshot():
                    original = session.personal_turns._idle_selection

                    def changed_head(*args, original=original, changed=changed):
                        witness, selected = original(*args)
                        witness = (
                            replace(witness, head_sequence=witness.head_sequence - 1)
                            if changed == "regressed"
                            else replace(witness, head_id=str(uuid4()))
                        )
                        return witness, selected

                    with patch.object(session.personal_turns, "_idle_selection", changed_head):
                        self.assertIsNone(session.personal_turns.next_queued(**self.args()))
                self.assertIsNone(self.slot().witness)

    def test_plain_transaction_cannot_reuse_explicit_snapshot_proof(self):
        self.closed_turn()
        self.assertIsNone(self.idle())
        if self.placeholder == "?":
            # Ordinary leased SQLite handles now reject manual transaction
            # control before it can impersonate an admitted snapshot.
            with (
                self.assertRaises(native.ConversationStorageError),
                self.storage.session(readonly=True) as session,
            ):
                session._connection.execute("BEGIN")
            self.assertIsNone(self.slot().witness)
            self.assertIsNone(self.slot().frontier)
            return
        with self.storage.session(readonly=True) as session:
            session._connection.execute(
                "BEGIN" if self.placeholder == "?" else "BEGIN ISOLATION LEVEL READ COMMITTED"
            )
            try:
                with (
                    patch.object(
                        session.personal_turns,
                        "_require_terminal_closure",
                        side_effect=RuntimeError("uncached implicit scope"),
                    ),
                    self.assertRaisesRegex(RuntimeError, "uncached implicit scope"),
                ):
                    session.personal_turns.next_queued(**self.args())
            finally:
                session._connection.execute("ROLLBACK")
        self.assertIsNone(self.slot().witness)

    def test_body_and_snapshot_settlement_failure_cannot_publish(self):
        self.closed_turn()
        with (
            self.assertRaisesRegex(RuntimeError, "body failed"),
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
            raise RuntimeError("body failed")
        self.assertIsNone(self.slot().witness)
        composition = sqlite_composition if self.placeholder == "?" else pg_composition
        name = "sqlite_read_snapshot" if self.placeholder == "?" else "postgresql_read_snapshot"
        original = getattr(composition, name)

        @contextmanager
        def uncertain(connection, **options):
            with original(connection, **options):
                yield
            raise TransactionRollbackOutcomeUnknownError("synthetic settlement uncertainty")

        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            self.storage.session(readonly=True) as session,
            patch.object(composition, name, uncertain),
            session.read_snapshot(),
        ):
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
        self.assertIsNone(self.slot().witness)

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

    def test_warm_claim_work_does_not_grow_with_unrelated_closed_turns(self):
        from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection

        def measured(expected):
            with self.storage.session(readonly=True) as session, session.read_snapshot():
                steps, statements = [], []
                connection = native_sqlite_connection(session._connection)
                connection.set_progress_handler(lambda: steps.append(1) or 0, 100)
                connection.set_trace_callback(statements.append)
                try:
                    self.assertEqual(session.personal_turns.next_queued(**self.args()), expected)
                finally:
                    connection.set_progress_handler(None, 0)
                    connection.set_trace_callback(None)
            self.assertTrue(any("turn_projection_changes" in sql for sql in statements))
            self.assertFalse(
                any("SELECT candidate_turn_id AS turn_id FROM facts" in sql for sql in statements)
            )
            return 100 * len(steps)

        self.closed_turn()
        self.assertIsNone(self.idle())
        self.assertIsNotNone(self.slot().frontier)
        first = self.create()
        before = measured(first)
        self._cancel_for_history(first)
        for _ in range(24):
            self.closed_turn()
        self.assertIsNone(self.idle())
        second = self.create()
        after = measured(second)
        self.assertLessEqual(after, before * 1.10 + 1000)

    def test_projection_change_locator_is_protected_and_rollback_sensitive(self):
        self.closed_turn()
        self.assertIsNone(self.idle())
        before = self.slot().frontier
        with (
            self.storage.session() as session,
            session.transaction(),
            self.assertRaises(sqlite3.DatabaseError),
        ):
            session._connection.execute("DELETE FROM turn_projection_changes")
        with (
            self.assertRaisesRegex(RuntimeError, "rollback"),
            self.storage.session() as session,
            session.transaction(),
        ):
            session._connection.execute("UPDATE conversation_agent_turns SET state=state")
            raise RuntimeError("rollback")
        self.assertIsNone(self.idle())
        self.assertEqual(self.slot().frontier, before)

    def test_connection_cleanup_failure_cannot_publish(self):
        from branespace.data_layer.sqlite.agents.conversation_turns import provider

        self.closed_turn()
        original = provider.ordinary_connection

        @contextmanager
        def failed_close(path, **options):
            with original(path, **options) as connection:
                yield connection
            raise provider.DatabaseSessionError("synthetic close failure")

        with (
            patch.object(provider, "ordinary_connection", failed_close),
            self.assertRaises(native.ConversationStorageError),
        ):
            self.idle()
        self.assertIsNone(self.slot().witness)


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
