"""SQL Server operator custody and preparation ordering; native DDL needs its fixture."""

import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaRequest,
    RecordSchemaUnavailable,
)
from branespace.kernel.domain.substrate.storage import CoreStorageRevision, CoreStoreIdentity
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.unit.extensions.test_native_record_fields import PLUGIN, record_declaration


@unittest.skipUnless(find_spec("pyodbc"), "requires the optional SQL Server driver")
class SQLServerRecordPreparationTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.common.transactions.schema_current import maintenance
        from branespace.data_layer.sqlserver.extensions import record_preparation
        from branespace.data_layer.sqlserver.runtime import privileges

        self.native = record_preparation
        self.connection = object()
        self.request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (record_declaration(),)
        )
        from branespace.data_layer.sqlserver.extensions.record_schema import schema_plan

        self.plan = schema_plan(self.request)
        self.runtime = SimpleNamespace(user="runtime_test")
        self.events = []
        self.commit_error = None
        self.phase = 0

        @contextmanager
        def transaction():
            self.phase += 1
            phase = self.phase
            self.events.append(("begin", phase))
            try:
                yield "scope"
            except BaseException:
                self.events.append(("rollback", phase))
                raise
            else:
                if phase == 2 and self.commit_error is not None:
                    self.events.append(("unknown", phase))
                    raise self.commit_error
                self.events.append(("commit", phase))

        self.transactions = Mock()
        self.transactions.transaction = transaction
        self.change = object()
        self.runtime_connection = object()
        self.enterContext(
            patch.object(
                self.native, "open_connection", return_value=nullcontext(self.runtime_connection)
            )
        )

        def begin(connection, dialect):
            self.assertIs(connection, self.connection)
            self.assertEqual(dialect, "sqlserver")
            self.events.append(("invalidate_profile", self.phase))
            return self.change

        def complete(connection, dialect, change, *, transactions, scope):
            self.assertIs(connection, self.connection)
            self.assertEqual(dialect, "sqlserver")
            self.assertIs(change, self.change)
            self.assertIs(transactions, self.transactions)
            self.assertEqual(scope, "scope")
            self.events.append(("publish_profile", self.phase))

        def check_privileges(connection, runtime):
            self.assertIs(connection, self.runtime_connection)
            self.assertIs(runtime, self.runtime)
            self.events.append(("verify_runtime", self.phase))

        self.enterContext(patch.object(maintenance, "begin_profile_change", side_effect=begin))
        self.enterContext(
            patch.object(maintenance, "complete_profile_change", side_effect=complete)
        )
        self.enterContext(
            patch.object(privileges, "require_runtime_privileges", side_effect=check_privileges)
        )
        self.enterContext(
            patch.object(self.native, "SQLServerUnitOfWork", return_value=self.transactions)
        )
        self.journal = Mock()
        self.journal.plan.return_value = self.plan
        self.enterContext(patch.object(self.native, "SchemaJournal", return_value=self.journal))
        self.journal.enter.side_effect = lambda plan, scope: self.events.append(
            ("intent", self.phase)
        )
        self.receipt = object()

        def materialize(plan, *, progress=None):
            self.events.append(("ddl_and_receipt", self.phase))
            return self.receipt

        self.journal.materialize.side_effect = materialize
        self.require_current = Mock(
            side_effect=lambda tx: self.events.append(("custody", self.phase))
        )

    def prepare(self):
        return self.native.prepare_under_custody(
            self.connection, self.runtime, self.request, self.require_current
        )

    def test_intent_commits_before_atomic_ddl_with_current_custody_checked_before_each_commit(self):
        self.assertIs(self.prepare(), self.receipt)
        self.assertEqual(
            self.events,
            [
                ("begin", 1),
                ("custody", 1),
                ("intent", 1),
                ("custody", 1),
                ("commit", 1),
                ("invalidate_profile", 1),
                ("begin", 2),
                ("custody", 2),
                ("ddl_and_receipt", 2),
                ("custody", 2),
                ("commit", 2),
                ("verify_runtime", 2),
                ("begin", 3),
                ("custody", 3),
                ("publish_profile", 3),
                ("commit", 3),
            ],
        )
        for call in self.require_current.call_args_list:
            self.assertIs(call.args[0], self.transactions)

    def test_lost_initial_custody_prevents_intent_and_ddl(self):
        self.require_current.side_effect = RecordSchemaUnavailable("lost custody")
        with self.assertRaises(RecordSchemaUnavailable):
            self.prepare()
        self.journal.enter.assert_not_called()
        self.journal.materialize.assert_not_called()
        self.assertEqual(self.events, [("begin", 1), ("rollback", 1)])

    def test_native_ddl_failure_rolls_back_once_and_does_not_retry(self):
        failure = self.native.Error("synthetic DDL failure")
        self.journal.materialize.side_effect = failure
        with self.assertRaises(RecordSchemaUnavailable) as error:
            self.prepare()
        self.assertIs(error.exception.__cause__, failure)
        self.assertEqual(self.events[-1], ("rollback", 2))
        self.journal.materialize.assert_called_once()
        self.assertEqual(self.phase, 2)

    def test_unknown_commit_is_preserved_without_a_success_receipt(self):
        self.commit_error = TransactionCommitOutcomeUnknownError("synthetic unknown commit")
        with self.assertRaises(TransactionCommitOutcomeUnknownError) as error:
            self.prepare()
        self.assertIs(error.exception, self.commit_error)
        self.assertEqual(self.events[-1], ("unknown", 2))
        self.journal.materialize.assert_called_once()

    def test_lost_custody_after_ddl_prevents_commit(self):
        self.require_current.side_effect = [
            None,
            None,
            None,
            RecordSchemaUnavailable("lost custody"),
        ]
        with self.assertRaises(RecordSchemaUnavailable):
            self.prepare()
        self.assertEqual(self.events[-1], ("rollback", 2))
        self.assertNotIn(("commit", 2), self.events)

    def test_operator_and_runtime_must_be_separate_accounts_on_exact_transport_and_database(self):
        from branespace.data_layer.sqlserver.database.connection import SQLServerDestination

        owner = SQLServerDestination(
            "127.0.0.1", 1433, "coredb", "dbo", "operator", lambda: "unused", local_tcp=True
        )
        runtime = replace(owner, user="runtime")
        with self.assertRaises(ValueError):
            replace(runtime, namespace="other")
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "1" * 64)
        revision = CoreStorageRevision(identity, 1, "2" * 64, identity.bootstrap_digest)
        self.native.SQLServerRecordSchemaMaintenance(owner, runtime, revision)
        for candidate in (
            owner,
            replace(runtime, database="otherdb"),
            replace(runtime, local_tcp=False),
            replace(runtime, tls_server_name="different"),
        ):
            with self.subTest(candidate=candidate.user), self.assertRaises(RecordSchemaUnavailable):
                self.native.SQLServerRecordSchemaMaintenance(owner, candidate, revision)
        with self.assertRaises(RecordSchemaUnavailable):
            self.native.SQLServerRecordSchemaMaintenance(owner, runtime, object())


@unittest.skipUnless(find_spec("pyodbc"), "requires the optional SQL Server driver")
class SQLServerMaterializationTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.sqlserver.extensions import record_preparation

        self.native = record_preparation
        self.connection, self.transactions = object(), Mock()
        declarations = (record_declaration(reference=True), record_declaration("target"))
        self.request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, declarations
        )
        from branespace.data_layer.sqlserver.extensions.record_schema import schema_plan

        self.plan = schema_plan(self.request)
        self.journal = self.native.SchemaJournal(
            self.connection, self.transactions, SimpleNamespace(user="runtime_test")
        )
        self.journal.layout = Mock(
            side_effect=lambda layout, objects: {
                "runtime_user": "runtime_test",
                "completion_event_id": None,
                "layout_brane_id": layout.root.name,
            }
        )
        self.journal.preparation = Mock(
            return_value={"completion_event_id": None, "preparation_brane_id": "fixture.prep"}
        )
        self.journal.append = Mock(return_value=SimpleNamespace(id=str(uuid4())))
        self.journal.require_prepared = Mock(return_value="receipt")
        self.catalog = self.enterContext(
            patch.object(self.native, "admitted_catalog", return_value={"record_fields": []})
        )
        self.execute = self.enterContext(patch.object(self.native, "execute", return_value=1))
        self.enterContext(patch.object(self.native, "read_catalog", return_value={}))
        self.enterContext(
            patch.object(self.native, "record_catalog", return_value={"native": "facts"})
        )
        self.grants = self.enterContext(patch.object(self.native, "require_grants"))

    def test_enter_records_branes_events_and_normalized_rows_with_bound_values(self):
        from branespace.data_layer.sqlserver.database.statements import _bind

        self.catalog.return_value = {"tables": [], "programs": [], "record_fields": []}
        self.journal.preparation.return_value = None
        self.journal.layout.side_effect = None
        self.journal.layout.return_value = None
        self.journal.registry = Mock()
        self.journal.registry.create_brane_in_current_transaction.side_effect = lambda **kwargs: (
            SimpleNamespace(id=str(uuid4()))
        )
        self.journal.append.side_effect = lambda *args: SimpleNamespace(id=str(uuid4()))
        with patch.object(self.native, "row", return_value=None):
            self.journal.enter(self.plan, "scope")
        expected_objects = sum(map(len, self.plan.objects))
        self.assertEqual(self.execute.call_count, expected_objects + 2 * len(self.plan.layouts) + 1)
        self.assertEqual(self.journal.append.call_count, len(self.plan.layouts) + 1)
        self.transactions.require_active_for_connection.assert_called_once_with(
            "scope", connection=self.connection
        )
        values = []
        for call in self.execute.call_args_list:
            connection, statement, parameters = call.args
            self.assertIs(connection, self.connection)
            self.assertTrue(statement.startswith("INSERT INTO [__core__].[plugin_record_"))
            sql, bound = _bind(statement, parameters)
            self.assertEqual(sql.count("?"), len(bound))
            self.assertNotIn(self.request.manifest_digest, sql)
            values.extend(bound)
        self.assertIn(self.request.manifest_digest, values)
        self.assertIn(self.request.plugin_id, values)
        self.assertEqual(
            sum(isinstance(value, bytes) and len(value) == 32 for value in values),
            len(self.plan.layouts),
        )

    def test_type_identity_conflict_is_rejected_before_any_new_intent(self):
        self.catalog.return_value = {"tables": [], "programs": [], "record_fields": []}
        self.journal.preparation.return_value = None
        self.journal.layout.side_effect = None
        self.journal.layout.return_value = None
        with (
            patch.object(self.native, "row", return_value={"exists": 1}),
            self.assertRaises(RecordSchemaUnavailable),
        ):
            self.journal.enter(self.plan, "scope")
        self.execute.assert_not_called()
        self.journal.append.assert_not_called()

    def test_stable_targets_precede_dependent_ddl_and_grants_precede_settlement(self):
        self.assertEqual(self.journal.materialize(self.plan), "receipt")
        sql = [call.args[1] for call in self.execute.call_args_list]
        targets = {layout.root.name + "_id" for layout in self.plan.layouts}
        first = [obj.sql for objects in self.plan.objects for obj in objects if obj.name in targets]
        self.assertEqual(sql[: len(first)], first)
        grants = [i for i, statement in enumerate(sql) if statement.startswith("GRANT")]
        settlements = [
            i for i, statement in enumerate(sql) if statement.startswith("UPDATE plugin_record")
        ]
        self.assertTrue(grants and settlements and max(grants) < min(settlements))
        self.assertTrue(all("GRANT SELECT,INSERT ON OBJECT::" in sql[index] for index in grants))
        self.assertEqual(self.grants.call_count, len(self.plan.layouts))
        self.transactions.require_writable.assert_called_once_with(self.connection)

    def test_unexplained_partial_ddl_prevents_any_effect(self):
        self.catalog.side_effect = RecordSchemaUnavailable("unsettled native object")
        with self.assertRaises(RecordSchemaUnavailable):
            self.journal.materialize(self.plan)
        self.execute.assert_not_called()
        self.journal.append.assert_not_called()

    def test_foreign_runtime_binding_prevents_ddl(self):
        self.journal.layout.return_value = {"runtime_user": "foreign", "completion_event_id": None}
        self.journal.layout.side_effect = None
        with self.assertRaises(RecordSchemaUnavailable):
            self.journal.materialize(self.plan)
        self.execute.assert_not_called()

    def test_settled_schema_reuses_receipt_without_replaying_ddl_or_grants(self):
        self.journal.layout.side_effect = lambda layout, objects: {
            "runtime_user": "runtime_test",
            "completion_event_id": "settled",
        }
        self.journal.preparation.return_value = {"completion_event_id": "settled"}
        steps = []
        self.assertEqual(
            self.journal.materialize(self.plan, progress=lambda *step: steps.append(step)),
            "receipt",
        )
        self.assertEqual(steps, [(0, 1), (1, 1)])
        self.journal.require_prepared.assert_called_once_with(self.request)
        self.catalog.assert_not_called()
        self.execute.assert_not_called()
        self.grants.assert_not_called()
        self.journal.append.assert_not_called()

    def test_receipt_update_must_change_one_row(self):
        self.execute.side_effect = lambda connection, sql, *args: (
            0 if sql.startswith("UPDATE plugin_record") else 1
        )
        with self.assertRaises(RecordSchemaUnavailable):
            self.journal.materialize(self.plan)
        self.journal.require_prepared.assert_not_called()

    def test_driver_failure_stops_before_receipt_publication(self):
        self.execute.side_effect = self.native.Error("synthetic native failure")
        with self.assertRaises(self.native.Error):
            self.journal.materialize(self.plan)
        self.execute.assert_called_once()
        self.journal.append.assert_not_called()


@unittest.skipUnless(find_spec("pyodbc"), "requires the optional SQL Server driver")
class SQLServerRecordPrivilegeTests(unittest.TestCase):
    def test_runtime_cannot_mutate_preparation_journal_or_get_update_delete_on_field_tables(self):
        from branespace.data_layer.sqlserver.runtime import privileges

        connection, runtime = object(), SimpleNamespace(namespace="core")
        journal = sorted(privileges._RECORD_PREPARATION_TABLES)
        table = "dr_" + "a" * 52
        permissions = {name: {"SELECT"} for name in journal} | {table: {"SELECT", "INSERT"}}
        facts = {
            "permissions": {"SCHEMA": {"VIEW DEFINITION"}},
            "objects": {(name, "U"): values for name, values in permissions.items()},
        }
        with (
            patch.object(privileges, "_require_base"),
            patch.object(privileges, "_privilege_inventory", return_value=facts),
            patch.object(privileges, "_prepared_tables", return_value={table}),
        ):
            privileges.require_runtime_privileges(connection, runtime)
            for name in [*journal, table]:
                for extra in ("UPDATE", "DELETE", "ALTER"):
                    permissions[name].add(extra)
                    with (
                        self.subTest(name=name, extra=extra),
                        self.assertRaises(privileges.CoreStorageUnavailable),
                    ):
                        privileges.require_runtime_privileges(connection, runtime)
                    permissions[name].remove(extra)

    def test_managed_preparation_requires_live_exclusion_and_a_settled_migration_phase(self):
        from branespace.data_layer.sqlserver.extensions import record_preparation
        from branespace.data_layer.sqlserver.runtime.namespace import SQLServerMaintenanceSession
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

        connection, runtime, custody = object(), object(), Mock()
        session = SQLServerMaintenanceSession(connection, runtime, custody)
        session.require_settled = Mock()
        with patch.object(
            record_preparation, "prepare_under_custody", return_value="receipt"
        ) as prepare:
            self.assertEqual(session.prepare_record_schema("request"), "receipt")
            session.require_settled.assert_called_once()
            prepare.call_args.args[3]("transactions")
            custody.assert_called_once()
            session._closed = True
            with self.assertRaises(NamespaceAdmissionError):
                prepare.call_args.args[3]("transactions")
            session._closed = False
            session.require_settled.side_effect = NamespaceAdmissionError("unsettled migration")
            prepare.reset_mock()
            with self.assertRaises(NamespaceAdmissionError):
                session.prepare_record_schema("request")
            prepare.assert_not_called()
