"""Composed native clocks never replace original transaction custody."""

import importlib
import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class NativeClockPartsTests(unittest.TestCase):
    def modules(self):
        for dialect, driver in (
            ("mysql", "pymysql"),
            ("oracle", "oracledb"),
            ("sqlserver", "pyodbc"),
        ):
            if importlib.util.find_spec(driver):
                yield (
                    dialect,
                    importlib.import_module(
                        f"branespace.data_layer.{dialect}.database.change_tracking"
                    ),
                )

    def test_complete_raw_tuple_and_malformed_or_ambiguous_evidence(self):
        for dialect, module in self.modules():
            record = dict(
                record_role="committed_change",
                record_key="1",
                record_position=None,
                committed_change_namespace="selected",
                committed_change_revision=7,
                committed_change_commit_scn=19,
            )
            expected = ("selected", 7, 19) if dialect == "oracle" else ("selected", 7)
            with self.subTest(dialect=dialect):
                self.assertEqual(module.decode_revision((record,)), expected)
                malformed = [(), (record, record), ({},)]
                for name, value in (
                    ("record_role", "storage"),
                    ("record_key", "2"),
                    ("record_position", 0),
                    ("committed_change_namespace", ""),
                    ("committed_change_revision", True),
                    ("committed_change_revision", -1),
                    ("committed_change_revision", None),
                ):
                    malformed.append((record | {name: value},))
                if dialect == "oracle":
                    malformed.extend(
                        (record | {"committed_change_commit_scn": value},)
                        for value in (None, True, -1)
                    )
                for rows in malformed:
                    with self.assertRaises(TransactionScopeError):
                        module.decode_revision(rows)

    def test_original_native_witness_is_required_after_composed_acquisition(self):
        for dialect, module in self.modules():
            with self.subTest(dialect=dialect):
                connection, witness = object(), object()
                transactions = SimpleNamespace(
                    _connection=connection,
                    _scope=None,
                    _observation_witness=Mock(return_value=witness),
                    _read_profile_eligible=Mock(return_value=True),
                )
                self.assertIs(module.revision_witness(connection, transactions), witness)
                module.require_revision_witness(connection, transactions, witness)
                transactions._observation_witness.return_value = object()
                with self.assertRaises(TransactionScopeError):
                    module.require_revision_witness(connection, transactions, witness)
                with self.assertRaises(TransactionScopeError):
                    module.require_revision_witness(connection, transactions, None)
                self.assertIsNone(module.revision_witness(object(), transactions))
                transactions._scope = object()
                self.assertIsNone(module.revision_witness(connection, transactions))
                with self.assertRaises(TransactionScopeError):
                    module.require_revision_witness(connection, transactions, witness)

    def test_ineligible_profile_disables_clock_reuse_without_a_synthetic_witness(self):
        for dialect, module in self.modules():
            with self.subTest(dialect=dialect):
                connection = object()
                transactions = SimpleNamespace(
                    _connection=connection,
                    _scope=None,
                    _observation_witness=Mock(return_value=object()),
                    _read_profile_eligible=Mock(return_value=False),
                )
                if dialect == "sqlserver":
                    # SQL Server's original native witness includes profile admission.
                    transactions._observation_witness.return_value = None
                self.assertIsNone(module.revision_witness(connection, transactions))
