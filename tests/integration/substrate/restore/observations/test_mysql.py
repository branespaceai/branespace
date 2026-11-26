"""Observe MySQL transactions and detect changes to their native state."""

from tests.integration.substrate.restore.mysql import fixture as native_fixture


class MySQLTransactionObservationTests(native_fixture.MySQLRestoreFixture):
    def test_selected_writer_overrides_one_shot_isolation_and_confirms_commit(self):
        from dataclasses import replace

        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute, row
        from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections
        from branespace.kernel.services.branes.service import BraneRegistryService

        history = self.enroll()
        resources = MySQLRuntimeConnections(
            self.runtime,
            expected_revision=self.revision,
            expected_history=history,
        )
        self.addCleanup(resources.close)
        provider = replace(self.provider(history), resources=resources)
        with provider.session() as session:
            brane = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session,
            ).create_brane(brane_type="fixture.writer.isolation", actor_id=None)
        written = []
        select = "SELECT brane_type FROM branes WHERE id=%s"
        update = "UPDATE branes SET brane_type=%s WHERE id=%s"
        with open_connection(self.operator) as operator:
            for mode in (None, "READ UNCOMMITTED", "READ COMMITTED", "REPEATABLE READ"):
                with self.subTest(mode=mode):
                    with provider.session() as session:
                        if mode is not None:
                            # Set this after pool admission/reset, immediately
                            # before the actual public generic writer starts.
                            execute(session._connection, "SET TRANSACTION ISOLATION LEVEL " + mode)
                        with session.transaction():
                            self.assertEqual(
                                row(session._connection, select, (brane.id,))["brane_type"],
                                brane.brane_type,
                            )
                            execute(operator, update, ("fixture.changed", brane.id))
                            try:
                                self.assertEqual(
                                    row(session._connection, select, (brane.id,))["brane_type"],
                                    brane.brane_type,
                                )
                            finally:
                                execute(operator, update, (brane.brane_type, brane.id))
                            written.append(
                                session.events.append(
                                    event_type="fixture.writer.isolation",
                                    actor_id=None,
                                    source="fixture.writer",
                                    payload={"index": len(written)},
                                )
                            )
                    self.assertTrue(session._fact_cleanup_receipt.confirmed)
                    with provider.session(readonly=True) as reader, reader.read_snapshot():
                        self.assertEqual(reader.events.get_event(written[-1].id), written[-1])
                    self.assertTrue(reader._fact_cleanup_receipt.confirmed)
        self.assertEqual(len(written), 4)

    def test_fixed_refresh_snapshot_is_coherent_and_rejects_native_writes(self):
        from unittest.mock import patch

        import pymysql

        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute, row
        from branespace.data_layer.mysql.transactions import unit_of_work
        from branespace.data_layer.mysql.transactions.fixed_reads import _snapshot

        with open_connection(self.operator) as operator, open_connection(self.runtime) as reader:
            execute(
                operator,
                "CREATE TABLE fixed_read_evidence(id INT PRIMARY KEY,value INT) ENGINE=InnoDB",
            )
            execute(operator, "INSERT INTO fixed_read_evidence VALUES(1,1)")
            execute(
                operator,
                f"GRANT SELECT,UPDATE ON `{self.runtime.database}`.fixed_read_evidence TO %s@'%%'",
                (self.runtime.user,),
            )
            # A caller's one-shot setting must not weaken this owned snapshot.
            execute(reader, "SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            manager = unit_of_work.MySQLUnitOfWork(reader, readonly=True)
            with (
                patch.object(
                    manager._native_observations,
                    "observe",
                    side_effect=AssertionError("generic witness"),
                ),
                patch.object(
                    manager._native_observations,
                    "begin",
                    side_effect=AssertionError("generic custody"),
                ),
                _snapshot(manager),
            ):
                self.assertEqual(row(reader, "SELECT value FROM fixed_read_evidence")["value"], 1)
                with self.assertRaises(pymysql.DatabaseError) as denied:
                    execute(reader, "UPDATE fixed_read_evidence SET value=2")
                self.assertEqual(denied.exception.args[0], 1792)
                execute(operator, "UPDATE fixed_read_evidence SET value=3")
                self.assertEqual(row(reader, "SELECT value FROM fixed_read_evidence")["value"], 1)
            self.assertFalse(unit_of_work.in_transaction(reader))
            self.assertEqual(row(reader, "SELECT value FROM fixed_read_evidence")["value"], 3)

    def test_mutation_profile_is_audited_once_per_writer_and_never_across_commit(self):
        from unittest.mock import patch

        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.transactions import unit_of_work

        with open_connection(self.runtime) as connection:
            manager = unit_of_work.MySQLUnitOfWork(connection)
            profiles = []
            with patch.object(
                unit_of_work,
                "capture_mutation_profile",
                wraps=unit_of_work.capture_mutation_profile,
            ) as audit:
                for _ in range(2):
                    with manager.transaction() as scope:
                        self.assertTrue(manager.pristine_writer(scope))
                        for _ in range(3):
                            checkpoint = manager.phase_checkpoint(scope)
                            manager.require_phase_unchanged(scope, checkpoint)
                        profiles.append(scope.mutation_profile)
                    self.assertEqual(audit.call_count, len(profiles))
            self.assertIsNot(profiles[0], profiles[1])
            self.assertEqual(profiles[0], profiles[1])

    def test_use_and_role_changes_cannot_hide_by_restoring_the_same_context(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        for statements in (
            ("USE information_schema", f"USE `{self.runtime.database}`"),
            ("SET ROLE NONE",),
            ("USE information_schema",),
        ):
            with self.subTest(statements=statements), open_connection(self.runtime) as connection:
                manager = MySQLUnitOfWork(connection)
                with self.assertRaises(TransactionScopeError), manager.transaction() as scope:
                    checkpoint = manager.phase_checkpoint(scope)
                    for statement in statements:
                        execute(connection, statement)
                    manager.require_phase_unchanged(scope, checkpoint)
                self.assertEqual(scope.outcome, "rolled_back")
                manager.require_rolled_back(scope)

    def test_mutation_profile_respects_schema_publication_gates(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.schema import _initialization_lock
        from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
        from branespace.kernel.ports.substrate.transactions import (
            TransactionAdmissionBusy,
            TransactionError,
            TransactionScopeError,
        )

        with open_connection(self.operator) as operator, open_connection(self.runtime) as runtime:
            writer = MySQLUnitOfWork(runtime)
            maintenance = MySQLUnitOfWork(operator, wait_for_locks=False)
            # Existing personal maintenance excludes new writers before any
            # profile can be captured or dynamic record schema DDL dispatched.
            with _initialization_lock(operator, self.runtime.database):
                with (
                    self.assertRaises(TransactionAdmissionBusy),
                    writer.transaction(defer_unstarted=True),
                ):
                    self.fail("Deferred writer entered during personal schema maintenance.")
                with (
                    self.assertRaisesRegex(TransactionError, "maintenance excludes"),
                    writer.transaction(),
                ):
                    self.fail("Ordinary writer entered during personal schema maintenance.")
            with writer.transaction() as scope:
                checkpoint = writer.phase_checkpoint(scope)
                with _initialization_lock(operator, self.runtime.database):
                    # Record preparation must journal its intent under this gate
                    # before DDL; an existing audited writer prevents that step.
                    with (
                        self.assertRaises(TransactionAdmissionBusy),
                        maintenance.transaction(defer_unstarted=True),
                    ):
                        self.fail("Record preparation crossed an admitted writer.")
                    writer.require_phase_unchanged(scope, checkpoint)
            self.namespace.drain()
            # Raw UOWs cannot capture a profile in managed maintenance's gap
            # between publishing its non-ready state and dispatching DDL.
            with self.assertRaises(TransactionScopeError), writer.transaction() as scope:
                writer.phase_checkpoint(scope)
            self.assertEqual(scope.outcome, "rolled_back")

    def test_read_witness_reuses_only_same_native_snapshot(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork

        with open_connection(self.runtime) as connection:
            manager = MySQLUnitOfWork(connection)
            with manager.read_snapshot():
                first = manager.observations.read(("fixture",), lambda: (1,))
                second = manager.observations.read(("fixture",), lambda: self.fail("not reused"))
                self.assertEqual(first, second)
            with manager.read_snapshot():
                self.assertEqual(manager.observations.read(("fixture",), lambda: (2,)), (2,))

    def test_native_replacement_and_mode_changes_retire_read_owner(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        for statements in (
            ("COMMIT", "START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY"),
            ("ROLLBACK", "START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY"),
            ("COMMIT AND CHAIN",),
            (
                "PREPARE fixture_commit FROM 'COMMIT'",
                "EXECUTE fixture_commit",
                "DEALLOCATE PREPARE fixture_commit",
                "PREPARE fixture_start FROM 'START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY'",
                "EXECUTE fixture_start",
                "DEALLOCATE PREPARE fixture_start",
            ),
            ("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY",),
            ("COMMIT", "START TRANSACTION READ WRITE"),
            ("SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED",),
        ):
            with self.subTest(statements=statements), open_connection(self.runtime) as connection:
                manager = MySQLUnitOfWork(connection)
                with self.assertRaises(TransactionScopeError), manager.read_snapshot():
                    manager.observations.read(("fixture",), lambda: "original")
                    for statement in statements:
                        execute(connection, statement)
                    for _ in range(2):
                        with self.assertRaises(TransactionScopeError):
                            manager._observation_witness()
                    with self.assertRaises(TransactionScopeError):
                        manager.require_readable(connection)
                    with self.assertRaises(TransactionScopeError), manager.coherent_read():
                        self.fail("Retired read manager exposed a coherent read.")
                with self.assertRaises(TransactionScopeError), manager.read_snapshot():
                    self.fail("Retired read manager was reused.")
                with self.assertRaises(TransactionScopeError), manager.transaction():
                    self.fail("Retired read manager entered a writer.")

    def test_read_exit_detects_replacement_without_later_reader(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute
        from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.runtime) as connection:
            manager = MySQLUnitOfWork(connection)
            with self.assertRaises(TransactionScopeError), manager.read_snapshot():
                connection.commit()
                execute(connection, "START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")

    def test_reset_and_matching_recreated_counters_cannot_alias_read_custody(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute, row, rows
        from branespace.data_layer.mysql.transactions.observations import _BOUNDARIES
        from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        names = _BOUNDARIES + ("Com_set_option",)

        def controls(connection):
            return {
                item["Variable_name"]: int(item["Value"])
                for item in rows(
                    connection,
                    "SHOW SESSION STATUS WHERE Variable_name IN ("
                    + ",".join("%s" for _ in names)
                    + ")",
                    names,
                )
            }

        with open_connection(self.runtime) as connection:
            manager = MySQLUnitOfWork(connection)
            with self.assertRaises(TransactionScopeError), manager.read_snapshot():
                before = controls(connection)
                identity = row(connection, "SELECT CONNECTION_ID() AS id")["id"]
                # Native COM_RESET_CONNECTION preserves the connection ID, but
                # clears counters, session variables and its current transaction.
                connection._execute_command(31, b"")
                connection._read_ok_packet()
                execute(connection, "SET @branespace_mutation_count = 0")
                execute(connection, "START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
                while controls(connection)["Com_set_option"] < before["Com_set_option"]:
                    execute(connection, "SET @fixture_padding = 0")
                self.assertEqual(controls(connection), before)
                self.assertEqual(row(connection, "SELECT CONNECTION_ID() AS id")["id"], identity)
                self.assertIsNone(
                    row(connection, "SELECT @branespace_transaction_custody AS id")["id"]
                )
                manager._observation_witness()

    def test_temporary_savepoint_dml_is_not_hidden_by_readonly(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute, row
        from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.operator) as connection:
            execute(
                connection, "CREATE TEMPORARY TABLE private_scratch(value INTEGER) ENGINE=InnoDB"
            )
            execute(connection, "INSERT INTO private_scratch VALUES (1)")
            manager = MySQLUnitOfWork(connection)
            with self.assertRaises(TransactionScopeError), manager.read_snapshot():
                execute(connection, "SAVEPOINT hidden_write")
                execute(connection, "UPDATE private_scratch SET value=2")
                execute(connection, "ROLLBACK TO SAVEPOINT hidden_write")
                manager._observation_witness()
            self.assertEqual(row(connection, "SELECT value FROM private_scratch")["value"], 1)

    def test_original_writer_is_unknown_after_committed_then_replaced_transaction(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute, row
        from branespace.data_layer.mysql.substrate.events import MySQLEventStore
        from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
            TransactionScopeError,
        )

        for failure in ("callback", "body_exception", "success_without_check", "swallowed_check"):
            with self.subTest(failure=failure), open_connection(self.runtime) as connection:
                manager = MySQLUnitOfWork(connection)
                original = row(connection, "SELECT revision FROM mysql_storage_changes")["revision"]
                expected = (
                    TransactionCommitOutcomeUnknownError
                    if failure in ("success_without_check", "swallowed_check")
                    else TransactionRollbackOutcomeUnknownError
                )
                with self.assertRaises(expected), manager.transaction() as scope:
                    # Ordinary admitted table DML is committed by the incorrect
                    # callback; rolling back the replacement cannot erase it.
                    MySQLEventStore(connection, manager).append(
                        event_type="fixture.custody", actor_id=None, source="fixture", payload={}
                    )
                    checkpoint = manager.phase_checkpoint(scope)
                    connection.commit()
                    execute(connection, "START TRANSACTION")
                    if failure == "body_exception":
                        raise ValueError("fixture body failure")
                    if failure == "callback":
                        manager.require_phase_unchanged(scope, checkpoint)
                    if failure == "swallowed_check":
                        with self.assertRaises(TransactionScopeError):
                            manager.require_phase_unchanged(scope, checkpoint)
                        with self.assertRaises(TransactionScopeError):
                            manager.require_active(scope)
                        with self.assertRaises(TransactionScopeError):
                            manager.require_readable(connection)
                        with self.assertRaises(TransactionScopeError), manager.coherent_read():
                            self.fail("Replaced writer exposed a coherent read.")
                self.assertEqual(scope.outcome, "unknown")
                with self.assertRaises(TransactionScopeError):
                    manager.require_rolled_back(scope)
                self.assertGreater(
                    row(connection, "SELECT revision FROM mysql_storage_changes")["revision"],
                    original,
                )
                with self.assertRaises(TransactionScopeError), manager.transaction():
                    self.fail("Replaced writer manager was reused.")

    def test_same_writer_savepoint_mutation_rolls_back_normally(self):
        from branespace.data_layer.mysql.database.connection import open_connection
        from branespace.data_layer.mysql.database.statements import execute, row
        from branespace.data_layer.mysql.substrate.events import MySQLEventStore
        from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.runtime) as connection:
            manager = MySQLUnitOfWork(connection)
            original = row(connection, "SELECT revision FROM mysql_storage_changes")["revision"]
            with self.assertRaises(TransactionScopeError), manager.transaction() as scope:
                checkpoint = manager.phase_checkpoint(scope)
                execute(connection, "SAVEPOINT hidden_write")
                MySQLEventStore(connection, manager).append(
                    event_type="fixture.custody", actor_id=None, source="fixture", payload={}
                )
                execute(connection, "ROLLBACK TO SAVEPOINT hidden_write")
                manager.require_phase_unchanged(scope, checkpoint)
            self.assertEqual(scope.outcome, "rolled_back")
            manager.require_rolled_back(scope)
            self.assertEqual(
                row(connection, "SELECT revision FROM mysql_storage_changes")["revision"], original
            )
