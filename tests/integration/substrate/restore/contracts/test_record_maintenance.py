"""Personal maintenance recovery through real native selected storage and app custody."""

import unittest
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from tests.integration.substrate.restore.contracts.record_maintenance import (
    require_interrupted_record_retry,
)
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class PersonalRecordMaintenanceContract:
    def setUp(self):
        from branespace.app.runtime.storage.selection import (
            _initialize_admitted_core,
            admitted_provider,
            select_core_storage,
        )
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.bootstrap.home.paths import ensure_home
        from branespace.bootstrap.storage.runtime import personal_storage_runtime

        fixture = import_module(
            "tests.support.substrate."
            + ("oracle_identity" if self.dialect == "oracle" else self.dialect)
        )
        native = fixture.initialize_fixture(self, initialize=False)
        self.operator, self.runtime = native.owner, native.runtime
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.home = ensure_home(self.root / "home")
        target_type = getattr(
            import_module(f"branespace.data_layer.{self.dialect}.database.destination"),
            self.prefix + "CoreDestination",
        )
        values = dict(
            host=self.operator.host,
            port=self.operator.port,
            runtime_user=self.runtime.user,
            operator_user=self.operator.user,
            runtime_secret_ref="env:TEST_RUNTIME",
            operator_secret_ref="env:TEST_OPERATOR",
        )
        if self.dialect == "mysql":
            values.update(
                database=self.operator.database,
                runtime_account_host="%",
                operator_account_host="%",
                tls_root_certificate=str(self.operator.tls_root_certificate),
                tls_root_sha256=self.operator.tls_root_sha256,
            )
        elif self.dialect == "oracle":
            values.update(
                namespace=self.operator.namespace,
                service_name=self.operator.service_name,
                transport="local-tcp",
            )
        else:
            values.update(
                namespace=self.operator.namespace,
                database=self.operator.database,
                transport="local-tcp" if self.operator.local_tcp else "tls",
                tls_server_name="" if self.operator.local_tcp else "localhost",
            )
        self.target = target_type(**values)
        passwords = {"TEST_RUNTIME": self.runtime.password, "TEST_OPERATOR": self.operator.password}
        self.vault = SimpleNamespace(
            require_home=lambda home: self.assertEqual(home, self.home),
            read_secret=lambda ref: SimpleNamespace(reveal=passwords[ref.name]),
        )
        with personal_storage_runtime(self.home):
            _initialize_admitted_core(
                self.home,
                admitted_provider(engine=self.dialect),
                destination=self.target.to_bytes(),
                vault=self.vault,
            )
        self.selected = select_core_storage(self.home, vault=self.vault)
        self.addCleanup(self.selected.close)
        with (
            self.selected.conversation_storage().session() as session,
            session.transaction() as scope,
        ):
            initialize_local_identity_in_session(session, scope=scope)

    def test_explicit_retry_rechecks_inputs_without_replaying_settled_native_effects(self):
        require_interrupted_record_retry(self, dialect=self.dialect)


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLRecordMaintenanceTests(PersonalRecordMaintenanceContract, unittest.TestCase):
    dialect, prefix = "mysql", "MySQL"


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleRecordMaintenanceTests(PersonalRecordMaintenanceContract, unittest.TestCase):
    dialect, prefix = "oracle", "Oracle"


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerRecordMaintenanceTests(PersonalRecordMaintenanceContract, unittest.TestCase):
    dialect, prefix = "sqlserver", "SQLServer"
