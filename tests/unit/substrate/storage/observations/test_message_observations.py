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
from unittest.mock import Mock, patch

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

    def test_changed_cut_cannot_combine_old_cached_rows_with_new_missing_rows(self):
        token, requested = [0], []
        records = TransactionObservations(lambda: token[0])
        records.read("one", lambda: "old")

        def read(keys):
            requested.append(keys)
            token[0] += 1
            return tuple("fresh" for _ in keys)

        self.assertEqual(records.read_many(("one", "two"), read), ("fresh", "fresh"))
        self.assertEqual(requested, [("two",), ("one", "two")])
        self.assertEqual(records._values, {})
        self.assertTrue(records._disabled)

    def test_failed_set_and_new_writer_cut_retire_all_selected_facts(self):
        token = [0]
        records = TransactionObservations(lambda: token[0])
        records.read_many(("one", "two"), lambda keys: tuple("before" for _ in keys))
        token[0] += 1
        self.assertEqual(
            records.read_many(("one", "two"), lambda keys: tuple("after" for _ in keys)),
            ("after", "after"),
        )
        with self.assertRaises(ValueError):
            records.read_many(("one", "other"), lambda _: ())
        self.assertEqual(records._values, {})
        self.assertTrue(records._disabled)

    def test_set_and_individual_records_share_one_native_witness_pair(self):
        witness = Mock(return_value="one native interval")
        records = TransactionObservations(witness)
        original = {"one": {"value": 1}, "absent": None}
        read = Mock(return_value=original)
        acquired = records.read("set", read, related=lambda values: values)
        self.assertEqual(witness.call_count, 2)
        acquired["one"]["value"] = 2
        self.assertEqual(records.read("one", read), {"value": 1})
        self.assertIsNone(records.read("absent", read))
        read.assert_called_once()
        self.assertEqual(witness.call_count, 4)

    def test_changed_fact_during_related_derivation_publishes_nothing(self):
        token = [0]
        records = TransactionObservations(lambda: token[0])

        def changed(value):
            token[0] += 1
            return {"one": value}

        records.read("set", lambda: "old", related=changed)
        self.assertEqual(records._values, {})
        self.assertEqual(records.read("one", lambda: "fresh"), "fresh")

    def test_related_records_keep_existing_capacity_and_exception_invalidation(self):
        records = TransactionObservations(lambda: 0)
        records.read("set", lambda: None, related=lambda _: dict.fromkeys(range(100)))
        self.assertEqual(len(records._values), 64)
        self.assertEqual(records.read(99, lambda: "uncached"), "uncached")
        with self.assertRaises(ValueError):
            records.read("bad", lambda: None, related=lambda _: {"bad": "collision"})
        self.assertEqual(records._values, {})
        self.assertEqual(records.read(0, lambda: "fresh"), "fresh")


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
    def test_exclusion_set_is_read_once_in_phase_and_mutation_never_reuses_it(self):
        from branespace.data_layer.sqlite.runtime.exclusions import current_exclusions
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.db.executescript(
            "CREATE TABLE events(event_type TEXT); "
            "CREATE TABLE core_history_deletion_exclusions(conversation_id TEXT);"
        )
        transactions = SimpleNamespace(
            _connection=self.db, _closed_writer_lifetime=None, witness_revision=0
        )
        reader = SQLiteHistoryReader(self.db, transactions)
        statements = []
        self.db.set_trace_callback(statements.append)
        with (
            patch.object(
                SQLiteHistoryReader,
                "current",
                return_value=SimpleNamespace(
                    transition_event_id=None,
                ),
            ),
            observation(reader) as phase,
        ):
            phase.session.history = reader
            self.assertEqual(current_exclusions(self.db, transactions), ())
            self.assertEqual(current_exclusions(self.db, transactions), ())
            self.assertEqual(len(statements), 1)
            self.db.execute("INSERT INTO core_history_deletion_exclusions VALUES ('orphan')")
            transactions.witness_revision += 1
            phase.checkpoint(None)
            with self.assertRaises(CoreStorageUnavailable):
                current_exclusions(self.db, transactions)
            with self.assertRaises(TransactionScopeError):
                phase.finish()
        # Another phase starts with a real read and must also reject the orphan.
        with (
            patch.object(
                SQLiteHistoryReader,
                "current",
                return_value=SimpleNamespace(
                    transition_event_id=None,
                ),
            ),
            observation(reader) as phase,
        ):
            phase.session.history = reader
            with self.assertRaises(CoreStorageUnavailable):
                current_exclusions(self.db, transactions)

    def test_native_fact_comparison_preserves_canonical_json_decisions(self):
        import json
        from dataclasses import dataclass
        from types import MappingProxyType

        from branespace.data_layer.common.transactions.observations import (
            _fact_value,
            same_canonical_facts,
        )

        @dataclass(frozen=True)
        class Record:
            values: object

        values = [
            None,
            False,
            True,
            0,
            1,
            0.0,
            -0.0,
            1.0,
            1e-20,
            "1",
            "é",
            [],
            {},
            {"a": [True, 1, 1.0]},
            {"b": 2, "a": 1},
            {"a": 1, "b": 2},
            MappingProxyType({"a": 1}),
            (1, 2),
            [1, 2],
            Record((1, 2)),
        ]
        for left in values:
            for right in values:
                with self.subTest(left=repr(left), right=repr(right)):
                    expected = json.dumps(
                        _fact_value(left), sort_keys=True, allow_nan=False
                    ) == json.dumps(_fact_value(right), sort_keys=True, allow_nan=False)
                    self.assertEqual(same_canonical_facts(left, right), expected)
        for bad in (float("nan"), float("inf"), {1: "non-string key"}, object()):
            for left, right in (([0, bad], [1]), ([1], [0, bad])):
                with self.assertRaises((ValueError, TypeError)):
                    same_canonical_facts(left, right)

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

    def test_real_sqlite_executes_one_facts_query_per_immutable_phase(self):
        self.db.execute("BEGIN")
        try:
            with observation(self.source):
                for _ in range(3):
                    self.assertEqual(self.source.current_revision(), (1, 2))
                    self.assertEqual(self.source.count(), 1)
            self.assertEqual(self.counts, {"facts": 1})
        finally:
            self.db.execute("ROLLBACK")

    def test_next_phase_reacquires_changed_data_instead_of_using_prior_observation(self):
        with observation(self.source):
            self.assertEqual(self.source.count(), 1)
            self.assertEqual(self.source.current_revision(), (1, 2))
        self.db.execute("INSERT INTO conversation_relevance_messages VALUES(1)")
        self.db.execute("INSERT INTO conversation_relevance_changes VALUES(2,3)")
        with observation(self.source):
            self.assertEqual(self.source.count(), 2)
            self.assertEqual(self.source.count(), 2)
            self.assertEqual(self.source.current_revision(), (2, 3))
        self.assertEqual(self.counts, {"facts": 2})

    def test_writers_observe_owned_changes_and_rollback_refuses_release(self):
        self.db.execute("BEGIN")
        try:
            with observation(self.source, writer=True) as phase:
                self.assertEqual(self.source.count(), 1)
                self.db.execute("SAVEPOINT sample")
                self.db.execute("INSERT INTO conversation_relevance_messages VALUES(1)")
                phase.accept_owned_writes(phase.scope)
                self.assertEqual(self.source.count(), 2)
                checkpoint = phase.checkpoint(phase.scope)
                self.db.execute("ROLLBACK TO sample")
                with self.assertRaises(TransactionScopeError):
                    phase.require_unchanged(phase.scope, checkpoint)
                self.assertEqual(self.source.count(), 1)
                with self.assertRaises(TransactionScopeError):
                    phase.finish()
            self.assertEqual(self.counts["facts"], 3)
        finally:
            self.db.execute("ROLLBACK")

    def test_standalone_and_ordinary_sessions_keep_uncached_behavior(self):
        for source in (self.source, SQLiteMessageRelevanceSource(self.db)):
            self.assertEqual(source.count(), source.count())
            self.assertEqual(source.current_revision(), source.current_revision())
        self.assertEqual(self.counts, {"facts": 8})

    def test_failure_disables_reuse_for_that_phase(self):
        with (
            observation(self.source),
            patch.object(
                self.source,
                "_read_facts",
                side_effect=[
                    RuntimeError("failed read"),
                    MessageSourceFacts(1, 2, 2, 3),
                    MessageSourceFacts(1, 2, 3, 4),
                ],
            ) as reader,
        ):
            with self.assertRaises(RuntimeError):
                self.source.count()
            self.assertEqual(self.source.count(), 2)
            self.assertEqual(self.source.count(), 3)
            self.assertEqual(reader.call_count, 3)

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


class WriterStageFactsTests(unittest.TestCase):
    def stage(self, *, closed=False):

        connection, scope = object(), object()
        current = {"revision": 0, "reads": 0}
        transactions = SimpleNamespace(_connection=connection)
        reader = SimpleNamespace(_connection=connection, _transactions=transactions)
        session = SimpleNamespace(
            _connection=connection, transactions=transactions, local_identity=reader
        )
        phase = StorageObservationPhase(
            session=session,
            scope=scope,
            observation=None,
            observe=lambda: current["revision"],
            active=lambda: True,
        )
        transactions._storage_phase = phase
        transactions.accept_phase_owned_writes = phase.accept_owned_writes
        self.addCleanup(phase.close)
        transactions._closed_writer_lifetime = None

        def acquire():
            current["reads"] += 1
            return {"revision": current["revision"]}

        if closed:
            from threading import get_ident

            from branespace.data_layer.common.transactions.phase import _ClosedWriterExit

            scope = SimpleNamespace(
                manager=transactions, connection=connection, thread_id=get_ident(), outcome="active"
            )
            phase.scope = scope
            transactions._scope, transactions._uncertain = scope, False
            _ClosedWriterExit(transactions, scope, command_phase=phase)
        return phase, reader, scope, current, acquire

    def test_own_writes_retire_facts_but_unchanged_checkpoints_keep_them(self):
        from branespace.data_layer.common.transactions.phase import (
            read_observed_record,
            repository_write,
        )

        phase, reader, scope, current, acquire = self.stage(closed=True)

        def read():
            return read_observed_record(
                reader, participant="local_identity", key="current", read=acquire
            )

        first = read()
        first["revision"] = 99
        self.assertEqual(read(), {"revision": 0})
        self.assertEqual(current["reads"], 1)
        with repository_write(reader, scope):
            current["revision"] += 1
            self.assertEqual(read(), {"revision": 1})
            current["revision"] += 1
            self.assertEqual(read(), {"revision": 2})
        self.assertEqual(read(), {"revision": 2})
        self.assertEqual(read(), {"revision": 2})
        self.assertEqual(current["reads"], 4)
        checkpoint = phase.checkpoint(scope)
        self.assertEqual(read(), {"revision": 2})
        phase.require_unchanged(scope, checkpoint)
        self.assertEqual(read(), {"revision": 2})
        self.assertEqual(current["reads"], 5)
        phase.close()
        with self.assertRaises(TransactionScopeError):
            read()

    def test_unregistered_write_never_releases_a_cached_fact(self):
        from branespace.data_layer.common.transactions.phase import read_observed_record
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        phase, reader, _scope, current, acquire = self.stage()

        def read():
            return read_observed_record(
                reader, participant="local_identity", key="current", read=acquire
            )

        self.assertEqual(read(), read())
        self.assertEqual(current["reads"], 2)
        current["revision"] += 1
        # An open writer without native reuse evidence reads afresh. Its
        # boundary still refuses the unacknowledged mutation before release.
        self.assertEqual(read(), {"revision": 1})
        self.assertEqual(current["reads"], 3)
        with self.assertRaises(TransactionScopeError):
            phase.finish()
        self.assertEqual(read(), {"revision": 1})
        self.assertEqual(current["reads"], 4)

    def test_unproved_writer_reads_fresh_and_checkpoint_keeps_native_mutation_guard(self):
        from branespace.data_layer.common.transactions.phase import read_observed_record

        phase, reader, scope, current, acquire = self.stage()
        phase._observe = Mock(side_effect=lambda: current["revision"])

        def read():
            return read_observed_record(
                reader, participant="local_identity", key="current", read=acquire
            )

        read()
        checkpoint = phase.checkpoint(scope)
        read()
        phase.require_unchanged(scope, checkpoint)
        self.assertEqual(read(), {"revision": 0})
        self.assertEqual(current["reads"], 3)
        self.assertEqual(phase._observe.call_count, 2)
        current["revision"] += 1  # Native witnesses also advance on rolled-back writes.
        with self.assertRaises(TransactionScopeError):
            phase.require_unchanged(scope, checkpoint)
        self.assertEqual(read(), {"revision": 1})
        self.assertEqual(current["reads"], 4)
        phase.close()
        with self.assertRaises(TransactionScopeError):
            read()
