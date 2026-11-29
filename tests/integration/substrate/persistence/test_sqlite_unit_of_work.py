from __future__ import annotations

import importlib.util
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.transactions.admission import CurrentStorageObservation
from branespace.data_layer.sqlite.transactions.snapshots import (
    sqlite_observation_phase,
    sqlite_read_snapshot,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.data_layer.sqlite.transactions.write_queue import SQLiteWriterAdmissionTimeout
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.extensions.runtime import RuntimeValidationError
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStoreIdentity
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScope,
    TransactionScopeError,
)


class SQLiteObservationConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:", isolation_level=None, cached_statements=0)
        self.addCleanup(self.connection.close)
        self.connection.execute("CREATE TABLE witness(label TEXT PRIMARY KEY,value INTEGER)")
        self.connection.execute("INSERT INTO witness VALUES('callback',0)")
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.transactions._install_phase_guard()
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        history = CoreHistoryAdmission(identity, identity.history_id)
        self.observation = CurrentStorageObservation(
            history,
            None,
            ProfilePreparationChangeCursor(
                identity.store_id, identity.history_id, 0, None, None, None
            ),
        )
        self.session = SimpleNamespace(
            _connection=self.connection,
            transactions=self.transactions,
            _expected_identity=identity,
            _expected_revision=None,
            _expected_history=history,
            _idle_proof=None,
            _require_read_participants=lambda: None,
        )

    def run_phase(self, confirm, completed, *, defer_unstarted=False):
        with sqlite_observation_phase(
            self.session,
            lambda scope: (self.observation, "validated facts"),
            confirm,
            writer=True,
            defer_unstarted=defer_unstarted,
        ) as (scope, facts):
            self.scope = scope
            self.connection.execute("INSERT INTO witness VALUES('owner',1)")
            self.transactions.accept_phase_owned_writes(scope)
        completed.append(facts)

    def require_confirmation_write_rejected(self, *, rollback):
        completed, calls = [], []

        def confirm(cursor):
            self.assertEqual(cursor, self.observation.cursor)
            calls.append(cursor)
            if rollback:
                self.connection.execute("SAVEPOINT confirmation")
            self.connection.execute("UPDATE witness SET value=9 WHERE label='callback'")
            if rollback:
                self.connection.execute("ROLLBACK TO confirmation")
                self.connection.execute("RELEASE confirmation")
            return self.observation

        with self.assertRaises(TransactionScopeError):
            self.run_phase(confirm, completed)
        self.assertEqual(calls, [self.observation.cursor])
        self.assertEqual(completed, [])
        self.assertEqual(
            self.connection.execute("SELECT * FROM witness").fetchall(), [("callback", 0)]
        )
        self.assertFalse(self.connection.in_transaction)
        self.assertIsNone(self.transactions._storage_phase)
        self.transactions.require_rolled_back(self.scope)

    def test_confirmation_dml_rolls_back_owner_writes_before_release(self):
        self.require_confirmation_write_rejected(rollback=False)

    def test_savepoint_rolled_back_confirmation_dml_still_aborts_phase(self):
        self.require_confirmation_write_rejected(rollback=True)

    def test_writer_queue_timeout_before_begin_is_deferrable(self):
        completed = []
        with (
            patch(
                "branespace.data_layer.sqlite.transactions.unit_of_work.queued_writer",
                side_effect=SQLiteWriterAdmissionTimeout("synthetic queue timeout"),
            ),
            self.assertRaises(TransactionAdmissionBusy),
        ):
            self.run_phase(
                lambda cursor: self.fail("confirmation ran"), completed, defer_unstarted=True
            )
        self.assertEqual(completed, [])
        self.assertFalse(self.connection.in_transaction)
        self.assertIsNone(self.transactions._storage_phase)

    def test_busy_after_admission_cannot_be_classified_as_safe_deferral(self):
        for failure_type in (sqlite3.OperationalError, TransactionAdmissionBusy):
            completed = []

            def confirm(cursor, error_type=failure_type):
                error = error_type("synthetic failure after admission")
                error.sqlite_errorcode = sqlite3.SQLITE_BUSY
                raise error

            expected = (
                TransactionError if failure_type is TransactionAdmissionBusy else failure_type
            )
            with self.subTest(failure_type=failure_type), self.assertRaises(expected) as caught:
                self.run_phase(confirm, completed)
            self.assertIs(type(caught.exception), expected)
            self.assertEqual(completed, [])
            self.assertEqual(
                self.connection.execute("SELECT * FROM witness").fetchall(), [("callback", 0)]
            )
            self.assertFalse(self.connection.in_transaction)
            self.assertIsNone(self.transactions._storage_phase)
            self.transactions.require_rolled_back(self.scope)

    def test_ordinary_writer_does_not_attest_a_timeout_raised_by_begin(self):
        for error_type in (SQLiteWriterAdmissionTimeout, sqlite3.OperationalError):
            error = error_type("BEGIN failed")
            error.sqlite_errorcode = sqlite3.SQLITE_BUSY
            with (
                self.subTest(error_type=error_type),
                patch.object(self.transactions, "_execute_owned_transaction", side_effect=error),
                self.assertRaises(error_type) as caught,
            ):
                self.run_phase(lambda cursor: self.fail("confirmation ran"), [])
            self.assertIs(caught.exception, error)
            self.assertIsNone(getattr(self.transactions, "_unstarted_refusal", None))
            self.assertFalse(self.connection.in_transaction)

    def test_read_only_confirmation_commits_acknowledged_owner_writes(self):
        completed = []

        def confirm(cursor):
            self.assertEqual(cursor, self.observation.cursor)
            self.assertEqual(
                self.connection.execute("SELECT count(*) FROM witness").fetchone()[0], 2
            )
            return self.observation

        self.run_phase(confirm, completed)
        self.assertEqual(completed, ["validated facts"])
        self.assertEqual(
            self.connection.execute("SELECT * FROM witness ORDER BY label").fetchall(),
            [("callback", 0), ("owner", 1)],
        )
        self.assertFalse(self.connection.in_transaction)

    def test_initial_read_proof_refuses_callback_dml_including_savepoint_rollback(self):
        from branespace.data_layer.common.transactions.observations import (
            observe_closed_prompt_reads,
        )

        for rollback in (False, True):
            reached_proof = []

            def acquire(scope, rollback=rollback, reached_proof=reached_proof):
                self.assertIsNone(scope)
                self.assertIsNotNone(self.transactions._read_acquisition)
                if rollback:
                    self.connection.execute("SAVEPOINT callback")
                self.connection.execute("UPDATE witness SET value=9 WHERE label='callback'")
                if rollback:
                    self.connection.execute("ROLLBACK TO callback")
                reached_proof.append(True)
                observe_closed_prompt_reads(
                    self.session,
                    dialect="sqlite",
                    observation=self.observation,
                    clock=0,
                    dependency="authorization",
                )
                return self.observation, "must not escape"

            with (
                self.subTest(rollback=rollback),
                self.assertRaises(TransactionScopeError),
                sqlite_observation_phase(self.session, acquire, None),
            ):
                self.fail("Callback mutation released an acquisition.")
            self.assertEqual(reached_proof, [True])
            self.assertIsNone(self.transactions._read_acquisition)
            self.assertEqual(self.connection.execute("SELECT value FROM witness").fetchone()[0], 0)


class SQLiteTransactionIdentityTests(unittest.TestCase):
    def test_generic_snapshot_replacement_reads_fresh_and_preserves_caller_callbacks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "identity.sqlite3"
            with (
                closing(sqlite3.connect(path, isolation_level=None)) as reader,
                closing(sqlite3.connect(path, isolation_level=None)) as writer,
            ):
                writer.execute("CREATE TABLE witness(value INTEGER)")
                writer.execute("INSERT INTO witness VALUES(1)")
                authorizations, traces, reads = [], [], []

                def authorize(action, *arguments):
                    authorizations.append(action)
                    return (
                        sqlite3.SQLITE_DENY
                        if action == sqlite3.SQLITE_DROP_TABLE
                        else sqlite3.SQLITE_OK
                    )

                reader.set_authorizer(authorize)
                reader.set_trace_callback(traces.append)
                transactions = SQLiteUnitOfWork(reader)

                def read():
                    reads.append(1)
                    return reader.execute("SELECT value FROM witness").fetchone()[0]

                with sqlite_read_snapshot(reader), transactions.observed_snapshot():
                    self.assertIsNone(transactions._observation_witness())
                    self.assertEqual(transactions.observations.read("value", read), 1)
                    reader.execute("COMMIT")
                    writer.execute("UPDATE witness SET value=2")
                    reader.execute("BEGIN")
                    self.assertEqual(transactions.observations.read("value", read), 2)
                    self.assertFalse(transactions.observations._values)
                with self.assertRaises(sqlite3.DatabaseError):
                    reader.execute("DROP TABLE witness")
                self.assertEqual(len(reads), 2)
                self.assertIn(sqlite3.SQLITE_DROP_TABLE, authorizations)
                self.assertIn("COMMIT", traces)

    def test_phase_openers_deny_repeated_raw_and_method_transaction_replacement(self):
        from branespace.data_layer.sqlite.database.manager import SQLiteDatabaseSessionFactory

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "identity.sqlite3"
            with closing(sqlite3.connect(path)) as setup:
                setup.execute("CREATE TABLE witness(value INTEGER)")
            for readonly in (False, True):
                with self.subTest(readonly=readonly):
                    factory = SQLiteDatabaseSessionFactory(path, statement_cache=False)
                    opener = factory.readonly() if readonly else factory.existing()
                    with opener as connection:
                        transactions = SQLiteUnitOfWork(connection)
                        transactions._install_phase_guard()
                        previous = None
                        # Reuse the exact SQL over sequential phases: a cached
                        # owner BEGIN/COMMIT/ROLLBACK must never bypass the gate.
                        for _ in range(2):
                            boundary = (
                                sqlite_read_snapshot(connection, transactions=transactions)
                                if readonly
                                else transactions.transaction()
                            )
                            with boundary:
                                token = transactions.mutation_witness()
                                self.assertIsNotNone(token)
                                self.assertNotEqual(previous, token)
                                previous = token
                                attempts = (
                                    lambda: connection.execute("COMMIT"),
                                    lambda: connection.execute("END"),
                                    lambda: connection.execute("ROLLBACK"),
                                    lambda: connection.execute("BEGIN"),
                                    connection.commit,
                                    connection.rollback,
                                    lambda: connection.executescript("SELECT 1;"),
                                )
                                for attempt in attempts:
                                    before = transactions.mutation_witness()
                                    with self.assertRaises(sqlite3.DatabaseError):
                                        attempt()
                                    self.assertTrue(connection.in_transaction)
                                    self.assertNotEqual(before, transactions.mutation_witness())
                                self.assertEqual(
                                    connection.execute("SELECT count(*) FROM witness").fetchone()[
                                        0
                                    ],
                                    0,
                                )
                            self.assertFalse(connection.in_transaction)
                            self.assertIsNone(transactions.mutation_witness())

    def test_owner_permit_is_consumed_before_existing_trace_callback_runs(self):
        with closing(
            sqlite3.connect(":memory:", isolation_level=None, cached_statements=0)
        ) as connection:
            transactions = SQLiteUnitOfWork(connection)
            transactions._install_phase_guard()
            attempts, traces = [], []

            def trace(statement):
                traces.append(statement)
                if statement == "BEGIN":
                    try:
                        connection.execute("COMMIT")
                    except sqlite3.DatabaseError:
                        attempts.append("denied")
                    else:
                        attempts.append("unexpected commit")

            connection.set_trace_callback(trace)
            with sqlite_read_snapshot(connection, transactions=transactions):
                self.assertTrue(connection.in_transaction)
                self.assertIsNotNone(transactions.mutation_witness())
            self.assertEqual(attempts, ["denied"])
            self.assertIn("ROLLBACK", traces)

    def test_observation_phase_rejects_unowned_connection_before_acquisition(self):
        with closing(sqlite3.connect(":memory:", isolation_level=None)) as connection:
            calls = []
            session = SimpleNamespace(
                _connection=connection, transactions=SQLiteUnitOfWork(connection)
            )
            with (
                self.assertRaises(TransactionScopeError),
                sqlite_observation_phase(
                    session, lambda scope: calls.append("acquire"), lambda cursor: None
                ),
            ):
                self.fail("Unowned connection released phase facts.")
            self.assertEqual(calls, [])


class SQLiteUnitOfWorkTests(unittest.TestCase):
    def test_phase_guard_prevents_raw_and_savepoint_rolled_back_ddl(self):
        with closing(
            sqlite3.connect(":memory:", isolation_level=None, cached_statements=0)
        ) as connection:
            connection.execute("CREATE TABLE witness(value INTEGER)")
            transactions = SQLiteUnitOfWork(connection)
            transactions._install_phase_guard()
            statements = (
                "CREATE TABLE forbidden(value INTEGER)",
                "CREATE TEMP TABLE forbidden(value INTEGER)",
                "DROP TABLE witness",
                "PRAGMA writable_schema=ON",
                "PRAGMA schema_version=90",
                "ATTACH ':memory:' AS other",
            )
            with transactions.transaction() as scope:
                for statement in statements:
                    with self.subTest(statement=statement):
                        checkpoint = transactions.phase_checkpoint(scope)
                        connection.execute("SAVEPOINT callback")
                        with self.assertRaises(sqlite3.DatabaseError):
                            connection.execute(statement)
                        connection.execute("ROLLBACK TO callback")
                        connection.execute("RELEASE callback")
                        with self.assertRaises(TransactionScopeError):
                            transactions.require_phase_unchanged(scope, checkpoint)
            self.assertEqual(connection.execute("SELECT count(*) FROM witness").fetchone()[0], 0)

    def test_phase_guard_detects_raw_dml_without_schema_queries_across_phases(self):
        with closing(
            sqlite3.connect(":memory:", isolation_level=None, cached_statements=0)
        ) as connection:
            connection.execute("CREATE TABLE witness(value INTEGER)")
            connection.execute("INSERT INTO witness VALUES (1)")
            transactions = SQLiteUnitOfWork(connection)
            transactions._install_phase_guard()
            statements = []
            connection.set_trace_callback(statements.append)
            for _ in range(2):
                with transactions.transaction() as scope:
                    for _ in range(10):
                        checkpoint = transactions.phase_checkpoint(scope)
                        transactions.require_phase_unchanged(scope, checkpoint)
                        self.assertTrue(transactions.pristine_writer(scope))
                    connection.execute("SAVEPOINT callback")
                    connection.execute("UPDATE witness SET value=value")
                    connection.execute("ROLLBACK TO callback")
                    connection.execute("RELEASE callback")
                    with self.assertRaises(TransactionScopeError):
                        transactions.require_phase_unchanged(scope, checkpoint)
            self.assertFalse(any("schema_version" in statement.lower() for statement in statements))
            self.assertEqual(connection.execute("SELECT value FROM witness").fetchone()[0], 1)

    def test_phase_guard_restricts_cached_ddl_and_is_never_reset_on_close(self):
        with closing(
            sqlite3.connect(":memory:", isolation_level=None, cached_statements=0)
        ) as connection:
            connection.execute("CREATE TABLE prepared(value INTEGER)")
            connection.execute("DROP TABLE prepared")
            connection.execute("SELECT 1")
            transactions = SQLiteUnitOfWork(connection)
            transactions._install_phase_guard()
            with self.assertRaises(sqlite3.DatabaseError):
                connection.execute("CREATE TABLE prepared(value INTEGER)")
            transactions._close_phase_guard()
            with self.assertRaises(sqlite3.DatabaseError):
                connection.execute("SELECT 1")
            with self.assertRaises(TransactionScopeError):
                transactions._install_phase_guard()

    def test_phase_guard_does_not_replace_stronger_discard_after_uncertain_rollback(self):
        from branespace.data_layer.sqlite.transactions.unit_of_work import (
            discard_after_unconfirmed_rollback,
        )

        with closing(
            sqlite3.connect(":memory:", isolation_level=None, cached_statements=0)
        ) as connection:
            transactions = SQLiteUnitOfWork(connection)
            transactions._install_phase_guard()
            discard_after_unconfirmed_rollback(connection, transactions=transactions)
            transactions._close_phase_guard()
            self.assertTrue(transactions._uncertain)
            self.assertIsNone(transactions.mutation_witness())
            with self.assertRaises(sqlite3.DatabaseError):
                connection.execute("SELECT 1")

    def test_runtime_can_observe_schema_without_mutating_it(self):
        from branespace.data_layer.sqlite.runtime.schema import runtime_authorizer

        with closing(sqlite3.connect(":memory:")) as connection:
            connection.execute("CREATE TABLE witness(value INTEGER)")
            connection.set_authorizer(runtime_authorizer)
            transactions = SQLiteUnitOfWork(connection)
            with transactions.transaction() as scope:
                self.assertTrue(transactions.pristine_writer(scope))
                with self.assertRaises(sqlite3.DatabaseError):
                    connection.execute("PRAGMA schema_version = 90")
                connection.execute("INSERT INTO witness VALUES (1)")
                self.assertFalse(transactions.pristine_writer(scope))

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


class SavepointRollbackCustodyTests(unittest.TestCase):
    def test_caught_registration_rollback_uncertainty_discards_sqlite_writer(self):
        from branespace.bootstrap.home.paths import ensure_home
        from branespace.data_layer.sqlite.database.manager import (
            connect_database,
            database_path,
            initialize_database,
        )
        from branespace.data_layer.sqlite.governance.connections.oauth_registrations import (
            SQLiteAuthorizationRegistrationStore,
        )
        from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
        from branespace.kernel.domain.external_authorizations.registrations import (
            ExternalRegistrationSlot,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
            OAuthClientRegistration,
        )
        from tests.contract.authorization.registrations.test_client_registrations import (
            registration_payload,
        )

        for after_dispatch, close_fails in (
            (False, False),
            (True, False),
            (False, True),
            (True, True),
        ):
            with (
                self.subTest(after_dispatch=after_dispatch, close_fails=close_fails),
                tempfile.TemporaryDirectory() as tmp,
            ):
                home = ensure_home(Path(tmp) / ".branespace")
                initialize_database(home)
                path = database_path(home)
                with closing(connect_database(path)) as native:
                    first = OAuthClientRegistration(registration_payload())
                    replacement = OAuthClientRegistration(registration_payload())
                    transactions = SQLiteUnitOfWork(native)
                    store = SQLiteAuthorizationRegistrationStore(
                        native, transactions=transactions, require_origin_current=lambda *_: None
                    )
                    with transactions.transaction() as scope:
                        store.publish(
                            scope=scope,
                            expected=ExternalRegistrationSlot(first.payload["slot_digest"]),
                            registration=first,
                            actor_id=None,
                        )
                    expected = store.get_slot(first.payload["slot_digest"])
                    previous_head = SQLiteEventStore(native).head_sequence()
                    fault = RegistrationRollbackFault(
                        native, after_dispatch=after_dispatch, close_fails=close_fails
                    )
                    transactions = SQLiteUnitOfWork(fault)
                    writer = SQLiteAuthorizationRegistrationStore(
                        fault, transactions=transactions, require_origin_current=lambda *_: None
                    )
                    with (
                        self.assertRaises(TransactionRollbackOutcomeUnknownError),
                        transactions.transaction() as scope,
                        patch.object(
                            writer,
                            "_write_pointer",
                            side_effect=LookupError("projection failed"),
                        ),
                        self.assertRaises(TransactionRollbackOutcomeUnknownError),
                    ):
                        writer.publish(
                            scope=scope,
                            expected=expected,
                            registration=replacement,
                            actor_id=None,
                        )
                    self.assertTrue(fault.close_attempted)
                    self.assertEqual(fault.discarded, not close_fails)
                    self.assertNotIn("COMMIT", fault.calls)
                    with self.assertRaises(TransactionScopeError):
                        transactions.require_rolled_back(scope)
                    with self.assertRaises(TransactionScopeError):
                        transactions.require_active(scope)
                    calls_before_reuse = list(fault.calls)
                    for _ in range(2):
                        with (
                            self.assertRaises(TransactionRollbackOutcomeUnknownError),
                            transactions.transaction(),
                        ):
                            self.fail("An uncertain participant must remain retired.")
                    self.assertEqual(fault.calls, calls_before_reuse)
                with closing(connect_database(path)) as reopened:
                    current = SQLiteAuthorizationRegistrationStore(
                        reopened,
                        transactions=SQLiteUnitOfWork(reopened),
                        require_origin_current=lambda *_: None,
                    )
                    self.assertEqual(SQLiteEventStore(reopened).head_sequence(), previous_head)
                    self.assertEqual(current.get_current(expected.slot_digest), first)
                    self.assertIsNone(
                        current.get_registration(replacement.payload["registration_id"])
                    )
                    self.assertIsNone(
                        reopened.execute(
                            "SELECT id FROM branes WHERE id=?",
                            (replacement.payload["registration_id"],),
                        ).fetchone()
                    )

    @unittest.skipUnless(importlib.util.find_spec("psycopg"), "requires optional psycopg driver")
    def test_caught_postgresql_registration_rollback_uncertainty_prevents_commit(self):
        from branespace.data_layer.postgresql.tools.registrations import (
            PostgreSQLAuthorizationRegistrationStore,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        for close_fails in (False, True):
            with self.subTest(close_fails=close_fails):
                connection = PostgreSQLRollbackFault(close_fails=close_fails)
                transactions = PostgreSQLUnitOfWork(connection)
                store = PostgreSQLAuthorizationRegistrationStore(
                    connection, transactions=transactions, require_origin_current=lambda *_: None
                )
                with (
                    self.assertRaises(TransactionRollbackOutcomeUnknownError),
                    transactions.transaction() as scope,
                    self.assertRaises(TransactionRollbackOutcomeUnknownError),
                    store._mutation(scope),
                ):
                    raise LookupError("projection failed")
                self.assertTrue(connection.close_attempted)
                self.assertEqual(connection.closed, not close_fails)
                self.assertIn(
                    "ROLLBACK TO SAVEPOINT authorization_registration_mutation", connection.calls
                )
                self.assertNotIn("COMMIT", connection.calls)
                with self.assertRaises(TransactionScopeError):
                    transactions.require_rolled_back(scope)
                with self.assertRaises(TransactionScopeError):
                    transactions.require_active(scope)
                calls_before_reuse = list(connection.calls)
                for _ in range(2):
                    with (
                        self.assertRaises(TransactionRollbackOutcomeUnknownError),
                        transactions.transaction(),
                    ):
                        self.fail("An uncertain participant must remain retired.")
                self.assertEqual(connection.calls, calls_before_reuse)


class RegistrationRollbackFault:
    def __init__(self, connection, *, after_dispatch, close_fails=False):
        self.connection, self.after_dispatch = connection, after_dispatch
        self.close_fails = close_fails
        self.calls, self.discarded, self.close_attempted = [], False, False

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def execute(self, statement, *args, **kwargs):
        self.calls.append(statement)
        if statement == "ROLLBACK TO SAVEPOINT authorization_registration_mutation":
            if self.after_dispatch:
                self.connection.execute(statement, *args, **kwargs)
            raise sqlite3.OperationalError("savepoint rollback acknowledgement unavailable")
        return self.connection.execute(statement, *args, **kwargs)

    def close(self):
        self.close_attempted = True
        if self.close_fails:
            raise sqlite3.OperationalError("connection disposal failed before dispatch")
        self.connection.close()
        self.discarded = True


class PostgreSQLRollbackFault:
    def __init__(self, *, close_fails=False):
        self.closed, self.calls = False, []
        self.close_fails, self.close_attempted = close_fails, False
        self.info = SimpleNamespace(transaction_status=0)

    def execute(self, statement, *args, **kwargs):
        from psycopg import OperationalError
        from psycopg.pq import TransactionStatus

        self.calls.append(statement)
        if statement.startswith("BEGIN"):
            self.info.transaction_status = TransactionStatus.INTRANS
            return SimpleNamespace(
                nextset=lambda: True,
                fetchone=lambda: {"writer_statement_budget": None},
                close=lambda: None,
            )
        if statement == "ROLLBACK TO SAVEPOINT authorization_registration_mutation":
            raise OperationalError("savepoint rollback dispatch failed")
        return SimpleNamespace(
            fetchone=lambda: {
                "admitted": True,
                "singleton": 1,
                "transaction_id": "fixture-native-transaction",
            }
        )

    def close(self):
        self.close_attempted = True
        if self.close_fails:
            raise RuntimeError("connection disposal failed before dispatch")
        self.closed = True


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
