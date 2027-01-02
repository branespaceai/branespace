"""SQL Server setup over its authorized HTTP surface, using synthetic ODBC observations."""

import json
import tempfile
import unittest
from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.bootstrap.adapters.secrets.boot_credentials import BootCredentialVault
from branespace.bootstrap.storage.credential_intents import read_setup_custody
from branespace.bootstrap.storage.files import read_bindings
from tests.integration.governance.secrets.test_storage_setup_operations import OwnedAPI
from tests.integration.substrate.restore.native.setup import NativeSetupContract

ACCEPT = 'application/json; profile="branespace.storage-setup.sqlserver.v1"'
CURRENT = 'application/json; profile="branespace.storage-setup.diagnostics.v2"'


@unittest.skipUnless(find_spec("pyodbc"), "requires the optional SQL Server driver")
class SQLServerSetupDiagnosticsTests(unittest.TestCase):
    _open_setup = NativeSetupContract._open_setup
    _post = NativeSetupContract._post

    def setUp(self):
        from branespace.data_layer.sqlserver.database import connection as driver

        self.driver = driver
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        self.api = OwnedAPI()
        self.vault = BootCredentialVault(self.api)
        self.enterContext(
            patch.object(driver.pyodbc, "drivers", return_value=["ODBC Driver 18 for SQL Server"])
        )
        self._open_setup()
        # These cases vary the selected server, while the installed adapter catalog stays fixed.
        catalog = self.owner._catalog()
        self.enterContext(patch.object(self.owner, "_catalog", return_value=catalog))
        self.facts = {
            "version": 17,
            "db": "brane_fixture",
            "principal": "dbo",
            "namespace": "dbo",
            "login": "brane_migration",
            "owns_database": 1,
            "snapshots": 1,
            "database_id": 5,
            "user_id": 1,
            "login_sid": b"synthetic",
            "session_id": 41,
        }

    def probe(self, profile, facts, expected, *, cleanup_error=False):
        self.headers["Accept"] = ACCEPT
        descriptor = next(
            p
            for p in self._post("inspect", {})["profiles"]
            if p["id"] == profile and p["engine"] == "sqlserver"
        )
        destination = {field["key"]: field["default"] for field in descriptor["fields"]}
        native = Mock()
        native.getinfo.return_value = "18.05.0002"
        if cleanup_error:
            native.close.side_effect = OSError("private native diagnostic")
        test_id = str(uuid4())
        with (
            patch.object(self.driver.pyodbc, "connect", return_value=native) as connect,
            patch.object(self.driver, "_configure_session"),
            patch.object(self.driver, "row", return_value=self.facts | facts) as read,
        ):
            result = self._post(
                "test-connection",
                {
                    "profile": profile,
                    "provider_id": descriptor["provider_id"],
                    "artifact_digest": descriptor["artifact_digest"],
                    "destination": destination
                    | {
                        "host": "db.example.test",
                        "port": 1433,
                        "database": "brane_fixture",
                        "namespace": "dbo",
                        "runtime_user": "brane_runtime",
                        "operator_user": "brane_migration",
                        "tls_server_name": "db.example.test",
                        "transport": "tls",
                    },
                    "passwords": {
                        "operator": "synthetic-migration-password",
                        "runtime": "synthetic-runtime-password",
                    },
                    "test_id": test_id,
                },
            )
        self.assertEqual((connect.call_count, read.call_count, native.close.call_count), (1, 1, 1))
        self.assertEqual(
            result["operation"],
            {
                "state": "unavailable",
                "error_code": expected,
                "connection_test_id": test_id,
                "native_index": None,
            },
        )
        legacy = "target_unavailable" if expected.startswith("sqlserver_") else expected
        for accept in ("application/json", "*/*", ACCEPT + ";q=0"):
            self.headers["Accept"] = accept
            self.assertEqual(
                self._post("inspect", {})["operation"], result["operation"] | {"error_code": legacy}
            )
        for accept in (ACCEPT, CURRENT):
            self.headers["Accept"] = accept
            self.assertEqual(self._post("inspect", {})["operation"], result["operation"])
        self.assertEqual(self.api.creates, 0)
        self.assertEqual(read_bindings(self.home), (None, None))
        self.assertEqual(read_setup_custody(self.home).intents, ())
        for private in (
            "synthetic-migration-password",
            "synthetic-runtime-password",
            "private native diagnostic",
            "db.example.test",
        ):
            self.assertNotIn(private, json.dumps(result))

    def test_exact_native_prerequisites_in_both_setup_profiles_and_legacy_client(self):
        for profile in ("personal-core.v1", "managed-core.model-only.v1"):
            for facts, expected in (
                ({"version": 16}, "sqlserver_version_unsupported"),
                ({"snapshots": 0}, "sqlserver_snapshot_isolation_required"),
                ({"snapshots": 2}, "sqlserver_snapshot_isolation_required"),
                ({"snapshots": 3}, "sqlserver_snapshot_isolation_required"),
                (
                    {"owns_database": 0, "principal": "brane_migration"},
                    "operator_permissions_required",
                ),
            ):
                with self.subTest(profile=profile, facts=facts):
                    self.probe(profile, facts, expected)

    def test_unverified_native_facts_and_failed_cleanup_stay_generic(self):
        for facts in (
            {"version": "private native diagnostic"},
            {"snapshots": False},
            {"snapshots": 4},
            {"version": 16, "db": "different"},
            {"version": 16, "login": "different"},
            {"version": 16, "session_id": 0},
            {"version": 16, "unexpected": "private native diagnostic"},
        ):
            with self.subTest(facts=facts):
                self.probe("personal-core.v1", facts, "target_unavailable")
        self.probe("personal-core.v1", {"version": 16}, "target_unavailable", cleanup_error=True)

    def test_setup_only_diagnostics_preserve_runtime_errors_and_empty_target_check(self):
        from branespace.data_layer.sqlserver.runtime import privileges
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.infrastructure.core_storage import StorageSetupProbeFailure

        operator = self.driver.SQLServerDestination(
            "db.example.test", 1433, "brane_fixture", "dbo", "brane_migration", lambda: "synthetic"
        )
        runtime = replace(operator, user="brane_runtime")
        for overrides in ({"version": 16}, {"snapshots": 0}):
            with self.subTest(overrides=overrides):
                native = Mock()
                native.getinfo.return_value = "18.05"
                with (
                    patch.object(self.driver.pyodbc, "connect", return_value=native),
                    patch.object(self.driver, "_configure_session"),
                    patch.object(self.driver, "row", return_value=self.facts | overrides),
                    self.assertRaises(ConversationStorageError) as failed,
                    self.driver.open_connection(operator, namespace_required=False),
                ):
                    self.fail("An ordinary runtime connection accepted the wrong profile.")
                self.assertIs(type(failed.exception), ConversationStorageError)
                native.close.assert_called_once()

        for occupied in (True, False):
            native = Mock()
            native.getinfo.return_value = "18.05"
            with (
                patch.object(self.driver.pyodbc, "connect", return_value=native) as connect,
                patch.object(self.driver, "_configure_session"),
                patch.object(
                    self.driver,
                    "row",
                    side_effect=[self.facts, self.facts | {"login": runtime.user}],
                ),
                patch.object(privileges, "_require_operator"),
                patch.object(
                    privileges,
                    "rows",
                    return_value=[{"name": "private_object"}] if occupied else [],
                ),
                self.assertRaises(StorageSetupProbeFailure) as failed,
            ):
                privileges.probe_initialization_credentials(operator, runtime)
            self.assertEqual(
                failed.exception.code,
                "namespace_not_empty" if occupied else "runtime_permissions_excessive",
            )
            self.assertEqual(connect.call_count, 1 if occupied else 2)
            self.assertEqual(native.close.call_count, connect.call_count)
