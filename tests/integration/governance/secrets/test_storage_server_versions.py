"""New setup checks both accounts and the actual initializer before making a claim."""

import importlib.util
import io
import json
import os
import tempfile
import unittest
from contextlib import nullcontext, redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.cli.main import main
from branespace.bootstrap.storage.files import read_bindings
from branespace.kernel.ports.infrastructure.core_storage import StorageSetupProbeFailure


def postgresql(major):
    def execute(query, *args):
        row = (
            {"server_version_num": str(major * 10000)}
            if query == "SHOW server_version_num"
            else {"exact_role": True}
        )
        return SimpleNamespace(fetchone=lambda: row)

    return SimpleNamespace(execute=execute)


class SetupServerVersionTests(unittest.TestCase):
    def test_setup_rejects_malformed_and_untrusted_probe_details(self):
        from branespace.app.runtime.storage.selection import probe_new_storage
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        for response in (
            False,
            {"state": "ready"},
            CoreStorageUnavailable("private native detail"),
        ):
            with self.subTest(kind=type(response).__name__):
                services = Mock()
                services.probe_initialization.side_effect = [response]
                with self.assertRaisesRegex(
                    CoreStorageUnavailable, "^Database prerequisites could not be confirmed[.]$"
                ):
                    probe_new_storage(services)
        error = StorageSetupProbeFailure("postgresql_version_unsupported")
        error.args = ("private native detail",)
        services.probe_initialization.side_effect = [error]
        with self.assertRaises(StorageSetupProbeFailure) as failure:
            probe_new_storage(services)
        self.assertEqual(str(failure.exception), "postgresql_version_unsupported")

    def test_only_opted_in_shell_receives_new_version_diagnostics(self):
        from starlette.requests import Request

        from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
        from branespace.surfaces.http.features.governance.storage_setup.routes import _snapshot

        home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        owner = StorageSetupOwner(home, generation_id=str(uuid4()))
        self.addCleanup(owner.close)
        snapshot = owner.inspect()
        profile = b'application/json; profile="branespace.storage-setup.diagnostics.v2"'
        legacy = b'application/json; profile="branespace.storage-setup.sqlserver.v1"'
        for code in ("postgresql_version_unsupported", "oracle_version_unsupported"):
            snapshot["operation"] = {"state": "unavailable", "error_code": code}
            for accepted in ([], [legacy], [profile, legacy], [profile + b";q=0"], [profile]):
                request = Request(
                    {"type": "http", "headers": [(b"accept", value) for value in accepted]}
                )
                response = _snapshot(snapshot, owner, request)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    json.loads(response.body)["operation"]["error_code"],
                    code if accepted == [profile] else "target_unavailable",
                )

    @unittest.skipUnless(importlib.util.find_spec("psycopg"), "requires PostgreSQL driver")
    def test_postgresql_probe_requires_both_roles_on_17(self):
        from branespace.data_layer.postgresql.database import probe
        from branespace.data_layer.postgresql.database.destination import PostgreSQLCoreDestination

        destination = PostgreSQLCoreDestination(**self.coordinates("postgresql"))
        for operator, runtime in ((16, 17), (17, 18), (19, 19), (17, 17)):
            with (
                self.subTest(operator=operator, runtime=runtime),
                patch.object(
                    probe,
                    "open_connection",
                    side_effect=[nullcontext(postgresql(n)) for n in (operator, runtime)],
                ),
            ):
                if operator == runtime == 17:
                    probe.probe_initialization_credentials(
                        destination.operator(None), destination.runtime(None)
                    )
                else:
                    with self.assertRaises(StorageSetupProbeFailure) as failure:
                        probe.probe_initialization_credentials(
                            destination.operator(None), destination.runtime(None)
                        )
                    self.assertEqual(failure.exception.code, "postgresql_version_unsupported")

    def coordinates(self, engine):
        common = dict(
            host="localhost",
            runtime_secret_ref="env:TEST_RUNTIME",
            operator_secret_ref="env:TEST_OPERATOR",
        )
        if engine == "postgresql":
            return dict(
                common,
                port=5432,
                database="synthetic",
                namespace="test_core",
                runtime_user="runtime",
                operator_user="operator",
            )
        return dict(
            common,
            port=1521,
            service_name="FREEPDB1",
            namespace="TEST_CORE",
            runtime_user="TEST_RUNTIME",
            operator_user="TEST_CORE",
        )

    @unittest.skipUnless(
        os.name == "posix", "private destination input requires POSIX file custody"
    )
    @unittest.skipUnless(
        importlib.util.find_spec("psycopg") and importlib.util.find_spec("oracledb"),
        "requires PostgreSQL and Oracle drivers",
    )
    def test_cli_rejects_before_publishing_coordinates_or_staging_a_binding(self):
        for engine, source, connection, expected in (
            ("postgresql", "postgresql.database.probe", postgresql(18), "PostgreSQL 17"),
            (
                "oracle",
                "oracle.runtime.privileges",
                SimpleNamespace(version="21.0.0.0.0"),
                "major version 23",
            ),
        ):
            for managed in (False, True):
                with (
                    self.subTest(engine=engine, managed=managed),
                    tempfile.TemporaryDirectory() as work,
                ):
                    home = Path(work) / "home"
                    path = Path(work) / "target.json"
                    path.write_text(json.dumps(self.coordinates(engine)))
                    path.chmod(0o600)
                    command = (
                        [
                            "managed-service",
                            "init",
                            "--storage-provider",
                            f"branespace.storage.{engine}.bundled",
                        ]
                        if managed
                        else ["init", "--storage-engine", engine]
                    )
                    module = "managed" if managed else "selection"
                    errors = io.StringIO()
                    with (
                        patch(
                            f"branespace.data_layer.{source}.open_connection",
                            return_value=nullcontext(connection),
                        ),
                        patch(
                            f"branespace.app.runtime.storage.{module}.publish_destination"
                        ) as publish,
                        redirect_stderr(errors),
                    ):
                        result = main([*command, "--home", str(home), "--destination", str(path)])
                    self.assertEqual(result, 1, errors.getvalue())
                    self.assertIn(expected, errors.getvalue())
                    publish.assert_not_called()
                    self.assertEqual(read_bindings(home), (None, None))

    @unittest.skipUnless(
        importlib.util.find_spec("psycopg") and importlib.util.find_spec("oracledb"),
        "requires PostgreSQL and Oracle drivers",
    )
    def test_initializer_rechecks_current_connection_before_claim(self):
        from branespace.data_layer.oracle.database import schema as oracle
        from branespace.data_layer.postgresql.database import schema as pg
        from branespace.kernel.domain.substrate.storage import CoreStoreIdentity

        target = SimpleNamespace(user="test", namespace="test")
        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "0" * 64)
        for module, initialize, connection, code in (
            (pg, pg.initialize_postgresql_core, postgresql(16), "postgresql_version_unsupported"),
            (
                oracle,
                oracle.initialize_oracle_core,
                SimpleNamespace(version="19.0"),
                "oracle_version_unsupported",
            ),
        ):
            with (
                self.subTest(code=code),
                patch.object(module, "open_connection", return_value=nullcontext(connection)),
                patch.object(module, "_initialization_lock", return_value=nullcontext()),
                patch.object(module, "allow_migration_statements") as allow,
                patch.object(module, "_claim") as claim,
                self.assertRaises(StorageSetupProbeFailure) as failure,
            ):
                initialize(target, identity)
            self.assertEqual(failure.exception.code, code)
            allow.assert_not_called()
            claim.assert_not_called()
