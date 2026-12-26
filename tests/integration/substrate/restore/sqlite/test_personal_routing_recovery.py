"""Native restoration retains route receipts without resuming routing work."""

import os
import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.server.features.agents.agent_sessions.routing import AppRoutingSessionEndpoint
from branespace.app.services.agents.routing.storage import routing_session
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.kernel.domain.agents.routing.attempts import (
    RoutingAttempt,
    RoutingAttemptConflict,
    RoutingTarget,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnValidationError
from tests.integration.substrate.persistence.test_conversation_storage import (
    ConversationStorageContract,
)
from tests.integration.substrate.restore.sqlite import test_personal_restore as restore


@unittest.skipUnless(os.name == "posix", "personal recovery currently requires POSIX custody")
class PersonalRoutingRecoveryTests(unittest.TestCase):
    new_conversation = ConversationStorageContract.create
    capture = restore.SQLitePersonalRestoreTests.create
    prepare = restore.SQLitePersonalRestoreTests.prepare
    apply = restore.SQLitePersonalRestoreTests.apply

    def setUp(self):
        restore.SQLitePersonalRestoreTests.setUp(self)
        self.provider = self.selected.conversation_storage()
        self.session_id = self.message.conversation_id
        self.target = RoutingTarget(
            "basic",
            "agent.run.composition_preset.model_only.v1",
            "preset_" + "a" * 32,
            "rev_" + "b" * 32,
        )

    def initial(self, *, session_id=None):
        return RoutingAttempt(
            attempt_id=str(uuid4()),
            session_id=session_id or self.session_id,
            router_profile_id="preset_" + "c" * 32,
            router_profile_revision="rev_" + "d" * 32,
            request_key_digest="sha256:" + uuid4().hex * 2,
            request_digest="sha256:" + "e" * 64,
            submitted_content_object_id=self.message.content_object_id,
        )

    def reserve(self, *, session_id=None):
        initial = self.initial(session_id=session_id)
        with self.provider.session() as session, session.transaction() as scope:
            record, created = session.routing_attempts.reserve(initial, scope=scope)
            self.assertTrue(created)
            return record

    def dispatching(self):
        record = self.reserve()
        with self.provider.session() as session, session.transaction() as scope:
            for values in (
                dict(state="classifying"),
                dict(state="selected", selected_target=self.target),
                dict(state="dispatching"),
            ):
                record = session.routing_attempts.advance(record, scope=scope, **values)
        return record

    def restore(self):
        self.capture()
        self.apply(self.prepare())
        self.provider = self.enterContext(select_core_storage(self.home)).conversation_storage()

    def recover_owner(self):
        def transaction(callback):
            with routing_session(PersonalExecutionStorage(self.provider)) as (store, context):
                return callback(store, context)

        AppRoutingSessionEndpoint._recover(SimpleNamespace(_transaction=transaction))

    def test_historical_routing_is_readable_but_not_an_active_owner(self):
        historical = self.dispatching()
        self.restore()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            store = session.routing_attempts
            self.assertEqual(store.get(historical.attempt_id), historical)
            self.assertEqual(store.by_request(historical.request_key_digest), historical)
            self.assertIsNone(store.active_for_conversation(self.session_id))
            self.assertEqual(store.pending(), ())
        self.recover_owner()
        with self.provider.session() as session, session.transaction() as scope:
            store = session.routing_attempts
            self.assertEqual(store.get(historical.attempt_id), historical)
            with self.assertRaises(RoutingAttemptConflict):
                store.advance(historical, state="outcome_unknown", scope=scope)
            session.intake.require_direct_submission_available(
                self.session_id, "fresh-direct-after-restore", scope=scope
            )
        fresh = self.reserve()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.routing_attempts.active_for_conversation(self.session_id), fresh
            )
            self.assertEqual(session.routing_attempts.pending(), (fresh,))
        self.recover_owner()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.routing_attempts.get(historical.attempt_id), historical)
            self.assertEqual(session.routing_attempts.get(fresh.attempt_id).state, "failed")

    def test_old_request_key_is_a_read_only_receipt_without_target_admission(self):
        historical = self.dispatching()
        self.restore()
        duplicate = replace(
            self.initial(),
            request_key_digest=historical.request_key_digest,
            request_digest=historical.request_digest,
        )
        with self.provider.session() as session, session.transaction() as scope:
            store = session.routing_attempts
            before = session._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            self.assertEqual(store.reserve(duplicate, scope=scope), (historical, False))
            with self.assertRaises(RoutingAttemptConflict):
                store.reserve(replace(duplicate, request_digest="sha256:" + "f" * 64), scope=scope)
            with self.assertRaises(RoutingAttemptConflict):
                store.require_target(
                    attempt_id=historical.attempt_id,
                    session_id=self.session_id,
                    family=self.target.family,
                    preset_id=self.target.preset_id,
                    preset_revision=self.target.preset_revision,
                    submitted_content_object_id=historical.submitted_content_object_id,
                    idempotency_key=historical.target_idempotency_key,
                    scope=scope,
                )
            with self.assertRaises(AgentSessionTurnValidationError):
                session.intake.require_routed_submission_available(historical, scope=scope)
            self.assertEqual(
                session._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0], before
            )

    def test_native_guards_prevent_historical_mutation_and_relabeling(self):
        historical = self.reserve()
        self.restore()
        fresh = self.reserve()
        with closing(connect_existing_database(database_path(self.home))) as connection:
            for statement, values in (
                (
                    "UPDATE conversation_routing_attempts SET state = 'failed' WHERE attempt_id = ?",
                    (historical.attempt_id,),
                ),
                (
                    "UPDATE conversation_routing_attempts SET history_transition_id = NULL WHERE attempt_id = ?",
                    (fresh.attempt_id,),
                ),
            ):
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(statement, values)
            value = dict(
                connection.execute(
                    "SELECT * FROM conversation_routing_attempts WHERE attempt_id = ?",
                    (historical.attempt_id,),
                ).fetchone()
            )
            value["history_transition_id"] = connection.execute(
                "SELECT history_transition_id FROM conversation_routing_attempts WHERE attempt_id = ?",
                (fresh.attempt_id,),
            ).fetchone()[0]
            connection.execute(
                "DELETE FROM conversation_routing_attempts WHERE attempt_id = ?",
                (historical.attempt_id,),
            )
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO conversation_routing_attempts ("
                    + ",".join(value)
                    + ") VALUES ("
                    + ",".join("?" for _ in value)
                    + ")",
                    tuple(value.values()),
                )
            connection.rollback()

    def test_missing_historical_projection_is_not_hidden_from_current_intake(self):
        historical = self.reserve()
        self.restore()
        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute(
                "DELETE FROM conversation_routing_attempts WHERE attempt_id = ?",
                (historical.attempt_id,),
            )
            connection.commit()
        with self.provider.session() as session, session.transaction() as scope:
            for lookup in (
                session.routing_attempts.pending,
                lambda: session.routing_attempts.active_for_conversation(self.session_id),
                lambda: session.intake.require_direct_submission_available(
                    self.session_id,
                    "fresh-request",
                    scope=scope,
                ),
            ):
                with self.assertRaises(RoutingAttemptConflict):
                    lookup()

    def test_second_restore_retains_both_old_reservations_without_starving_new_work(self):
        original = self.reserve()
        self.restore()
        intermediate = self.reserve()
        self.directory = self.root / "second-archive"
        self.capture()
        self.apply(
            restore.prepare_personal_restore(
                home=self.home,
                backup_directory=self.directory,
                safety_directory=self.root / "second-safety",
                clock=lambda: 1792340001,
            )
        )
        self.provider = self.enterContext(select_core_storage(self.home)).conversation_storage()
        fresh = self.reserve()
        with self.provider.session() as session, session.transaction() as scope:
            store = session.routing_attempts
            self.assertEqual(store.pending(), (fresh,))
            self.assertEqual(store.active_for_conversation(self.session_id), fresh)
            for old in (original, intermediate):
                self.assertEqual(store.get(old.attempt_id), old)
                with self.assertRaises(RoutingAttemptConflict):
                    store.advance(old, state="failed", scope=scope)
        self.recover_owner()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.routing_attempts.pending(), ())
            for old in (original, intermediate):
                self.assertEqual(session.routing_attempts.get(old.attempt_id), old)

    def test_more_than_one_recovery_batch_of_old_routes_does_not_hide_current_work(self):
        historical = [self.reserve()]
        for index in range(64):
            conversation = self.new_conversation("old-route-" + str(index)).session.session_id
            historical.append(self.reserve(session_id=conversation))
        self.restore()
        fresh = self.reserve()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.routing_attempts.pending(), (fresh,))
        self.recover_owner()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.routing_attempts.get(fresh.attempt_id).state, "failed")
            self.assertEqual(session.routing_attempts.pending(), ())
            for old in historical:
                self.assertEqual(session.routing_attempts.get(old.attempt_id), old)
