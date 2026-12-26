"""Disposable real TLS/CLI proof for the bounded managed PostgreSQL profile."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.bootstrap.storage.files import read_bindings
from branespace.data_layer.postgresql.database import migrations
from branespace.data_layer.postgresql.database.migrations import _require_plain_forward_script
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError


class PackagedPostgreSQLMigrationTests(unittest.TestCase):
    def package(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in migrations._MIGRATION_GROUPS:
            (root / name).mkdir()
        target = root / "substrate" / "0001_example.sql"
        target.write_text("SELECT 1;")
        self.enterContext(patch.object(migrations.resources, "files", return_value=root))
        return root, target

    def test_warm_script_validation_rechecks_changed_bytes_even_with_same_file_metadata(self):
        _, target = self.package()
        previous = migrations.manifest_digest()
        original = target.stat()
        for source, accepted in (("COMMIT;  ", False), ("SELECT 2;", True)):
            target.write_text(source)
            os.utime(target, ns=(original.st_atime_ns, original.st_mtime_ns))
            self.assertEqual(target.stat().st_size, original.st_size)
            if accepted:
                self.assertNotEqual(migrations.manifest_digest(), previous)
            else:
                with self.assertRaises(ConversationStorageError):
                    migrations.load_migrations()

    def test_warm_script_validation_does_not_hide_changed_resource_identity_or_layout(self):
        root, target = self.package()
        previous = migrations.manifest_digest()
        renamed = target.with_name("0001_renamed.sql")
        target.rename(renamed)
        self.assertNotEqual(migrations.manifest_digest(), previous)
        target.write_text(renamed.read_text())
        with self.assertRaises(ConversationStorageError):
            migrations.load_migrations()
        target.unlink()
        (root / "substrate" / "unexpected").mkdir()
        with self.assertRaises(ConversationStorageError):
            migrations.load_migrations()

    def test_native_transaction_control_cannot_escape_atomic_receipt(self):
        for source in (
            "ABORT;",
            "CREATE TABLE example(a int); ABORT AND CHAIN;",
            "CREATE TABLE before$tag$ (a int); COMMIT; BEGIN; SELECT 1 AS after$tag$;",
            "/* outer /* inner */ */ COMMIT;",
            "SELECT E'\\\\'; ROLLBACK;",
        ):
            with self.subTest(source=source), self.assertRaises(ConversationStorageError):
                _require_plain_forward_script(source)
        for source in (
            "SELECT 'COMMIT;';",
            "SELECT E'\\'; COMMIT;';",
            'SELECT "ROLLBACK";',
            "DO $body$ BEGIN PERFORM 1; END $body$;",
            "SELECT 'a\\'; /* COMMIT; */ SELECT 1;",
        ):
            with self.subTest(source=source):
                _require_plain_forward_script(source)


class PostgreSQLTLSFixture:
    """Isolated roles, namespaces and copied source for public startup tests."""

    def setUp(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import (
            PostgreSQLDestination,
            open_connection,
        )

        fixture = Path(os.environ["BRANESPACE_TEST_POSTGRES_TLS_ROOT"])
        settings = dict(
            line.split("=", 1)
            for line in (fixture / "postgres.env").read_text().splitlines()
            if "=" in line
        )
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        shutil.copytree(
            Path(__file__).resolve().parents[4] / "branespace",
            self.source / "branespace",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        self.home, self.role = self.root / "home", "managed_runtime_" + uuid4().hex
        self.namespace = "managed_boot_" + uuid4().hex
        credential = secrets.token_urlsafe(32)
        self.env = {
            **os.environ,
            "BRANESPACE_BOOT_OPERATOR": settings["POSTGRES_PASSWORD"],
            "BRANESPACE_BOOT_RUNTIME": credential,
        }
        self.destination = {
            "host": "127.0.0.1",
            "port": int(os.environ["BRANESPACE_TEST_POSTGRES_TLS_PORT"]),
            "database": settings["POSTGRES_DB"],
            "namespace": self.namespace,
            "runtime_user": self.role,
            "operator_user": settings["POSTGRES_USER"],
            "runtime_secret_ref": "env:BRANESPACE_BOOT_RUNTIME",
            "operator_secret_ref": "env:BRANESPACE_BOOT_OPERATOR",
            "tls_root_certificate": str(fixture / "ca.crt"),
            "tls_root_sha256": hashlib.sha256((fixture / "ca.crt").read_bytes()).hexdigest(),
        }
        self.setup_file = self.root / "destination.json"
        self.setup_file.write_text(json.dumps(self.destination))
        self.setup_file.chmod(0o600)
        self.operator = PostgreSQLDestination(
            host=self.destination["host"],
            port=self.destination["port"],
            database=settings["POSTGRES_DB"],
            user=settings["POSTGRES_USER"],
            namespace=self.namespace,
            password=lambda: settings["POSTGRES_PASSWORD"],
            tls_root_certificate=fixture / "ca.crt",
        )
        with open_connection(self.operator, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(self.role), sql.Literal(credential)
                )
            )
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.operator, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(self.namespace))
            )
            connection.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(self.role)))

    def cli(self, action, *, expected=0):
        arguments = [
            sys.executable,
            "-B",
            "-m",
            "branespace",
            "managed-service",
            action,
            "--home",
            str(self.home),
        ]
        if action == "init":
            arguments.extend(("--destination", str(self.setup_file)))
        result = subprocess.run(
            arguments, cwd=self.source, env=self.env, capture_output=True, text=True, timeout=30
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        for secret in (self.env["BRANESPACE_BOOT_OPERATOR"], self.env["BRANESPACE_BOOT_RUNTIME"]):
            self.assertNotIn(secret, result.stdout + result.stderr)
        return result

    def python(self, source, *, expected=0, timeout=30):
        result = subprocess.run(
            [sys.executable, "-B", "-c", source, str(self.home), str(self.setup_file)],
            cwd=self.source,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def upgrade(self):
        module = self.source / "branespace/__init__.py"
        module.write_text(module.read_text() + "\n# Managed artifact revision.\n")
        (
            self.source
            / "branespace/data_layer/postgresql/migrations/substrate/9999_managed_probe.sql"
        ).write_text("CREATE TABLE managed_upgrade_probe (value TEXT NOT NULL);\n")

    def drain(self):
        self.python("""
import sys
from pathlib import Path
from branespace.app.runtime.storage.managed_maintenance import inspect_managed_core_namespace
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
with inspect_managed_core_namespace(Path(sys.argv[1]), vault=default_secret_vault_registry()) as namespace:
    namespace.drain()
""")


class PostgreSQLSelectedCliFixture(PostgreSQLTLSFixture):
    """Initialize the selected home, then run commands with runtime access alone."""

    def setUp(self):
        super().setUp()
        code, output, error = self.run_cli(
            [
                "init",
                "--home",
                str(self.home),
                "--storage-engine",
                "postgresql",
                "--destination",
                str(self.setup_file),
            ]
        )
        self.assertEqual(code, 0, output + error)
        self.env.pop("BRANESPACE_BOOT_OPERATOR")
        self.enterContext(
            patch.dict(os.environ, {"BRANESPACE_BOOT_RUNTIME": self.env["BRANESPACE_BOOT_RUNTIME"]})
        )

    def run_cli(self, arguments):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "branespace", *arguments],
            cwd=self.source,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        for name in ("BRANESPACE_BOOT_OPERATOR", "BRANESPACE_BOOT_RUNTIME"):
            if secret := self.env.get(name):
                self.assertNotIn(secret, result.stdout + result.stderr)
        return result.returncode, result.stdout, result.stderr


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"),
    "requires disposable TLS PostgreSQL fixture",
)
class ManagedStorageBootstrapTests(PostgreSQLTLSFixture, unittest.TestCase):
    @unittest.skipUnless(
        sys.platform == "darwin" and os.environ.get("BRANESPACE_TEST_BOOT_KEYCHAIN") == "1",
        "requires explicit disposable native Keychain proof",
    )
    def test_native_setup_password_vault_tls_database_and_restart_selection(self):
        from fastapi.testclient import TestClient

        from branespace.app.runtime.storage.managed import select_managed_core_storage
        from branespace.app.runtime.storage_setup.authority import StorageSetupAuthority
        from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
        from branespace.app.server.application.storage_setup import create_storage_setup_app
        from branespace.bootstrap.adapters.secrets.boot_credentials import (
            default_boot_credential_vault,
        )
        from branespace.bootstrap.storage.credential_intents import read_setup_custody
        from branespace.kernel.ports.substrate.secrets import SecretNotFound

        vault = default_boot_credential_vault()
        origin = "http://127.0.0.1:39281"
        authority = StorageSetupAuthority(self.home, origin, "127.0.0.1:39281")
        owner = StorageSetupOwner(
            self.home, generation_id=authority.generation_id, owned_vault=vault
        )
        self.addCleanup(owner.close)
        app = create_storage_setup_app(owner=owner, authority=authority)
        client = TestClient(app, base_url=origin)
        self.addCleanup(client.close)
        handoff = client.post(
            "/api/v1/storage-setup/authority-handoff",
            headers={"Origin": origin},
            json={"handoff_code": authority.launch_url().split("=", 1)[1]},
        )
        self.assertEqual(handoff.status_code, 200)
        headers = {"Origin": origin, "Authorization": "Bearer " + handoff.json()["authority_token"]}

        def dispatch(operation, payload):
            response = client.post(
                "/api/v1/storage-setup/" + operation, headers=headers, json=payload
            )
            self.assertEqual(response.status_code, 200)

        destination = {
            key: value for key, value in self.destination.items() if not key.endswith("secret_ref")
        }
        choice = next(
            item
            for item in owner.inspect()["profiles"]
            if item["id"] == "managed-core.model-only.v1"
        )
        dispatch(
            "prepare",
            {
                "profile": choice["id"],
                "provider_id": choice["provider_id"],
                "artifact_digest": choice["artifact_digest"],
                "destination": destination,
            },
        )
        owner._thread.join(10)
        prepared = owner.inspect()
        self.assertEqual(prepared["intent"]["state"], "planned", prepared)
        claims = tuple(item.claim for item in read_setup_custody(self.home).active.credentials)

        def clean_synthetic_vault_items():
            for claim in claims:
                with suppress(SecretNotFound):
                    vault.delete_owned(claim)

        self.addCleanup(clean_synthetic_vault_items)
        dispatch(
            "create",
            {
                "intent_id": prepared["intent"]["intent_id"],
                "expected_revision": prepared["intent"]["revision"],
                "passwords": {
                    "runtime": self.env["BRANESPACE_BOOT_RUNTIME"],
                    "operator": self.env["BRANESPACE_BOOT_OPERATOR"],
                },
            },
        )
        owner._thread.join(30)
        self.assertFalse(owner._thread.is_alive())
        ready = owner.inspect()
        self.assertEqual(ready["operation"]["state"], "completed", ready)
        self.assertEqual(ready["state"], "managed_storage_ready", ready)
        owner.close()
        # Ordinary service composition resolves only the exact owned envelope;
        # no injected password-bearing fallback is needed after setup exits.
        selected = select_managed_core_storage(self.home, vault=None)
        with selected.runtime_storage().session(readonly=True):
            pass
        reopened = StorageSetupOwner(self.home, generation_id=str(uuid4()))
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.inspect()["state"], "managed_storage_ready")
        for path in (self.home / "config").iterdir():
            if path.is_file():
                contents = path.read_bytes()
                for password in (
                    self.env["BRANESPACE_BOOT_RUNTIME"],
                    self.env["BRANESPACE_BOOT_OPERATOR"],
                ):
                    self.assertNotIn(password.encode(), contents)

    def test_preadoption_probe_authenticates_both_roles_without_creating_namespace(self):
        from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.database.destination import PostgreSQLCoreDestination
        from branespace.data_layer.postgresql.database.probe import probe_initialization_credentials

        destination = PostgreSQLCoreDestination(**self.destination)
        with patch.dict(os.environ, self.env):
            vault = default_secret_vault_registry()
            operator, runtime = destination.operator(vault), destination.runtime(vault)
            probe_initialization_credentials(operator, runtime)
            with self.assertRaises(ConversationStorageError):
                probe_initialization_credentials(
                    operator, replace(runtime, password=lambda: "synthetic-incorrect-password")
                )
            with self.assertRaises(ConversationStorageError):
                probe_initialization_credentials(operator, operator)
        with open_connection(self.operator, namespace_required=False, readonly=True) as connection:
            self.assertIsNone(
                connection.execute(
                    "SELECT oid FROM pg_namespace WHERE nspname=%s", (self.namespace,)
                ).fetchone()
            )
        self.assertFalse(self.home.exists())

    def test_actual_cli_bootstrap_runtime_and_independent_captain(self):
        self.cli("init")
        before = read_bindings(self.home)[1]
        self.cli("init")
        self.assertEqual(read_bindings(self.home)[1], before)
        self.python("""
import sys
from pathlib import Path
from branespace.app.runtime.storage.managed import select_managed_core_storage
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
selected = select_managed_core_storage(Path(sys.argv[1]), vault=default_secret_vault_registry())
namespace = selected.operator_namespace()
service = namespace.start_service()
captain = namespace.operator_admission()
try:
    assert captain.stamp == service.stamp
    with (selected.operator_storage().session() as session, captain.admission(session),
          session.transactions.transaction() as scope):
        captain.validate_transaction(session, scope)
        session.events.append(event_type='test.captain', source='test', actor_id='local.node.operator', payload={})
    with (selected.runtime_storage().session() as session, service.admission(session),
          session.transactions.transaction() as scope):
        service.validate_transaction(session, scope)
        session.events.append(event_type='test.runtime', source='test', actor_id='local.node.operator', payload={})
    for table in ('core_storage_identity', 'core_schema_migrations', 'managed_namespace_history'):
        try:
            with selected.runtime_storage().session() as session:
                session._connection.execute('DELETE FROM ' + table)
        except ConversationStorageError:
            pass
        else:
            raise AssertionError('runtime mutated maintenance custody')
finally:
    captain.close()
    service.close()
import os
os.environ.pop('BRANESPACE_BOOT_OPERATOR')
runtime_only = select_managed_core_storage(Path(sys.argv[1]), vault=default_secret_vault_registry())
with runtime_only.runtime_storage().session(readonly=True):
    pass
""")

    def test_exact_destination_digest_precedes_any_credential_read(self):
        self.cli("init")
        path = self.home / "config/core-storage.destination.json"
        content = json.loads(path.read_bytes())
        content["runtime_user"] = "different_user"
        path.write_text(json.dumps(content, sort_keys=True, separators=(",", ":")) + "\n")
        self.python("""
import sys
from pathlib import Path
from branespace.app.runtime.storage.managed import select_managed_core_storage
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
class Vault:
    def read_secret(self, ref):
        raise AssertionError('credential read preceded exact binding validation')
try:
    select_managed_core_storage(Path(sys.argv[1]), vault=Vault())
except CoreStorageUnavailable:
    pass
else:
    raise AssertionError('tampered destination admitted')
""")

    def test_real_cli_forward_upgrade_preserves_identity_and_settles_publication_crash(self):
        self.cli("init")
        before = read_bindings(self.home)[1]
        self.drain()
        self.upgrade()
        self.cli("init", expected=1)
        self.python(
            """
import os, sys
from pathlib import Path
from unittest.mock import patch
from branespace.app.runtime.storage.managed_maintenance import maintain_managed_core
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
with patch('branespace.app.runtime.storage.managed_maintenance.publish_maintained_binding',
           side_effect=lambda *a: os._exit(87)):
    maintain_managed_core(Path(sys.argv[1]), vault=default_secret_vault_registry())
""",
            expected=87,
        )
        self.assertEqual(read_bindings(self.home)[1], before)
        self.cli("maintain")
        self.cli("maintain")
        after = read_bindings(self.home)[1]
        self.assertEqual(after.identity, before.identity)
        self.assertEqual(after.selection_revision, 2)
        self.python("""
import sys
from pathlib import Path
from branespace.app.runtime.storage.managed import select_managed_core_storage
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
selected = select_managed_core_storage(Path(sys.argv[1]), vault=default_secret_vault_registry())
with selected.runtime_storage().session() as session:
    assert session._connection.execute(
        "SELECT count(*) AS n FROM events WHERE event_type='kernel.storage.provider_admitted.v1'"
    ).fetchone()['n'] == 1
    session._connection.execute("INSERT INTO managed_upgrade_probe VALUES ('after')")
""")

    def test_partial_initialization_crash_recovers_only_exact_staged_identity(self):
        self.python(
            """
import os, sys
from pathlib import Path
from unittest.mock import patch
from branespace.app.runtime.storage.managed import initialize_managed_core
from branespace.app.runtime.storage.destination_input import load_destination_bytes
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.data_layer.postgresql.database.migrations import run_forward_migrations
def crash(connection):
    run_forward_migrations(connection)
    os._exit(86)
with patch('branespace.data_layer.postgresql.database.schema.run_forward_migrations', crash):
    initialize_managed_core(Path(sys.argv[1]), destination=load_destination_bytes(Path(sys.argv[2])),
                            vault=default_secret_vault_registry())
""",
            expected=86,
        )
        staged, current = read_bindings(self.home)
        self.assertIsNone(current)
        self.cli("init")
        self.assertEqual(read_bindings(self.home)[1], staged)

    def test_partial_forward_ddl_crash_stays_closed_until_exact_recovery(self):
        self.cli("init")
        self.drain()
        self.upgrade()
        self.python(
            """
import os, sys
from pathlib import Path
from unittest.mock import patch
from branespace.app.runtime.storage.managed_maintenance import maintain_managed_core
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.data_layer.postgresql.database.migrations import run_forward_migrations
def crash(connection):
    run_forward_migrations(connection)
    os._exit(88)
with patch('branespace.data_layer.postgresql.runtime.provider_selection.run_forward_migrations', crash):
    maintain_managed_core(Path(sys.argv[1]), vault=default_secret_vault_registry())
""",
            expected=88,
        )
        self.cli("init", expected=1)
        self.cli("maintain")
        self.assertEqual(read_bindings(self.home)[1].selection_revision, 2)

    def test_managed_maintenance_requires_prior_drain(self):
        self.cli("init")
        self.upgrade()
        self.cli("maintain", expected=1)
        self.assertFalse((self.home / "config/core-storage.maintenance.json").exists())
        # Explicit captain drain still works against the previous receipt.
        self.drain()
        self.cli("maintain")

    def test_grant_settlement_failure_retains_recovery_after_canonical_upgrade(self):
        self.cli("init")
        before = read_bindings(self.home)[1]
        self.drain()
        self.upgrade()
        self.python("""
import sys
from pathlib import Path
from unittest.mock import patch
from branespace.app.runtime.storage.managed import _compose
from branespace.app.runtime.storage.managed_maintenance import maintain_managed_core
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.bootstrap.storage.maintenance import read_maintenance
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError
home = Path(sys.argv[1])
vault = default_secret_vault_registry()
def fail_grants(*args):
    selected = _compose(home, read_maintenance(home).after, vault)
    try:
        with selected.operator_namespace().maintenance(repair=True):
            raise AssertionError('grant settlement lost the native maintenance barrier')
    except NamespaceAdmissionError:
        pass
    raise RuntimeError('synthetic grant failure')
with patch('branespace.data_layer.postgresql.runtime.namespace.'
           'PostgreSQLMaintenanceSession.grant_runtime_access',
           side_effect=fail_grants):
    try:
        maintain_managed_core(home, vault=vault)
    except RuntimeError as error:
        assert str(error) == 'synthetic grant failure'
    else:
        raise AssertionError('failed runtime grants reopened managed storage')
""")
        self.assertEqual(read_bindings(self.home)[1], before)
        self.cli("init", expected=1)
        self.python("""
import sys
from pathlib import Path
from branespace.app.runtime.storage.managed import _compose
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.bootstrap.storage.maintenance import read_maintenance
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError
home = Path(sys.argv[1])
pending = read_maintenance(home)
selected = _compose(home, pending.after, default_secret_vault_registry())
assert selected.operator_namespace().inspect()[1] == 'recovery'
try:
    selected.operator_namespace().start_service()
except NamespaceAdmissionError:
    pass
else:
    raise AssertionError('unsettled runtime grants admitted the service')
""")
        self.cli("maintain")
        self.assertEqual(read_bindings(self.home)[1].selection_revision, 2)
        self.python("""
import sys
from pathlib import Path
from branespace.app.runtime.storage.managed import select_managed_core_storage
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
selected = select_managed_core_storage(Path(sys.argv[1]), vault=default_secret_vault_registry())
service = selected.operator_namespace().start_service()
try:
    with selected.runtime_storage().session() as session, service.admission(session):
        assert session._connection.execute(
            "SELECT count(*) AS n FROM events WHERE event_type='kernel.storage.provider_admitted.v1'"
        ).fetchone()['n'] == 1
        session._connection.execute("INSERT INTO managed_upgrade_probe VALUES ('settled')")
finally:
    service.close()
""")

    def test_tls_consumes_verified_snapshot_despite_source_replacement(self):
        import psycopg

        from branespace.data_layer.postgresql.database.connection import open_connection

        actual_ca = self.operator.tls_root_certificate.read_bytes()
        alternate_ca = self.root / "unrelated-ca.pem"
        result = subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=unrelated-disposable-ca",
                "-keyout",
                str(self.root / "unrelated-ca.key"),
                "-out",
                str(alternate_ca),
            ],
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, "Disposable test CA construction failed.")
        wrong_ca = alternate_ca.read_bytes()
        mutable = self.root / "rotating-ca.pem"
        connect = psycopg.connect
        snapshots = []
        for admitted, replacement, succeeds in (
            (actual_ca, wrong_ca, True),
            (wrong_ca, actual_ca, False),
        ):
            with self.subTest(succeeds=succeeds):
                mutable.write_bytes(admitted)

                def password(replacement=replacement):
                    mutable.write_bytes(replacement)
                    return self.operator.password()

                def observed_connect(admitted=admitted, **options):
                    snapshot = Path(options["sslrootcert"])
                    snapshots.append(snapshot)
                    self.assertNotEqual(snapshot, mutable)
                    self.assertEqual(snapshot.read_bytes(), admitted)
                    self.assertEqual(snapshot.stat().st_mode & 0o777, 0o400)
                    self.assertEqual(snapshot.parent.stat().st_mode & 0o777, 0o700)
                    return connect(**options)

                destination = replace(
                    self.operator,
                    password=password,
                    tls_root_certificate=mutable,
                    tls_root_sha256=hashlib.sha256(admitted).hexdigest(),
                )
                with patch(
                    "branespace.data_layer.postgresql.database.connection.psycopg.connect",
                    observed_connect,
                ):
                    if succeeds:
                        with open_connection(destination, namespace_required=False) as connection:
                            self.assertEqual(
                                connection.execute("SELECT 1 AS value").fetchone()["value"], 1
                            )
                    else:
                        with (
                            self.assertRaises(ConversationStorageError),
                            open_connection(destination, namespace_required=False),
                        ):
                            self.fail("Substituted unadmitted TLS roots were accepted.")
                self.assertFalse(snapshots[-1].exists())
                self.assertFalse(snapshots[-1].parent.exists())

    def test_tls_digest_failure_precedes_secret_resolution(self):
        from branespace.data_layer.postgresql.database.connection import open_connection

        def no_secret():
            self.fail("A mismatched TLS root reached credential resolution.")

        destination = replace(self.operator, tls_root_sha256="0" * 64, password=no_secret)
        with (
            self.assertRaises(ConversationStorageError),
            open_connection(destination, namespace_required=False),
        ):
            self.fail("Mismatched TLS roots were accepted.")

    def test_another_home_cannot_adopt_the_same_populated_namespace(self):
        self.cli("init")
        original_home = self.home
        original = read_bindings(original_home)[1]
        self.home = self.root / "other-home"
        self.cli("init", expected=1)
        staged, current = read_bindings(self.home)
        self.assertIsNotNone(staged)
        self.assertIsNone(current)
        self.assertNotEqual(staged.identity, original.identity)
        self.home = original_home
        self.cli("init")

    def test_retained_provider_and_cursor_reader_deny_a_new_artifact_revision(self):
        from branespace.data_layer.postgresql.agents.composition.provider import (
            PostgreSQLConversationProofProvider,
        )
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.cli("init")
        before = read_bindings(self.home)[1]
        provider = PostgreSQLConversationProofProvider(
            self.operator, before.store_id, expected_revision=before.admitted_revision
        )
        reader = provider.preparation_reader()
        self.addCleanup(reader.close)
        cursor = reader.read().cursor
        self.drain()
        module = self.source / "branespace/__init__.py"
        module.write_text(module.read_text() + "\n# Code-only managed artifact revision.\n")
        self.cli("maintain")
        with self.assertRaises(CoreStorageUnavailable), provider.session():
            self.fail("An old provider reopened after a new artifact admission.")
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            reader.read(cursor=cursor)

    def test_native_admission_reads_one_fresh_migration_snapshot(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.runtime.provider_selection import (
            require_selected_revision,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import (
            postgresql_read_snapshot,
        )

        self.cli("init")
        revision = read_bindings(self.home)[1].admitted_revision
        package = self.root / "migration-resources"
        shutil.copytree(
            migrations.resources.files("branespace.data_layer.postgresql.migrations"), package
        )
        target = next((package / "substrate").glob("*.sql"))
        original = target.read_bytes()
        with (
            open_connection(self.operator, readonly=True) as connection,
            postgresql_read_snapshot(connection),
            patch.object(migrations.resources, "files", return_value=package) as reads,
        ):
            require_selected_revision(connection, revision)
            self.assertEqual(reads.call_count, 1)
            target.write_bytes(original + b"\n-- changed packaged migration\n")
            with self.assertRaises(ConversationStorageError):
                require_selected_revision(connection, revision)
            self.assertEqual(reads.call_count, 2)
            target.write_bytes(original)
            require_selected_revision(connection, revision)
            self.assertEqual(reads.call_count, 3)

    def test_cleanup_preserves_unknown_outcome_and_still_removes_tls_snapshot(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        )

        original_exit = tempfile.TemporaryDirectory.__exit__
        removed = []

        def failing_cleanup(directory, *arguments):
            original_exit(directory, *arguments)
            removed.append(Path(directory.name))
            raise OSError("Synthetic cleanup failure without private contents.")

        destination = replace(
            self.operator,
            tls_root_sha256=hashlib.sha256(
                self.operator.tls_root_certificate.read_bytes()
            ).hexdigest(),
        )
        for error_type in (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        ):
            with (
                self.subTest(error_type=error_type),
                patch("tempfile.TemporaryDirectory.__exit__", failing_cleanup),
                self.assertRaises(error_type),
                open_connection(destination, namespace_required=False),
            ):
                raise error_type("Synthetic unknown outcome.")
        with (
            patch("tempfile.TemporaryDirectory.__exit__", failing_cleanup),
            self.assertLogs(
                "branespace.data_layer.postgresql.database.connection", level="WARNING"
            ),
            open_connection(destination, namespace_required=False),
        ):
            pass
        self.assertEqual(len(removed), 3)
        self.assertTrue(all(not path.exists() for path in removed))

    def test_initialization_unlock_failure_preserves_unknown_owner_outcome(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.database.schema import _initialization_lock
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        with open_connection(self.operator, namespace_required=False) as connection:

            class LostUnlock:
                closed = False

                def execute(self, statement, values):
                    if "pg_advisory_unlock(" in statement:
                        raise OSError("Synthetic unlock failure.")
                    return connection.execute(statement, values)

            expected = TransactionCommitOutcomeUnknownError("Synthetic unknown initialization.")
            with (
                self.assertRaises(TransactionCommitOutcomeUnknownError) as caught,
                _initialization_lock(LostUnlock(), self.namespace),
            ):
                raise expected
            self.assertIs(caught.exception, expected)
        # The enclosing dedicated connection still releases the native lock.
        with (
            open_connection(self.operator, namespace_required=False) as connection,
            _initialization_lock(connection, self.namespace),
        ):
            pass

    def test_acknowledged_writer_result_survives_both_cleanup_faults(self):
        from psycopg import Connection

        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        self.cli("init")
        destination = replace(
            self.operator,
            tls_root_sha256=hashlib.sha256(
                self.operator.tls_root_certificate.read_bytes()
            ).hexdigest(),
        )
        original_close, original_exit = Connection.close, tempfile.TemporaryDirectory.__exit__
        cleanups = []

        def failed_close(connection):
            original_close(connection)
            cleanups.append("connection")
            raise OSError("Synthetic connection cleanup failure.")

        def failed_snapshot(directory, *arguments):
            original_exit(directory, *arguments)
            cleanups.append("snapshot")
            raise OSError("Synthetic snapshot cleanup failure.")

        def write():
            with open_connection(destination) as connection:
                transactions = PostgreSQLUnitOfWork(connection)
                with transactions.transaction():
                    event = PostgreSQLEventStore(connection, transactions).append(
                        event_type="test.acknowledged",
                        source="test",
                        actor_id="local.node.operator",
                        payload={},
                    )
            return event.id

        with (
            patch.object(Connection, "close", failed_close),
            patch("tempfile.TemporaryDirectory.__exit__", failed_snapshot),
            self.assertLogs(
                "branespace.data_layer.postgresql.database.connection", level="WARNING"
            ) as logs,
        ):
            event_id = write()
        self.assertEqual(cleanups, ["connection", "snapshot"])
        self.assertEqual(
            logs.records[0].message, "PostgreSQL connection custody cleanup could not be confirmed."
        )
        with open_connection(destination) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) AS n FROM events WHERE id=%s", (event_id,)
                ).fetchone()["n"],
                1,
            )

    def test_committed_captain_unlock_failure_poisoned_before_failed_discard(self):
        from psycopg import Connection

        from branespace.data_layer.postgresql.agents.composition.provider import (
            PostgreSQLConversationProofProvider,
        )
        from branespace.data_layer.postgresql.runtime.namespace import PostgreSQLManagedNamespace
        from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError

        self.cli("init")
        binding = read_bindings(self.home)[1]
        runtime = replace(
            self.operator, user=self.role, password=lambda: self.env["BRANESPACE_BOOT_RUNTIME"]
        )
        namespace = PostgreSQLManagedNamespace(
            self.operator, runtime, expected_store_id=binding.store_id
        )
        captain = namespace.operator_admission()
        self.addCleanup(captain.close)
        provider = PostgreSQLConversationProofProvider(
            self.operator, binding.store_id, binding.admitted_revision
        )
        retained = []

        def fail_discard(connection):
            self.assertTrue(captain._namespace._custody_failed)
            retained.append(connection)
            raise OSError("Synthetic discard failure before native close.")

        try:
            with (
                patch.object(
                    captain._namespace, "_unlock", side_effect=OSError("Synthetic unlock failure.")
                ),
                patch.object(Connection, "close", fail_discard),
                self.assertLogs(
                    "branespace.data_layer.postgresql.database.connection", level="WARNING"
                ),
                provider.session() as session,
                captain.admission(session),
                session.transactions.transaction() as scope,
            ):
                captain.validate_transaction(session, scope)
                event = session.events.append(
                    event_type="test.captain.acknowledged",
                    source="test",
                    actor_id="local.node.operator",
                    payload={},
                )
            self.assertTrue(retained)
            with (
                provider.session() as session,
                self.assertRaises(NamespaceAdmissionError),
                captain.admission(session),
            ):
                self.fail("Poisoned captain admitted another operation.")
        finally:
            for connection in retained:
                connection.close()
        with provider.session(readonly=True) as session:
            self.assertEqual(
                session.events.get_event(event.id).event_type, "test.captain.acknowledged"
            )
