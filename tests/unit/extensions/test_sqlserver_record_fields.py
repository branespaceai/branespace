"""SQL Server field boundary checks; native SQL semantics need the server probe."""

import unittest
from dataclasses import asdict, replace
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.data_layer.common.domain_record_fields.layout import compile_record_layout
from branespace.data_layer.common.domain_record_fields.rows import (
    content_identity,
    decompose_record,
)
from branespace.data_layer.sqlserver.database.statements import _bind
from branespace.kernel.domain.domain_records.storage import (
    RecordFieldsIntegrityError,
    RecordVersion,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.unit.extensions.test_native_record_fields import (
    PLUGIN,
    record_declaration,
    sample_document,
)


@unittest.skipUnless(find_spec("pyodbc"), "requires the optional SQL Server driver")
class SQLServerRecordFieldBoundaryTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.sqlserver.extensions import domain_records

        self.native = domain_records
        self.connection, self.transactions = object(), Mock()
        self.principal = PrincipalScope(str(uuid4()), str(uuid4()))
        self.layout = compile_record_layout(PLUGIN, record_declaration())
        self.document = sample_document()
        self.version = RecordVersion(
            str(uuid4()),
            1,
            str(uuid4()),
            content_identity(self.layout, self.document),
            str(uuid4()),
        )
        self.fields = self.native.SQLServerRecordFields(
            self.connection,
            transactions=self.transactions,
            layout=self.layout,
            principal=self.principal,
        )
        self.row = self.enterContext(
            patch.object(self.native, "native_row", return_value={"owned": 1})
        )
        self.rows = self.enterContext(patch.object(self.native, "native_rows"))
        self.execute = self.enterContext(patch.object(self.native, "native_execute"))

    def test_private_scope_cannot_be_absent_or_structurally_forged(self):
        for principal in (
            None,
            SimpleNamespace(
                principal_id=self.principal.principal_id,
                private_space_id=self.principal.private_space_id,
            ),
        ):
            with (
                self.subTest(principal=type(principal).__name__),
                self.assertRaises(RecordFieldsIntegrityError),
            ):
                self.native.SQLServerRecordFields(
                    self.connection,
                    transactions=self.transactions,
                    layout=self.layout,
                    principal=principal,
                )
        self.row.assert_not_called()

    def test_transaction_custody_precedes_owner_or_record_reads(self):
        self.transactions.require_writable.side_effect = TransactionScopeError("no writer")
        self.transactions.require_readable.side_effect = TransactionScopeError("no reader")
        with self.assertRaises(TransactionScopeError):
            self.fields.publish(self.version, self.document)
        with self.assertRaises(TransactionScopeError):
            self.fields.read(self.version.key)
        with self.assertRaises(TransactionScopeError):
            self.fields.resolve_version(self.version.record_id, self.version.revision)
        self.row.assert_not_called()
        self.rows.assert_not_called()
        self.execute.assert_not_called()

    def test_foreign_owner_is_rejected_without_fields_or_mutation(self):
        self.row.return_value = None
        with self.assertRaises(RecordFieldsIntegrityError):
            self.fields.read(self.version.key)
        with self.assertRaises(RecordFieldsIntegrityError):
            self.fields.publish(self.version, self.document)
        with self.assertRaises(RecordFieldsIntegrityError):
            self.fields.resolve_version(self.version.record_id, self.version.revision)
        for call in self.row.call_args_list:
            self.assertEqual(
                call.args[2],
                (
                    self.version.record_id,
                    self.principal.principal_id,
                    self.principal.private_space_id,
                ),
            )
        self.rows.assert_not_called()
        self.execute.assert_not_called()

    def test_content_identity_and_typed_version_are_checked_before_insert(self):
        with self.assertRaises(RecordFieldsIntegrityError):
            self.fields.publish(replace(self.version, content_object_id="f" * 64), self.document)
        self.execute.assert_not_called()
        self.row.reset_mock()
        with self.assertRaises(RecordFieldsIntegrityError):
            self.fields.publish(self.version.key, self.document)
        self.row.assert_not_called()

    def test_field_values_remain_bound_odbc_parameters(self):
        document = self.document | {"label": "x');DROP TABLE events;--"}
        version = replace(self.version, content_object_id=content_identity(self.layout, document))
        self.fields.publish(version, document)
        sent = []
        for call in self.execute.call_args_list:
            _, statement, parameters = call.args
            sql, bound = _bind(statement, parameters)
            self.assertNotIn(document["label"], sql)
            self.assertNotIn(document["text"], sql)
            self.assertNotIn("%(", sql)
            self.assertEqual(sql.count("?"), len(bound))
            sent.extend(bound)
        self.assertIn(document["label"], sent)
        self.assertIn(document["text"], sent)
        self.assertIn(2**60 + 1, sent)
        self.assertIn(None, sent)

    def test_native_failure_is_not_retried_or_converted_to_success(self):
        error = RuntimeError("synthetic driver failure")
        self.execute.side_effect = [1, error]
        with self.assertRaises(RuntimeError) as raised:
            self.fields.publish(self.version, self.document)
        self.assertIs(raised.exception, error)
        self.assertEqual(self.execute.call_count, 2)

    def test_resolve_binds_exact_revision_without_reading_payload_or_mutating(self):
        self.row.side_effect = [{"owned": 1}, asdict(self.version)]
        self.assertEqual(
            self.fields.resolve_version(self.version.record_id, self.version.revision),
            self.version,
        )
        _, statement, parameters = self.row.call_args.args
        sql, bound = _bind(statement, parameters)
        self.assertIn("WHERE record_id=? AND revision=?", sql)
        self.assertEqual(bound, (self.version.record_id, self.version.revision))
        self.assertNotIn(self.version.record_id, sql)
        self.rows.assert_not_called()
        self.execute.assert_not_called()

    def test_resolve_rejects_invalid_coordinates_before_database_reads(self):
        for record_id, revision in (
            ("not-a-uuid", 1),
            (self.version.record_id, 0),
            (self.version.record_id, True),
            (self.version.record_id, "1"),
        ):
            with self.subTest(revision=revision), self.assertRaises(ValueError):
                self.fields.resolve_version(record_id, revision)
        self.row.assert_not_called()
        self.rows.assert_not_called()

    def test_resolve_missing_or_wrong_revision_never_substitutes_latest(self):
        self.row.side_effect = [{"owned": 1}, None]
        self.assertIsNone(self.fields.resolve_version(self.version.record_id, 9))
        for change in ({"record_id": str(uuid4())}, {"revision": 2}):
            self.row.side_effect = [{"owned": 1}, asdict(self.version) | change]
            with self.subTest(change=change), self.assertRaises(RecordFieldsIntegrityError):
                self.fields.resolve_version(self.version.record_id, self.version.revision)
        self.rows.assert_not_called()
        self.execute.assert_not_called()

    def prepare_read(self, *, records=None):
        self.row.side_effect = [
            {"owned": 1},
            {
                "record_id": self.version.record_id,
                "revision": 1,
                "content_object_id": self.version.content_object_id,
            },
        ]
        fields = decompose_record(self.layout, self.document).rows
        tables = {table.name: table for table in self.layout.tables}
        source = fields if records is None else records
        self.rows.side_effect = [
            [
                dict(
                    zip(
                        (*table.keys[1:], *table.value_columns),
                        (*item.positions, *item.values),
                        strict=True,
                    )
                )
                for item in source
                if item.table == table.name
            ]
            for table in tables.values()
        ]

    def test_read_reconstructs_exact_native_values_and_binds_a_finite_limit(self):
        self.prepare_read()
        self.assertEqual(dict(self.fields.read(self.version.key)), self.document)
        for call in self.rows.call_args_list:
            _, statement, parameters = call.args
            sql, bound = _bind(statement, parameters)
            self.assertIn("SELECT TOP (?)", sql)
            self.assertEqual(bound[1], self.version.version_id)
            self.assertGreater(bound[0], 0)
            self.assertLessEqual(bound[0], self.native.MAX_FIELD_ROWS + 1)
        self.execute.assert_not_called()

    def test_mismatched_version_does_not_read_any_fields(self):
        self.row.side_effect = [
            {"owned": 1},
            {
                "record_id": str(uuid4()),
                "revision": 1,
                "content_object_id": self.version.content_object_id,
            },
        ]
        with self.assertRaises(RecordFieldsIntegrityError):
            self.fields.read(self.version.key)
        self.rows.assert_not_called()

    def test_missing_nested_rows_and_excess_rows_are_not_silently_accepted(self):
        fields = decompose_record(self.layout, self.document).rows
        self.prepare_read(records=fields[:-1])
        with self.assertRaises(RecordFieldsIntegrityError):
            self.fields.read(self.version.key)
        self.prepare_read()
        with (
            patch.object(self.native, "MAX_FIELD_ROWS", 0),
            self.assertRaises(RecordFieldsIntegrityError),
        ):
            self.fields.read(self.version.key)
        self.assertEqual(self.rows.call_args.args[2], (self.version.version_id, 1))


@unittest.skipUnless(find_spec("pyodbc"), "requires the optional SQL Server driver")
class SQLServerSelectedRecordPortTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.sqlserver.extensions import domain_records, record_recovery
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest

        self.native = domain_records
        self.connection, self.transactions, self.ownership = object(), Mock(), Mock()
        self.principal = PrincipalScope(str(uuid4()), str(uuid4()))
        self.request = RecordSchemaRequest(
            PLUGIN, "1.0.0", "sha256:" + "a" * 64, None, (record_declaration(),)
        )
        self.port = self.native.SQLServerDomainRecordFieldStore(
            self.connection,
            transactions=self.transactions,
            ownership=self.ownership,
        ).for_private_scope(self.principal)
        self.catalog = Mock()
        self.catalog.plan.side_effect = record_recovery.schema_plan
        self.catalog.preparation.return_value = {"completion_event_id": "settled"}
        self.catalog.layout.return_value = {"completion_event_id": "settled"}
        self.enterContext(patch.object(record_recovery, "SchemaCatalog", return_value=self.catalog))
        self.fields = self.enterContext(patch.object(self.native, "SQLServerRecordFields"))

    def test_read_rechecks_current_owner_and_receipt_with_pure_compilation_reuse(self):
        for _ in range(2):
            self.port.read(
                request=self.request, record_type_id="fixture.entry.v1", version="version"
            )
        self.assertEqual(self.catalog.preparation.call_count, 2)
        self.assertEqual(self.catalog.layout.call_count, 2)
        self.assertEqual(self.ownership.require_private_scope.call_count, 3)
        self.fields.assert_called_with(
            self.connection,
            transactions=self.transactions,
            layout=self.port._compiled.layouts[0],
            principal=self.principal,
        )
        self.assertEqual(self.fields.return_value.read.call_count, 2)

    def test_unsettled_preparation_or_layout_never_opens_native_fields(self):
        for target in (self.catalog.preparation, self.catalog.layout):
            original = target.return_value
            for state in (None, {"completion_event_id": None}):
                target.return_value = state
                with (
                    self.subTest(state=state),
                    self.assertRaises(self.native.RecordSchemaUnavailable),
                ):
                    self.port.read(
                        request=self.request, record_type_id="fixture.entry.v1", version="version"
                    )
            target.return_value = original
        self.fields.assert_not_called()

    def test_undeclared_record_type_and_unbound_private_scope_are_rejected(self):
        with self.assertRaises(self.native.RecordSchemaUnavailable):
            self.port.read(
                request=self.request, record_type_id="foreign.type.v1", version="version"
            )
        unbound = self.native.SQLServerDomainRecordFieldStore(
            self.connection,
            transactions=self.transactions,
            ownership=self.ownership,
        )
        with self.assertRaises(self.native.RecordSchemaUnavailable):
            unbound.read(request=self.request, record_type_id="fixture.entry.v1", version="version")
        self.fields.assert_not_called()

    def test_foreign_transaction_or_owner_stops_before_receipt_and_dml(self):
        self.transactions.require_active_for_connection.side_effect = TransactionScopeError(
            "foreign writer"
        )
        with self.assertRaises(TransactionScopeError):
            self.port.publish(
                request=self.request,
                record_type_id="fixture.entry.v1",
                version="version",
                document={},
                scope="foreign",
            )
        self.catalog.preparation.assert_not_called()
        self.ownership.require_private_scope.side_effect = self.native.RecordSchemaUnavailable(
            "foreign owner"
        )
        with self.assertRaises(self.native.RecordSchemaUnavailable):
            self.port.read(
                request=self.request, record_type_id="fixture.entry.v1", version="version"
            )
        self.fields.assert_not_called()

    def test_resolve_requires_current_receipt_and_exact_declared_type(self):
        arguments = dict(
            request=self.request,
            record_type_id="fixture.entry.v1",
            record_id=str(uuid4()),
            revision=1,
        )
        self.port.resolve_version(**arguments)
        self.fields.return_value.resolve_version.assert_called_once_with(arguments["record_id"], 1)
        self.fields.reset_mock()
        with self.assertRaises(self.native.RecordSchemaUnavailable):
            self.port.resolve_version(**(arguments | {"record_type_id": "foreign.type.v1"}))
        self.catalog.preparation.return_value = {"completion_event_id": None}
        with self.assertRaises(self.native.RecordSchemaUnavailable):
            self.port.resolve_version(**arguments)
        self.fields.assert_not_called()

    def test_schema_inspection_requires_current_read_custody(self):
        self.transactions.require_readable.side_effect = TransactionScopeError("no snapshot")
        with self.assertRaises(TransactionScopeError):
            self.port.require_prepared(self.request)
        self.catalog.require_prepared.assert_not_called()
