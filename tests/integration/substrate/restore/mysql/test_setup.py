"""MySQL adapter selection, native TLS and password onboarding through HTTP."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.integration.substrate.restore.native.setup import NativeSetupContract
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED, initialize_fixture


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLSetupTests(NativeSetupContract, unittest.TestCase):
    engine = "mysql"

    def setUp(self):
        self.native = initialize_fixture(self, initialize=False)

    def destination(self):
        owner, runtime = self.native.owner, self.native.runtime
        return {
            "host": owner.host,
            "port": owner.port,
            "database": owner.database,
            "operator_user": owner.user,
            "runtime_user": runtime.user,
            "operator_account_host": owner.account_host,
            "runtime_account_host": runtime.account_host,
            "tls_root_certificate": str(owner.tls_root_certificate),
            "tls_root_sha256": owner.tls_root_sha256,
        }

    def invalid_tls_destination(self):
        return self.destination() | {"tls_root_sha256": "0" * 64}


class MySQLSetupAvailabilityTests(unittest.TestCase):
    def test_missing_optional_driver_omits_mysql_choices_and_keeps_sqlite_default(self):
        from branespace.app.runtime.storage_setup.profiles import setup_catalog
        from branespace.bootstrap.home.paths import ensure_home

        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())).resolve())
        original = importlib.util.find_spec
        with patch(
            "branespace.app.runtime.storage_setup.profiles.importlib.util.find_spec",
            side_effect=lambda name: None if name == "pymysql" else original(name),
        ):
            catalog = setup_catalog(home)
        self.assertFalse(any(p["engine"] == "mysql" for p in catalog))
        self.assertEqual([p["engine"] for p in catalog if p["is_default"]], ["sqlite"])
