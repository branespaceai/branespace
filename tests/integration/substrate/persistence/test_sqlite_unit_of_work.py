from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing
from threading import Thread

from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import RuntimeValidationError
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
)


class SQLiteUnitOfWorkTests(unittest.TestCase):
    def test_transaction_yields_scope_active_only_inside_context(self) -> None:
        with closing(sqlite3.connect(":memory:")) as connection:
            transactions = SQLiteUnitOfWork(connection)

            with transactions.transaction() as scope:
                transactions.require_active(scope)
                self.assertTrue(connection.in_transaction)
                with self.assertRaisesRegex(TransactionScopeError, "confirmed rollback"):
                    transactions.require_rolled_back(scope)

            self.assertFalse(connection.in_transaction)
            with self.assertRaisesRegex(TransactionScopeError, "no longer active"):
                transactions.require_active(scope)
            with self.assertRaisesRegex(TransactionScopeError, "confirmed rollback"):
                transactions.require_rolled_back(scope)

    def test_require_active_rejects_missing_scope(self) -> None:
        with closing(sqlite3.connect(":memory:")) as connection:
            transactions = SQLiteUnitOfWork(connection)

            with self.assertRaisesRegex(TransactionScopeError, "scope is required"):
                transactions.require_active(None)

    def test_require_active_rejects_foreign_scope(self) -> None:
        with closing(sqlite3.connect(":memory:")) as connection:
            transactions = SQLiteUnitOfWork(connection)

            with self.assertRaisesRegex(TransactionScopeError, "foreign"):
                transactions.require_active(TransactionScope())

    def test_require_active_rejects_scope_from_another_manager_on_same_connection(
        self,
    ) -> None:
        with closing(sqlite3.connect(":memory:")) as connection:
            owner = SQLiteUnitOfWork(connection)
            other = SQLiteUnitOfWork(connection)

            with (
                owner.transaction() as scope,
                self.assertRaisesRegex(TransactionScopeError, "does not belong"),
            ):
                other.require_active(scope)

    def test_require_active_rejects_scope_bound_to_another_connection(self) -> None:
        with (
            closing(sqlite3.connect(":memory:")) as owner_connection,
            closing(sqlite3.connect(":memory:")) as other_connection,
        ):
            owner = SQLiteUnitOfWork(owner_connection)
            other = SQLiteUnitOfWork(other_connection)

            with (
                owner.transaction() as scope,
                self.assertRaisesRegex(TransactionScopeError, "does not belong"),
            ):
                other.require_active(scope)

    def test_require_active_rejects_cross_thread_use(self) -> None:
        with closing(sqlite3.connect(":memory:")) as connection:
            transactions = SQLiteUnitOfWork(connection)
            errors: list[BaseException] = []

            with transactions.transaction() as scope:

                def validate_from_other_thread() -> None:
                    try:
                        transactions.require_active(scope)
                    except BaseException as exc:
                        errors.append(exc)

                thread = Thread(target=validate_from_other_thread)
                thread.start()
                thread.join()

                transactions.require_active(scope)

            self.assertEqual(len(errors), 1)
            self.assertIsInstance(errors[0], TransactionScopeError)
            self.assertIn("another thread", str(errors[0]))

    def test_require_active_rejects_scope_after_underlying_transaction_ends(self) -> None:
        with closing(sqlite3.connect(":memory:")) as connection:
            transactions = SQLiteUnitOfWork(connection)

            with (
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                transactions.transaction() as scope,
            ):
                connection.execute("ROLLBACK")
                with self.assertRaisesRegex(TransactionScopeError, "no active SQLite"):
                    transactions.require_active(scope)

    def test_body_failure_rolls_back_and_preserves_original_exception(self) -> None:
        with closing(sqlite3.connect(":memory:")) as connection:
            connection.execute("CREATE TABLE records (value TEXT NOT NULL)")
            transactions = SQLiteUnitOfWork(connection)
            body_fault = RuntimeValidationError("body failed.")

            with (
                self.assertRaises(RuntimeValidationError) as raised,
                transactions.transaction() as scope,
            ):
                transactions.require_active(scope)
                connection.execute("INSERT INTO records (value) VALUES ('transient')")
                raise body_fault

            self.assertIs(raised.exception, body_fault)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM records").fetchone()[0], 0)
            self.assertFalse(connection.in_transaction)
            with self.assertRaises(TransactionScopeError):
                transactions.require_active(scope)
            transactions.require_rolled_back(scope)

    def test_insert_or_rollback_cannot_supply_manager_verified_rollback_proof(self) -> None:
        with closing(sqlite3.connect(":memory:")) as connection:
            connection.execute("CREATE TABLE records (value TEXT UNIQUE NOT NULL)")
            transactions = SQLiteUnitOfWork(connection)

            with (
                self.assertRaises(TransactionRollbackOutcomeUnknownError) as raised,
                transactions.transaction() as scope,
            ):
                transactions.require_active(scope)
                connection.execute("INSERT INTO records (value) VALUES ('duplicate')")
                connection.execute("INSERT OR ROLLBACK INTO records (value) VALUES ('duplicate')")

            self.assertIsInstance(raised.exception.__cause__, sqlite3.IntegrityError)
            self.assertFalse(connection.in_transaction)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM records").fetchone()[0], 0)
            with self.assertRaisesRegex(TransactionScopeError, "confirmed rollback"):
                transactions.require_rolled_back(scope)

    def test_inner_commit_followed_by_body_failure_is_never_reported_as_rollback(self) -> None:
        with closing(sqlite3.connect(":memory:")) as connection:
            connection.execute("CREATE TABLE records (value TEXT NOT NULL)")
            transactions = SQLiteUnitOfWork(connection)
            body_fault = RuntimeValidationError("body failed after inner commit.")

            with (
                self.assertRaises(TransactionRollbackOutcomeUnknownError) as raised,
                transactions.transaction() as scope,
            ):
                connection.execute("INSERT INTO records (value) VALUES ('committed')")
                connection.execute("COMMIT")
                raise body_fault

            self.assertIs(raised.exception.__cause__, body_fault)
            self.assertEqual(
                connection.execute("SELECT value FROM records").fetchone()[0], "committed"
            )
            with self.assertRaisesRegex(TransactionScopeError, "confirmed rollback"):
                transactions.require_rolled_back(scope)

    def test_deferred_foreign_key_commit_failure_rolls_back_and_preserves_error(self) -> None:
        with closing(sqlite3.connect(":memory:")) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("CREATE TABLE parents (id INTEGER PRIMARY KEY)")
            connection.execute(
                """
                CREATE TABLE children (
                    parent_id INTEGER NOT NULL,
                    FOREIGN KEY (parent_id) REFERENCES parents(id)
                        DEFERRABLE INITIALLY DEFERRED
                )
                """
            )
            transactions = SQLiteUnitOfWork(connection)

            with (
                self.assertRaises(sqlite3.IntegrityError) as raised,
                transactions.transaction() as scope,
            ):
                transactions.require_active(scope)
                connection.execute("INSERT INTO children (parent_id) VALUES (404)")

            self.assertNotIsInstance(raised.exception, TransactionOutcomeUnknownError)
            self.assertFalse(connection.in_transaction)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM children").fetchone()[0], 0)
            transactions.require_rolled_back(scope)

    def test_begin_failure_is_not_reported_as_commit_uncertainty(self) -> None:
        connection = BeginFailingConnection()

        with (
            self.assertRaisesRegex(sqlite3.OperationalError, "begin failed"),
            SQLiteUnitOfWork(connection).transaction(),  # type: ignore[arg-type]
        ):
            self.fail("transaction body must not run")

        self.assertEqual(connection.calls, ["BEGIN IMMEDIATE"])

    def test_nested_transaction_is_rejected_before_begin_dispatch(self) -> None:
        with closing(sqlite3.connect(":memory:")) as connection:
            transactions = SQLiteUnitOfWork(connection)

            with (
                transactions.transaction(),
                self.assertRaisesRegex(TransactionError, "nested"),
                transactions.transaction(),
            ):
                self.fail("nested transaction body must not run")

    def test_commit_acknowledgement_loss_is_typed_and_never_rolled_back(self) -> None:
        connection = CommitAcknowledgementLostConnection()
        transactions = SQLiteUnitOfWork(connection)  # type: ignore[arg-type]

        with (
            self.assertRaises(TransactionCommitOutcomeUnknownError) as raised,
            transactions.transaction() as scope,
        ):
            transactions.require_active(scope)

        self.assertIsInstance(raised.exception.__cause__, sqlite3.OperationalError)
        self.assertIsInstance(raised.exception, TransactionOutcomeUnknownError)
        self.assertEqual(connection.calls, ["BEGIN IMMEDIATE", "COMMIT"])
        self.assertFalse(connection.in_transaction)
        with self.assertRaises(TransactionScopeError):
            transactions.require_active(scope)
        with self.assertRaisesRegex(TransactionScopeError, "confirmed rollback"):
            transactions.require_rolled_back(scope)

    def test_rollback_acknowledgement_loss_is_typed_outcome_uncertainty(self) -> None:
        connection = RollbackAcknowledgementLostConnection()
        transactions = SQLiteUnitOfWork(connection)  # type: ignore[arg-type]

        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError) as raised,
            transactions.transaction() as scope,
        ):
            transactions.require_active(scope)
            raise RuntimeValidationError("body failed.")

        rollback_failure = raised.exception.__cause__
        self.assertIsInstance(raised.exception, TransactionOutcomeUnknownError)
        self.assertIsInstance(rollback_failure, sqlite3.OperationalError)
        self.assertIsInstance(rollback_failure.__context__, RuntimeValidationError)
        self.assertEqual(connection.calls, ["BEGIN IMMEDIATE", "ROLLBACK"])
        self.assertFalse(connection.in_transaction)
        with self.assertRaises(TransactionScopeError):
            transactions.require_active(scope)
        with self.assertRaisesRegex(TransactionScopeError, "confirmed rollback"):
            transactions.require_rolled_back(scope)


class BeginFailingConnection:
    def __init__(self) -> None:
        self.in_transaction = False
        self.calls: list[str] = []

    def execute(self, statement: str) -> None:
        self.calls.append(statement)
        raise sqlite3.OperationalError("begin failed")


class CommitAcknowledgementLostConnection:
    def __init__(self) -> None:
        self.in_transaction = False
        self.calls: list[str] = []

    def execute(self, statement: str) -> None:
        self.calls.append(statement)
        if statement == "BEGIN IMMEDIATE":
            self.in_transaction = True
            return
        if statement == "COMMIT":
            self.in_transaction = False
            raise sqlite3.OperationalError("commit acknowledgement lost")
        if statement == "ROLLBACK":
            raise AssertionError("uncertain commit must not be rolled back")
        raise AssertionError(f"unexpected statement: {statement}")


class RollbackAcknowledgementLostConnection:
    def __init__(self) -> None:
        self.in_transaction = False
        self.calls: list[str] = []

    def execute(self, statement: str) -> None:
        self.calls.append(statement)
        if statement == "BEGIN IMMEDIATE":
            self.in_transaction = True
            return
        if statement == "ROLLBACK":
            self.in_transaction = False
            raise sqlite3.OperationalError("rollback acknowledgement lost")
        if statement == "COMMIT":
            raise AssertionError("body failure must not be committed")
        raise AssertionError(f"unexpected statement: {statement}")


if __name__ == "__main__":
    unittest.main()
