"""Only disposable selected databases; no configured development home is opened."""

import tempfile
from pathlib import Path
from uuid import uuid4

from branespace.kernel.domain.substrate.storage import CoreStoreIdentity
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.support.substrate.oracle import OracleFixture


class SQLiteVectorFixture:
    def setUp(self):
        import sqlite3

        self.native_error = sqlite3.IntegrityError
        from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
            SQLiteConversationStorageProvider,
        )
        from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap

        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = self.home / "instance.sqlite3"
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "1" * 64)
        SQLiteCoreStorageBootstrap(path).initialize(identity)
        self.provider = SQLiteConversationStorageProvider(path, expected_identity=identity)


class PostgreSQLVectorFixture(PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        import psycopg

        self.native_error = psycopg.Error
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = self.provider()


class OracleVectorFixture(OracleFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.runtime.identity import publish_initial_identity
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        with open_connection(cls.owner) as connection:
            transactions = OracleUnitOfWork(connection)
            with transactions.transaction() as scope:
                publish_initial_identity(
                    connection, transactions, cls.initialization_identity, scope=scope
                )

    def setUp(self):
        import oracledb

        self.native_error = oracledb.DatabaseError
        from branespace.data_layer.oracle.agents.composition.session import (
            OracleConversationProofProvider,
        )

        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = OracleConversationProofProvider(
            self.runtime, self.initialization_identity.store_id
        )
        self.addCleanup(self.provider.close)


class IsolatedOracleVectorFixture(OracleVectorFixture):
    @classmethod
    def setUpClass(cls):
        # Frozen source-wide quarantine belongs to the preserved test history.
        # Each case therefore gets a schema; cleanup never falsifies that history.
        pass

    def setUp(self):
        test_case = self

        class Database(OracleVectorFixture):
            @classmethod
            def addClassCleanup(cls, function, *args, **kwargs):
                test_case.addCleanup(function, *args, **kwargs)

        Database.setUpClass()
        self.owner = Database.owner
        self.runtime = Database.runtime
        self.initialization_identity = Database.initialization_identity
        super().setUp()


class MySQLVectorFixture:
    def setUp(self):
        import pymysql

        self.native_error = pymysql.DatabaseError
        from branespace.data_layer.mysql.agents.composition.session import (
            MySQLConversationProofProvider,
        )
        from tests.support.substrate.mysql import initialize_fixture

        native = initialize_fixture(self)
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = MySQLConversationProofProvider(native.runtime, native.identity.store_id)


class SQLServerVectorFixture:
    def setUp(self):
        import pyodbc

        self.native_error = pyodbc.Error
        from branespace.data_layer.sqlserver.agents.composition.session import (
            SQLServerConversationProofProvider,
        )
        from tests.support.substrate.sqlserver import initialize_fixture

        native = initialize_fixture(self)
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = SQLServerConversationProofProvider(native.runtime, native.identity.store_id)
