"""SQL Server adapter selection, native TLS and password onboarding through HTTP."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.integration.substrate.restore.native.setup import NativeSetupContract
from tests.support.substrate.sqlserver import (
    SQLSERVER_AVAILABLE,
    SQLSERVER_REQUIRED,
    initialize_fixture,
)


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerSetupTests(NativeSetupContract, unittest.TestCase):
    engine = "sqlserver"

    def setUp(self):
        self.native = initialize_fixture(self, initialize=False)

    def destination(self):
        owner, runtime = self.native.owner, self.native.runtime
        return {
            "host": owner.host,
            "port": owner.port,
            "database": owner.database,
            "namespace": owner.namespace,
            "operator_user": owner.user,
            "runtime_user": runtime.user,
            "tls_server_name": owner.tls_server_name,
        }

    def invalid_tls_destination(self):
        return self.destination() | {"tls_server_name": "wrong.invalid"}


class SQLServerSetupAvailabilityTests(unittest.TestCase):
    def test_missing_optional_driver_explains_unavailable_choices_and_keeps_sqlite_default(self):
        from branespace.app.runtime.storage_setup.profiles import setup_catalog
        from branespace.bootstrap.home.paths import ensure_home

        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())).resolve())
        original = importlib.util.find_spec
        with patch(
            "branespace.app.runtime.storage_setup.profiles.importlib.util.find_spec",
            side_effect=lambda name: None if name == "pyodbc" else original(name),
        ):
            catalog = setup_catalog(home)
        choices = [p for p in catalog if p["engine"] == "sqlserver"]
        self.assertEqual(len(choices), 2)
        self.assertTrue(all(not p["available"] for p in choices))
        self.assertTrue(all("pyodbc" in p["unavailable_reason"] for p in choices))
        self.assertEqual([p["engine"] for p in catalog if p["is_default"]], ["sqlite"])

    @unittest.skipUnless(importlib.util.find_spec("pyodbc"), "requires optional ODBC binding")
    def test_missing_native_odbc_driver_explains_unavailable_choices(self):
        from branespace.app.runtime.storage_setup.profiles import setup_catalog
        from branespace.bootstrap.home.paths import ensure_home

        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())).resolve())
        with patch(
            "branespace.data_layer.sqlserver.database.connection.pyodbc.drivers", return_value=[]
        ):
            choices = [p for p in setup_catalog(home) if p["engine"] == "sqlserver"]
        self.assertEqual(len(choices), 2)
        self.assertTrue(all(not p["available"] for p in choices))
        self.assertTrue(all("Microsoft ODBC Driver 18" in p["unavailable_reason"] for p in choices))

    @unittest.skipUnless(importlib.util.find_spec("pyodbc"), "requires optional ODBC binding")
    def test_registered_native_driver_exposes_selectable_choices_without_opening_database(self):
        from branespace.app.runtime.storage_setup.profiles import setup_catalog
        from branespace.bootstrap.home.paths import ensure_home

        home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())).resolve())
        with (
            patch(
                "branespace.data_layer.sqlserver.database.connection.pyodbc.drivers",
                return_value=["ODBC Driver 18 for SQL Server"],
            ),
            patch(
                "branespace.data_layer.sqlserver.database.connection.pyodbc.connect",
                side_effect=AssertionError("Discovery must not open a database"),
            ),
        ):
            choices = [p for p in setup_catalog(home) if p["engine"] == "sqlserver"]
        self.assertEqual(len(choices), 2)
        self.assertTrue(all(p["available"] and p["unavailable_reason"] is None for p in choices))
