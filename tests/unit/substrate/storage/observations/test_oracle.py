"""Oracle observation phases, native transaction witnesses and loan lifetimes."""

import importlib.util
import sqlite3
import unittest
from collections import Counter
from contextlib import contextmanager
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.data_layer.common.authorization_journal.ceremony.projection.access import (
    ProjectionAccess,
)
from branespace.data_layer.common.authorization_journal.phase import queries
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.unit.substrate.storage.native import test_oracle_read_reuse


class OracleVisitContextWitnessTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import MagicMock

        self.values = dict(
            identity="native-tx",
            step=1,
            principal="RUNTIME",
            namespace="CORE",
            current_user="RUNTIME",
            roles=0,
        )
        self.cursor = MagicMock()
        self.cursor.__enter__.return_value = self.cursor
        self.cursor.var.side_effect = lambda *_args, **_options: SimpleNamespace(
            getvalue=lambda: None
        )

        def execute(_sql, bindings):
            for name, value in self.values.items():
                bindings[name].getvalue = lambda value=value: value

        self.cursor.execute.side_effect = execute
        self.connection = SimpleNamespace(
            cursor=lambda: self.cursor, autocommit=False, transaction_in_progress=True
        )
        self.transactions = OracleUnitOfWork(self.connection)

    def test_entry_check_is_lent_only_to_the_exact_native_boundary(self):
        from functools import partial

        from branespace.data_layer.oracle.transactions.unit_of_work import _OracleScope

        manager = self.transactions
        manager._reading, manager._read_token = True, (object(), ("native-tx", 1))
        self.assertIs(
            manager._phase_entry_witness(manager.read_snapshot, None), manager._read_token[0]
        )
        self.assertIs(
            manager._phase_entry_witness(lambda: manager.read_snapshot(), None), NotImplemented
        )
        manager._reading, manager._scope = False, _OracleScope(manager)
        manager._scope.native_transaction_id, manager._admission_step = "native-tx", 1
        self.assertEqual(
            manager._phase_entry_witness(manager.transaction, manager._scope), ("native-tx", 1)
        )
        self.assertEqual(
            manager._phase_entry_witness(
                partial(manager.transaction, defer_unstarted=True), manager._scope
            ),
            ("native-tx", 1),
        )
        with patch.object(manager, "transaction", wraps=manager.transaction):
            self.assertIs(
                manager._phase_entry_witness(manager.transaction, manager._scope), NotImplemented
            )
        self.cursor.execute.assert_not_called()

    def test_entry_check_uses_the_protected_clock_lock_witness(self):
        from branespace.data_layer.common.transactions.observations import _PromptWriteInterval
        from branespace.data_layer.oracle.transactions.unit_of_work import _OracleScope

        manager = self.transactions
        manager._scope = _OracleScope(manager)
        manager._scope.native_transaction_id, manager._admission_step = "native-tx", 1
        tracked = object.__new__(_PromptWriteInterval)
        tracked.session = SimpleNamespace(_connection=self.connection)
        tracked.transactions, tracked.scope, tracked.dialect = manager, manager._scope, "oracle"
        tracked.safe, tracked.depth, tracked.last = True, 0, ("native-tx", 2)
        manager._prompt_write_interval = tracked
        self.assertEqual(
            manager._phase_entry_witness(manager.transaction, manager._scope), tracked.last
        )
        tracked.depth = 1
        self.assertIs(
            manager._phase_entry_witness(manager.transaction, manager._scope), NotImplemented
        )
        self.cursor.execute.assert_not_called()

    def test_read_exit_receipt_is_one_use_and_refuses_a_replaced_owner(self):
        from branespace.data_layer.common.transactions.phase import StorageObservationPhase

        manager = self.transactions
        for replace_owner in (False, True):
            manager._reading, manager._read_thread = True, get_ident()
            manager._read_token = object(), ("native-tx", 1)
            session = SimpleNamespace(transactions=manager, _connection=self.connection)
            phase = StorageObservationPhase(
                session=session,
                scope=None,
                observation=None,
                observe=lambda: manager._read_token[0],
                active=lambda: True,
            )
            manager._storage_phase = phase
            phase.finish()
            manager._seal_phase_read_exit(phase)
            phase.close()
            manager._storage_phase = None
            if replace_owner:
                with (
                    patch.object(manager, "_connection", object()),
                    self.assertRaises(TransactionScopeError),
                ):
                    manager._consume_phase_read_exit()
            else:
                self.assertTrue(manager._consume_phase_read_exit())
            self.assertFalse(manager._consume_phase_read_exit())
        self.cursor.execute.assert_not_called()

    def test_writer_witness_rejects_current_schema_user_or_role_drift(self):
        for field, value in (
            ("namespace", "OTHER"),
            ("principal", "OTHER"),
            ("current_user", "OTHER"),
        ):
            with self.subTest(field=field):
                self.transactions._visit_native_context = None
                original = self.values[field]
                self.assertEqual(self.transactions._native_witness(), ("native-tx", 1))
                self.values[field] = value
                self.assertIsNone(self.transactions._native_witness())
                self.values[field] = original
        self.transactions._visit_native_context = None
        self.values["roles"] = 1
        with patch(
            "branespace.data_layer.oracle.transactions.unit_of_work.rows",
            side_effect=[({"role": "ONE"},), ({"role": "TWO"},)],
        ):
            self.assertEqual(self.transactions._native_witness(), ("native-tx", 1))
            self.assertIsNone(self.transactions._native_witness())

    def test_read_witness_proves_existing_maintenance_locks(self):
        self.transactions._read_exclusion = (11, 12)
        self.assertEqual(
            self.transactions._native_witness(),
            ("native-tx", 1, ("RUNTIME", "CORE", "RUNTIME", ())),
        )
        statement, bindings = self.cursor.execute.call_args.args
        self.assertIn("DBMS_LOCK.CONVERT", statement)
        self.assertEqual((bindings["schema_lock"], bindings["barrier_lock"]), (11, 12))

    def test_writer_witness_proves_selected_lease_locks_and_rejects_lost_owner(self):
        self.connection._lease = lease = object()
        state = dict(active=True, thread=get_ident(), lease=lease, keys=(21, 22))
        self.transactions._structural_profile_owner = SimpleNamespace(
            _lifecycle_profile=True,
            _preparation={lease: state},
            destination=SimpleNamespace(user="RUNTIME", namespace="CORE"),
        )
        with patch(
            "branespace.data_layer.oracle.transactions.unit_of_work.LeaseConnection",
            SimpleNamespace,
        ):
            self.assertEqual(self.transactions._native_witness(), ("native-tx", 1))
            statement, bindings = self.cursor.execute.call_args.args
            self.assertIn("DBMS_LOCK.CONVERT", statement)
            self.assertEqual((bindings["schema_lock"], bindings["barrier_lock"]), (21, 22))
            state["active"] = False
            calls = self.cursor.execute.call_count
            self.assertIsNone(self.transactions._native_witness())
            self.assertEqual(self.cursor.execute.call_count, calls)


class OraclePhaseCompositionTests(unittest.TestCase):
    """Exercise branch semantics locally; native Oracle also checks real LOBs."""

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript(
            "CREATE TABLE first_evidence(id TEXT,value BLOB);"
            "CREATE TABLE second_evidence(id TEXT,value TEXT);"
            "INSERT INTO first_evidence VALUES('a',X'0102'),('a',X'0304');"
            "INSERT INTO second_evidence VALUES('a','{\"value\":1}');"
        )
        self.parts = tuple(self.part(name) for name in ("first", "second"))

    @staticmethod
    def part(name):
        key = (
            f"SELECT '{name}_evidence' AS record_role,id AS record_key,"
            f"NULL AS record_position FROM {name}_rows"
        )
        return (
            [f"{name}_rows AS (SELECT * FROM {name}_evidence WHERE id=:{name}_id)"],
            [key, key],
            [f"{name}_row.value AS {name}_value"],
            [
                f"LEFT JOIN {name}_rows {name}_row ON "
                f"k.record_role='{name}_evidence' AND {name}_row.id=k.record_key"
            ],
            {name + "_id": "a"},
        )

    def rows(self, dialect):
        sql, parameters = queries.statement(self.parts, dialect=dialect)
        # Only the final row-limit spelling is native in these small fragments.
        sql = sql.replace(f"FETCH FIRST {queries.MAX_PHASE_ROWS + 1} ROWS ONLY", "")
        sql = sql.replace(
            "FETCH FIRST :closed_maximum_rows ROWS ONLY", "LIMIT :closed_maximum_rows"
        )
        sql = sql.replace(f"TOP ({queries.MAX_PHASE_ROWS + 1}) ", "")
        return tuple(dict(row) for row in self.db.execute(sql, parameters))

    def test_owner_branches_preserve_typed_values_duplicate_evidence_and_null_padding(self):
        expected, actual = self.rows("sqlite"), self.rows("oracle")
        self.assertEqual(len(actual), 3)
        self.assertEqual(
            Counter(tuple(sorted(row.items())) for row in actual),
            Counter(tuple(sorted(row.items())) for row in expected),
        )
        first = [row for row in actual if row["record_role"] == "first_evidence"]
        self.assertEqual({row["first_value"] for row in first}, {b"\x01\x02", b"\x03\x04"})
        self.assertTrue(all(row["second_value"] is None for row in first))

    def test_each_owner_keeps_its_joins_and_the_combined_overflow_bound(self):
        sql, parameters = queries.statement(self.parts, dialect="oracle")
        branches = sql.split(" UNION ALL ")
        self.assertEqual(len(branches), 2)
        self.assertNotIn("LEFT JOIN second_rows", branches[0])
        self.assertNotIn("LEFT JOIN first_rows", branches[1])
        self.assertTrue(sql.endswith("FETCH FIRST :closed_maximum_rows ROWS ONLY"))
        self.assertEqual(
            parameters,
            {"first_id": "a", "second_id": "a", "closed_maximum_rows": queries.MAX_PHASE_ROWS + 1},
        )

    def test_sqlserver_owner_branches_preserve_the_same_evidence_and_bound(self):
        expected, actual = self.rows("sqlite"), self.rows("sqlserver")
        self.assertEqual(
            Counter(tuple(sorted(row.items())) for row in actual),
            Counter(tuple(sorted(row.items())) for row in expected),
        )
        sql, _ = queries.statement(self.parts, dialect="sqlserver")
        branches = sql.split(" UNION ALL ")
        self.assertEqual(len(branches), 2)
        self.assertNotIn("LEFT JOIN second_rows", branches[0])
        self.assertNotIn("LEFT JOIN first_rows", branches[1])
        self.assertIn(f"SELECT TOP ({queries.MAX_PHASE_ROWS + 1}) * FROM (", sql)

    def test_locator_only_part_supplies_other_owners_without_an_empty_evidence_branch(self):
        first, second = self.parts
        support = (("locators AS (SELECT 'a' AS id)",), (), (), (), {})
        first = (
            ("first_rows AS (SELECT * FROM first_evidence WHERE id IN (SELECT id FROM locators))",),
            *first[1:],
        )
        self.parts = support, first, second
        expected = Counter(tuple(sorted(row.items())) for row in self.rows("sqlite"))
        for dialect in ("oracle", "sqlserver"):
            with self.subTest(dialect=dialect):
                actual = Counter(tuple(sorted(row.items())) for row in self.rows(dialect))
                self.assertEqual(actual, expected)

    def test_unaliased_exact_cursor_keys_inherit_the_closed_key_contract(self):
        first, second = self.parts
        cursor = (
            (),
            ("SELECT 'phase_cursor',id,0 FROM second_evidence",),
            ("pc.id AS phase_cursor_id",),
            ("LEFT JOIN second_evidence pc ON pc.id=k.record_key",),
            {},
        )
        self.parts = (first, second, cursor)
        actual = [row for row in self.rows("oracle") if row["record_role"] == "phase_cursor"]
        self.assertEqual(len(actual), 1)
        self.assertEqual(actual[0]["record_key"], "a")
        self.assertEqual(actual[0]["record_position"], 0)
        self.assertEqual(actual[0]["phase_cursor_id"], "a")

    def test_colliding_parameters_or_output_names_cannot_hide_an_owner(self):
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            queries.statement((self.parts[0], self.parts[0]), dialect="oracle")
        first, second = self.parts
        conflicting = (*second[:2], first[2], *second[3:])
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            queries.statement((first, conflicting), dialect="oracle")

    def test_combined_overflow_is_rejected_before_any_partial_evidence_is_released(self):
        self.db.execute("DELETE FROM first_evidence")
        self.db.executemany(
            "INSERT INTO first_evidence VALUES('a',?)",
            ((str(number),) for number in range(queries.MAX_PHASE_ROWS)),
        )
        access = ProjectionAccess(self.db, "sqlite", None)

        def read(sql, parameters, maximum):
            sql = sql.replace(
                "FETCH FIRST :closed_maximum_rows ROWS ONLY", "LIMIT :closed_maximum_rows"
            )
            sql = sql.replace(f"FETCH FIRST {maximum + 1} ROWS ONLY", f"LIMIT {maximum + 1}")
            return access.read(sql, parameters, maximum)

        actual = queries.acquire((self.parts[0],), read=read, dialect="oracle")
        self.assertEqual(len(actual), queries.MAX_PHASE_ROWS)
        self.db.execute("INSERT INTO first_evidence VALUES('a','overflow')")
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            queries.acquire((self.parts[0],), read=read, dialect="oracle")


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
class OracleFixedLoanSegmentTests(unittest.TestCase):
    setUp = test_oracle_read_reuse.OracleObservedReadTests.setUp

    def loan(self):
        from branespace.data_layer.common.transactions.canonical_commands import (
            FixedPromptObservation,
        )
        from branespace.data_layer.common.transactions.observations import _PromptWriteInterval
        from branespace.data_layer.common.transactions.phase import _ClosedCommandPhase
        from branespace.data_layer.oracle.transactions.unit_of_work import _OracleScope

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
