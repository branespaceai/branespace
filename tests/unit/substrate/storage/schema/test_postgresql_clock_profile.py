"""Physical clock eligibility validates packaged trigger structure, without I/O."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.data_layer.common.transactions.schema_current import (
    maintenance as schema_maintenance,
)
from branespace.data_layer.postgresql.database import migrations
from branespace.data_layer.postgresql.runtime import privileges
from branespace.data_layer.postgresql.transactions import change_tracking
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class PostgreSQLPhysicalClockProfileTests(unittest.TestCase):
    def setUp(self):
        self.body = "BEGIN RETURN NULL; END"
        self.connection, self.destination = Mock(), object()
        self.head = self.enterContext(
            patch.object(schema_maintenance, "_head", return_value={"complete": 1, "revision": 1})
        )
        self.privileges = self.enterContext(patch.object(privileges, "require_runtime_privileges"))
        self.enterContext(
            patch.object(
                migrations,
                "load_migrations",
                return_value=(
                    SimpleNamespace(
                        version="0032", source=f"prefix $clock${self.body}$clock$ suffix"
                    ),
                ),
            )
        )

    def record(self, table="events", **changes):
        return dict(
            dict(
                table_name=table,
                tgname=change_tracking.TRIGGER_NAME,
                tgtype=30,
                tgenabled="O",
                tgnargs=0,
                tgargs=b"",
                tgqual=None,
                proname=change_tracking.FUNCTION_NAME,
                pronargs=0,
                trigger_function=True,
                prosecdef=True,
                proconfig=["search_path=pg_catalog"],
                prosrc=self.body,
                lanname="plpgsql",
                same_namespace=True,
            ),
            **changes,
        )

    def audit(self, *records):
        self.connection.execute.return_value.fetchall.return_value = records
        return change_tracking.require_physical_mutation_profile(self.connection, self.destination)

    def test_missing_duplicate_or_uninstrumented_table_refuses_profile(self):
        for records in (
            (),
            (self.record(), self.record()),
            (self.record(), self.record("new_table", proname=None)),
        ):
            with self.subTest(records=len(records)), self.assertRaises(TransactionScopeError):
                self.audit(*records)
