"""Real PostgreSQL read ownership, transaction replacement and local DML evidence."""

import os
import unittest
from pathlib import Path
from uuid import uuid4

from branespace.kernel.ports.substrate.transactions import TransactionScopeError


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly supplied disposable PostgreSQL",
)
class PostgreSQLReadObservationTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from psycopg.rows import dict_row

        from branespace.data_layer.postgresql.transactions.unit_of_work import (
            PostgreSQLUnitOfWork,
            postgresql_read_snapshot,
        )

        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if "=" in line
        )
        self.connection = psycopg.connect(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            dbname=settings["POSTGRES_DB"],
            user=settings["POSTGRES_USER"],
            password=settings["POSTGRES_PASSWORD"],
            autocommit=True,
            row_factory=dict_row,
        )
        self.addCleanup(self.connection.close)
        self.namespace = "read_observation_" + uuid4().hex
        self.connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.namespace)))
        self.addCleanup(self.cleanup_schema)
        self.connection.execute(
            sql.SQL("SET search_path TO {},pg_catalog").format(sql.Identifier(self.namespace))
        )
        self.connection.execute("CREATE TABLE evidence(id integer PRIMARY KEY,value integer)")
        self.connection.execute("INSERT INTO evidence VALUES(1,1)")
        self.connection.execute("CREATE TABLE core_write_serialization(singleton integer)")
        self.connection.execute("INSERT INTO core_write_serialization VALUES(1)")
        self.manager_type, self.snapshot = PostgreSQLUnitOfWork, postgresql_read_snapshot

    def cleanup_schema(self):
        from psycopg import sql

        self.connection.execute("ROLLBACK")
        self.connection.execute(
            sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.namespace))
        )

    def test_entry_freezes_readonly_before_acquisition_and_denies_dml_and_ddl(self):
        from psycopg.errors import ActiveSqlTransaction, ReadOnlySqlTransaction

        manager, connection = self.manager_type(self.connection), self.connection
        with self.snapshot(connection), manager.observed_snapshot():
            witness = manager._observation_witness()
            for statement, error in (
                ("SET TRANSACTION READ WRITE", ActiveSqlTransaction),
                ("SET LOCAL transaction_read_only=off", ActiveSqlTransaction),
                ("UPDATE evidence SET value=2 WHERE id=1", ReadOnlySqlTransaction),
                ("CREATE TABLE forbidden(id integer)", ReadOnlySqlTransaction),
            ):
                with self.subTest(statement=statement):
                    connection.execute("SAVEPOINT denied_change")
                    with self.assertRaises(error):
                        connection.execute(statement)
                    connection.execute("ROLLBACK TO SAVEPOINT denied_change")
                    connection.execute("RELEASE SAVEPOINT denied_change")
                    self.assertIs(manager._observation_witness(), witness)
            self.assertEqual(
                connection.execute("SELECT value FROM evidence").fetchone()["value"], 1
            )

    def test_replacement_transaction_retires_read_owner_even_after_savepoint_rollback(self):
        connection = self.connection
        for mode in ("READ WRITE", "ISOLATION LEVEL REPEATABLE READ READ ONLY"):
            with self.subTest(mode=mode):
                manager = self.manager_type(connection)
                with (
                    self.snapshot(connection),
                    self.assertRaises(TransactionScopeError),
                    manager.observed_snapshot(),
                ):
                    manager._observation_witness()
                    connection.execute("COMMIT")
                    connection.execute("BEGIN " + mode)
                    if mode == "READ WRITE":
                        connection.execute("SAVEPOINT hidden_write")
                        connection.execute("UPDATE evidence SET value=2 WHERE id=1")
                        connection.execute("ROLLBACK TO SAVEPOINT hidden_write")
                    for _ in range(2):
                        with self.assertRaises(TransactionScopeError):
                            manager._observation_witness()
                # A later native transaction cannot revive this retired manager.
                with (
                    self.snapshot(connection),
                    self.assertRaises(TransactionScopeError),
                    manager.observed_snapshot(),
                ):
                    self.fail("A replaced read owner was reused.")
                with self.assertRaises(TransactionScopeError), manager.transaction():
                    self.fail("A retired read owner entered a writer.")
                self.assertEqual(
                    connection.execute("SELECT value FROM evidence").fetchone()["value"], 1
                )

    def test_temporary_dml_cannot_hide_behind_readonly_or_savepoint_rollback(self):
        connection = self.connection
        connection.execute("CREATE TEMP TABLE private_scratch(value integer)")
        connection.execute("INSERT INTO private_scratch VALUES(1)")
        manager = self.manager_type(connection)
        with (
            self.snapshot(connection),
            self.assertRaises(TransactionScopeError),
            manager.observed_snapshot(),
        ):
            manager._observation_witness()
            connection.execute("SAVEPOINT hidden_write")
            connection.execute("UPDATE private_scratch SET value=2")
            connection.execute("ROLLBACK TO SAVEPOINT hidden_write")
            with self.assertRaises(TransactionScopeError):
                manager._observation_witness()
        self.assertEqual(
            connection.execute("SELECT value FROM private_scratch").fetchone()["value"], 1
        )

    def test_context_exit_checks_replacement_without_a_later_reader(self):
        manager, connection = self.manager_type(self.connection), self.connection
        with (
            self.snapshot(connection),
            self.assertRaises(TransactionScopeError),
            manager.observed_snapshot(),
        ):
            connection.execute("COMMIT")
            connection.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")

    def test_pristine_writer_cannot_reuse_observations_after_empty_transaction_replacement(self):
        import psycopg
        from psycopg import sql
        from psycopg.rows import dict_row

        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        connection, role = self.connection, "read_observation_role_" + uuid4().hex
        connection.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(role)))
        try:
            connection.execute(
                sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                    sql.Identifier(self.namespace), sql.Identifier(role)
                )
            )
            connection.execute(
                sql.SQL("GRANT SELECT,UPDATE ON ALL TABLES IN SCHEMA {} TO {}").format(
                    sql.Identifier(self.namespace), sql.Identifier(role)
                )
            )
            # Setup DDL has native catalog-write counters on its backend. The
            # runtime participant opens separately after infrastructure setup.
            with psycopg.connect(
                connection.info.dsn,
                password=connection.info.password,
                autocommit=True,
                row_factory=dict_row,
            ) as runtime:
                runtime.execute(
                    sql.SQL("SET search_path TO {},pg_catalog").format(
                        sql.Identifier(self.namespace)
                    )
                )
                runtime.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
                manager = self.manager_type(runtime)
                with (
                    self.assertRaises(TransactionRollbackOutcomeUnknownError),
                    manager.transaction() as scope,
                ):
                    self.assertIs(manager._observation_witness(), scope)
                    runtime.execute("COMMIT")
                    runtime.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
                    manager._observation_witness()
                self.assertEqual(scope.outcome, "unknown")
                with self.assertRaises(TransactionScopeError):
                    manager._observation_witness()
                with self.assertRaises(TransactionScopeError), manager.transaction():
                    self.fail("A replaced writer was reused.")
        finally:
            connection.execute("ROLLBACK")
            connection.execute("RESET ROLE")
            connection.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
            connection.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))

    def test_callback_replacement_cannot_claim_committed_owner_writes_rolled_back(self):
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        connection, manager = self.connection, self.manager_type(self.connection)
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            manager.transaction() as scope,
        ):
            connection.execute("UPDATE evidence SET value=2 WHERE id=1")
            checkpoint = manager.phase_checkpoint(scope)
            connection.execute("COMMIT")
            connection.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
            manager.require_phase_unchanged(scope, checkpoint)
        self.assertEqual(scope.outcome, "unknown")
        self.assertEqual(connection.execute("SELECT value FROM evidence").fetchone()["value"], 2)

    def test_same_transaction_callback_savepoint_write_rolls_back_normally(self):
        connection, manager = self.connection, self.manager_type(self.connection)
        with self.assertRaises(TransactionScopeError), manager.transaction() as scope:
            connection.execute("UPDATE evidence SET value=2 WHERE id=1")
            checkpoint = manager.phase_checkpoint(scope)
            connection.execute("SAVEPOINT hidden_write")
            connection.execute("UPDATE evidence SET value=3 WHERE id=1")
            connection.execute("ROLLBACK TO SAVEPOINT hidden_write")
            manager.require_phase_unchanged(scope, checkpoint)
        self.assertEqual(scope.outcome, "rolled_back")
        self.assertEqual(connection.execute("SELECT value FROM evidence").fetchone()["value"], 1)

    def test_replacement_is_detected_on_both_exits_without_a_later_callback(self):
        from psycopg.errors import DivisionByZero

        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        connection = self.connection
        for body_exit in ("return", "python_error", "caught_sql_error"):
            with self.subTest(body_exit=body_exit):
                connection.execute("UPDATE evidence SET value=1")
                manager = self.manager_type(connection)
                with (
                    self.assertRaises(TransactionRollbackOutcomeUnknownError),
                    manager.transaction() as scope,
                ):
                    connection.execute("UPDATE evidence SET value=2")
                    connection.execute("COMMIT")
                    connection.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
                    if body_exit == "python_error":
                        raise RuntimeError("Synthetic body failure after native replacement.")
                    if body_exit == "caught_sql_error":
                        with self.assertRaises(DivisionByZero):
                            connection.execute("SELECT 1/0")
                self.assertEqual(scope.outcome, "unknown")
                self.assertEqual(
                    connection.execute("SELECT value FROM evidence").fetchone()["value"], 2
                )
                with self.assertRaises(TransactionScopeError), manager.transaction():
                    self.fail("The replaced writer owner was reused.")

    def test_original_rollback_does_not_certify_committed_replacement_writes(self):
        from psycopg.errors import DivisionByZero

        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        connection, manager = self.connection, self.manager_type(self.connection)
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            manager.transaction() as scope,
        ):
            connection.execute("UPDATE evidence SET value=2")
            connection.execute("ROLLBACK")
            connection.execute("BEGIN")
            connection.execute("UPDATE evidence SET value=3")
            connection.execute("COMMIT")
            connection.execute("BEGIN")
            with self.assertRaises(DivisionByZero):
                connection.execute("SELECT 1/0")
        self.assertEqual(scope.outcome, "unknown")
        self.assertEqual(connection.execute("SELECT value FROM evidence").fetchone()["value"], 3)

    def test_original_statement_abort_remains_a_confirmed_rollback(self):
        from psycopg.errors import DivisionByZero

        from branespace.kernel.ports.substrate.transactions import TransactionError

        connection = self.connection
        for caught in (False, True):
            with self.subTest(caught=caught):
                manager = self.manager_type(connection)
                with (
                    self.assertRaises(TransactionError if caught else DivisionByZero),
                    manager.transaction() as scope,
                ):
                    connection.execute("UPDATE evidence SET value=2")
                    if caught:
                        with self.assertRaises(DivisionByZero):
                            connection.execute("SELECT 1/0")
                    else:
                        connection.execute("SELECT 1/0")
                self.assertEqual(scope.outcome, "rolled_back")
                self.assertEqual(
                    connection.execute("SELECT value FROM evidence").fetchone()["value"], 1
                )
