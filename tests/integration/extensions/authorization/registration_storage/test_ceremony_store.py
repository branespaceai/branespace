"""The selected session owns exact consent, replay and rollback on each engine."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import UUID, uuid5

from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.services.connections.oauth._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    operation_reserved_event,
)
from branespace.kernel.services.connections.oauth._operation_records.operations import (
    OAUTH_OPERATION_RELATION,
)
from tests.contract.authorization.ceremonies.test_ceremony_records import (
    CONNECTION_ID,
    EPOCH,
    uid,
)
from tests.integration.agents.function_tool_preparation.storage.fixture import drop_native_namespace
from tests.integration.extensions.authorization.lifecycle import ceremony_fixture
from tests.integration.substrate.persistence import test_conversation_storage as storage


class CeremonyStoreContract:
    def arrange(self):
        clock = patch(
            "branespace.data_layer.common.authorization_journal.ceremony.commands.ceremonies.time.time_ns",
            return_value=EPOCH * 1_000_000,
        )
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.calls = []
        self.failure = None
        review, fields = ceremony_fixture.connection_inputs("Selected journal fixture")
        with self.provider.session() as session, session.transaction():
            connection, event = ceremony_fixture.record_connection(
                session.connections, session.events, fields
            )
        ceremony_fixture.bind_operation(self, review, connection, event)

    def store(self, session, *, historical=False):
        def admit(name, *args):
            if historical:
                self.fail("readback repeated admission")
            session.require_active(args[-1])
            self.calls.append(name)
            if self.failure == name:
                raise ValueError("synthetic_participant_failure")

        return session.authorization_ceremony_store(
            require_parents_current=lambda *args: admit("parents", *args),
            require_presenter_decision=lambda *args: admit("decision", *args),
            require_coordinator_start=lambda *args: admit("start", *args),
        )

    def read(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return self.store(session, historical=True).get_authorization(uid(2))

    assert_current_matches_history = ceremony_fixture.assert_current_matches_history

    def prepare(self, operation=None, approval=None):
        with self.provider.session() as session, session.transaction() as scope:
            return self.store(session).prepare(
                scope=scope,
                operation=operation or self.operation,
                approval=approval or self.approval,
            )

    def decide(self, expected=None, successor="approved"):
        with self.provider.session() as session, session.transaction() as scope:
            return self.store(session).decide(
                scope=scope, expected=expected or self.approval, successor=successor
            )

    def consume(self, expected):
        with self.provider.session() as session, session.transaction() as scope:
            return self.store(session).consume(scope=scope, expected=expected)

    def facts(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return tuple(
                e for e in session.events.list_events() if e.source == OPERATION_EVENT_SOURCE
            )

    def test_restart_preserves_exact_preparation_approval_consumption_and_lookup(self):
        self.assertIsNone(self.read())
        prepared = self.prepare()
        self.assert_current_matches_history(self.read(), prepared)
        self.assertEqual(self.prepare(), prepared)
        approved = self.decide()
        self.assert_current_matches_history(self.read(), approved)
        consumed = self.consume(approved.approvals[0])
        self.assertEqual(consumed.lifecycle.state, "authorizing")
        self.assert_current_matches_history(self.read(), consumed)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            journal = self.store(session, historical=True)
            self.assertEqual(journal.get_operation(uid(1)), consumed.operations[0])
            self.assert_current_matches_history(
                journal.get_for_connection(
                    CONNECTION_ID, self.operation.payload["authorization_profile_id"]
                ),
                consumed,
            )
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.consume(approved.approvals[0])
        self.assert_current_matches_history(self.read(), consumed)

    def test_duplicate_operation_reservations_fail_closed_after_restart(self):
        self.prepare()
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=OPERATION_RESERVED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=operation_reserved_event(self.operation),
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()

    def test_history_dependency_batch_keeps_foreign_effect_collision_and_original_reader(self):
        from types import SimpleNamespace

        from branespace.data_layer.common.authorization_journal.ceremony.history.dependencies import (
            HistoryDependencies,
        )
        from branespace.kernel.services.connections.oauth._journals.effect_events import (
            EFFECT_RESERVED_EVENT,
        )

        self.prepare()
        effect_id = uid(90)
        with self.provider.session() as session, session.transaction():
            collision = session.events.append(
                event_type=EFFECT_RESERVED_EVENT,
                source="fixture.foreign.source",
                actor_id="local.node.operator",
                payload={"effect_id": effect_id},
            )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            journal = self.store(session, historical=True)
            facts = journal._facts(uid(2)) + (
                SimpleNamespace(payload={"effect_id": effect_id}, event_type="fixture", sequence=1),
            )
            batch = journal._history_dependencies(facts)
            self.assertIs(type(batch), HistoryDependencies)
            expected = journal._reservation(uid(1))
            self.assertEqual(batch._reservation(uid(1)), expected)
            self.assertEqual(batch._effect_reservation_ids(effect_id), (collision.id,))
            self.assertEqual(
                batch._effect_reservation_ids(effect_id), journal._effect_reservation_ids(effect_id)
            )
            batch._require_single_identity(self.operation)
            with patch.object(journal, "_reservation", side_effect=ValueError("custom dependency")):
                self.assertIs(journal._history_dependencies(facts), journal)

    def test_owned_graph_repair_preserves_all_canonical_facts(self):
        expected = self.prepare()
        before = self.facts()
        relation_id = str(uuid5(UUID(uid(1)), OAUTH_OPERATION_RELATION))
        with self.provider.session() as session, session.transaction():
            self.erase_projection(session, relation_id)
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()
        with self.provider.session() as session, session.transaction() as scope:
            repaired = self.store(session, historical=True).rebuild(
                scope=scope, authorization_id=uid(2)
            )
        self.assertEqual(repaired, expected)
        self.assert_current_matches_history(self.read(), expected)
        self.assertEqual(self.facts(), before)

    def test_graph_rowset_overflow_and_bind_fallback_preserve_complete_history(self):
        import sys

        from branespace.data_layer.common.authorization_journal.ceremony.projection import (
            ceremony_graph_reads,
        )

        self.prepare()
        expected, events = self._read_graph_audit(), self.facts()
        original = ceremony_graph_reads._GraphReadBatch._load_set.__code__
        for limit in ("_SET_ROWS", "_BIND_BATCH"):
            with self.subTest(limit=limit), patch.object(ceremony_graph_reads, limit, 1):
                outcomes = []

                def observe(frame, event, value, outcomes=outcomes):
                    if event == "return" and frame.f_code is original:
                        outcomes.append(value)

                self.assertIsNone(sys.getprofile())
                sys.setprofile(observe)
                try:
                    actual = self._read_graph_audit()
                finally:
                    sys.setprofile(None)
                self.assertTrue(outcomes, "The native reader must exercise the graph batch.")
                self.assertTrue(all(value is False for value in outcomes))
                self.assertEqual(actual, expected)
                self.assertEqual(self.facts(), events)

    def _read_graph_audit(self):
        # Inspect the native canonical replay directly. SQLite's independent
        # immutable replay memo can otherwise renew recorded SQL without
        # entering a new graph batch, which would not exercise these branches.
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return self.store(session, historical=True)._audit_state(uid(2))

    def test_one_decision_wins_between_independent_connections(self):
        self.prepare()
        barrier = Barrier(2)

        def decide():
            barrier.wait(5)
            try:
                return self.decide()
            except AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: decide(), range(2)))
        self.assertEqual(sum(r is not None for r in results), 1)
        self.assertEqual(self.read().approvals[0].payload["state"], "approved")


class SQLiteCeremonyStoreTests(CeremonyStoreContract, unittest.TestCase):
    reopen = storage.SQLiteConversationStorageTests.reopen

    def erase_projection(self, session, relation_id):
        session._connection.execute("DELETE FROM relations WHERE id = ?", (relation_id,))

    def setUp(self):
        storage.SQLiteConversationStorageTests.setUp(self)
        self.arrange()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLCeremonyStoreTests(CeremonyStoreContract, unittest.TestCase):
    reopen = storage.PostgreSQLConversationStorageTests.reopen

    def erase_projection(self, session, relation_id):
        session._connection.execute("DELETE FROM relations WHERE id = %s", (relation_id,))

    def setUp(self):
        if self._testMethodName == (
            "test_history_dependency_batch_keeps_foreign_effect_collision_and_original_reader"
        ):
            from branespace.data_layer.common.transactions.connections.leased_handles import (
                LeaseConnection,
            )

            from .fixture import RegistrationFixture

            RegistrationFixture.postgres_setup(self)
            self.assertIsNotNone(self.provider.connection_owner)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                self.assertIs(type(session._connection), LeaseConnection)
            return
        storage.PostgreSQLConversationStorageTests.setUp(self)
        self.addCleanup(drop_native_namespace, self.destination)
        self.arrange()
