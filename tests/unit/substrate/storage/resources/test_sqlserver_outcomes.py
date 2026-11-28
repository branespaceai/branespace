"""SQL Server outcome/retirement control flow with synthetic native facts.

These checks establish no native SQL, session-reset or transport conformance.
"""

import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)


@unittest.skipUnless(importlib.util.find_spec("pyodbc"), "requires the optional SQL Server driver")
class SQLServerOutcomeLifetimeTests(unittest.TestCase):
    def test_only_lock_statement_refusal_confirms_a_clean_prebody_result(self):
        from pyodbc import ProgrammingError

        driver_error = ProgrammingError("42000", "synthetic unrelated timeout (1222)")
        with (
            patch.object(self.module, "admit_core_write", side_effect=driver_error),
            self.assertRaises(ProgrammingError) as raised,
            self.owner.transaction(defer_unstarted=True),
        ):
            self.fail("Unacknowledged admission entered the body")
        self.assertIs(raised.exception, driver_error)
        self.assertIsNone(self.owner._unstarted_refusal)
        with (
            patch.object(self.module, "admit_core_write", side_effect=TransactionAdmissionBusy),
            self.assertRaises(TransactionError) as raised,
            self.owner.transaction(defer_unstarted=True),
        ):
            self.fail("An unverified refusal entered the body")
        self.assertIs(type(raised.exception), TransactionError)
        with self.assertRaises(TransactionError) as raised, self.owner.transaction():
            raise TransactionAdmissionBusy("synthetic body refusal")
        self.assertIs(type(raised.exception), TransactionError)
        self.assertIsNone(self.owner._unstarted_refusal)

    def test_lost_rollback_after_gate_refusal_stays_unknown(self):
        self.failure = "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION"
        with (
            patch.object(self.owner, "_acquire_writer_gate", return_value={"singleton": -1}),
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            self.owner.transaction(),
        ):
            self.fail("An unconfirmed rollback entered the body")
        self.assertIsNone(self.owner._unstarted_refusal)
        self.assert_uncertain_cannot_be_caught_to_reuse()

    def setUp(self):
        from branespace.data_layer.sqlserver.transactions import unit_of_work

        self.module = unit_of_work
        self.connection = SimpleNamespace(autocommit=True)
        self.native = dict(
            transaction_id=7,
            nesting=0,
            state=0,
            isolation=2,
            value=0,
            writes=0,
            database_id=5,
            user_id=2,
            login_sid=b"synthetic-runtime",
            namespace="core",
        )
        self.statements, self.reads = [], []
        self.failure = None
        self.commit_leaves_transaction = False
        self.enterContext(patch.object(unit_of_work, "execute", self.execute))
        self.enterContext(patch.object(unit_of_work, "row", self.row))
        self.enterContext(patch.object(unit_of_work, "admit_core_write"))
        self.owner = unit_of_work.SQLServerUnitOfWork(self.connection)

    def execute(self, connection, statement, *args, **kwargs):
        self.assertIs(connection, self.connection)
        self.statements.append(statement)
        if statement.startswith("SET TRANSACTION ISOLATION LEVEL"):
            self.native["isolation"] = 5 if statement.endswith("SNAPSHOT") else 2
        elif statement == "BEGIN TRANSACTION":
            self.native["transaction_id"] += 1
            self.native.update(nesting=1, state=1)
        elif statement == "COMMIT TRANSACTION":
            if not self.commit_leaves_transaction:
                self.native.update(nesting=0, state=0)
        elif statement == "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION":
            self.native.update(nesting=0, state=0)
        if statement == self.failure:
            raise OSError("Synthetic lost native acknowledgement")

    def row(self, connection, statement, *args, **kwargs):
        self.assertIs(connection, self.connection)
        self.reads.append(statement)
        if statement.startswith("SELECT 1 AS missing"):
            return None
        return dict(self.native, singleton=1)

    def counts(self):
        return len(self.statements), len(self.reads)

    def assert_uncertain_cannot_be_caught_to_reuse(self):
        self.assertTrue(self.owner._uncertain)
        self.assertIsNone(self.owner._scope)
        before = self.counts()
        with self.assertRaises(TransactionError), self.owner.transaction():
            self.fail("Uncertain owner admitted a later transaction")
        self.assertEqual(self.counts(), before)
        self.assertFalse(self.owner.retire())
        self.assertEqual(self.counts(), before)

    def test_settled_retirement_preserves_commit_and_stops_all_new_boundaries(self):
        with self.owner.transaction() as scope:
            pass
        before = self.counts()
        self.assertEqual(scope.outcome, "committed")
        self.assertTrue(self.owner.retire())
        self.assertFalse(self.owner.retire())
        self.assertTrue(self.owner.observations._disabled)
        self.assertEqual(scope.outcome, "committed")
        for boundary in (
            self.owner.transaction,
            self.owner.read_snapshot,
            self.owner.observed_read_snapshot,
            self.owner.coherent_read,
            self.owner.savepoint,
        ):
            with (
                self.subTest(boundary=boundary.__name__),
                self.assertRaises(TransactionScopeError),
                boundary(),
            ):
                self.fail("Retired logical owner admitted native work")
        self.assertEqual(self.counts(), before)

    def test_confirmed_rollback_receipt_is_preserved_but_cannot_be_reused(self):
        body = ValueError("Synthetic body failure")
        with self.assertRaises(ValueError) as raised, self.owner.transaction() as scope:
            raise body
        self.assertIs(raised.exception, body)
        self.assertEqual(scope.outcome, "rolled_back")
        self.owner.require_rolled_back(scope)
        before = self.counts()
        self.assertTrue(self.owner.retire())
        with self.assertRaises(TransactionScopeError):
            self.owner.require_rolled_back(scope)
        self.assertEqual(scope.outcome, "rolled_back")
        self.assertEqual(self.counts(), before)

    def test_lost_commit_acknowledgement_remains_unknown_after_native_idle(self):
        self.failure = "COMMIT TRANSACTION"
        with (
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            pass
        self.assertEqual(scope.outcome, "unknown")
        self.assertEqual(self.native["nesting"], 0)
        self.assert_uncertain_cannot_be_caught_to_reuse()
        self.assertEqual(scope.outcome, "unknown")

    def test_commit_acknowledgement_with_live_transaction_is_not_clean(self):
        self.commit_leaves_transaction = True
        with (
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            pass
        self.assertEqual(scope.outcome, "unknown")
        self.assert_uncertain_cannot_be_caught_to_reuse()

    def test_lost_writer_rollback_acknowledgement_remains_unknown_after_native_idle(self):
        self.failure = "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION"
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            raise ValueError("Synthetic body failure")
        self.assertEqual(scope.outcome, "unknown")
        self.assertEqual(self.native["nesting"], 0)
        self.assert_uncertain_cannot_be_caught_to_reuse()

    def test_lost_read_rollback_acknowledgement_cannot_be_caught_to_reuse(self):
        self.failure = "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION"
        with self.assertRaises(TransactionRollbackOutcomeUnknownError), self.owner.read_snapshot():
            pass
        self.assertEqual(self.native["nesting"], 0)
        self.assertFalse(self.owner._reading)
        self.assert_uncertain_cannot_be_caught_to_reuse()

    def test_lost_read_begin_acknowledgement_never_grants_cleanup_custody(self):
        self.failure = "BEGIN TRANSACTION"
        with self.assertRaises(OSError), self.owner.read_snapshot():
            self.fail("Unconfirmed BEGIN admitted the read")
        self.assertEqual(self.native["nesting"], 1)
        self.assertNotIn("IF @@TRANCOUNT>0 ROLLBACK TRANSACTION", self.statements)
        self.assertFalse(self.owner._reading)
        self.assertTrue(self.owner._read_retired)
        self.assert_uncertain_cannot_be_caught_to_reuse()

    def test_failed_read_profile_setup_cannot_certify_idle_local_flags(self):
        self.failure = "SET TRANSACTION ISOLATION LEVEL SNAPSHOT"
        with self.assertRaises(OSError), self.owner.read_snapshot():
            self.fail("Unconfirmed session setup admitted the read")
        self.assertEqual(self.native["nesting"], 0)
        self.assertNotIn("BEGIN TRANSACTION", self.statements)
        self.assert_uncertain_cannot_be_caught_to_reuse()

    def test_unsettled_local_lifetimes_are_rejected_without_touching_native_state(self):
        for name in (
            "_scope",
            "_reading",
            "_read_thread",
            "_read_token",
            "_read_exclusion",
            "_read_profile",
            "_storage_phase",
            "_read_acquisition",
            "_closed_writer_lifetime",
            "_uncertain",
            "_read_retired",
        ):
            with self.subTest(name=name):
                owner = self.module.SQLServerUnitOfWork(self.connection)
                setattr(owner, name, object())
                before = self.counts()
                self.assertFalse(owner.retire())
                self.assertFalse(owner.retire())
                with self.assertRaises(TransactionScopeError), owner.transaction():
                    self.fail("Unsettled retired owner admitted native work")
                self.assertEqual(self.counts(), before)

    def test_returned_owner_cannot_touch_a_transport_reused_by_another_uow(self):
        self.assertTrue(self.owner.retire())
        fresh = self.module.SQLServerUnitOfWork(self.connection)
        with fresh.transaction() as scope:
            before = self.counts()
            operations = (
                self.owner._native_step,
                self.owner._native_read_state,
                self.owner._validate_deferred_references,
                lambda: self.owner._acquire_writer_gate(nonblocking=False),
                lambda: self.owner._rollback(require_active=False),
                lambda: self.owner.require_readable(self.connection),
                lambda: self.owner.require_writable(self.connection),
            )
            for operation in operations:
                with self.assertRaises(TransactionScopeError):
                    operation()
            self.assertEqual(self.counts(), before)
        self.assertEqual(scope.outcome, "committed")
        self.assertTrue(fresh.retire())

    def test_retirement_inside_live_writer_never_runs_late_cleanup_on_returned_transport(self):
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            self.assertFalse(self.owner.retire())
            before = self.counts()
        self.assertEqual(self.counts(), before)
        self.assertEqual(scope.outcome, "unknown")

    def test_retirement_inside_live_read_never_runs_late_cleanup_on_returned_transport(self):
        with self.assertRaises(TransactionRollbackOutcomeUnknownError), self.owner.read_snapshot():
            self.assertFalse(self.owner.retire())
            before = self.counts()
        self.assertEqual(self.counts(), before)
        self.assertFalse(self.owner.retire())
