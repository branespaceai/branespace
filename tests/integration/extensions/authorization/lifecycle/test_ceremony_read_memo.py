"""Fresh SQL dependencies, detached replay values, and transaction-local mutations."""

from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing
from json import dumps
from types import SimpleNamespace
from unittest.mock import patch

from branespace.data_layer.common.authorization_journal.ceremony.history import ceremony_replay
from branespace.data_layer.sqlite.database import _dependency_memo
from branespace.data_layer.sqlite.governance.authorizations import ceremonies, ceremony_read_memo
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.services.connections.oauth._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    operation_reserved_event,
)
from tests.contract.authorization.ceremonies.test_ceremony_records import uid
from tests.integration.extensions.authorization.lifecycle import test_ceremony_journal as fixture


def _spy(owner, method):
    return patch.object(owner, method, wraps=getattr(owner, method))


def _expected_history(case, store, current):
    # The mutation returns bounded current facts. Reconstruct the full history
    # without a checkpoint as the independent reference for cached audit reads.
    with store._snapshot():
        history, _ = ceremony_replay.replay_ceremony(store, current.authorization_id)
    fixture.CeremonyJournalTests.assert_current_matches_history(case, history, current)
    return history


class CeremonyReadMemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.CeremonyJournalTests.setUpClass.__func__(cls)

    def setUp(self):
        self.f = fixture.open_journal(self)
        self.prepared = self.f.prepare()
        self.expected = _expected_history(self, self.f.store, self.prepared)
        ceremony_read_memo._memo.clear()
        self.addCleanup(ceremony_read_memo._memo.clear)

    def read(self, connection=None):
        store = (
            self.f.store
            if connection is None
            else self.f.make_store(connection, SQLiteUnitOfWork(connection))
        )
        return store.get_authorization(uid(2))

    # The unbatched repair reducer can reuse its prefix only after revalidation.
    @patch.object(ceremonies.SQLiteAuthorizationCeremonyStore, "_history_dependencies", None)
    def test_repair_reuses_fold_but_repairs_current_graph_without_appending_events(self):
        self.read()
        before = self.f.events.list_events()
        self.f.database.execute("DELETE FROM relation_adjacency")
        with (
            _spy(ceremony_replay, "replay_operation_event") as operations,
            self.f.transactions.transaction(),
        ):
            repaired, _ = self.f.store._read(uid(2), repair=True)
        self.assertEqual(operations.call_count, 0)
        self.assertEqual(repaired, self.expected)
        self.assertEqual(self.f.events.list_events(), before)
        self.assertEqual(self.read(), self.expected)

    def test_duplicate_prior_operation_in_foreign_history_rejects_reused_prefix(self):
        self.read()
        with self.f.transactions.transaction():
            self.f.events.append(
                event_type=OPERATION_RESERVED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=operation_reserved_event(self.f.operation) | {"authorization_id": uid(90)},
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()

    def test_small_capture_budget_falls_back_without_changing_the_result(self):
        for limits in ({"maximum_queries": 1}, {"maximum_entry_bytes": 1024}):
            with self.subTest(limits=limits):
                memo = CeremonyReadMemoBoundaryTests.memo(**limits)
                with patch.object(ceremony_read_memo, "_memo", memo):
                    self.assertEqual(self.read(), self.expected)
                    with self.f.transactions.transaction() as scope:
                        self.assertEqual(
                            self.f.store.rebuild(scope=scope, authorization_id=uid(2)),
                            self.prepared,
                        )
                    self.assertEqual(memo._bytes, 0)
                    self.assertEqual(len(memo._entries), 0)


class CeremonyReadMemoBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("BEGIN")
        self.journal = SimpleNamespace(_db=self.db)
        self.addCleanup(self.db.close)
        ceremony_read_memo._memo.clear()
        self.addCleanup(ceremony_read_memo._memo.clear)

    @staticmethod
    def memo(**overrides):
        limits = dict(
            maximum_queries=4096,
            maximum_entry_bytes=16 * 1024 * 1024,
            maximum_total_bytes=64 * 1024 * 1024,
            maximum_entries=8,
        )
        return _dependency_memo._DependencyMemo(**(limits | overrides))

    def history_reads(self):
        self.db.execute(
            "CREATE TABLE events (sequence INTEGER PRIMARY KEY, id, event_type, source, payload_json)"
        )
        keys = (
            "caller_plugin_id",
            "capability_name",
            "risk_class",
            "authority_scope_schema_id",
            "authority_scope_digest",
        )
        for sequence, event_type, selector in (
            (2, "grant", "a"),
            (5, "revoke", "a"),
            (8, "grant", "a"),
            (12, "grant", "b"),
        ):
            self.db.execute(
                "INSERT INTO events VALUES (?, ?, ?, ?, ?)",
                (
                    sequence,
                    str(sequence),
                    event_type,
                    "fixture",
                    dumps(dict.fromkeys(keys, selector)),
                ),
            )
        for sequence, payload in enumerate(
            ({"effect_id": "one"}, {"effect_id": "two"}, {"effect_id": 1}, {"effect_id": None}, {}),
            start=20,
        ):
            self.db.execute(
                "INSERT INTO events VALUES (?, ?, 'effect', 'fixture', ?)",
                (sequence, str(sequence), dumps(payload)),
            )
        reader = _dependency_memo._ReplayReader(
            self.db, maximum_queries=4096, maximum_entry_bytes=16 * 1024 * 1024
        )
        for selector in ("a", "b"):
            for cutoff in (1, 2, 3, 5, 6, 8, 9, 12, 13, 30):
                reader.execute(
                    ceremony_read_memo._GRANT_READ, (cutoff, "grant", "revoke", *((selector,) * 5))
                )
        for effect in ("one", "two"):
            reader.execute(ceremony_read_memo._EFFECT_READ, ("effect", effect))
        reader.execute("SELECT 42 AS ordinary_dependency")
        return tuple(reader.reads.items())

    def test_history_batch_detects_changed_grants_foreign_duplicates_and_rollback(self):
        reads = self.history_reads()
        mutations = (
            "UPDATE events SET source='changed' WHERE sequence=2",
            "UPDATE events SET event_type='revoke' WHERE sequence=8",
            "UPDATE events SET payload_json=json_set(payload_json, '$.extra', 1) WHERE sequence=12",
            "DELETE FROM events WHERE sequence=5",
            "INSERT INTO events SELECT 7, '7', 'grant', source, payload_json FROM events WHERE sequence=2",
            "INSERT INTO events SELECT 50, 'foreign', event_type, source, payload_json FROM events WHERE sequence=20",
            "UPDATE events SET id=20 WHERE sequence=20",
        )
        for sql in mutations:
            with self.subTest(sql=sql):
                self.db.execute("SAVEPOINT changed")
                try:
                    self.db.execute(sql)
                    self.assertFalse(_dependency_memo._matches(self.db, reads))
                    self.assertFalse(ceremony_read_memo._renew_history(self.db, reads))
                finally:
                    self.db.execute("ROLLBACK TO changed")
                    self.db.execute("RELEASE changed")
                self.assertTrue(ceremony_read_memo._renew_history(self.db, reads))

    def test_history_batch_retains_columns_types_and_unbatched_empty_effects(self):
        reads = self.history_reads()
        for kind in ("columns", "types"):
            changed = []
            for key, (columns, rows) in reads:
                if key[0] == ceremony_read_memo._EFFECT_READ:
                    if kind == "columns":
                        columns = (("wrong", *columns[0][1:]),)
                    else:
                        rows = (((int, 20),),)
                changed.append((key, (columns, rows)))
            with self.subTest(kind=kind):
                self.assertFalse(ceremony_read_memo._renew_history(self.db, changed))
        reader = _dependency_memo._ReplayReader(
            self.db, maximum_queries=4096, maximum_entry_bytes=16 * 1024 * 1024
        )
        reader.execute(ceremony_read_memo._EFFECT_READ, ("effect", "missing"))
        self.assertTrue(ceremony_read_memo._renew_history(self.db, tuple(reader.reads.items())))

    def test_unsupported_reader_or_cursor_operation_falls_back_to_ordinary_replay(self):
        for operation in ("cursor", "description", "fetchmany"):
            with self.subTest(operation=operation):
                calls = []

                def replay(journal, authorization_id, operation=operation, calls=calls):
                    calls.append(journal._db is self.db)
                    if operation == "cursor":
                        with closing(journal._db.cursor()) as cursor:
                            return cursor.execute("SELECT 1").fetchone()[0], ()
                    cursor = journal._db.execute("SELECT 1 AS value")
                    if operation == "description":
                        return cursor.description[0][0], ()
                    return cursor.fetchmany(1)[0][0], ()

                self.assertEqual(
                    ceremony_read_memo.replay_unchanged(
                        self.journal, "probe", replay, snapshot_only=True
                    ),
                    "value" if operation == "description" else 1,
                )
                self.assertEqual(calls, [False, True])
                self.assertIsNone(ceremony_read_memo._memo.get(("probe", replay)))

    def test_unsupported_hit_scalar_uses_ordinary_replay_without_changing_its_error(self):
        failure = None

        def replay(journal, authorization_id):
            if failure is not None:
                raise failure
            return journal._db.execute("SELECT 1").fetchone()[0], ()

        self.assertEqual(
            ceremony_read_memo.replay_unchanged(self.journal, "probe", replay), (1, ())
        )
        with patch.object(_dependency_memo, "_typed", side_effect=_dependency_memo._Uncacheable):
            self.assertEqual(
                ceremony_read_memo.replay_unchanged(self.journal, "probe", replay), (1, ())
            )
            failure = ValueError("ordinary replay failure")
            with self.assertRaises(ValueError) as caught:
                ceremony_read_memo.replay_unchanged(self.journal, "probe", replay)
            self.assertIs(caught.exception, failure)
