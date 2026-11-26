"""SQL Server mutation evidence rejects native guard and runtime authority drift."""

import unittest
from unittest.mock import patch

from tests.integration.substrate.restore.sqlserver.test_relevance_contracts import (
    SelectedSQLServerFixture,
)
from tests.support.substrate.sqlserver import (
    SQLSERVER_AVAILABLE,
    SQLSERVER_REQUIRED,
    initialize_fixture,
)


class SQLServerAvailabilityGuardTests(SelectedSQLServerFixture):
    def test_phase_getters_are_local_but_native_exit_still_rejects_mutation(self):
        from contextlib import nullcontext

        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.sqlserver.transactions import unit_of_work
        from branespace.data_layer.transactions.admission import CurrentStorageObservation
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
        )
        from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
        from branespace.kernel.ports.substrate.transactions import (
            TransactionOutcomeUnknownError,
            TransactionScopeError,
        )

        for change in (None, "replace", "rolled_back_write"):
            with self.subTest(change=change), self.provider().phase_session() as owner:
                observed = []

                def acquire(session, scope, observed=observed):
                    identity = session._expected_revision.identity
                    history = session._expected_history or CoreHistoryAdmission(
                        identity, identity.history_id
                    )
                    observation = CurrentStorageObservation(
                        history,
                        session._expected_revision,
                        ProfilePreparationChangeCursor(
                            identity.store_id, history.history_id, 0, None, None, None
                        ),
                    )
                    observed.append(observation)
                    return observation, "fixed facts"

                expected = (
                    nullcontext()
                    if change is None
                    else self.assertRaises(
                        TransactionOutcomeUnknownError
                        if change == "replace"
                        else TransactionScopeError
                    )
                )
                with (
                    expected,
                    owner.observation_phase(
                        acquire, lambda cursor, observed=observed: observed[0], writer=True
                    ) as (session, scope, facts),
                ):
                    phase = session.transactions._storage_phase
                    if change == "replace":
                        execute(session._connection, "ROLLBACK TRANSACTION")
                        execute(session._connection, "BEGIN TRANSACTION")
                    elif change == "rolled_back_write":
                        execute(session._connection, "SAVE TRANSACTION changed_phase")
                        execute(
                            session._connection,
                            "UPDATE oauth_resource_use_global "
                            "SET last_sequence=last_sequence WHERE singleton=1",
                        )
                        execute(session._connection, "ROLLBACK TRANSACTION changed_phase")
                    with patch.object(unit_of_work, "row", wraps=unit_of_work.row) as reads:
                        for _ in range(20):
                            phase.require_scope(scope)
                            self.assertEqual(facts, "fixed facts")
                        reads.assert_not_called()
                if change == "replace":
                    self.assertTrue(session.transactions._uncertain)

    def test_generic_snapshot_rejects_lost_read_inside_outer_handler(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.runtime) as connection:
            manager = SQLServerUnitOfWork(connection, readonly=True)
            try:
                raise ValueError("Unrelated caller failure")
            except ValueError:
                with self.assertRaises(TransactionScopeError), manager.read_snapshot():
                    execute(connection, "ROLLBACK TRANSACTION")
            self.assertTrue(manager._read_retired)
            self.assertEqual(row(connection, "SELECT @@TRANCOUNT AS nesting"), {"nesting": 0})

    def test_core_only_privilege_check_does_not_read_record_preparation(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.runtime import privileges

        with (
            open_connection(self.runtime) as connection,
            patch.object(privileges, "_prepared_tables", side_effect=AssertionError),
            patch.object(privileges, "rows", wraps=privileges.rows) as reads,
        ):
            privileges.require_runtime_privileges(connection, self.runtime)
            self.assertEqual(reads.call_count, 1)

    def test_fixed_snapshot_acknowledges_cleanup_without_generic_callback_checks(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import row
        from branespace.data_layer.sqlserver.transactions import fixed_reads as refresh_reads
        from branespace.data_layer.sqlserver.transactions import unit_of_work

        with open_connection(self.runtime) as connection:
            manager = unit_of_work.SQLServerUnitOfWork(connection, readonly=True)
            with (
                patch.object(manager, "_native_read_state", side_effect=AssertionError),
                patch.object(unit_of_work, "in_transaction", side_effect=AssertionError),
                refresh_reads._snapshot(manager),
            ):
                self.assertEqual(
                    row(connection, "SELECT @@TRANCOUNT AS nesting,XACT_STATE() AS state"),
                    {"nesting": 1, "state": 1},
                )
            self.assertEqual(
                row(connection, "SELECT @@TRANCOUNT AS nesting,XACT_STATE() AS state"),
                {"nesting": 0, "state": 0},
            )
            self.assertFalse(manager._uncertain)
            self.assertFalse(manager._read_retired)

    def test_fixed_snapshot_refuses_foreign_transaction_and_lost_cleanup(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.transactions import fixed_reads as refresh_reads
        from branespace.data_layer.sqlserver.transactions import unit_of_work
        from branespace.kernel.ports.substrate.transactions import (
            TransactionError,
            TransactionRollbackOutcomeUnknownError,
        )

        with open_connection(self.runtime) as connection:
            for mode in ("OFF", "ON"):
                with self.subTest(xact_abort=mode):
                    manager = unit_of_work.SQLServerUnitOfWork(connection, readonly=True)
                    execute(connection, "SET XACT_ABORT " + mode)
                    execute(connection, "BEGIN TRANSACTION")
                    original = row(
                        connection,
                        "SELECT CURRENT_TRANSACTION_ID() AS transaction_id,@@TRANCOUNT AS nesting",
                    )
                    with (
                        patch.object(
                            refresh_reads, "_control", wraps=refresh_reads._control
                        ) as control,
                        self.assertRaises(TransactionError),
                        refresh_reads._snapshot(manager),
                    ):
                        self.fail("Foreign transaction admitted a private read")
                    control.assert_called_once_with(connection, refresh_reads._BEGIN)
                    self.assertEqual(
                        row(
                            connection,
                            "SELECT CURRENT_TRANSACTION_ID() AS transaction_id,@@TRANCOUNT AS nesting",
                        ),
                        original,
                    )
                    self.assertTrue(manager._read_retired)
                    execute(connection, "ROLLBACK TRANSACTION")
            execute(connection, "SET XACT_ABORT OFF")
            manager = unit_of_work.SQLServerUnitOfWork(connection, readonly=True)
            try:
                raise ValueError("Unrelated caller failure")
            except ValueError:
                with (
                    self.assertRaises(TransactionRollbackOutcomeUnknownError),
                    refresh_reads._snapshot(manager),
                ):
                    # Fault injection at the private adapter boundary, never an
                    # application callback admitted by a fixed read operation.
                    # The caller's exception handler cannot weaken cleanup.
                    execute(connection, "ROLLBACK TRANSACTION")
            self.assertTrue(manager._uncertain)
            self.assertTrue(manager._read_retired)
            self.assertEqual(row(connection, "SELECT @@TRANCOUNT AS nesting"), {"nesting": 0})

    def test_fixed_snapshot_lost_begin_reply_retires_without_guessing_custody(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.transactions import fixed_reads as refresh_reads
        from branespace.data_layer.sqlserver.transactions import unit_of_work
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        original = refresh_reads._control

        def lost_reply(connection, statement):
            original(connection, statement)
            raise RuntimeError("Synthetic lost native acknowledgement")

        with open_connection(self.runtime) as connection:
            manager = unit_of_work.SQLServerUnitOfWork(connection, readonly=True)
            with (
                patch.object(refresh_reads, "_control", side_effect=lost_reply) as control,
                self.assertRaises(TransactionScopeError),
                refresh_reads._snapshot(manager),
            ):
                self.fail("Unconfirmed snapshot admitted its body")
            self.assertTrue(manager._uncertain)
            self.assertTrue(manager._read_retired)
            self.assertEqual(row(connection, "SELECT @@TRANCOUNT AS nesting"), {"nesting": 1})
            control.assert_called_once_with(connection, refresh_reads._BEGIN)
            # The fixture owns its deliberate fault. Production retires this
            # private connection; it must not guess whether BEGIN acquired it.
            execute(connection, "ROLLBACK TRANSACTION")

    def test_fixed_snapshot_refuses_implicit_transaction_mode_before_begin(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.transactions import fixed_reads as refresh_reads
        from branespace.data_layer.sqlserver.transactions import unit_of_work
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.runtime) as connection:
            manager = unit_of_work.SQLServerUnitOfWork(connection, readonly=True)
            execute(connection, "SET IMPLICIT_TRANSACTIONS ON")
            try:
                with self.assertRaises(TransactionScopeError), refresh_reads._snapshot(manager):
                    self.fail("Implicit transaction mode admitted a private read")
                self.assertEqual(row(connection, "SELECT @@TRANCOUNT AS nesting"), {"nesting": 0})
                self.assertTrue(manager._read_retired)
            finally:
                execute(connection, "SET IMPLICIT_TRANSACTIONS OFF")

    def test_fixed_control_does_not_discard_a_native_error_after_a_row_count(self):
        from pyodbc import DatabaseError

        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.transactions.fixed_reads import _control

        with open_connection(self.runtime) as connection, self.assertRaises(DatabaseError):
            _control(
                connection,
                "SET NOCOUNT OFF; DECLARE @fixture TABLE (value int); "
                "INSERT INTO @fixture VALUES (1); "
                "THROW 51000,'Synthetic delayed native error.',1;",
            )

    def test_null_binding_preserves_typed_values_and_result_metadata(self):
        from contextlib import closing

        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import _bind, _execute

        query = (
            "SELECT CAST(%(missing)s AS nvarchar(max)) AS text_value,"
            "CAST(%(missing)s AS varbinary(32)) AS binary_value,"
            "CAST(%(missing)s AS bigint) AS integer_value,"
            "CAST(%(missing)s AS decimal(18,4)) AS decimal_value,"
            "CAST(%(missing)s AS datetime2) AS time_value,"
            "CAST(%(present)s AS nvarchar(max)) AS present_value,"
            "CASE WHEN %(missing)s IS NULL THEN 1 ELSE 0 END AS absent "
            "UNION ALL SELECT N'text',0x00ff,42,1.25,"
            "CAST('2026-10-28T12:00:00' AS datetime2),N'other',0"
        )
        parameters = {"missing": None, "present": "Unicode: Žluťoučký 🐈 '; --"}
        with open_connection(self.runtime) as connection:
            with closing(connection.cursor()) as cursor:
                original, values = _bind(query, parameters)
                cursor.execute(original, *values)
                expected_metadata = cursor.description
                expected = tuple(tuple(row) for row in cursor)
            with closing(connection.cursor()) as cursor:
                _execute(connection, cursor, query, parameters)
                self.assertEqual(cursor.description, expected_metadata)
                self.assertEqual(tuple(tuple(row) for row in cursor), expected)

    def test_runtime_connection_applies_the_complete_native_session_profile(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import row

        with open_connection(self.runtime) as connection:
            settings = row(
                connection,
                "SELECT @@OPTIONS AS options,@@LOCK_TIMEOUT AS lock_timeout,"
                "@@TRANCOUNT AS nesting,CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8)) AS writes",
            )
        enabled = 8 | 16 | 32 | 64 | 256 | 4096
        disabled = 2 | 512 | 8192 | 16384
        self.assertEqual(settings["options"] & enabled, enabled)
        self.assertEqual(settings["options"] & disabled, 0)
        self.assertEqual(settings["lock_timeout"], 5000)
        self.assertEqual(settings["nesting"], 0)
        self.assertEqual(settings["writes"], 0)

    def test_empty_record_preparation_does_not_inspect_the_whole_schema(self):
        from branespace.data_layer.sqlserver.extensions import record_recovery

        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(
                record_recovery, "admitted_catalog", side_effect=AssertionError("unneeded catalog")
            ),
        ):
            self.assertEqual(record_recovery.admitted_record_tables(session._connection), set())

    def test_empty_record_projection_does_not_hide_canonical_preparation(self):
        from branespace.data_layer.domain_record_fields.preparation import EVENT_SOURCE
        from branespace.data_layer.sqlserver.extensions.record_recovery import (
            admitted_record_tables,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

        with self.storage.session() as session:
            with self.assertRaises(RecordSchemaUnavailable), session.transaction():
                session.events.append(
                    event_type=EVENT_SOURCE + ".layout_entered.v1",
                    source=EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload={"synthetic": True},
                )
                admitted_record_tables(session._connection)
            with session.read_snapshot():
                self.assertEqual(admitted_record_tables(session._connection), set())

    def test_mutation_profile_is_audited_once_per_writer_and_never_across_commit(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.transactions import unit_of_work

        with open_connection(self.runtime) as connection:
            manager = unit_of_work.SQLServerUnitOfWork(connection)
            with patch.object(
                unit_of_work,
                "change_tracking_eligible",
                wraps=unit_of_work.change_tracking_eligible,
            ) as audit:
                for expected in (1, 2):
                    with manager.transaction() as scope:
                        checkpoint = manager.phase_checkpoint(scope)
                        manager.require_phase_unchanged(scope, checkpoint)
                        first = manager.observations.read(("fixture",), lambda: (1,))
                        second = manager.observations.read(
                            ("fixture",), lambda: self.fail("not reused")
                        )
                        self.assertEqual(first, second)
                        self.assertEqual(audit.call_count, expected)

    def test_operator_snapshot_reads_without_retaining_runtime_observations(self):
        with self.provider(operator=True).session() as session, session.read_snapshot():
            observations = session.transactions.observations
            self.assertEqual(observations.read(("fixture",), lambda: (1,)), (1,))
            self.assertEqual(observations.read(("fixture",), lambda: (2,)), (2,))
            self.assertFalse(observations._values)
            self.assertTrue(observations._disabled)
            session.transactions.require_readable(session._connection)

    def test_retained_mutation_profile_detects_writes_rolled_back_to_a_savepoint(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.runtime) as connection:
            manager = SQLServerUnitOfWork(connection)
            with self.assertRaises(TransactionScopeError), manager.transaction() as scope:
                checkpoint = manager.phase_checkpoint(scope)
                clock_sql = (
                    "SELECT revision,CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8)) AS writes "
                    "FROM sqlserver_storage_changes WHERE singleton=1"
                )
                before = row(connection, clock_sql)
                execute(connection, "SAVE TRANSACTION changed")
                self.assertEqual(
                    execute(
                        connection,
                        "UPDATE oauth_resource_use_global SET last_sequence=last_sequence "
                        "WHERE singleton=1",
                    ),
                    1,
                )
                written = row(connection, clock_sql)
                self.assertEqual(written["revision"], before["revision"] + 1)
                self.assertEqual(written["writes"], before["writes"] + 1)
                execute(connection, "ROLLBACK TRANSACTION changed")
                restored = row(connection, clock_sql)
                self.assertEqual(restored["revision"], before["revision"])
                self.assertEqual(restored["writes"], written["writes"])
                manager.require_phase_unchanged(scope, checkpoint)
            self.assertEqual(scope.outcome, "rolled_back")

    def test_mutation_profile_cannot_follow_a_database_context_change(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.runtime) as connection:
            manager = SQLServerUnitOfWork(connection)
            with self.assertRaises(TransactionScopeError), manager.transaction() as scope:
                checkpoint = manager.phase_checkpoint(scope)
                execute(connection, "USE master")
                manager.require_phase_unchanged(scope, checkpoint)
            self.assertEqual(scope.outcome, "rolled_back")
            self.assertTrue(manager._read_retired)

    def test_snapshot_cannot_follow_a_database_context_change(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.runtime) as connection:
            manager = SQLServerUnitOfWork(connection)
            with self.assertRaises(TransactionScopeError), manager.read_snapshot():
                original = manager._native_read_state()
                execute(connection, "USE master")
                self.assertEqual(row(connection, "SELECT DB_NAME() AS name"), {"name": "master"})
                changed = manager._native_read_state()
                self.assertEqual(original[:4], changed[:4])
                self.assertEqual(original[-1], changed[-1])
                self.assertNotEqual(original[4], changed[4])
                manager.require_readable(connection)
            self.assertTrue(manager._read_retired)

    def test_read_phase_audits_once_and_excludes_schema_maintenance(self):
        from unittest.mock import patch

        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.locks import session_lock
        from branespace.data_layer.sqlserver.database.schema import _initialization_lock
        from branespace.data_layer.sqlserver.transactions import unit_of_work
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        with (
            open_connection(self.operator) as operator,
            open_connection(self.runtime) as runtime,
            open_connection(self.runtime) as concurrent,
        ):
            owner = unit_of_work.SQLServerUnitOfWork(runtime)
            with patch.object(
                unit_of_work,
                "change_tracking_eligible",
                wraps=unit_of_work.change_tracking_eligible,
            ) as audit:
                for cycle in range(2):
                    with owner.observed_read_snapshot():
                        first = owner._observation_witness()
                        self.assertIsNotNone(first)
                        self.assertIs(owner._observation_witness(), first)
                        self.assertEqual(audit.call_count, cycle + 1)
                        with unit_of_work.SQLServerUnitOfWork(concurrent).transaction():
                            pass
                        with (
                            self.assertRaises(CoreStorageUnavailable),
                            _initialization_lock(operator, self.runtime.namespace),
                        ):
                            self.fail("Personal maintenance crossed the read phase")
                        with (
                            self.assertRaises(CoreStorageUnavailable),
                            session_lock(operator, self.runtime.namespace, "managed:barrier"),
                        ):
                            self.fail("Managed maintenance crossed the read phase")
                    with (
                        _initialization_lock(operator, self.runtime.namespace),
                        session_lock(operator, self.runtime.namespace, "managed:barrier"),
                    ):
                        pass
                with owner.read_snapshot():
                    owner._observation_witness()
                    owner._observation_witness()
                self.assertEqual(audit.call_count, 4)

    def test_mutation_profile_respects_schema_publication_gates(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.schema import _initialization_lock
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
        from branespace.kernel.ports.substrate.transactions import (
            TransactionAdmissionBusy,
            TransactionScopeError,
        )

        with open_connection(self.operator) as operator, open_connection(self.runtime) as runtime:
            writer = SQLServerUnitOfWork(runtime)
            maintenance = SQLServerUnitOfWork(operator, wait_for_locks=False)
            with (
                _initialization_lock(operator, self.runtime.namespace),
                self.assertRaises(TransactionAdmissionBusy),
                writer.transaction(defer_unstarted=True),
            ):
                self.fail("Writer entered during personal schema maintenance")
            with writer.transaction() as scope:
                checkpoint = writer.phase_checkpoint(scope)
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    _initialization_lock(operator, self.runtime.namespace),
                ):
                    self.fail("Schema maintenance crossed an admitted writer")
                with (
                    self.assertRaises(TransactionAdmissionBusy),
                    maintenance.transaction(defer_unstarted=True),
                ):
                    self.fail("Record preparation crossed an admitted writer")
                writer.require_phase_unchanged(scope, checkpoint)
            self.namespace.drain()
            try:
                with self.assertRaises(TransactionScopeError), writer.transaction() as scope:
                    writer.phase_checkpoint(scope)
                self.assertEqual(scope.outcome, "rolled_back")
            finally:
                self.namespace.resume_after_drain()

    def test_disabled_or_altered_guard_cannot_prove_availability(self):
        from branespace.data_layer.sqlserver.database.change_tracking import _definition, _name
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute

        name = _name("events")
        original = _definition("events")
        with open_connection(self.operator) as operator, self.storage.session() as session:
            for alteration in (False, True):
                with self.subTest(altered=alteration):
                    before = session.relevance_queries.capture_availability_revision()
                    with session.transaction():
                        self.assertTrue(
                            session.relevance_queries.availability_revision_matches(before)
                        )
                    if alteration:
                        execute(operator, f"DROP TRIGGER {name}")
                        execute(
                            operator,
                            f"CREATE TRIGGER {name} ON events AFTER INSERT,UPDATE,DELETE AS BEGIN SET NOCOUNT ON; END",
                        )
                    else:
                        execute(operator, f"DISABLE TRIGGER {name} ON events")
                    try:
                        after = session.relevance_queries.capture_availability_revision()
                        with session.transaction():
                            self.assertFalse(
                                session.relevance_queries.availability_revision_matches(before)
                            )
                            self.assertFalse(
                                session.relevance_queries.availability_revision_matches(after)
                            )
                    finally:
                        execute(operator, f"DROP TRIGGER {name}")
                        execute(operator, original)
            restored = session.relevance_queries.capture_availability_revision()
            with session.transaction():
                self.assertTrue(session.relevance_queries.availability_revision_matches(restored))

    def test_owner_or_mutable_clock_privileges_cannot_prove_availability(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute

        with self.provider(operator=True).session() as session:
            before = session.relevance_queries.capture_availability_revision()
            with session.transaction():
                self.assertFalse(session.relevance_queries.availability_revision_matches(before))
        with open_connection(self.operator) as operator, self.storage.session() as session:
            before = session.relevance_queries.capture_availability_revision()
            principal = self.runtime.user
            execute(operator, f"GRANT UPDATE ON sqlserver_storage_changes TO {principal}")
            try:
                after = session.relevance_queries.capture_availability_revision()
                with session.transaction():
                    self.assertFalse(
                        session.relevance_queries.availability_revision_matches(before)
                    )
                    self.assertFalse(session.relevance_queries.availability_revision_matches(after))
            finally:
                execute(operator, f"REVOKE UPDATE ON sqlserver_storage_changes FROM {principal}")
            restored = session.relevance_queries.capture_availability_revision()
            with session.transaction():
                self.assertTrue(session.relevance_queries.availability_revision_matches(restored))


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerReadSnapshotGuardTests(unittest.TestCase):
    """Native transaction identity is required independently of a DML count."""

    def setUp(self):
        # These transaction tests intentionally provision only their own tiny
        # tables, not the complete Core namespace. Keep native session checks.
        self.native = initialize_fixture(self, initialize=False)

    def assert_retired(self, uow):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.assertRaises(TransactionScopeError), uow.read_snapshot():
            self.fail("A retired participant entered another read snapshot")
        with self.assertRaises(TransactionScopeError), uow.transaction():
            self.fail("A retired participant entered a writer transaction")

    def test_owned_snapshot_keeps_native_identity_without_server_wide_privileges(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import row
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with uow.read_snapshot():
                before = uow._native_read_state()
                self.assertEqual(row(connection, "SELECT 7 AS value"), {"value": 7})
                uow.require_readable(connection)
                self.assertEqual(before, uow._native_read_state())
            with uow.read_snapshot():
                self.assertNotEqual(before[0], uow._native_read_state()[0])

    def test_replaced_transaction_cannot_reuse_an_unchanged_write_counter(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with self.assertRaises(TransactionScopeError), uow.read_snapshot():
                before = uow._native_read_state()
                execute(connection, "COMMIT TRANSACTION")
                execute(connection, "BEGIN TRANSACTION")
                after = uow._native_read_state()
                self.assertNotEqual(before[0], after[0])
                self.assertEqual(before[1:], after[1:])
                with self.assertRaises(TransactionScopeError):
                    uow.require_readable(connection)
                self.assertTrue(uow._read_retired)
            self.assert_retired(uow)

    def test_replacement_is_rejected_at_exit_without_another_read(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with self.assertRaises(TransactionScopeError), uow.read_snapshot():
                execute(connection, "COMMIT TRANSACTION")
                execute(connection, "BEGIN TRANSACTION")
            self.assert_retired(uow)

    def test_replaced_read_retires_even_when_body_raises(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with self.assertRaisesRegex(ValueError, "body failed"), uow.read_snapshot():
                execute(connection, "COMMIT TRANSACTION")
                execute(connection, "BEGIN TRANSACTION")
                raise ValueError("body failed")
            self.assert_retired(uow)

    def test_ordinary_read_exception_preserves_the_participant(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with self.assertRaisesRegex(ValueError, "body failed"), uow.read_snapshot():
                raise ValueError("body failed")
            with uow.read_snapshot():
                uow.require_readable(connection)

    def test_isolation_change_retires_the_read_participant(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with self.assertRaises(TransactionScopeError), uow.read_snapshot():
                execute(connection, "SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            self.assert_retired(uow)

    def test_rolled_back_triggered_dml_retires_the_read_participant(self):
        from branespace.data_layer.sqlserver.database.change_tracking import _definition
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with open_connection(self.native.owner, namespace_required=False) as owner:
            execute(owner, "CREATE TABLE sqlserver_storage_changes(singleton int,revision bigint)")
            execute(owner, "INSERT INTO sqlserver_storage_changes VALUES(1,0)")
            execute(owner, "CREATE TABLE observed_writes(value int)")
            execute(owner, "INSERT INTO observed_writes VALUES(1)")
            execute(owner, _definition("observed_writes"))
            execute(owner, "GRANT SELECT,UPDATE ON observed_writes TO " + self.native.runtime.user)
        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with self.assertRaises(TransactionScopeError), uow.read_snapshot():
                before = uow._native_read_state()
                execute(connection, "SAVE TRANSACTION adversarial_write")
                execute(connection, "UPDATE observed_writes SET value=2")
                execute(connection, "ROLLBACK TRANSACTION adversarial_write")
                self.assertEqual(row(connection, "SELECT value FROM observed_writes"), {"value": 1})
                after = uow._native_read_state()
                self.assertEqual(before[:-1], after[:-1])
                self.assertGreater(after[-1], before[-1])
            self.assert_retired(uow)

    def test_failed_native_evidence_permanently_retires_the_participant(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

        with open_connection(self.native.runtime, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with (
                patch.object(uow, "_native_read_state", side_effect=RuntimeError("proof failed")),
                self.assertRaisesRegex(RuntimeError, "proof failed"),
                uow.read_snapshot(),
            ):
                self.fail("A read entered without native evidence")
            self.assert_retired(uow)

    def prepare_writer(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute

        with open_connection(self.native.owner, namespace_required=False) as owner:
            execute(owner, "CREATE TABLE core_write_serialization(singleton int)")
            execute(owner, "INSERT INTO core_write_serialization VALUES(1)")
            execute(owner, "CREATE TABLE writer_value(value int CHECK(value<10))")
            execute(owner, "INSERT INTO writer_value VALUES(1)")

    def test_writer_replacement_cannot_claim_rollback_of_the_original(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
            TransactionScopeError,
        )

        self.prepare_writer()
        with open_connection(self.native.owner, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with (
                self.assertRaises(TransactionRollbackOutcomeUnknownError),
                uow.transaction() as scope,
            ):
                execute(connection, "UPDATE writer_value SET value=2")
                execute(connection, "COMMIT TRANSACTION")
                execute(connection, "BEGIN TRANSACTION")
                with self.assertRaises(TransactionScopeError):
                    uow._callback_witness()
                raise ValueError("The callback failure was caught by its caller")
            self.assertEqual(scope.outcome, "unknown")
            self.assertEqual(row(connection, "SELECT value FROM writer_value"), {"value": 2})
            self.assert_retired(uow)

    def test_writer_replacement_is_unknown_at_commit_without_another_check(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        self.prepare_writer()
        with open_connection(self.native.owner, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with (
                patch.object(uow, "_validate_deferred_references"),
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                uow.transaction() as scope,
            ):
                execute(connection, "COMMIT TRANSACTION")
                execute(connection, "BEGIN TRANSACTION")
            self.assertEqual(scope.outcome, "unknown")
            self.assert_retired(uow)

    def test_ordinary_writer_exception_still_proves_rollback(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

        self.prepare_writer()
        with open_connection(self.native.owner, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with self.assertRaisesRegex(ValueError, "ordinary failure"), uow.transaction() as scope:
                execute(connection, "UPDATE writer_value SET value=2")
                raise ValueError("ordinary failure")
            self.assertEqual(scope.outcome, "rolled_back")
            self.assertEqual(row(connection, "SELECT value FROM writer_value"), {"value": 1})
            with uow.read_snapshot():
                uow.require_readable(connection)

    def test_server_ended_writer_cannot_be_certified_by_later_rollback(self):
        from pyodbc import DatabaseError

        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.statements import execute, row
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        self.prepare_writer()
        with open_connection(self.native.owner, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            with (
                self.assertRaises(TransactionRollbackOutcomeUnknownError),
                uow.transaction() as scope,
            ):
                execute(connection, "SET XACT_ABORT ON")
                with self.assertRaises(DatabaseError):
                    execute(connection, "UPDATE writer_value SET value=20")
                # Outside a server-side TRY/CATCH, this constraint failure ends
                # the native transaction before the next client command. An
                # empty transaction state cannot prove the original outcome.
                self.assertEqual(
                    row(connection, "SELECT XACT_STATE() AS state,@@TRANCOUNT AS nesting"),
                    {"state": 0, "nesting": 0},
                )
                raise ValueError("The server already ended this transaction")
            self.assertEqual(scope.outcome, "unknown")
            self.assertEqual(row(connection, "SELECT value FROM writer_value"), {"value": 1})
            self.assert_retired(uow)


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerNotificationMigrationTests(unittest.TestCase):
    def test_populated_predecessor_backfill_and_failed_state_mutations_are_atomic(self):
        import json

        from pyodbc import Error

        from branespace.data_layer.sqlserver.database import migrations, schema
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.records import insert
        from branespace.data_layer.sqlserver.database.statements import execute, row, rows
        from branespace.data_layer.sqlserver.substrate.branes import SQLServerBraneStore
        from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore
        from branespace.data_layer.sqlserver.substrate.notifications import (
            SQLServerNotificationRepository,
        )
        from branespace.data_layer.sqlserver.substrate.relations import SQLServerRelationStore
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.domain.substrate.notifications import (
            NOTIFICATION_SCOPE,
            NOTIFICATION_SOURCE,
            PUBLISHED,
            NotificationDraft,
        )
        from branespace.kernel.services.status.notifications import (
            notification_from_event,
            project_notification_links,
        )

        native = initialize_fixture(self, initialize=False)
        current = migrations.load_migrations()
        index = next(
            i
            for i, item in enumerate(current)
            if item.name == "substrate/0037_notification_projection_state"
        )
        with (
            patch.object(migrations, "load_migrations", return_value=current[:index]),
            patch.object(schema, "load_migrations", return_value=current[:index]),
        ):
            schema.initialize_sqlserver_core(native.owner, native.identity)
        with open_connection(native.owner, namespace_required=False) as connection:
            uow = SQLServerUnitOfWork(connection)
            events = SQLServerEventStore(connection, uow)
            branes, relations = (
                SQLServerBraneStore(connection, uow),
                SQLServerRelationStore(connection, uow),
            )
            identities = []
            with uow.transaction():
                for key in ("first", "second", "third"):
                    draft = NotificationDraft(
                        source_kind="kernel",
                        source_id="notification.native.backfill",
                        source_key=key,
                        title="Predecessor notice",
                        body="Preserved native data.",
                        severity="info",
                        evidence=(),
                    )
                    event = events.append(
                        event_type=PUBLISHED,
                        actor_id=draft.source_id,
                        source=NOTIFICATION_SOURCE,
                        payload={
                            "schema_version": 1,
                            "notification_id": draft.notification_id,
                            "scope": NOTIFICATION_SCOPE,
                            "revision": 1,
                            "notice": draft.payload(),
                        },
                    )
                    notice = notification_from_event(event, None)
                    project_notification_links(notice, branes, relations)
                    insert(
                        connection,
                        "notifications",
                        {
                            "notification_id": notice.notification_id,
                            **{
                                name: getattr(notice, name)
                                for name in (
                                    "source_kind",
                                    "source_id",
                                    "source_key",
                                    "source_scope",
                                    "release_id",
                                    "title",
                                    "body",
                                    "severity",
                                )
                            },
                            "evidence_json": json.dumps(
                                notice.payload()["evidence"], sort_keys=True
                            ),
                            "published_event_sequence": event.sequence,
                        },
                    )
                    insert(
                        connection,
                        "notification_attention",
                        {
                            "notification_id": notice.notification_id,
                            "recipient_scope": NOTIFICATION_SCOPE,
                            "revision": 1,
                            "last_event_sequence": event.sequence,
                        },
                    )
                    identities.append(notice.notification_id)
                execute(
                    connection,
                    "UPDATE notification_projection SET event_sequence=%(1)s,"
                    "notice_count=3,inbox_count=3,unread_count=3 WHERE singleton=1",
                    (event.sequence,),
                )
            with schema._initialization_lock(connection, native.owner.namespace) as lease:
                self.assertEqual(
                    migrations.run_forward_migrations(
                        connection, require_custody=lease.require_held
                    ),
                    len(current) - index,
                )
            repository = SQLServerNotificationRepository(connection, uow)
            self.assertEqual(
                [item.notification_id for item in repository.list_page().items],
                list(reversed(identities)),
            )
            physical = row(connection, "SELECT * FROM notification_projection_state")
            self.assertEqual(
                tuple(
                    physical[key]
                    for key in (
                        "actual_notices",
                        "actual_attention",
                        "actual_inbox",
                        "actual_unread",
                    )
                ),
                (3, 3, 3, 3),
            )
            before = rows(
                connection, "SELECT * FROM notification_attention ORDER BY notification_id"
            )
            for fault in ("missing", "overflow"):
                with self.subTest(fault=fault):
                    execute(connection, "BEGIN TRANSACTION")
                    if fault == "missing":
                        execute(connection, "DELETE FROM notification_projection_state")
                        invalid = "UPDATE notification_attention SET revision=revision+1"
                    else:
                        execute(
                            connection,
                            "UPDATE notification_attention SET read_event_sequence=last_event_sequence",
                        )
                        execute(
                            connection,
                            "UPDATE notification_projection_state SET actual_unread=9223372036854775807",
                        )
                        invalid = "UPDATE notification_attention SET read_event_sequence=NULL"
                    with self.assertRaises(Error):
                        execute(connection, invalid)
                    with self.assertRaises(Error):
                        execute(connection, "COMMIT TRANSACTION")
                    execute(connection, "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION")
                    self.assertEqual(
                        rows(
                            connection,
                            "SELECT * FROM notification_attention ORDER BY notification_id",
                        ),
                        before,
                    )
                    self.assertEqual(
                        row(connection, "SELECT * FROM notification_projection_state"), physical
                    )
            self.assertEqual(len(repository.list_page().items), 3)
