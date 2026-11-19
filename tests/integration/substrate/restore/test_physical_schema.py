"""An ordinary or joined admission uses the schema audited on its own transport."""

import sqlite3
import unittest
from contextlib import ExitStack, closing
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.relevance.storage.fixture import (
    SelectedMySQLRecordFixture,
    SelectedOracleRecordFixture,
    SelectedPostgreSQLRecordFixture,
    SelectedSQLServerRecordFixture,
)


class PhysicalSchemaContract:
    def advance_foreign_revision(self):
        # Publish the effect of another maintainer without notifying this process's pool.
        engine = self.record_engine
        if engine == "sqlite":
            with closing(sqlite3.connect(self.storage.path)) as connection, connection:
                connection.execute("BEGIN IMMEDIATE").close()
                connection.execute("UPDATE core_schema_current SET revision=revision+1").close()
            return
        prefix = f"branespace.data_layer.{engine}.database."
        with ExitStack() as stack:
            connection = stack.enter_context(import_module(prefix + "connection").open_connection(self.operator))
            if engine == "postgresql":
                schema = import_module(prefix + "schema")
                stack.enter_context(schema._initialization_lock(connection, self.runtime.namespace))
                barrier = "branespace.managed:" + self.runtime.namespace + ":barrier"
                stack.enter_context(schema._custody_lock(connection, barrier))
                connection.execute("UPDATE core_schema_current SET revision=revision+1").close()
                return
            namespace = self.runtime.database if engine == "mysql" else self.runtime.namespace
            lock = import_module(prefix + "locks").session_lock
            for purpose in ("initialization", "managed:barrier"):
                stack.enter_context(lock(connection, namespace, purpose))
            table = "[__core__].core_schema_current" if engine == "sqlserver" else "core_schema_current"
            import_module(prefix + "statements").execute(connection, f"UPDATE {table} SET revision=revision+1")
            if engine == "oracle":
                connection.commit()

    def test_foreign_revision_retires_the_ordinary_lease_and_reaches_joined_admission(self):
        slot = {"mysql": "resources", "sqlserver": "connections"}.get(self.record_engine, "connection_owner")
        owner = getattr(self.storage, slot)
        with patch.object(owner, "require_structure_revision", wraps=owner.require_structure_revision) as checked:
            with self.storage.session(readonly=True) as session:
                original_history = session.admitted_history
            previous = checked.call_args.args[1]
            self.assertIs(type(previous), int)
            self.advance_foreign_revision()
            with (self.assertRaises((TransactionScopeError, CoreStorageUnavailable)),
                  self.storage.session(readonly=True)):
                self.fail("The consumer received the old physical profile")
            self.assertEqual(checked.call_args.args[1], previous + 1)
            with self.storage.session(readonly=True) as session:
                self.assertEqual(session.admitted_history, original_history)
            checked.reset_mock()
            catalog = self.storage.runtime_catalog_facts(expected_history=original_history)
            self.assertEqual(catalog.history, original_history)
            self.assertEqual(checked.call_args.args[1], previous + 1)


class SQLitePhysicalSchemaTests(PhysicalSchemaContract, unittest.TestCase):
    record_engine = "sqlite"

    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        initialize_selected_core(home)
        self.storage = self.enterContext(select_core_storage(home)).conversation_storage()


class PostgreSQLPhysicalSchemaTests(PhysicalSchemaContract, SelectedPostgreSQLRecordFixture):
    pass


class MySQLPhysicalSchemaTests(PhysicalSchemaContract, SelectedMySQLRecordFixture):
    pass


class OraclePhysicalSchemaTests(PhysicalSchemaContract, SelectedOracleRecordFixture):
    pass


class SQLServerPhysicalSchemaTests(PhysicalSchemaContract, SelectedSQLServerRecordFixture):
    pass
