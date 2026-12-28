"""One combined facts acquisition per immutable phase; no cross-phase retention.

The SQLite checks execute the actual source SQL. Other adapters exercise their
identical observation/ownership interface with fixed readers, not native SQL.
"""

import sqlite3
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.data_layer.common.transactions.observations import TransactionObservations
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.data_layer.common.transactions.query_parts.message_sources import MessageSourceFacts
from branespace.data_layer.sqlite.relevance.projections.message_source import (
    SQLiteMessageRelevanceSource,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_SOURCES = (
    ("sqlite.relevance.projections.message_source", "SQLiteMessageRelevanceSource"),
    ("postgresql.relevance.messages", "PostgreSQLMessageRelevanceSource"),
    ("mysql.relevance.messages", "MySQLMessageRelevanceSource"),
    ("oracle.relevance.messages", "OracleMessageRelevanceSource"),
    ("sqlserver.relevance.messages", "SQLServerMessageRelevanceSource"),
)


class RelatedRecordObservationTests(unittest.TestCase):
    def test_overlapping_sets_and_scalars_read_only_missing_facts(self):
        records = TransactionObservations(lambda: "one native cut")
        requested = []

        def read(keys):
            requested.append(keys)
            return tuple(None if key == "absent" else {"key": key} for key in keys)

        first = records.read_many(("one", "absent"), read)
        first[0]["key"] = "caller mutation"
        self.assertEqual(records.read_many(("absent", "two"), read), (None, {"key": "two"}))
        self.assertEqual(
            records.read_many(("two", "one", "absent"), read),
            ({"key": "two"}, {"key": "one"}, None),
        )
        self.assertEqual(
            records.read("one", lambda: self.fail("cached scalar reread")), {"key": "one"}
        )
        self.assertEqual(requested, [("one", "absent"), ("two",)])


class ForeignProcessGrantObservationTests(unittest.TestCase):
    def test_foreign_revocation_after_warm_set_is_read_fresh_at_next_boundary(self):
        import subprocess
        import sys

        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolSessionUnavailable,
        )
        from tests.integration.agents.function_tools.storage.test_currentness_facts import (
            SQLiteCurrentnessFactsTests,
        )

        fixture = SQLiteCurrentnessFactsTests("runTest")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        request = fixture.request_facts()
        with fixture.storage.read("fixture_before_foreign_grant_revoke") as phase:
            before = phase.session.scoped_permissions.get_current_set_with_event_revisions(
                grants=request.grants
            )
            self.assertEqual(
                phase.session.scoped_permissions.get_current_set_with_event_revisions(
                    grants=request.grants
                ),
                before,
            )
        grant = request.grants[0]
        code = """
import sys
from pathlib import Path
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
selected = select_core_storage(Path(sys.argv[1]))
with selected.conversation_storage().session() as writer:
    ScopedPermissionGrantService(grants=writer.scoped_permissions, events=writer.events,
        transactions=writer).revoke(caller_plugin_id=sys.argv[2], capability_name=sys.argv[3],
        risk_class=RiskClass(sys.argv[4]), authority_scope_schema_id=sys.argv[5],
        authority_scope_digest=sys.argv[6], actor_id="fixture.foreign")
selected.close()
"""
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                code,
                str(fixture.home),
                grant.caller_plugin_id,
                grant.capability_name,
                grant.risk_class.value,
                grant.authority_scope_schema_id,
                grant.authority_scope_digest,
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        with fixture.storage.read("fixture_after_foreign_grant_revoke") as phase:
            after = phase.session.scoped_permissions.get_current_set_with_event_revisions(
                grants=request.grants
            )
            self.assertEqual(after[0][0].status.value, "revoked")
            self.assertGreater(after[0][1], before[0][1])
            with self.assertRaises(FunctionToolSessionUnavailable):
                fixture.outer.read_current_boundary(None, (), phase=phase)


@contextmanager
def observation(source, *, writer=False):
    transactions = source._transactions
    session = SimpleNamespace(
        _connection=source._connection,
        transactions=transactions,
        relevance_messages=source,
    )
    witness = object()
    phase = StorageObservationPhase(
        session=session,
        scope=object() if writer else None,
        observation=None,
        observe=lambda: getattr(transactions, "witness_revision", witness),
        active=lambda: True,
        _acquired_witness=getattr(transactions, "witness_revision", witness),
    )
    transactions._storage_phase = phase
    try:
        yield phase
    finally:
        phase.close()
        transactions._storage_phase = None


class MessageSourceObservationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript(
            "CREATE TABLE conversation_relevance_changes(corpus_revision INTEGER,source_event_sequence INTEGER);"
            "CREATE TABLE conversation_relevance_messages(eligible INTEGER);"
            "INSERT INTO conversation_relevance_changes VALUES(1,2);"
            "INSERT INTO conversation_relevance_messages VALUES(1);"
        )
        migration = Path(
            "branespace/data_layer/sqlite/migrations/relevance/0025_message_source_state.sql"
        )
        self.db.executescript(migration.read_text())
        self.counts = Counter()
        self.db.set_trace_callback(self.record)
        self.transactions = SimpleNamespace(
            _connection=self.db, _storage_phase=None, witness_revision=0
        )
        self.source = SQLiteMessageRelevanceSource(self.db, transactions=self.transactions)

    def record(self, statement):
        if statement.startswith("SELECT"):
            self.counts["facts"] += 1
        elif statement.startswith(
            ("INSERT", "UPDATE", "DELETE", "ROLLBACK", "SAVEPOINT", "RELEASE")
        ):
            # Model the native mutation witness, including reverted writes.
            self.transactions.witness_revision += 1

    def test_foreign_owner_and_thread_fail_before_reading_sql(self):
        with observation(self.source), ThreadPoolExecutor(max_workers=1) as executor:
            with self.assertRaises(TransactionScopeError):
                executor.submit(self.source.count).result(timeout=1)
            with (
                patch.object(self.transactions, "_connection", object()),
                self.assertRaises(TransactionScopeError),
            ):
                self.source.current_revision()
        self.assertFalse(self.counts)

    def test_all_five_sources_share_snapshot_reuse_and_fresh_unproved_writer_reads(self):
        for module_name, class_name in _SOURCES:
            with self.subTest(adapter=module_name):
                source_type = getattr(
                    import_module("branespace.data_layer." + module_name), class_name
                )
                connection = object()
                transactions = SimpleNamespace(_connection=connection, _storage_phase=None)
                source = source_type(connection, transactions=transactions)
                with patch.object(
                    source, "_read_facts", return_value=MessageSourceFacts(2, 3, 7, 9)
                ) as reader:
                    with observation(source):
                        self.assertEqual(source.current_revision(), (2, 3))
                        self.assertEqual(source.count(), 7)
                        self.assertEqual(source.current_revision(), source.current_revision())
                        self.assertEqual(source.count(), source.count())
                    self.assertEqual(reader.call_count, 1)
                    with observation(source, writer=True):
                        source.current_revision()
                        source.current_revision()
                        source.count()
                        source.count()
                    # This synthetic writer supplies no fixed program or native
                    # observation owner; each ordinary getter must read afresh.
                    self.assertEqual(reader.call_count, 5)
