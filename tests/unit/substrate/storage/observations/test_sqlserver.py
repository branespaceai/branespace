"""Repeated native observations depend on exact adapter-owned cursor activity."""

import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch


@unittest.skipUnless(importlib.util.find_spec("pyodbc"), "requires SQL Server driver")
class SQLServerReadObservationTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.sqlserver.database.connection import SQLServerConnection
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

        self.facts = dict(
            transaction_id=11,
            nesting=1,
            state=1,
            isolation=5,
            writes=0,
            database_id=5,
            user_id=2,
            login_sid=b"runtime",
            namespace="core",
        )
        self.cursor = Mock(description=tuple((key,) for key in self.facts))
        self.cursor.nextset.return_value = None
        self.cursor.fetchone.side_effect = lambda: tuple(self.facts.values())
        self.transport = Mock(autocommit=True)
        self.transport.cursor.return_value = self.cursor
        self.connection = SQLServerConnection(self.transport, SimpleNamespace(namespace="core"))
        self.owner = SQLServerUnitOfWork(self.connection, readonly=True)

    def test_no_native_activity_means_no_repeated_status_query(self):
        expected = self.owner._native_read_state()
        for _ in range(20):
            self.assertEqual(self.owner._native_read_state(), expected)
        self.assertEqual(self.cursor.execute.call_count, 1)

    def test_any_owned_cursor_activity_requires_a_fresh_observation(self):
        original = self.owner._native_read_state()
        with self.connection._cursor() as cursor:
            cursor.execute("synthetic native activity")
            self.facts["writes"] += 1
        current = self.owner._native_read_state()
        self.assertNotEqual(current, original)
        self.assertEqual(self.owner._native_read_state(), current)
        self.assertEqual(self.cursor.execute.call_count, 3)

    def test_open_cursor_never_permits_observation_reuse(self):
        self.owner._native_read_state()
        with self.connection._cursor():
            self.owner._native_read_state()
            self.owner._native_read_state()
        self.owner._native_read_state()
        self.assertEqual(self.cursor.execute.call_count, 4)

    def test_raw_cursor_or_handle_exposure_disables_reuse(self):
        for expose in (lambda: self.connection.cursor(), lambda: self.connection._native):
            with self.subTest(expose=expose):
                self.setUp()
                self.owner._native_read_state()
                expose()
                self.facts["transaction_id"] += 1
                observed = self.owner._native_read_state()
                self.assertEqual(observed[0], self.facts["transaction_id"])
                self.owner._native_read_state()
                self.assertEqual(self.cursor.execute.call_count, 3)

    def test_caught_cursor_failure_invalidates_prior_observation(self):
        self.owner._native_read_state()
        self.cursor.execute.side_effect = OSError("synthetic transport failure")
        with self.assertRaises(OSError), self.connection._cursor() as cursor:
            cursor.execute("synthetic failed operation")
        self.cursor.execute.side_effect = None
        self.facts["state"] = 0
        self.assertIsNone(self.owner._native_read_state())

    def test_replacement_connection_cannot_reuse_original_observation(self):
        from branespace.data_layer.sqlserver.database.connection import SQLServerConnection

        first = self.owner._native_read_state()
        replacement = SQLServerConnection(self.transport, SimpleNamespace(namespace="core"))
        self.owner._connection = self.owner._owned_connection = replacement
        self.facts["transaction_id"] += 1
        self.assertNotEqual(self.owner._native_read_state(), first)
        self.assertEqual(self.cursor.execute.call_count, 2)

    def test_failed_cursor_close_never_permits_reuse(self):
        self.owner._native_read_state()
        self.cursor.close.side_effect = OSError("synthetic cleanup failure")
        with self.assertRaises(OSError), self.connection._cursor():
            pass
        self.cursor.close.side_effect = None
        self.owner._native_read_state()
        self.owner._native_read_state()
        self.assertEqual(self.cursor.execute.call_count, 3)


@unittest.skipUnless(importlib.util.find_spec("pyodbc"), "requires SQL Server driver")
class SQLServerReadAdmissionTests(unittest.TestCase):
    def setUp(self):
        from threading import get_ident

        fixture = SQLServerReadObservationTests()
        fixture.setUp()
        self.owner, self.connection = fixture.owner, fixture.connection
        self.facts = fixture.facts | {
            "initialization_mode": "Shared",
            "barrier_mode": "Shared",
            "profile_phase": "ready",
        }
        self.head = dict(
            singleton=1,
            format_version=1,
            revision=7,
            complete=1,
            store_id="store",
            initialization_event_id="initialized",
            source_event_id="initialized",
            migration_digest="a" * 64,
            migration_count=1,
            terminal_version="0001",
            terminal_checksum="b" * 64,
        )
        self.selected = SimpleNamespace(
            _revision="revision", _history="history", _structural_profile=None
        )
        self.owner._structural_profile_owner = self.selected
        self.owner._read_exclusion = "schema", "barrier"
        self.owner._reading, self.owner._read_thread = True, get_ident()

    def profile(self):
        context = tuple(self.facts[k] for k in ("database_id", "user_id", "login_sid", "namespace"))
        return (
            self.selected._revision,
            self.selected._history,
            context,
            tuple(sorted(self.head.items())),
        )

    def test_one_entry_acquisition_supplies_repeated_native_and_profile_checks(self):
        from branespace.data_layer.sqlserver.transactions import fixed_reads, unit_of_work

        self.selected._structural_profile = self.profile()
        with (
            patch.object(fixed_reads, "rows", return_value=(self.head | self.facts,)) as reads,
            patch.object(
                unit_of_work,
                "change_tracking_eligible",
                side_effect=AssertionError("repeated structural audit"),
            ),
        ):
            state = fixed_reads._initial_read_observation(self.owner)
            self.owner._read_token = object(), state
            with patch.object(
                unit_of_work, "row", side_effect=AssertionError("repeated native read")
            ):
                for _ in range(20):
                    self.assertIs(self.owner._observation_witness(), self.owner._read_token[0])
            reads.assert_called_once()
            self.assertTrue(self.owner._read_profile)
            self.assertEqual(self.owner._structural_profile_candidate, self.profile())

    def test_unknown_or_changed_profile_requires_full_audit_and_cannot_grant_eligibility(self):
        from branespace.data_layer.sqlserver.transactions import fixed_reads, unit_of_work

        for cached in (None, self.profile()[:-1] + ((),)):
            for eligible in (False, True):
                self.selected._structural_profile = cached
                self.owner._structural_profile_candidate = None
                with (
                    self.subTest(cached=cached is not None, eligible=eligible),
                    patch.object(fixed_reads, "rows", return_value=(self.head | self.facts,)),
                    patch.object(
                        unit_of_work, "change_tracking_eligible", return_value=eligible
                    ) as audit,
                ):
                    fixed_reads._initial_read_observation(self.owner)
                    audit.assert_called_once_with(self.connection)
                    self.assertIs(self.owner._read_profile, eligible)
                    self.assertEqual(
                        self.owner._structural_profile_candidate,
                        self.profile() if eligible else None,
                    )

    def test_invalid_initial_facts_are_rejected_before_profile_reuse(self):
        from branespace.data_layer.sqlserver.transactions import fixed_reads, unit_of_work
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        original = self.head | self.facts
        cases = [(), (dict(original), dict(original))]
        cases.extend(
            (original | delta,)
            for delta in (
                {"complete": True},
                {"unexpected_column": 1},
                {"state": 0},
                {"isolation": 2},
                {"initialization_mode": "NoLock"},
                {"profile_phase": "preparing"},
                {"login_sid": None},
            )
        )
        self.selected._structural_profile = self.profile()
        for index, records in enumerate(cases):
            with (
                self.subTest(case=index),
                patch.object(fixed_reads, "rows", return_value=records),
                patch.object(unit_of_work, "change_tracking_eligible") as audit,
                self.assertRaises((CoreStorageUnavailable, TransactionScopeError)),
            ):
                fixed_reads._initial_read_observation(self.owner)
            audit.assert_not_called()
            self.assertIsNone(self.owner._read_profile)


@unittest.skipUnless(importlib.util.find_spec("pyodbc"), "requires SQL Server driver")
class SQLServerOwnedCompletionTests(unittest.TestCase):
    def setUp(self):
        from threading import get_ident

        from tests.unit.substrate.storage.native import test_sqlserver_transactions as fixture

        self.fixture = fixture.SQLServerTransactionIdentityTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.use_owned_connection()
        self.owner, self.connection = self.fixture.owner, self.fixture.connection
        self.connection._runtime_owned = self.connection._borrowed = True
        self.connection._borrow_thread = get_ident()
        self.connection.destination = SimpleNamespace(namespace="core")

    def status_reads(self):
        return self.fixture.reads.count("SELECT @@TRANCOUNT AS nesting,XACT_STATE() AS state")

    def test_acknowledged_owned_commit_has_no_post_completion_query(self):
        with self.owner.transaction() as scope:
            pass
        self.assertEqual(scope.outcome, "committed")
        self.assertEqual(self.status_reads(), 1)  # Native admission only.

    def test_acknowledged_owned_rollback_has_no_post_completion_query(self):
        with self.assertRaisesRegex(ValueError, "body failed"), self.owner.transaction() as scope:
            raise ValueError("body failed")
        self.assertEqual(scope.outcome, "rolled_back")
        self.assertEqual(self.status_reads(), 1)

    def test_protected_snapshot_has_one_idle_admission_and_no_cleanup_query(self):
        with self.fixture.protected_reader(), self.owner.observed_read_snapshot():
            self.owner.require_readable(self.connection)
        self.assertEqual(self.status_reads(), 1)
        self.assertEqual(self.fixture.native["nesting"], 0)

    def test_unowned_exposed_or_open_cursor_keeps_native_confirmation(self):
        for field, value in (
            ("_runtime_owned", False),
            ("_raw_exposed", True),
            ("_cursor_count", 1),
            ("_cursor_failed", True),
        ):
            with self.subTest(field=field), patch.object(self.connection, field, value):
                self.fixture.reads.clear()
                with self.owner.transaction() as scope:
                    pass
                self.assertEqual(scope.outcome, "committed")
                self.assertEqual(self.status_reads(), 2)

    def test_lost_commit_acknowledgement_stays_unknown_without_a_status_probe(self):
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        def execute(connection, statement, *args, **kwargs):
            self.fixture.execute(connection, statement, *args, **kwargs)
            if statement == "COMMIT TRANSACTION":
                raise OSError("lost completion")

        with (
            patch.object(self.fixture.module, "execute", execute),
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            pass
        self.assertEqual(scope.outcome, "unknown")
        self.assertEqual(self.status_reads(), 1)

    def test_lost_rollback_acknowledgement_stays_unknown(self):
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        def execute(connection, statement, *args, **kwargs):
            self.fixture.execute(connection, statement, *args, **kwargs)
            if statement == "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION":
                raise OSError("lost completion")

        with (
            patch.object(self.fixture.module, "execute", execute),
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            raise ValueError("body failed")
        self.assertEqual(scope.outcome, "unknown")
        self.assertEqual(self.status_reads(), 1)

    def test_existing_foreign_transaction_is_rejected_without_rolling_it_back(self):
        from branespace.kernel.ports.substrate.transactions import TransactionError

        self.fixture.execute(self.connection, "BEGIN TRANSACTION")
        before = list(self.fixture.statements)
        with (
            self.fixture.protected_reader(),
            self.assertRaises(TransactionError),
            self.owner.observed_read_snapshot(),
        ):
            self.fail("foreign transaction admitted")
        self.assertEqual(self.fixture.statements, before)
        self.assertEqual(self.fixture.native["nesting"], 1)

    def test_custom_snapshot_factory_keeps_its_original_boundary(self):
        from contextlib import nullcontext

        from branespace.data_layer.sqlserver.transactions import fixed_reads

        self.owner._structural_profile_owner = object()
        for target in (self.owner, type(self.owner)):
            with (
                self.subTest(target=type(target).__name__),
                self.fixture.protected_reader(),
                patch.object(target, "read_snapshot", return_value=nullcontext()) as custom,
                patch.object(
                    fixed_reads,
                    "observed_snapshot",
                    side_effect=AssertionError("custom snapshot bypassed"),
                ),
                self.owner.observed_read_snapshot(),
            ):
                custom.assert_called_once_with()

    def test_exposed_transport_keeps_generic_snapshot_guards(self):
        from branespace.data_layer.sqlserver.transactions import fixed_reads

        self.owner._structural_profile_owner = object()
        self.connection._raw_exposed = True
        with (
            self.fixture.protected_reader(),
            patch.object(
                fixed_reads,
                "observed_snapshot",
                side_effect=AssertionError("exposed transport admitted"),
            ),
            self.owner.observed_read_snapshot(),
        ):
            self.owner.require_readable(self.connection)
        self.assertEqual(self.status_reads(), 3)
