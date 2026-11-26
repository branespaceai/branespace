"""Oracle connection cleanup, bounded diagnostics and exact installed mutation guards."""

import importlib.util
import re
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

from . import test_oracle_read_reuse


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleNativeWitnessLeaseTests(unittest.TestCase):
    """Legacy leases have native custody without selected lifecycle preparation."""

    borrow = test_oracle_read_reuse.OracleConnectionOwnershipTests.borrow
    unit = test_oracle_read_reuse.OracleConnectionOwnershipTests.unit

    def setUp(self):
        from unittest.mock import MagicMock

        test_oracle_read_reuse.OracleConnectionOwnershipTests.setUp(self)
        self.addCleanup(self.owner.close)
        self.cleanup = self.adapter.OracleCleanupReceipt()
        self.values = dict(
            identity="fixture-transaction",
            step=10,
            principal="BRANE_RUNTIME",
            namespace="BRANE_OWNER",
            current_user="BRANE_RUNTIME",
            roles=0,
        )
        self.cursor = MagicMock()
        self.cursor.__enter__.return_value = self.cursor
        self.cursor.var.side_effect = lambda *args, **kwargs: Mock()

        def execute(statement, parameters):
            for name, value in self.values.items():
                parameters[name].getvalue.return_value = value

        self.cursor.execute.side_effect = execute

    @contextmanager
    def witness(self):
        with self.borrow() as connection:
            connection._lease.connection.cursor = Mock(return_value=self.cursor)
            unit = self.unit(connection)
            self.cleanup.transactions = unit
            yield unit, connection._lease

    def test_unpinned_lease_reads_fresh_identity_and_mutation_without_preparation(self):
        self.assertFalse(self.owner._lifecycle_profile)
        with self.witness() as (unit, _):
            self.assertEqual(self.owner._preparation, {})
            self.assertEqual(unit._native_witness(), ("fixture-transaction", 10))
            self.values["step"] = 11
            self.assertEqual(unit._native_witness(), ("fixture-transaction", 11))
            self.assertEqual(self.cursor.execute.call_count, 2)
            self.assertNotIn("DBMS_LOCK.CONVERT", self.cursor.execute.call_args.args[0])
            self.values["namespace"] = "OTHER_OWNER"
            self.assertIsNone(unit._native_witness())

    def test_unpinned_fixed_read_preserves_explicit_maintenance_custody(self):
        with self.witness() as (unit, _):
            unit._read_exclusion = (17, 19)
            self.assertEqual(
                unit._native_witness(),
                ("fixture-transaction", 10, ("BRANE_RUNTIME", "BRANE_OWNER", "BRANE_RUNTIME", ())),
            )
            sql, bindings = self.cursor.execute.call_args.args
            self.assertEqual(sql.count("DBMS_LOCK.CONVERT"), 2)
            self.assertEqual((bindings["schema_lock"], bindings["barrier_lock"]), (17, 19))

    def test_selected_profile_refuses_missing_or_unowned_preparation_before_rpc(self):
        from threading import get_ident

        with self.witness() as (unit, lease):
            self.owner._lifecycle_profile = True
            for state in (
                None,
                dict(active=False, thread=get_ident(), lease=lease),
                dict(active=True, thread=-1, lease=lease),
                dict(active=True, thread=get_ident(), lease=object()),
            ):
                with self.subTest(state=state):
                    if state is None:
                        self.owner._preparation.clear()
                    else:
                        self.owner._preparation[lease] = state
                    self.assertIsNone(unit._native_witness())
            self.cursor.execute.assert_not_called()
            self.owner._preparation.clear()

    def test_selected_profile_retains_its_prepared_maintenance_lock_checks(self):
        from threading import get_ident

        with self.witness() as (unit, lease):
            self.owner._lifecycle_profile = True
            self.owner._preparation[lease] = dict(
                active=True, thread=get_ident(), lease=lease, keys=(23, 29)
            )
            self.assertEqual(unit._native_witness(), ("fixture-transaction", 10))
            sql, bindings = self.cursor.execute.call_args.args
            self.assertEqual(sql.count("DBMS_LOCK.CONVERT"), 2)
            self.assertEqual((bindings["schema_lock"], bindings["barrier_lock"]), (23, 29))
            self.owner._preparation.clear()


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleStandaloneCleanupTests(unittest.TestCase):
    def test_standalone_recovery_cleanup_uses_only_its_operation_exception(self):
        from branespace.data_layer.oracle.database import connection
        from tests.unit.substrate.storage.resources.fixture import (
            assert_standalone_recovery_cleanup,
        )

        destination = connection.OracleDestination(
            "127.0.0.1",
            1521,
            "synthetic",
            "BRANE_RUNTIME",
            "BRANE_OWNER",
            password=lambda: "synthetic",
            local_tcp=True,
        )

        @contextmanager
        def open_session(close_error):
            native = Mock()
            native.close.side_effect = close_error
            receipt = connection.OracleCleanupReceipt()
            with (
                patch.object(connection.oracledb, "connect", return_value=native),
                patch.object(connection, "_prepare_connection"),
                connection.open_connection(destination, cleanup_receipt=receipt),
            ):
                yield receipt, native.close

        assert_standalone_recovery_cleanup(self, open_session, connection.__name__)


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleMutationProfileTests(unittest.TestCase):
    def setUp(self):
        import sqlite3

        from branespace.data_layer.oracle.database import change_tracking, migrations

        self.module = change_tracking
        self.connection = object()
        # Execute the actual combined privilege predicate against public Oracle
        # catalog-shaped rows. DUAL.USER supplies the correlated USER constant.
        self.catalog = sqlite3.connect(":memory:")
        self.addCleanup(self.catalog.close)
        self.catalog.row_factory = sqlite3.Row
        self.catalog.create_function(
            "SYS_CONTEXT",
            2,
            lambda _scope, key: {"SESSION_USER": "RUNTIME", "CURRENT_SCHEMA": "OWNER"}[key],
        )
        self.catalog.executescript("""
            CREATE TABLE dual(user TEXT);
            INSERT INTO dual VALUES ('RUNTIME');
            CREATE TABLE session_roles(role TEXT);
            INSERT INTO session_roles VALUES ('FIXTURE_ROLE');
            CREATE TABLE session_privs(privilege TEXT);
            INSERT INTO session_privs VALUES ('CREATE SESSION');
            CREATE TABLE all_tab_privs(table_schema TEXT, table_name TEXT, grantee TEXT, privilege TEXT);
            CREATE TABLE all_col_privs(table_schema TEXT, table_name TEXT, grantee TEXT, privilege TEXT);
            INSERT INTO all_tab_privs VALUES ('OWNER','ORACLE_STORAGE_CHANGES','RUNTIME','SELECT');
        """)
        self.guards = []
        for migration in migrations.load_migrations():
            source = migration.source
            if re.match(
                r"CREATE TRIGGER \S+ BEFORE INSERT OR UPDATE OR DELETE ON \S+\s+BEGIN\b",
                source,
                re.IGNORECASE,
            ):
                declaration, body = re.split(r"\s+(?=BEGIN\b)", source, maxsplit=1)
                self.guards.append(
                    {
                        "trigger_name": declaration.split()[2].upper(),
                        "table_name": declaration.rsplit(" ON ", 1)[1].upper(),
                        "trigger_body": body,
                    }
                )

        def row(connection, statement):
            self.assertIs(connection, self.connection)
            return dict(self.catalog.execute(statement).fetchone())

        self.enterContext(patch.object(self.module, "row", side_effect=row))

        def rows(connection, statement, parameters=None):
            self.assertIs(connection, self.connection)
            self.assertIn("FROM all_triggers", statement)
            return self.guards

        self.enterContext(patch.object(self.module, "rows", side_effect=rows))

    def test_every_installed_core_clock_guard_is_recognized(self):
        self.assertGreaterEqual(
            {value["table_name"] for value in self.guards},
            self.module._SUBSTRATE_TABLES - {"ORACLE_STORAGE_CHANGES"},
        )
        self.assertTrue(self.module.change_tracking_eligible(self.connection))

    def test_changed_guard_body_or_missing_guard_refuses_eligibility(self):
        guard = next(value for value in self.guards if value["table_name"] == "EVENTS")
        original = guard["trigger_body"]
        for body in (
            original.replace("revision=revision+1", "revision=revision"),
            original.replace("SQL%ROWCOUNT<>1", "SQL%ROWCOUNT<0"),
            original + " NULL;",
        ):
            with self.subTest(body_changed=True):
                guard["trigger_body"] = body
                self.assertFalse(self.module.change_tracking_eligible(self.connection))
        self.guards.remove(guard)
        self.assertFalse(self.module.change_tracking_eligible(self.connection))

    def test_corpus_head_guards_keep_exact_installed_names_and_targets(self):
        for table in ("EVENT_TYPE_HEADS", "JOB_EVENT_HEADS", "TURN_PROJECTION_CHANGES"):
            guard = next(value for value in self.guards if value["table_name"] == table)
            self.assertEqual(guard["trigger_name"], self.module._trigger(table))
            with self.subTest(table=table), patch.dict(guard, table_name="OTHER_TABLE"):
                self.assertFalse(self.module.change_tracking_eligible(self.connection))

    def test_excess_clock_authority_refuses_eligibility(self):
        for table in ("all_tab_privs", "all_col_privs"):
            for grantee in ("RUNTIME", "PUBLIC", "FIXTURE_ROLE"):
                with self.subTest(table=table, grantee=grantee):
                    self.catalog.execute(
                        f"INSERT INTO {table} VALUES (?,?,?,?)",
                        ("OWNER", "ORACLE_STORAGE_CHANGES", grantee, "UPDATE"),
                    )
                    self.assertFalse(self.module.change_tracking_eligible(self.connection))
                    self.catalog.rollback()

    def test_multiline_upgrade_guard_still_requires_the_complete_program(self):
        guard = next(value for value in self.guards if value["table_name"] == "WORKER_WAKE_STATE")
        original = guard["trigger_body"]
        self.assertIn("\n", original)
        for body in (
            original.replace("revision=revision+1", "revision=revision"),
            original.replace("SQL%ROWCOUNT<>1", "SQL%ROWCOUNT<0"),
            original + " NULL;",
        ):
            with self.subTest(body_changed=True):
                guard["trigger_body"] = body
                self.assertFalse(self.module.change_tracking_eligible(self.connection))


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleWriterProfileTests(unittest.TestCase):
    """Real selected lease types; only native SQL execution is substituted."""

    borrow = test_oracle_read_reuse.OracleConnectionOwnershipTests.borrow
    unit = test_oracle_read_reuse.OracleConnectionOwnershipTests.unit

    def setUp(self):
        import json
        from unittest.mock import MagicMock

        from branespace.data_layer.oracle.database import change_tracking

        test_oracle_read_reuse.OracleConnectionOwnershipTests.setUp(self)
        self.addCleanup(self.owner.close)
        self.module = change_tracking
        self.head = dict(
            singleton=1,
            format_version=1,
            revision=1,
            complete=1,
            store_id="fixture-store",
            initialization_event_id="fixture-initialization",
            source_event_id="fixture-source",
            migration_digest="a" * 64,
            migration_count=1,
            terminal_version="fixture-version",
            terminal_checksum="b" * 64,
        )
        self.identity = dict(
            principal="BRANE_RUNTIME",
            namespace="BRANE_OWNER",
            current_user="BRANE_RUNTIME",
            proxy=None,
        )
        self.roles, self.managed, self.fail_probe = [], "ready", False
        self.probes = []
        self.audit = self.enterContext(
            patch.object(change_tracking, "change_tracking_eligible", return_value=True)
        )
        self.enterContext(patch.object(self.owner, "_prepare_owned", return_value=None))
        self.owner._revision = object()
        self.owner._history = object()
        self.cleanup = self.adapter.OracleCleanupReceipt()

        def native_cursor():
            cursor = MagicMock()
            cursor.__enter__.return_value = cursor
            cursor.var.side_effect = lambda *args, **kwargs: SimpleNamespace(
                value=None, getvalue=lambda: None
            )

            def execute(statement, parameters):
                self.probes.append(statement)
                if self.fail_probe:
                    raise RuntimeError("synthetic lost maintenance lock")
                values = (
                    self.head
                    | self.identity
                    | dict(
                        managed_phase=self.managed,
                        roles=SimpleNamespace(read=lambda: json.dumps(self.roles)),
                    )
                )
                for name, value in values.items():
                    parameters[name].getvalue = lambda value=value: value

            cursor.execute.side_effect = execute
            return cursor

        self.native_cursor = native_cursor

    @contextmanager
    def writer(self):
        from threading import get_ident

        from branespace.data_layer.oracle.database.locks import _lock_id
        from branespace.data_layer.oracle.transactions.unit_of_work import _OracleScope

        self.cleanup = self.adapter.OracleCleanupReceipt()
        with self.adapter.open_connection(
            self.destination,
            connection_owner=self.owner,
            cleanup_receipt=self.cleanup,
            readonly=False,
            expected_revision=self.owner._revision,
            expected_history=self.owner._history,
        ) as connection:
            native = connection.native_for_validation()
            native.cursor = self.native_cursor
            transactions = self.unit(connection)
            self.cleanup.transactions = transactions
            scope = _OracleScope(transactions)
            scope.native_transaction_id = "fixture-writer"
            transactions._scope = scope
            native.transaction_in_progress = True
            state = dict(
                lease=connection._lease,
                native=native,
                active=True,
                thread=get_ident(),
                keys=tuple(
                    _lock_id(self.destination.namespace, purpose)
                    for purpose in ("initialization", "managed:barrier")
                ),
            )
            self.owner._preparation[connection._lease] = state
            try:
                yield transactions, state
            finally:
                self.owner._preparation.pop(connection._lease)
                transactions._scope = None
                native.transaction_in_progress = False

    def test_stable_writer_audits_once_but_probes_every_time_and_publishes_after_cleanup(self):
        with self.writer() as (unit, _):
            for _ in range(3):
                self.assertTrue(unit._writer_change_tracking())
            self.assertIsNone(self.owner._structural_profile)
        self.audit.assert_called_once()
        self.assertEqual(len(self.probes), 3)
        self.assertIsNotNone(self.owner._structural_profile)
        with self.writer() as (unit, _):
            self.assertTrue(unit._writer_change_tracking())
        self.audit.assert_called_once()
        self.assertEqual(len(self.probes), 4)
        for sql in self.probes:
            self.assertEqual(sql.count("DBMS_LOCK.CONVERT"), 2)
            self.assertNotIn("DBMS_LOCK.REQUEST", sql)
            self.assertIn("FROM session_roles", sql)
            self.assertIn("FROM core_schema_current", sql)
            self.assertIn("FROM managed_namespace_history", sql)
            self.assertNotIn("FOR UPDATE", sql)

    def test_changed_head_or_roles_reaudit_and_unready_context_refuses(self):
        with self.writer() as (unit, _):
            self.assertTrue(unit._writer_change_tracking())
            self.head["revision"] += 1
            self.assertTrue(unit._writer_change_tracking())
            self.roles = ["REVIEWED_ROLE"]
            self.assertTrue(unit._writer_change_tracking())
            self.assertEqual(self.audit.call_count, 3)
            self.audit.return_value = False
            self.roles = ["CHANGED_ROLE"]
            self.assertFalse(unit._writer_change_tracking())
            self.managed = "draining"
            self.assertFalse(unit._writer_change_tracking())
            self.managed = "ready"
            self.identity["namespace"] = "OTHER_OWNER"
            self.assertFalse(unit._writer_change_tracking())
            self.assertEqual(self.audit.call_count, 4)

    def test_proxy_malformed_roles_and_lost_maintenance_cannot_reuse(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.writer() as (unit, _):
            self.assertTrue(unit._writer_change_tracking())
            self.identity["proxy"] = "PROXY"
            with self.assertRaises(TransactionScopeError):
                unit._writer_change_tracking()
            self.identity["proxy"] = None
            self.roles = ["ROLE", "ROLE"]
            with self.assertRaises(TransactionScopeError):
                unit._writer_change_tracking()
            self.roles = []
            self.fail_probe = True
            with self.assertRaisesRegex(RuntimeError, "lost maintenance"):
                unit._writer_change_tracking()
        self.audit.assert_called_once()

    def test_foreign_custody_and_new_writer_do_not_consume_candidate(self):
        from branespace.data_layer.oracle.transactions.unit_of_work import _OracleScope
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.writer() as (unit, state):
            self.assertTrue(unit._writer_change_tracking())
            unit._scope = _OracleScope(unit)
            self.assertTrue(unit._writer_change_tracking())
            self.assertEqual(self.audit.call_count, 2)
            state["active"] = False
            with self.assertRaises(TransactionScopeError):
                unit._writer_change_tracking()
            self.assertEqual(len(self.probes), 2)

    def test_eligibility_reuse_never_reuses_the_database_change_counter(self):
        from branespace.data_layer.transactions import observations

        with self.writer() as (unit, _):
            components = SimpleNamespace(
                clock=SimpleNamespace(parts=lambda: (), decode=lambda rows: rows[0]),
                read=Mock(side_effect=[(("OWNER", 5, 10),), (("OWNER", 6, 11),)]),
            )
            session = SimpleNamespace(transactions=unit, _connection=unit._connection)
            with (
                patch.object(observations, "clock_components", return_value=components),
                patch(
                    "branespace.data_layer.transactions.query_parts.statement",
                    return_value=("CLOCK", {}),
                ),
            ):
                before = observations.read_serialized_clock(
                    session, dialect="oracle", scope=unit._scope
                )[1]
                after = observations.read_serialized_clock(
                    session, dialect="oracle", scope=unit._scope
                )[1]
            self.assertNotEqual(before, after)
            self.assertEqual(components.read.call_count, 2)
        self.audit.assert_called_once()
        self.assertEqual(len(self.probes), 2)

    def test_raw_writer_keeps_full_audit_on_every_read(self):
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        unit = OracleUnitOfWork(SimpleNamespace())
        with patch.object(self.module, "row", return_value={"phase": "ready"}) as namespace:
            self.assertTrue(self.module.writer_clock_eligible(unit))
            self.assertTrue(self.module.writer_clock_eligible(unit))
        self.assertEqual(namespace.call_count, 2)
        self.assertEqual(self.audit.call_count, 2)


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleFixedGraphReadTests(unittest.TestCase):
    setUp = test_oracle_read_reuse.OracleObservedReadTests.setUp
    phase = test_oracle_read_reuse.OracleObservedReadTests.phase

    def test_writer_clock_reads_once_per_protected_segment_and_refreshes_after_callback(self):
        from branespace.data_layer.oracle.transactions.unit_of_work import _OracleScope
        from branespace.data_layer.transactions import observations
        from branespace.data_layer.transactions.phase import StorageObservationPhase
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self.connection.transaction_in_progress = True
        scope = self.owner._scope = _OracleScope(self.owner)
        session = SimpleNamespace(transactions=self.owner, _connection=self.connection)
        phase = StorageObservationPhase(
            session=session,
            scope=scope,
            observation=object(),
            observe=self.witness,
            active=lambda: True,
        )
        self.owner._storage_phase = phase
        tracked = object.__new__(observations._PromptWriteInterval)
        tracked.session, tracked.transactions = session, self.owner
        tracked.scope, tracked.dialect = scope, "oracle"
        tracked.depth, tracked.safe = 0, True
        tracked.preserved, tracked.last = frozenset(), self.witness()
        tracked._counter_value = tracked._counter_segment = None
        tracked._witness = self.witness
        self.owner._prompt_write_interval = tracked
        components = SimpleNamespace(
            clock=SimpleNamespace(parts=lambda: (), decode=lambda rows: rows[0]),
            read=Mock(side_effect=lambda *_: (("OWNER", self.native[1], 10),)),
        )

        def read():
            checkpoint = phase.read_checkpoint(scope)
            result = observations.read_serialized_clock(
                session, dialect="oracle", scope=scope, checkpoint=checkpoint
            )[1]
            phase.require_read_unchanged(scope, checkpoint)
            return result

        try:
            with (
                patch.object(observations, "clock_components", return_value=components),
                patch.object(self.owner, "_writer_change_tracking", return_value=True) as eligible,
                patch(
                    "branespace.data_layer.transactions.query_parts.statement",
                    return_value=("CLOCK", {}),
                ),
            ):
                first = read()
                self.assertEqual(read(), first)
                self.assertEqual(components.read.call_count, 1)
                self.assertEqual(eligible.call_count, 1)
                phase.checkpoint(scope)  # An external callback ends the cached segment.
                eligible.return_value = False
                with self.assertRaises(TransactionScopeError):
                    read()
                eligible.return_value = True
                self.native[1] += 1  # Includes native evidence surviving savepoint rollback.
                phase.checkpoint(scope)
                self.assertNotEqual(read(), first)
                self.assertEqual(components.read.call_count, 2)
                self.owner._prompt_write_interval = None
                read()
                read()
                self.assertEqual(
                    components.read.call_count, 4
                )  # Unlocked READ COMMITTED remains fresh.
        finally:
            phase.close()
            self.owner._scope = self.owner._storage_phase = None
            self.owner._prompt_write_interval = None
            self.connection.transaction_in_progress = False

    def test_initial_writer_admission_needs_live_exclusion_and_unchanged_native_phase(self):
        from branespace.data_layer.oracle.transactions.unit_of_work import _OracleScope
        from branespace.data_layer.transactions.admission_rows import initial_writer_admission
        from branespace.data_layer.transactions.observations import _PromptWriteInterval
        from branespace.data_layer.transactions.phase import StorageObservationPhase

        self.connection.transaction_in_progress = True
        scope = self.owner._scope = _OracleScope(self.owner)
        session = SimpleNamespace(transactions=self.owner, _connection=self.connection)
        phase = StorageObservationPhase(
            session=session,
            scope=scope,
            observation=object(),
            observe=self.witness,
            active=lambda: True,
        )
        self.owner._storage_phase = phase
        try:
            self.assertIsNone(initial_writer_admission(phase))  # Ordinary READ COMMITTED writer.
            tracked = object.__new__(_PromptWriteInterval)
            tracked.session, tracked.transactions = session, self.owner
            tracked.scope, tracked.dialect = scope, "oracle"
            self.owner._prompt_write_interval = tracked
            with patch.object(self.owner, "_writer_change_tracking", return_value=True) as eligible:
                self.assertIs(initial_writer_admission(phase), phase.observation)
                self.assertIs(initial_writer_admission(phase), phase.observation)
                self.assertEqual(
                    eligible.call_count, 2
                )  # Roles and maintenance custody stay fresh.
                eligible.return_value = False
                self.assertIsNone(initial_writer_admission(phase))
                eligible.return_value = True
                self.native[1] += 1
                phase.checkpoint(scope)  # Callback boundary observes the changed writer.
                self.assertIsNone(initial_writer_admission(phase))
                phase._accepted = phase.checkpoint(scope)
                self.assertIsNone(initial_writer_admission(phase))
        finally:
            phase.close()
            self.owner._scope = self.owner._storage_phase = None
            self.owner._prompt_write_interval = None
            self.connection.transaction_in_progress = False

    def test_nested_getters_borrow_visit_checks_and_do_not_keep_the_loan(self):
        from branespace.data_layer.agent_custody.graph_sets.observations import fixed_graph_reads

        with self.phase():
            phase = self.owner._storage_phase
            original = self.owner.observations, phase._read_records
            self.witness.reset_mock()
            reads = Mock(side_effect=lambda: {"complete": 1})
            with fixed_graph_reads(phase.session):
                for _ in range(20):
                    phase._read_records.read("graph", reads)["complete"] = 2
                    self.assertEqual(self.owner.observations.read("graph", reads), {"complete": 1})
                with fixed_graph_reads(phase.session):
                    self.owner.observations.read("graph", reads)
            self.witness.assert_not_called()
            reads.assert_called_once()
            self.assertIs(self.owner.observations, original[0])
            self.assertIs(phase._read_records, original[1])
            self.assertIsNone(phase._fixed_graph_records)
            with fixed_graph_reads(phase.session):
                phase._read_records.read("graph", reads)
            self.assertEqual(reads.call_count, 2)
            self.witness.assert_not_called()
        self.assertGreater(self.witness.call_count, 0)  # Exit remains fresh.

    def test_callback_checkpoints_stay_native_and_mutation_is_rejected_before_return(self):
        from branespace.data_layer.agent_custody.graph_sets.observations import fixed_graph_reads
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        released = []
        with self.assertRaises(TransactionScopeError):
            with self.phase():
                phase = self.owner._storage_phase
                original = self.owner.observations, phase._read_records
                with fixed_graph_reads(phase.session):
                    self.witness.reset_mock()
                    checkpoint = phase.checkpoint(None)
                    phase.require_unchanged(None, checkpoint)
                    self.assertEqual(self.witness.call_count, 2)
                    self.native[1] += 1  # Includes savepoint-rolled-back DML evidence.
                self.assertIs(self.owner.observations, original[0])
                self.assertIs(phase._read_records, original[1])
            released.append("value")
        self.assertEqual(released, [])

    def test_read_committed_writer_without_clock_exclusion_keeps_original_memos(self):
        from branespace.data_layer.agent_custody.graph_sets.observations import fixed_graph_reads
        from branespace.data_layer.oracle.transactions.unit_of_work import _OracleScope
        from branespace.data_layer.transactions.observations import fixed_writer_reads_excluded
        from branespace.data_layer.transactions.phase import StorageObservationPhase

        self.connection.transaction_in_progress = True
        scope = self.owner._scope = _OracleScope(self.owner)
        session = SimpleNamespace(transactions=self.owner, _connection=self.connection)
        phase = StorageObservationPhase(
            session=session,
            scope=scope,
            observation=object(),
            observe=lambda: ("original", 1),
            active=lambda: True,
        )
        self.owner._storage_phase = phase
        try:
            original = self.owner.observations, phase._read_records
            self.assertFalse(fixed_writer_reads_excluded(session))
            with fixed_graph_reads(session):
                self.assertIs(self.owner.observations, original[0])
                self.assertIs(phase._read_records, original[1])
                self.assertIsNone(getattr(phase, "_fixed_graph_records", None))
        finally:
            phase.close()
            self.owner._scope = self.owner._storage_phase = None
            self.connection.transaction_in_progress = False


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleFixedLoanSegmentTests(unittest.TestCase):
    setUp = test_oracle_read_reuse.OracleObservedReadTests.setUp

    def loan(self):
        from branespace.data_layer.oracle.transactions.unit_of_work import _OracleScope
        from branespace.data_layer.transactions.canonical_commands import FixedPromptObservation
        from branespace.data_layer.transactions.observations import _PromptWriteInterval
        from branespace.data_layer.transactions.phase import _ClosedCommandPhase

        self.connection.transaction_in_progress = True
        scope = self.owner._scope = _OracleScope(self.owner)
        scope.native_transaction_id = self.native[0]
        session = SimpleNamespace(transactions=self.owner, _connection=self.connection)
        phase = _ClosedCommandPhase(session, scope, None, "oracle")
        self.addCleanup(phase.close)
        self.owner._storage_phase = phase
        interval = object.__new__(_PromptWriteInterval)
        interval.session, interval.transactions, interval.scope = session, self.owner, scope
        interval.dialect, interval.depth, interval.safe = "oracle", 1, True
        interval.preserved = frozenset({"authorization"})
        loan = object.__new__(FixedPromptObservation)
        loan.phase, loan.interval, loan.transactions = phase, interval, self.owner
        loan.active, loan.writing, loan.generation = True, False, (1, 2)
        loan.program = lambda: True
        loan._program = loan.program
        loan.frontier = tuple(self.native)
        loan.proofs = {
            "authorization": SimpleNamespace(local_owner=SimpleNamespace(prompt_generation=(1, 2)))
        }
        loan.records = Mock()
        phase._prompt_observation_loan = phase._invocation_observations = loan
        phase._invocation_store = object()
        self.enterContext(patch.object(self.owner, "_writer_change_tracking", return_value=True))
        return loan

    def test_exact_closed_invocation_getters_do_not_resample_native_witness(self):
        loan = self.loan()
        self.assertIsNotNone(loan.proof("authorization"))
        self.assertIsNotNone(loan.proof("authorization"))
        self.witness.assert_not_called()
        with loan.owned_fragment():
            self.native[1] += 1
        self.assertEqual(self.witness.call_count, 1)
        self.assertIsNotNone(loan.proof("authorization"))
        self.assertEqual(self.witness.call_count, 1)

    def test_overlapping_writer_requires_fresh_equal_native_witness(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        loan = self.loan()
        phase, scope = loan.phase, loan.phase.scope
        cut = phase.read_checkpoint(scope)
        loan.proofs["authorization"].local_owner.prompt_generation = (1, 3)
        phase.require_read_unchanged(scope, cut)
        self.witness.assert_called_once()
        self.assertIsNone(loan.proof("authorization"))
        self.native[1] += 1
        with self.assertRaises(TransactionScopeError):
            phase.require_read_unchanged(scope, cut)

    def test_callback_suspension_retires_reuse(self):
        loan = self.loan()
        loan.phase._exit_owner.suspend()
        self.assertIsNone(loan.proof("authorization"))
        self.assertFalse(loan.interval.safe)
        self.witness.assert_not_called()

    def test_missing_closed_program_retains_mutation_check(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        loan = self.loan()
        loan.phase._invocation_observations = None
        self.native[1] += 1
        with self.assertRaisesRegex(TransactionScopeError, "outside its owned fragment"):
            loan.proof("authorization")
        self.witness.assert_called_once()

    def test_program_drift_and_interval_substitution_do_not_bypass_native_check(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        loan = self.loan()
        loan.program = lambda: False
        self.assertIsNone(loan.proof("authorization"))
        self.assertFalse(loan.interval.safe)
        loan.phase.close()
        loan = self.loan()
        with patch.object(loan.interval, "_witness", return_value=("changed", 1)) as changed:
            with self.assertRaisesRegex(TransactionScopeError, "outside its owned fragment"):
                loan.proof("authorization")
            changed.assert_called_once()


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleDiscardCleanupTests(unittest.TestCase):
    setUp = test_oracle_read_reuse.OracleConnectionOwnershipTests.setUp
    borrow = test_oracle_read_reuse.OracleConnectionOwnershipTests.borrow
    unit = test_oracle_read_reuse.OracleConnectionOwnershipTests.unit
    clean_call = test_oracle_read_reuse.OracleConnectionOwnershipTests.clean_call

    def test_provider_factories_withhold_failed_native_cleanup_and_preserve_body(self):
        from contextlib import suppress
        from uuid import uuid4

        from branespace.data_layer.oracle.agents.composition import provider as composition
        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryAdmission,
            CoreStorageUnavailable,
            CoreStoreIdentity,
        )
        from tests.unit.substrate.storage.resources.fixture import assert_provider_cleanup_boundary

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        history = CoreHistoryAdmission(identity, identity.history_id)

        @contextmanager
        def open_session(entry, readonly):
            resources = self.adapter.OracleConnectionOwner(self.destination)
            provider = composition.OracleConversationProofProvider(
                self.destination,
                identity.store_id,
                expected_history=history,
                connection_owner=resources,
            )
            try:
                with (
                    patch.object(
                        composition, "require_current_session_admission", return_value=history
                    ),
                    getattr(provider, entry)(readonly=readonly) as yielded,
                ):
                    session = getattr(yielded, "_session", yielded)
                    native = self.opened[-1]

                    def fail_close():
                        native.close.side_effect = OSError("native close failed")
                        native.createlob = Mock(return_value=object())
                        session._connection.createlob("fixture", "fixture")

                    yield session, fail_close
            finally:
                with suppress(CoreStorageUnavailable):
                    resources.close()

        assert_provider_cleanup_boundary(self, open_session)

    def _discarded_read(self, *, close_error=False, uncertain=False):
        self.cleanup = self.adapter.OracleCleanupReceipt()
        self.owner._structural_profile = ("previous-profile",)
        with self.borrow() as connection:
            native = connection.native_for_validation()
            native.createlob = Mock(return_value=object())
            if close_error:
                native.close.side_effect = OSError("synthetic close failure")
            transactions = self.unit(connection)
            transactions._uncertain = uncertain
            transactions._structural_profile_candidate = ("candidate-profile",)
            self.cleanup.transactions = transactions
            connection.createlob("synthetic-type", "synthetic-content")
        return native

    def test_settled_discard_requires_native_close_and_does_not_publish_profile(self):
        native = self._discarded_read()
        self.assertTrue(self.cleanup.confirmed)
        native.close.assert_called_once()
        self.assertIsNone(self.owner._structural_profile)
        self.assertEqual(self.owner.state().idle, 0)
        self.assertIsNot(self.clean_call(), native)
        self.owner.close()

    def test_failed_discard_close_withholds_cleanup_and_fences_owner(self):
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self._discarded_read(close_error=True)
        self.assertFalse(self.cleanup.confirmed)
        self.assertIsNone(self.owner._structural_profile)
        self.assertGreater(self.owner.state().cleanup_failures, 0)
        with self.assertRaises(CoreStorageUnavailable):
            self.clean_call()
        with self.assertRaises(CoreStorageUnavailable):
            self.owner.close()

    def test_uncertain_transaction_is_not_attested_by_successful_close(self):
        native = self._discarded_read(uncertain=True)
        self.assertFalse(self.cleanup.confirmed)
        native.close.assert_called_once()
        self.assertIsNone(self.owner._structural_profile)
        self.owner.close()

    def test_handled_outer_error_does_not_invalidate_a_successful_new_borrow(self):
        try:
            raise LookupError("previous operation was denied")
        except LookupError:
            native = self.clean_call()
            native.close.assert_not_called()
            self.assertIs(self._discarded_read(), native)
            self.assertTrue(self.cleanup.confirmed)
        native.close.assert_called_once()
        self.assertEqual(self.owner.state().idle, 0)
        self.owner.close()

    def test_borrower_failure_inside_a_handled_outer_error_stays_unconfirmed(self):
        try:
            raise LookupError("previous operation was denied")
        except LookupError:
            self.cleanup = self.adapter.OracleCleanupReceipt()
            with self.assertRaisesRegex(ValueError, "borrower failed"), self.borrow() as connection:
                self.cleanup.transactions = self.unit(connection)
                native = connection.native_for_validation()
                raise ValueError("borrower failed") from None
        self.assertFalse(self.cleanup.confirmed)
        native.close.assert_called_once()
        self.assertEqual(self.owner.state().idle, 0)
        self.owner.close()


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleDriverDiagnosticsTests(unittest.TestCase):
    setUp = test_oracle_read_reuse.OracleConnectionOwnershipTests.setUp
    borrow = test_oracle_read_reuse.OracleConnectionOwnershipTests.borrow
    unit = test_oracle_read_reuse.OracleConnectionOwnershipTests.unit

    def tearDown(self):
        self.owner.close()

    def driver_error(self, code="ORA-00904"):
        from oracledb.errors import _Error

        detail = _Error(message=code + ": synthetic-private-detail", context="synthetic-context")
        self.assertEqual(detail.full_code, code)
        return self.adapter.oracledb.DatabaseError(detail)

    def assert_conversion(self, caught, original):
        self.assertIs(type(caught.exception), ConversationStorageError)
        self.assertEqual(str(caught.exception), "Oracle storage is unavailable.")
        self.assertIs(caught.exception.__context__, original)
        self.assertIsNone(caught.exception.__cause__)
        self.assertTrue(caught.exception.__suppress_context__)

    def direct_connect_failure(self, error):
        self.connect.side_effect = error
        receipt = self.adapter.OracleCleanupReceipt()
        with (
            self.assertRaises(ConversationStorageError) as caught,
            self.adapter.open_connection(self.destination, cleanup_receipt=receipt),
        ):
            self.fail("A failed connection must not yield.")
        self.assert_conversion(caught, error)
        self.assertFalse(receipt.confirmed)
        self.assertEqual(self.opened, [])
        return caught.exception

    def test_actual_driver_metadata_emits_one_code_without_prose_or_traceback(self):
        for code in ("ORA-00904", "DPY-1001", "DPI-1047"):
            with self.subTest(code=code):
                error = self.driver_error(code)
                with self.assertLogs(self.adapter.__name__, level="WARNING") as logs:
                    self.direct_connect_failure(error)
                self.assertEqual(len(logs.records), 1)
                record = logs.records[0]
                self.assertEqual(record.msg, "Oracle storage driver failure: %s")
                self.assertEqual(record.args, (code,))
                self.assertEqual(record.getMessage(), "Oracle storage driver failure: " + code)
                self.assertIs(record.exc_info, False)
                self.assertIsNone(record.exc_text)
                self.assertIsNone(record.stack_info)
                self.assertNotIn("synthetic-private-detail", str(record.__dict__))
                self.assertNotIn("synthetic-context", str(record.__dict__))

    def test_malformed_and_string_subclass_codes_are_not_logged_or_coerced(self):
        class DerivedCode(str):
            def __str__(self):
                raise AssertionError("A code subclass must not be coerced.")

        class CoercibleCode:
            def __str__(self):
                raise AssertionError("Metadata must not be coerced.")

        values = (
            None,
            904,
            True,
            b"ORA-00904",
            DerivedCode("ORA-00904"),
            CoercibleCode(),
            "",
            "ORA-904",
            "ORA-000904",
            "ora-00904",
            "DPY-10001",
            "DPI-104",
            "ORA-００９０４",
            "ORA-00904\n",
            "ORA-00904: synthetic-private-detail",
            "ORA-00904 DPY-1001",
            "x" * 10000,
        )
        for value in values:
            with self.subTest(kind=type(value).__name__):
                error = self.adapter.oracledb.DatabaseError(SimpleNamespace(full_code=value))
                with self.assertNoLogs(self.adapter.__name__, level="WARNING"):
                    self.direct_connect_failure(error)

    def test_prose_only_and_missing_metadata_are_not_parsed(self):
        for arguments in ((), ("ORA-00904: synthetic-private-detail",), (904,), ({},)):
            with self.subTest(argument_count=len(arguments)):
                error = self.adapter.oracledb.DatabaseError(*arguments)
                with self.assertNoLogs(self.adapter.__name__, level="WARNING"):
                    self.direct_connect_failure(error)

    def test_dynamic_or_raising_metadata_is_never_invoked(self):
        calls = []

        class RaisingMetadata:
            @property
            def full_code(self):
                calls.append("descriptor")
                raise RuntimeError("synthetic-private-detail")

        class DynamicMetadata:
            def __getattr__(self, name):
                calls.append("dynamic")
                return "ORA-00904"

        for detail in (RaisingMetadata(), DynamicMetadata()):
            with self.subTest(kind=type(detail).__name__):
                error = self.adapter.oracledb.DatabaseError(detail)
                with self.assertNoLogs(self.adapter.__name__, level="WARNING"):
                    self.direct_connect_failure(error)
        self.assertEqual(calls, [])

    def test_metadata_inspection_failure_cannot_replace_conversion(self):
        for failure in (RuntimeError("synthetic"), KeyboardInterrupt(), SystemExit()):
            with self.subTest(kind=type(failure).__name__):
                error = self.driver_error()
                with (
                    patch.object(self.adapter, "getattr_static", side_effect=failure),
                    self.assertNoLogs(self.adapter.__name__, level="WARNING"),
                ):
                    self.direct_connect_failure(error)

    def test_logger_creation_failure_cannot_replace_conversion(self):
        error = self.driver_error()
        with patch.object(self.adapter.logging, "getLogger", side_effect=SystemExit()):
            self.direct_connect_failure(error)

    def test_logger_failure_preserves_direct_body_error_and_acknowledged_cleanup(self):
        for failure in (RuntimeError("synthetic"), KeyboardInterrupt(), SystemExit()):
            with self.subTest(kind=type(failure).__name__):
                error = self.driver_error()
                receipt = self.adapter.OracleCleanupReceipt()
                logger = Mock()
                logger.warning.side_effect = failure
                with (
                    patch.object(self.adapter.logging, "getLogger", return_value=logger),
                    self.assertRaises(ConversationStorageError) as caught,
                    self.adapter.open_connection(
                        self.destination, cleanup_receipt=receipt
                    ) as native,
                ):
                    raise error
                self.assert_conversion(caught, error)
                native.close.assert_called_once()
                self.assertTrue(receipt.confirmed)
                logger.warning.assert_called_once_with(
                    "Oracle storage driver failure: %s",
                    "ORA-00904",
                    exc_info=False,
                    stack_info=False,
                )

    def test_direct_preparation_failure_closes_transport_and_logs_once(self):
        error = self.driver_error()
        self.prepare.side_effect = error
        receipt = self.adapter.OracleCleanupReceipt()
        with (
            self.assertLogs(self.adapter.__name__, level="WARNING") as logs,
            self.assertRaises(ConversationStorageError) as caught,
            self.adapter.open_connection(self.destination, cleanup_receipt=receipt),
        ):
            self.fail("A failed preparation must not yield.")
        self.assert_conversion(caught, error)
        self.assertEqual(len(logs.records), 1)
        self.opened[0].close.assert_called_once()
        self.assertTrue(receipt.confirmed)

    def test_retained_transport_failure_logs_once_without_yield_or_cleanup_claim(self):
        error = self.driver_error()
        self.connect.side_effect = error
        self.cleanup = self.adapter.OracleCleanupReceipt()
        with (
            self.assertLogs(self.adapter.__name__, level="WARNING") as logs,
            self.assertRaises(ConversationStorageError) as caught,
            self.borrow(),
        ):
            self.fail("A failed retained transport must not yield.")
        self.assert_conversion(caught, error)
        self.assertEqual(len(logs.records), 1)
        self.assertFalse(self.cleanup.confirmed)
        self.assertEqual(self.opened, [])

    def test_retained_body_failure_and_logger_failure_still_discard_transport(self):
        error = self.driver_error()
        self.cleanup = self.adapter.OracleCleanupReceipt()
        logger = Mock()
        logger.warning.side_effect = KeyboardInterrupt()
        with (
            patch.object(self.adapter.logging, "getLogger", return_value=logger),
            self.assertRaises(ConversationStorageError) as caught,
            self.borrow() as native,
        ):
            self.cleanup.transactions = self.unit(native)
            raw = native.native_for_validation()
            raise error
        self.assert_conversion(caught, error)
        raw.close.assert_called_once()
        self.assertFalse(self.cleanup.confirmed)
        self.assertEqual(self.owner.state().cleanup_failures, 0)
        logger.warning.assert_called_once()

    def test_non_driver_failure_keeps_identity_and_emits_no_driver_code(self):
        error = ValueError("synthetic-private-detail")
        receipt = self.adapter.OracleCleanupReceipt()
        with (
            self.assertNoLogs(self.adapter.__name__, level="WARNING"),
            self.assertRaises(ValueError) as caught,
            self.adapter.open_connection(self.destination, cleanup_receipt=receipt) as native,
        ):
            raise error
        self.assertIs(caught.exception, error)
        native.close.assert_called_once()
        self.assertTrue(receipt.confirmed)
