"""MySQL's fixed read has checked cleanup and no generic callback interface."""

import unittest
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.data_layer.mysql.extensions.preparation_changes import (
    MySQLProfilePreparationChangeReader,
)
from branespace.data_layer.mysql.transactions import fixed_reads as refresh_reads
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.ports.substrate.transactions import (
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from tests.unit.substrate.storage.authorization import test_closed_reads as oracle


class MySQLSingleMemoryProgramTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.common.transactions.fact_readers import FactComponents

        self.components = FactComponents("mysql")
        self.connection = SimpleNamespace(thread_id=Mock(return_value=7))
        self.destination = SimpleNamespace(database="selected", user="runtime", account_host="%")
        self.record = dict(
            single_connection=7,
            single_database="selected",
            single_principal="runtime@%",
            single_roles="NONE",
            single_autocommit=1,
            single_isolation="REPEATABLE-READ",
            single_maintenance=None,
            payload="raw",
        )
        self.components.read = Mock(return_value=(self.record,))

    def program(self):
        from branespace.data_layer.mysql.transactions.memory_reads import _OneProgram

        return _OneProgram(self.components, self.connection, self.destination)

    def test_one_program_keeps_context_in_same_result_and_cannot_dispatch_twice(self):
        program = self.program()
        self.assertEqual(
            program.read(self.connection, "WITH fixed AS (SELECT 1) SELECT * FROM fixed", {}),
            ({"payload": "raw"},),
        )
        statement = self.components.read.call_args.args[1]
        self.assertTrue(statement.startswith("SELECT fact.*, CONNECTION_ID()"))
        self.assertIn("IS_USED_LOCK", statement)
        self.assertIn(" FROM (WITH fixed AS (SELECT 1) SELECT * FROM fixed) fact", statement)
        self.assertIn("single_connection", self.record)
        with self.assertRaises(TransactionScopeError):
            program.read(self.connection, "SELECT 1", {})
        self.components.read.assert_called_once()

    def test_foreign_connection_and_missing_or_substituted_context_cannot_publish(self):
        with self.assertRaises(TransactionScopeError):
            self.program().read(object(), "SELECT 1", {})
        self.components.read.assert_not_called()
        for key in tuple(self.record):
            if key == "payload":
                continue
            for value in (object(), True):
                with self.subTest(key=key, value_type=type(value).__name__):
                    self.components.read.return_value = (dict(self.record, **{key: value}),)
                    with self.assertRaises(TransactionScopeError):
                        self.program().read(self.connection, "SELECT 1", {})
            missing = dict(self.record)
            del missing[key]
            self.components.read.return_value = (missing,)
            with self.assertRaises(TransactionScopeError):
                self.program().read(self.connection, "SELECT 1", {})
        self.components.read.return_value = ()
        with self.assertRaises(TransactionScopeError):
            self.program().read(self.connection, "SELECT 1", {})

    def test_failed_dispatch_and_replaced_connection_cannot_rebaseline_or_retry(self):
        program = self.program()
        self.components.read.side_effect = OSError("native read failed")
        with self.assertRaises(OSError):
            program.read(self.connection, "SELECT 1", {})
        with self.assertRaises(TransactionScopeError):
            program.read(self.connection, "SELECT 1", {})
        self.components.read.assert_called_once()
        self.components.read.side_effect = None
        self.connection.thread_id.side_effect = (7, 8)
        with self.assertRaises(TransactionScopeError):
            self.program().read(self.connection, "SELECT 1", {})

    def test_original_fact_bound_and_role_admission_remain_mandatory(self):
        from branespace.data_layer.common.transactions.fact_readers import MAX_FACT_ROWS
        from branespace.data_layer.mysql.runtime.privileges import _grants
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        del self.components.read
        with (
            patch.object(
                self.components.statements,
                "rows",
                return_value=(self.record,) * (MAX_FACT_ROWS + 1),
            ),
            self.assertRaises(ValueError),
        ):
            self.program().read(self.connection, "SELECT 1", {})
        with (
            patch(
                "branespace.data_layer.mysql.runtime.privileges.rows",
                return_value=({"grant": "GRANT `role`@`%` TO `runtime`@`%`"},),
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            tuple(_grants(self.connection))

    def test_only_exact_selected_owner_routes_and_failure_never_falls_back(self):
        from branespace.data_layer.mysql.agents.composition.provider import (
            MySQLConversationProofProvider,
        )
        from branespace.data_layer.mysql.transactions import memory_reads
        from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections
        from branespace.kernel.domain.substrate.storage import (
            CoreStorageRevision,
            CoreStoreIdentity,
        )

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "0" * 64)
        revision = CoreStorageRevision(identity, 1, "1" * 64, identity.bootstrap_digest)
        resources = object.__new__(MySQLRuntimeConnections)
        selected = MySQLConversationProofProvider(
            self.destination, identity.store_id, expected_revision=revision, resources=resources
        )
        fallback = Mock(return_value="generic")
        with (
            patch(
                "branespace.data_layer.common.agent_custody.memory_currentness.read."
                "acquire_memory_participant_facts",
                fallback,
            ),
            patch.object(
                memory_reads, "acquire", side_effect=TransactionScopeError("closed failure")
            ) as fixed,
        ):
            with self.assertRaises(TransactionScopeError):
                selected.memory_participant_facts(object())
            fixed.assert_called_once()
            fallback.assert_not_called()
            for options in (
                {"resources": None},
                {"resources": object()},
                {"expected_revision": None},
            ):
                from dataclasses import replace

                candidate = replace(selected, **options)
                self.assertEqual(candidate.memory_participant_facts(object()), "generic")

            class CustomProvider(MySQLConversationProofProvider):
                pass

            custom = CustomProvider(
                self.destination, identity.store_id, expected_revision=revision, resources=resources
            )
            self.assertEqual(custom.memory_participant_facts(object()), "generic")
            self.assertEqual(fallback.call_count, 4)


class MySQLClosedConfirmationTests(oracle.OracleClosedConfirmationTests):
    reader_type = MySQLProfilePreparationChangeReader
    dialect = "mysql"

    def test_closed_admission_failure_discards_transport_without_retry_or_result(self):
        from branespace.data_layer.common.transactions.admission import CurrentStorageObservation
        from branespace.data_layer.mysql.runtime import history
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangeCursor,
            ProfilePreparationChangesUnavailable,
        )

        self.owner.restrict_to_current_admission()
        cursor = ProfilePreparationChangeCursor(
            self.identity.store_id, self.history.history_id, 0, None, None, None
        )
        result = CurrentStorageObservation(self.history, None, cursor)

        @contextmanager
        def failed_cleanup(_transactions):
            yield
            raise TransactionRollbackOutcomeUnknownError("synthetic cleanup loss")

        for value, snapshot in ((object(), nullcontext), (result, failed_cleanup)):
            failed_leases = []

            @contextmanager
            def borrowed(*, require_cleanup, failed_leases=failed_leases):
                self.assertTrue(require_cleanup)
                try:
                    yield object()
                except BaseException:
                    failed_leases.append(True)
                    raise

            with (
                self.subTest(cleanup=snapshot.__name__),
                patch.object(self.owner, "_open", borrowed),
                patch.object(refresh_reads, "_snapshot", snapshot),
                patch.object(history, "_read_current_admission", return_value=value) as query,
                self.assertRaises(ProfilePreparationChangesUnavailable),
            ):
                self.owner.observe_current(cursor=cursor)
            query.assert_called_once()
            self.assertEqual(failed_leases, [True])


class MySQLClosedReadLifetimeTests(unittest.TestCase):
    def setUp(self):
        self.connection = SimpleNamespace(server_status=0, get_autocommit=Mock(return_value=True))
        self.connection.rollback = Mock(side_effect=self.rolled_back)
        self.manager = MySQLUnitOfWork(self.connection, readonly=True)
        self.statements = []
        self.enterContext(patch.object(refresh_reads, "execute", self.execute))

    def execute(self, connection, statement):
        self.assertIs(connection, self.connection)
        self.statements.append(statement)
        if statement.startswith("START"):
            connection.server_status = 8193

    def rolled_back(self):
        self.connection.server_status = 0

    def test_snapshot_sets_its_isolation_and_cleans_up_before_releasing_result(self):
        with refresh_reads._snapshot(self.manager):
            self.assertTrue(self.manager._reading)
        self.assertEqual(
            self.statements,
            [
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ",
                "START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY",
            ],
        )
        self.connection.rollback.assert_called_once()
        self.assertFalse(self.manager._reading)
        self.assertIsNone(self.manager._read_thread)
        self.assertEqual(self.connection.server_status, 0)

    def test_ended_transaction_or_lost_readonly_flag_retires_owner(self):
        for status in (0, 1, 8192):
            with self.subTest(status=status):
                manager = MySQLUnitOfWork(self.connection, readonly=True)
                with self.assertRaises(TransactionScopeError), refresh_reads._snapshot(manager):
                    self.connection.server_status = status
                self.assertTrue(manager._observation_retired)
                with self.assertRaises(TransactionScopeError), refresh_reads._snapshot(manager):
                    self.fail("Retired participant was reused")

    def test_rollback_failure_withholds_result_and_retires_owner(self):
        self.connection.rollback.side_effect = RuntimeError("synthetic rollback loss")
        with self.assertRaises(TransactionRollbackOutcomeUnknownError):
            with refresh_reads._snapshot(self.manager):
                pass
            self.fail("Result escaped failed cleanup")
        self.assertTrue(self.manager._uncertain)
        self.assertTrue(self.manager._observation_retired)

    def test_unacknowledged_begin_still_cleans_up_and_cannot_enter_body(self):
        with (
            patch.object(
                refresh_reads, "execute", side_effect=RuntimeError("synthetic begin loss")
            ),
            self.assertRaises(RuntimeError),
            refresh_reads._snapshot(self.manager),
        ):
            self.fail("Unacknowledged begin entered read body")
        self.connection.rollback.assert_called_once()
        self.assertTrue(self.manager._observation_retired)
