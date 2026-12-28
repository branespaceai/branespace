"""Real SQLite restart, exact consent CAS, writer exclusion and partial-commit faults."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
    SQLiteAuthorizationCeremonyStore,
)
from branespace.data_layer.sqlite.governance.authorizations.writer import SQLiteAuthorizationWriter
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
)
from branespace.kernel.services.connections.oauth._operation_records.events import (
    OPERATION_EVENT_SOURCE,
)
from tests.contract.authorization.ceremonies.test_ceremony_records import (
    EPOCH,
    uid,
)
from tests.integration.extensions.authorization.lifecycle import ceremony_fixture


class CeremonyJournalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="branespace-ceremony-journal-")
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        cls.base = cls.root / "base"
        initialize_database(cls.base)

    def setUp(self):
        self.path = database_path(self.root / str(uuid4()))
        self.path.parent.mkdir(parents=True)
        shutil.copyfile(database_path(self.base), self.path)
        self.database = connect_existing_database(self.path)
        self.addCleanup(self.database.close)
        self.transactions = SQLiteUnitOfWork(self.database)
        self.events = SQLiteEventStore(self.database)
        review, fields = ceremony_fixture.connection_inputs("Disposable metadata discovery")
        with self.transactions.transaction():
            connection, event = ceremony_fixture.record_connection(
                SQLiteConnectionStore(self.database), self.events, fields
            )
        ceremony_fixture.bind_operation(self, review, connection, event)
        self.calls = []
        self.fail_participant = None
        self.store = self.make_store(self.database, self.transactions)
        clock = patch(
            "branespace.data_layer.common.authorization_journal.ceremony.commands.ceremonies.time.time_ns",
            return_value=EPOCH * 1_000_000,
        )
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def make_store(self, database, transactions):
        def participant(name, *args):
            transactions.require_active_for_connection(args[-1], connection=database)
            self.calls.append(name)
            if self.fail_participant == name:
                raise RuntimeError("synthetic_participant_unavailable")

        return SQLiteAuthorizationCeremonyStore(
            database,
            transactions=transactions,
            require_parents_current=lambda *args: participant("parents", *args),
            require_presenter_decision=lambda *args: participant("presenter", *args),
            require_coordinator_start=lambda *args: participant("coordinator", *args),
        )

    def prepare(self, operation=None, approval=None):
        with self.transactions.transaction() as scope:
            return self.store.prepare(
                scope=scope,
                operation=operation or self.operation,
                approval=approval or self.approval,
            )

    def decide(self, successor="approved", expected=None):
        with self.transactions.transaction() as scope:
            return self.store.decide(
                scope=scope, expected=expected or self.approval, successor=successor
            )

    def consume(self, expected):
        with self.transactions.transaction() as scope:
            return self.store.consume(scope=scope, expected=expected)

    def count(self):
        return self.database.execute(
            "SELECT count(*) FROM events WHERE source = ?", (OPERATION_EVENT_SOURCE,)
        ).fetchone()[0]

    def cancel(self, operation, diagnostic="cancelled"):
        with self.transactions.transaction() as scope:
            return self.store.cancel_before_exchange(
                scope=scope, expected_operation=operation, diagnostic_code=diagnostic
            )

    assert_current_matches_history = ceremony_fixture.assert_current_matches_history

    def test_writer_current_reads_reject_other_connection_graph_changes(self):
        self.prepare()
        writer = SQLiteAuthorizationWriter(self.database)
        with writer.transaction(self.store):
            self.store.get_current(uid(2))
        with closing(connect_existing_database(self.path)) as other:
            with (
                self.assertRaises(AuthorizationCeremonyConflict),
                writer.transaction(self.make_store(other, SQLiteUnitOfWork(other))),
            ):
                pass
            with SQLiteUnitOfWork(other).transaction():
                other.execute("DELETE FROM relation_adjacency")
        with self.assertRaises(AuthorizationCeremonyUnavailable), writer.transaction(self.store):
            self.store.get_current(uid(2))
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.store.get_authorization(uid(2))

    def test_restart_retains_prepared_approved_consumed_and_exact_predecessor(self):
        prepared = self.prepare()
        self.assertEqual(self.count(), 3)
        self.assertEqual((prepared.lifecycle.state, prepared.lifecycle.revision), ("absent", 0))
        self.assertEqual(prepared.lease.operation_id, uid(1))
        self.assertEqual(prepared.operations[0].state.stage, "discovery_approval")
        self.assertEqual(self.calls, ["parents"])
        approved = self.decide()
        self.assertEqual(self.count(), 4)
        with closing(connect_existing_database(self.path)) as reopened:
            store = self.make_store(reopened, SQLiteUnitOfWork(reopened))
            self.assertEqual(store.get_current(uid(2)), approved)
        consumed = self.consume(approved.approvals[0])
        self.assertEqual(self.count(), 7)
        self.assertEqual(
            (consumed.lifecycle.state, consumed.lifecycle.revision), ("authorizing", 1)
        )
        self.assertEqual(consumed.operations[0].state.stage, "discovering")
        self.assertEqual(consumed.approvals[0].payload["state"], "consumed")
        ended = self.cancel(consumed.operations[0])
        self.assertEqual(self.count(), 9)
        self.assertEqual((ended.lifecycle.state, ended.lifecycle.revision), ("absent", 2))
        self.assertIsNone(ended.lease.operation_id)
        self.assertEqual(ended.lease.generation, 1)

    def test_explicit_expiry_releases_only_proven_pre_exchange_attempt(self):
        prepared = self.prepare()
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.cancel(prepared.operations[0], "expired")
        self.clock.return_value = (EPOCH + 120_000) * 1_000_000
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.decide()
        ended = self.cancel(prepared.operations[0], "expired")
        self.assertEqual(ended.approvals[0].payload["state"], "expired")
        self.assertIsNone(ended.lease.operation_id)
        self.assertEqual(self.count(), 5)

    def test_unknown_effect_fact_prevents_false_no_effect_cleanup(self):
        prepared = self.prepare()
        with self.transactions.transaction():
            self.events.append(
                event_type="kernel.connection_authorization.oauth.effect.traced",
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload={"authorization_id": uid(2), "operation_id": uid(1)},
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.cancel(prepared.operations[0])
        self.assertEqual(self.count(), 4)

    def test_lost_commit_acknowledgement_retains_consumption_without_reentry(self):
        self.prepare()
        approved = self.decide().approvals[0]
        with closing(connect_existing_database(self.path)) as database:
            transactions = SQLiteUnitOfWork(database)
            store = self.make_store(database, transactions)
            writer = SQLiteAuthorizationWriter(database)
            with writer.transaction(store):
                self.assertEqual(store.get_authorization(uid(2)).approvals[0], approved)
            transaction = transactions.transaction

            @contextmanager
            def lost_acknowledgement():
                # Keep the real adapter's trustworthy write witness. Inject
                # only the caller's lost acknowledgement after durable COMMIT.
                with transaction() as scope:
                    yield scope
                raise TransactionCommitOutcomeUnknownError("synthetic commit acknowledgement lost")

            with (
                patch.object(transactions, "transaction", lost_acknowledgement),
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                writer.transaction(store) as scope,
            ):
                store.consume(scope=scope, expected=approved)
                self.assertEqual(
                    store.get_authorization(uid(2)).approvals[0].payload["state"], "consumed"
                )
            with (
                patch.object(store, "_replay", wraps=store._replay) as replay,
                writer.transaction(store),
            ):
                self.assertEqual(
                    store.get_authorization(uid(2)).approvals[0].payload["state"], "consumed"
                )
                self.assertEqual(replay.call_count, 1)
        current = self.store.get_authorization(uid(2))
        self.assertEqual(current.approvals[0].payload["state"], "consumed")
        self.assertEqual(current.lease.operation_id, uid(1))
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.consume(approved)
        self.assertEqual(self.count(), 7)


def open_journal(owner):
    fixture = CeremonyJournalTests()
    fixture.root, fixture.base = owner.root, owner.base
    fixture.addCleanup = owner.addCleanup
    fixture.setUp()
    return fixture


class CurrentCeremonyProjectionOwnerTests(unittest.TestCase):
    """Atomic current projection prefixes never escape or survive rollback."""

    @classmethod
    def setUpClass(cls):
        CeremonyJournalTests.setUpClass.__func__(cls)

    def setUp(self):
        self.f = open_journal(self)

    def test_nested_projection_write_failure_restores_private_reducer_and_saved_state(self):
        prepared = self.f.prepare()
        owner = self.f.store._projection
        original = owner._write

        def fail_head(statement, parameters):
            if statement.startswith("UPDATE oauth_ceremony_heads"):
                raise RuntimeError("synthetic projection failure")
            return original(statement, parameters)

        with self.f.transactions.transaction() as scope, self.f.store._mutation(scope):
            self.assertEqual(self.f.store.get_current(uid(2)), prepared)
            with (
                patch.object(owner, "_write", side_effect=fail_head),
                self.assertRaises(AuthorizationCeremonyUnavailable),
            ):
                self.f.store.decide(scope=scope, expected=self.f.approval, successor="approved")
            self.assertEqual(self.f.store.get_current(uid(2)), prepared)
            approved = self.f.store.decide(
                scope=scope, expected=self.f.approval, successor="approved"
            )
        self.assertEqual(self.f.store.get_current(uid(2)), approved)
        self.assertEqual(self.f.count(), 4)
        self.assertEqual(owner._entries, {})
