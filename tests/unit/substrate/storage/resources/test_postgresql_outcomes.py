"""PostgreSQL outcome/lifetime control flow with explicit synthetic native facts.

These checks do not establish native SQL, cleanup, or transport conformance.
"""

import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)


@unittest.skipUnless(importlib.util.find_spec("psycopg"), "requires the optional PostgreSQL driver")
class PostgreSQLOutcomeLifetimeTests(unittest.TestCase):
    def setUp(self):
        from psycopg.pq import TransactionStatus

        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        self.status = TransactionStatus
        self.connection = SimpleNamespace(
            info=SimpleNamespace(transaction_status=TransactionStatus.IDLE),
            closed=False,
            execute=self.execute,
        )
        self.commit_message = "COMMIT"
        self.commit_status = self.rollback_status = TransactionStatus.IDLE
        self.commit_error = self.rollback_error = None
        self.statements = []
        self.owner = PostgreSQLUnitOfWork(self.connection)
        # Native witness algorithms have separate adapter tests. This fixture
        # supplies their successful result to isolate durable-outcome handling.
        self.enterContext(patch.object(self.owner, "_verify_writer_exit"))
        self.enterContext(patch.object(self.owner, "_restore_writer_for_rollback"))

    def execute(self, statement, *, prepare=None):
        self.statements.append(statement)
        if statement.startswith("BEGIN "):
            self.connection.info.transaction_status = self.status.INTRANS
            return SimpleNamespace(
                nextset=lambda: True,
                fetchone=lambda: {"writer_statement_budget": "6s"},
                close=lambda: None,
            )
        elif statement.startswith("SELECT pg_try_advisory"):
            return SimpleNamespace(fetchone=lambda: {"admitted": True})
        elif statement.startswith("SELECT singleton"):
            return SimpleNamespace(fetchone=lambda: {"singleton": 1, "transaction_id": "7"})
        elif statement.startswith("SAVEPOINT "):
            pass
        elif statement == "COMMIT":
            self.connection.info.transaction_status = self.commit_status
            if self.commit_error is not None:
                raise self.commit_error
            return SimpleNamespace(statusmessage=self.commit_message)
        elif statement == "ROLLBACK":
            self.connection.info.transaction_status = self.rollback_status
            if self.rollback_error is not None:
                raise self.rollback_error
            return SimpleNamespace(statusmessage="ROLLBACK")
        else:
            raise AssertionError("Unexpected synthetic native command")
        return SimpleNamespace(statusmessage="OK")

    def assert_uncertainty_survives_caller_catch(self):
        self.assertIsNone(self.owner._scope)
        statements = tuple(self.statements)
        with self.assertRaises(TransactionRollbackOutcomeUnknownError), self.owner.transaction():
            self.fail("Uncertain owner was reused")
        self.assertEqual(tuple(self.statements), statements)
        self.assertFalse(self.owner.retire())

    def test_lost_commit_acknowledgement_latches_uncertainty_even_after_native_idle(self):
        self.commit_error = OSError("Synthetic lost acknowledgement")
        with (
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            pass
        self.assertEqual(scope.outcome, "unknown")
        self.assertEqual(self.connection.info.transaction_status, self.status.IDLE)
        self.assert_uncertainty_survives_caller_catch()

    def test_unexpected_commit_reply_cannot_be_caught_to_reuse_idle_owner(self):
        self.commit_message = "UNEXPECTED"
        with (
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            pass
        self.assertEqual(scope.outcome, "unknown")
        self.assert_uncertainty_survives_caller_catch()

    def test_commit_acknowledgement_with_active_native_transaction_is_not_clean(self):
        self.commit_status = self.status.INTRANS
        with (
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            pass
        self.assertEqual(scope.outcome, "unknown")
        self.assert_uncertainty_survives_caller_catch()

    def test_transaction_ended_before_commit_latches_uncertainty(self):
        with (
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            self.connection.info.transaction_status = self.status.IDLE
        self.assertEqual(scope.outcome, "unknown")
        self.assertNotIn("COMMIT", self.statements)
        self.assert_uncertainty_survives_caller_catch()

    def test_lost_rollback_acknowledgement_latches_uncertainty_even_after_native_idle(self):
        self.rollback_error = OSError("Synthetic lost acknowledgement")
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            raise ValueError("Synthetic body failure")
        self.assertEqual(scope.outcome, "unknown")
        self.assertEqual(self.connection.info.transaction_status, self.status.IDLE)
        self.assert_uncertainty_survives_caller_catch()

    def test_failed_commit_and_unconfirmed_rollback_cannot_be_caught_to_reuse_owner(self):
        self.commit_status = self.status.INTRANS
        self.commit_error = OSError("Synthetic commit failure")
        self.rollback_error = OSError("Synthetic rollback failure")
        with (
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            self.owner.transaction() as scope,
        ):
            pass
        self.assertEqual(scope.outcome, "unknown")
        self.assert_uncertainty_survives_caller_catch()

    def test_confirmed_rollback_after_failed_commit_preserves_original_failure(self):
        self.commit_status = self.status.INTRANS
        self.commit_error = OSError("Synthetic commit failure")
        with self.assertRaises(OSError) as raised, self.owner.transaction() as scope:
            pass
        self.assertIs(raised.exception, self.commit_error)
        self.assertEqual(scope.outcome, "rolled_back")
        self.assertTrue(self.owner.retire())

    def test_retiring_settled_owner_preserves_acknowledged_commit_and_issues_no_sql(self):
        with self.owner.transaction() as scope:
            pass
        previous = tuple(self.statements)
        self.assertEqual(scope.outcome, "committed")
        self.assertTrue(self.owner.retire())
        self.assertFalse(self.owner.retire())
        self.assertEqual(scope.outcome, "committed")
        self.assertEqual(tuple(self.statements), previous)
        with self.assertRaises(TransactionScopeError), self.owner.transaction():
            self.fail("Retired owner started a transaction")
        with self.assertRaises(TransactionScopeError), self.owner.observed_snapshot():
            self.fail("Retired owner started an observation")
        self.assertEqual(tuple(self.statements), previous)

    def test_retirement_rejects_each_unsettled_local_lifetime_and_always_retires(self):
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        for name in ("_scope", "_read_token", "_storage_phase", "_read_acquisition", "_uncertain"):
            with self.subTest(name=name):
                owner = PostgreSQLUnitOfWork(self.connection)
                setattr(owner, name, object())
                previous = tuple(self.statements)
                self.assertFalse(owner.retire())
                self.assertTrue(owner._observation_retired)
                self.assertFalse(owner.retire())
                with self.assertRaises(TransactionScopeError), owner.transaction():
                    self.fail("Retired owner started a transaction")
                self.assertEqual(tuple(self.statements), previous)

    def test_retirement_fences_old_rollback_scope_without_rewriting_it(self):
        with self.assertRaises(ValueError), self.owner.transaction() as scope:
            raise ValueError("Synthetic body failure")
        self.assertEqual(scope.outcome, "rolled_back")
        self.owner.require_rolled_back(scope)
        self.assertTrue(self.owner.retire())
        with self.assertRaises(TransactionScopeError):
            self.owner.require_rolled_back(scope)
        self.assertEqual(scope.outcome, "rolled_back")

    def test_caught_read_rollback_uncertainty_retires_owning_uow(self):
        from branespace.data_layer.postgresql.transactions.unit_of_work import (
            postgresql_read_snapshot,
        )

        self.rollback_error = OSError("Synthetic read rollback acknowledgement lost")
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            postgresql_read_snapshot(self.connection, transactions=self.owner),
        ):
            pass
        self.assertEqual(self.connection.info.transaction_status, self.status.IDLE)
        previous = tuple(self.statements)
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            postgresql_read_snapshot(self.connection, transactions=self.owner),
        ):
            self.fail("Uncertain read owner was reused")
        self.assertEqual(tuple(self.statements), previous)
        self.assert_uncertainty_survives_caller_catch()

    def test_closed_acquisition_snapshot_keeps_rollback_uncertainty_on_its_owner(self):
        from branespace.data_layer.common.transactions.phase import fixed_read_boundary

        session = SimpleNamespace(_connection=self.connection, transactions=self.owner)
        self.rollback_error = OSError("Synthetic read rollback acknowledgement lost")
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            fixed_read_boundary(session, "postgresql"),
        ):
            pass
        self.assert_uncertainty_survives_caller_catch()

    def test_read_snapshot_rejects_retired_or_foreign_owner_before_begin(self):
        from branespace.data_layer.postgresql.transactions.unit_of_work import (
            PostgreSQLUnitOfWork,
            postgresql_read_snapshot,
        )

        self.owner.retire()
        foreign = PostgreSQLUnitOfWork(SimpleNamespace())
        for owner in (self.owner, foreign):
            with (
                self.subTest(owner=owner),
                self.assertRaises(TransactionScopeError),
                postgresql_read_snapshot(self.connection, transactions=owner),
            ):
                self.fail("Unavailable owner began a read")
        self.assertEqual(self.statements, [])

    def test_confirmed_read_rollback_leaves_owner_eligible_for_local_retirement(self):
        from branespace.data_layer.postgresql.transactions.unit_of_work import (
            postgresql_read_snapshot,
        )

        with postgresql_read_snapshot(self.connection, transactions=self.owner):
            pass
        self.assertTrue(self.owner.retire())
