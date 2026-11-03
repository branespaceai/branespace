"""The same schedule archive contract on each independent native database adapter."""

from branespace.data_layer.mysql.runtime.objects import capture_object_roster as mysql_roster
from branespace.data_layer.oracle.runtime.objects import capture_object_roster as oracle_roster
from branespace.data_layer.postgresql.database.object_manifest import (
    capture_object_roster as pg_roster,
)
from branespace.data_layer.sqlserver.runtime.objects import (
    capture_object_roster as sqlserver_roster,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.mysql.test_application_contracts import (
    native_fixture_execute as mysql_execute,
)
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.oracle.test_application_contracts import (
    native_fixture_execute as oracle_execute,
)
from tests.integration.substrate.restore.schedules.contract import (
    NativeScheduleBackupContract,
    verify_native_schedule_heads,
)
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.integration.substrate.restore.sqlserver.test_application_contracts import (
    native_fixture_execute as sqlserver_execute,
)


class PostgreSQLScheduleBackupTests(NativeScheduleBackupContract, PostgreSQLRestoreFixture):
    capture_roster = staticmethod(pg_roster)

    @staticmethod
    def fixture_execute(session, statement, values):
        session._connection.execute(statement.replace("?", "%s"), values)

    def test_native_current_heads_preserve_transactions_and_reject_corruption(self):
        from branespace.data_layer.postgresql.database.connection import open_connection

        verify_native_schedule_heads(
            self,
            dialect="postgresql",
            runtime=lambda: open_connection(self.runtime),
            operator=lambda: open_connection(self.operator),
        )


class OracleScheduleBackupTests(NativeScheduleBackupContract, OracleRestoreFixture):
    capture_roster = staticmethod(oracle_roster)
    fixture_execute = staticmethod(oracle_execute)

    def test_native_current_heads_preserve_transactions_and_reject_corruption(self):
        from branespace.data_layer.oracle.database.connection import open_connection

        verify_native_schedule_heads(
            self,
            dialect="oracle",
            runtime=lambda: open_connection(self.runtime),
            operator=lambda: open_connection(self.operator),
        )


class MySQLScheduleBackupTests(NativeScheduleBackupContract, MySQLRestoreFixture):
    capture_roster = staticmethod(mysql_roster)
    fixture_execute = staticmethod(mysql_execute)

    def test_native_current_heads_preserve_transactions_and_reject_corruption(self):
        from branespace.data_layer.mysql.database.connection import open_connection

        verify_native_schedule_heads(
            self,
            dialect="mysql",
            runtime=lambda: open_connection(self.runtime),
            operator=lambda: open_connection(self.operator),
        )


class SQLServerScheduleBackupTests(NativeScheduleBackupContract, SQLServerRestoreFixture):
    capture_roster = staticmethod(sqlserver_roster)
    fixture_execute = staticmethod(sqlserver_execute)

    def test_native_current_heads_preserve_transactions_and_reject_corruption(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection

        verify_native_schedule_heads(
            self,
            dialect="sqlserver",
            runtime=lambda: open_connection(self.runtime),
            operator=lambda: open_connection(self.operator),
        )
