"""Real SQLite and opt-in disposable PostgreSQL namespace lifecycle checks."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.runtime.namespace import SQLiteManagedNamespace
from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.runtime import test_core_storage_maintenance as packages
from tests.integration.substrate.runtime import test_managed_storage_bootstrap as tls


class _LifecycleCases:
    def test_operator_authorizes_its_transaction_without_taking_live_service_ownership(self):
        service = self.namespace.start_service()
        self.addCleanup(service.close)
        operator = self.namespace.operator_admission()
        self.addCleanup(operator.close)
        self.assertEqual(operator.stamp, service.stamp)
        with (
            self.operator_provider.session() as session,
            operator.admission(session),
            session.transactions.transaction() as scope,
        ):
            operator.validate_transaction(session, scope)
            session.events.append(
                event_type="test.operator.inspected",
                source="test.operator",
                actor_id="local.node.operator",
                payload={"generation": operator.stamp.generation},
            )
        self.assertEqual(self.namespace.inspect()[0], service.stamp)
        with (
            self.provider.session() as session,
            service.admission(session),
            session.transactions.transaction() as scope,
        ):
            service.validate_transaction(session, scope)

    def test_operator_permit_intersects_maintenance_and_rechecks_after_writer_gate(self):
        operator = self.namespace.operator_admission()
        self.addCleanup(operator.close)
        with self.operator_provider.session() as session, operator.admission(session):
            self.namespace.drain()
            with self.assertRaises(NamespaceAdmissionError), self.namespace.maintenance():
                self.fail("maintenance overtook a captain permit")
            with (
                session.transactions.transaction() as scope,
                self.assertRaises(NamespaceAdmissionError),
            ):
                operator.validate_transaction(session, scope)
        with self.namespace.maintenance():
            pass
        with (
            self.operator_provider.session() as session,
            self.assertRaises(NamespaceAdmissionError),
            operator.admission(session),
        ):
            self.fail("old operator generation survived maintenance")

    def test_operator_requires_live_exact_namespace_and_active_transaction(self):
        operator = self.namespace.operator_admission()
        self.addCleanup(operator.close)
        with (
            self.foreign_provider.session() as session,
            self.assertRaises(NamespaceAdmissionError),
            operator.admission(session),
        ):
            self.fail("operator admitted another namespace")
        with (
            self.operator_provider.session() as session,
            self.assertRaises(NamespaceAdmissionError),
        ):
            operator.validate_transaction(session, None)
        operator.close()
        with (
            self.operator_provider.session() as session,
            self.assertRaises(NamespaceAdmissionError),
            operator.admission(session),
        ):
            self.fail("closed operator handle admitted work")

    def test_drain_between_early_permit_and_writer_denies_authorization(self):
        service = self.namespace.start_service()
        self.addCleanup(service.close)
        with self.provider.session() as session, service.admission(session):
            self.namespace.drain()
            with (
                session.transactions.transaction() as scope,
                self.assertRaises(NamespaceAdmissionError),
            ):
                service.validate_transaction(session, scope)

    def test_duplicate_service_and_stale_generation(self):
        first = self.namespace.start_service()
        self.addCleanup(first.close)
        with self.assertRaises(NamespaceAdmissionError):
            self.namespace.start_service()

        with (
            self.provider.session() as session,
            first.admission(session),
            session.transactions.transaction() as scope,
        ):
            session.require_participants(scope)
            first.validate_transaction(session, scope)
        first.close()
        second = self.namespace.start_service()
        self.addCleanup(second.close)
        self.assertGreater(second.stamp.generation, first.stamp.generation)
        with (
            self.provider.session() as session,
            self.assertRaises(NamespaceAdmissionError),
            first.admission(session),
        ):
            self.fail("Closed generation admitted data")
            with second.admission(session), session.read_snapshot():
                self.assertEqual(session.events.list_events(), ())

    def test_barrier_intersects_ordinary_transaction_and_disclosure(self):
        service = self.namespace.start_service()
        self.addCleanup(service.close)
        with (
            self.provider.session() as session,
            service.admission(session),
            session.transactions.transaction() as scope,
        ):
            session.require_participants(scope)
            with self.assertRaises(NamespaceAdmissionError), self.namespace.maintenance():
                self.fail("DDL overtook an ordinary transaction")
        # A bounded disclosure permit also excludes DDL, independently of SQL.
        with self.provider.session() as session, service.admission(session):
            self.namespace.drain()
            with self.assertRaises(NamespaceAdmissionError), self.namespace.maintenance():
                self.fail("DDL overtook disclosure")
        with (
            self.provider.session() as session,
            self.assertRaises(NamespaceAdmissionError),
            service.admission(session),
        ):
            self.fail("Drain admitted new work")
        with self.namespace.maintenance() as migration:
            migration.apply_sql("empty-v1", "CREATE TABLE managed_test_empty (value INTEGER);")
            with (
                self.provider.session() as session,
                self.assertRaises(NamespaceAdmissionError),
                service.admission(session),
            ):
                self.fail("Maintenance admitted ordinary work")
        with (
            self.provider.session() as session,
            self.assertRaises(NamespaceAdmissionError),
            service.admission(session),
        ):
            self.fail("Old generation revived after maintenance")
        self.assertEqual(self.namespace.inspect()[1], "ready")

    def test_partial_upgrade_stays_closed_until_verified_repair(self):
        service = self.namespace.start_service()
        self.addCleanup(service.close)
        self.namespace.drain()
        bad_sql = "CREATE TABLE rolled_back_step (value INTEGER); SELECT missing_field;"
        with self.assertRaises(self.migration_error), self.namespace.maintenance() as migration:
            migration.apply_sql("good-v1", "CREATE TABLE retained_step (value INTEGER);")
            migration.apply_sql("bad-v1", bad_sql)
        self.assertEqual(self.namespace.inspect()[1], "recovery")
        service.close()
        with self.assertRaises(NamespaceAdmissionError):
            self.namespace.start_service()
        with self.assertRaises(NamespaceAdmissionError), self.namespace.maintenance(repair=True):
            pass
        with self.namespace.maintenance(repair=True) as migration:
            migration.confirm_repair(
                "bad-v1", hashlib.sha256(bad_sql.encode()).hexdigest(), self._verify_partial_state
            )
        next_service = self.namespace.start_service()
        self.addCleanup(next_service.close)
        with (
            self.provider.session() as session,
            next_service.admission(session),
            session.transactions.transaction() as scope,
        ):
            session.require_participants(scope)

    def test_cross_namespace_session_is_denied(self):
        service = self.namespace.start_service()
        self.addCleanup(service.close)
        with (
            self.foreign_provider.session() as session,
            self.assertRaises(NamespaceAdmissionError),
            service.admission(session),
        ):
            self.fail("Foreign namespace entered admission")


class SQLiteManagedNamespaceTests(_LifecycleCases, unittest.TestCase):
    migration_error = sqlite3.DatabaseError

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name) / "primary"
        foreign_home = Path(temporary.name) / "foreign"
        initialize_selected_core(home)
        initialize_selected_core(foreign_home)
        self.path = database_path(home)
        foreign = database_path(foreign_home)
        with select_core_storage(home) as selected:
            identity = selected.binding
        self.namespace = SQLiteManagedNamespace(self.path, expected_store_id=identity.store_id)
        self.namespace.provision()
        self.assertEqual(self.namespace.inspect()[0].history_id, identity.history_id)
        self.provider = SQLiteConversationStorageProvider(self.path)
        self.operator_provider = self.provider
        self.foreign_provider = SQLiteConversationStorageProvider(foreign)

    def _verify_partial_state(self):
        with self.namespace._connection() as connection:
            names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
            return "retained_step" in names and "rolled_back_step" not in names

    def test_runtime_connection_denies_ddl_and_lifecycle_mutation(self):
        service = self.namespace.start_service()
        self.addCleanup(service.close)
        with self.provider.session() as session, service.admission(session):
            for query in (
                "CREATE TABLE forbidden (value INTEGER)",
                "DELETE FROM managed_namespace_history",
                "PRAGMA writable_schema = ON",
                "UPDATE kernel_migrations SET checksum = checksum",
            ):
                with self.assertRaises(sqlite3.DatabaseError):
                    session._connection.execute(query)

    def test_managed_admission_reuses_selected_transport_without_replacing_its_guard(self):
        owner = SQLiteConnectionOwner(self.path)
        self.addCleanup(owner.close)
        provider = replace(self.provider, connection_owner=owner)
        service = self.namespace.start_service()
        self.addCleanup(service.close)
        operator = self.namespace.operator_admission()
        self.addCleanup(operator.close)
        native = None
        for admission in (service, operator, service):
            with provider.session() as session, admission.admission(session):
                connection = session._connection
                if native is None:
                    native = connection.native_for_validation()
                self.assertIs(connection.native_for_validation(), native)
                with session.transactions.transaction() as scope:
                    admission.validate_transaction(session, scope)
                for sql in (
                    "PRAGMA cache_size=17",
                    "PRAGMA query_only=ON",
                    "CREATE TABLE forbidden(value INTEGER)",
                    "DELETE FROM managed_namespace_history",
                ):
                    with self.assertRaises(sqlite3.DatabaseError):
                        connection.execute(sql)
            self.assertEqual((owner.state().idle, owner.state().owned), (1, 1))
        with self.assertRaises(TransactionScopeError):
            connection.require_runtime_profile()

    def test_managed_admission_rejects_an_escaped_selected_profile(self):
        owner = SQLiteConnectionOwner(self.path)
        self.addCleanup(owner.close)
        provider = replace(self.provider, connection_owner=owner)
        service = self.namespace.start_service()
        self.addCleanup(service.close)
        with provider.session() as session:
            session._connection.set_authorizer(lambda *_: sqlite3.SQLITE_OK)
            with self.assertRaises(TransactionScopeError), service.admission(session):
                self.fail("An escaped lease entered managed admission")
        self.assertEqual(owner.state().owned, 0)

    def test_closed_owner_cannot_be_replaced_across_live_permit(self):
        service = self.namespace.start_service()
        with self.provider.session() as session, service.admission(session):
            service.close()
            with self.assertRaises(NamespaceAdmissionError):
                self.namespace.start_service()
        replacement = self.namespace.start_service()
        self.addCleanup(replacement.close)

    def test_hardlink_alias_cannot_bypass_namespace_locks(self):
        service = self.namespace.start_service()
        self.addCleanup(service.close)
        alias = self.path.with_name("alias.sqlite3")
        os.link(self.path, alias)
        self.addCleanup(alias.unlink)
        with self.assertRaises(NamespaceAdmissionError):
            SQLiteManagedNamespace(alias, expected_store_id=self.namespace.expected_store_id)
        with self.assertRaises(NamespaceAdmissionError):
            self.namespace.start_service()
        with (
            self.provider.session() as session,
            self.assertRaises(NamespaceAdmissionError),
            service.admission(session),
        ):
            self.fail("Hard-link alias admitted data")

    def test_startup_refuses_changed_core_schema_history(self):
        with self.namespace._connection() as connection:
            connection.execute("UPDATE kernel_migrations SET checksum = 'changed'")
        with self.assertRaises(NamespaceAdmissionError):
            self.namespace.start_service()
        with self.assertRaises(NamespaceAdmissionError):
            self.namespace.operator_admission()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly configured disposable PostgreSQL",
)
class PostgreSQLManagedNamespaceTests(_LifecycleCases, unittest.TestCase):
    def setUp(self):
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        self.migration_error = ConversationStorageError
        from psycopg import sql

        from branespace.data_layer.postgresql.agents.composition.provider import (
            PostgreSQLConversationProofProvider,
        )
        from branespace.data_layer.postgresql.database.connection import (
            PostgreSQLDestination,
            open_connection,
        )
        from branespace.data_layer.postgresql.database.schema import initialize_conversation_proof
        from branespace.data_layer.postgresql.runtime.namespace import PostgreSQLManagedNamespace

        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if "=" in line
        )
        self.operator = PostgreSQLDestination(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            database=settings["POSTGRES_DB"],
            user=settings["POSTGRES_USER"],
            namespace="managed_test_" + uuid4().hex,
            password=lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.role = "runtime_" + uuid4().hex
        credential = secrets.token_urlsafe(32)
        self.runtime = replace(self.operator, user=self.role, password=lambda: credential)
        store_id = initialize_conversation_proof(self.operator)
        self.foreign = replace(self.operator, namespace="foreign_test_" + uuid4().hex)
        foreign_id = initialize_conversation_proof(self.foreign)
        self.namespace = PostgreSQLManagedNamespace(
            self.operator, self.runtime, expected_store_id=store_id
        )
        self.namespace.provision()
        with open_connection(self.operator) as connection:
            connection.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(self.role), sql.Literal(credential)
                )
            )
            for destination in (self.operator, self.foreign):
                connection.execute(
                    sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                        sql.Identifier(destination.namespace), sql.Identifier(self.role)
                    )
                )
                connection.execute(
                    sql.SQL(
                        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {} TO {}"
                    ).format(sql.Identifier(destination.namespace), sql.Identifier(self.role))
                )
            for table in (
                "managed_namespace_history",
                "managed_migration_steps",
                "core_storage_identity",
                "core_schema_migrations",
                "core_storage_history_receipts",
                "core_history_deletion_exclusions",
            ):
                connection.execute(
                    sql.SQL("REVOKE INSERT, UPDATE, DELETE ON {} FROM {}").format(
                        sql.Identifier(table), sql.Identifier(self.role)
                    )
                )
        self.addCleanup(self._cleanup)
        self.provider = PostgreSQLConversationProofProvider(self.runtime, store_id)
        self.operator_provider = PostgreSQLConversationProofProvider(self.operator, store_id)
        self.foreign_provider = PostgreSQLConversationProofProvider(
            replace(self.foreign, user=self.role, password=lambda: credential), foreign_id
        )

    def _cleanup(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.operator, namespace_required=False) as connection:
            for destination in (self.operator, self.foreign):
                connection.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(destination.namespace))
                )
            connection.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(self.role)))

    def _verify_partial_state(self):
        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.operator) as connection:
            return connection.execute(
                "SELECT to_regclass('retained_step') IS NOT NULL AND to_regclass('rolled_back_step') IS NULL AS valid"
            ).fetchone()["valid"]

    def test_runtime_role_cannot_ddl_or_change_lifecycle(self):
        from psycopg.errors import InsufficientPrivilege

        service = self.namespace.start_service()
        self.addCleanup(service.close)
        with self.provider.session() as session, service.admission(session):
            for query in (
                "CREATE TABLE forbidden (value INTEGER)",
                "DELETE FROM managed_namespace_history",
                "ALTER TABLE events ADD COLUMN forbidden TEXT",
                "UPDATE core_storage_identity SET migration_checksum = migration_checksum",
            ):
                with self.assertRaises(InsufficientPrivilege):
                    session._connection.execute(query)
        self.assertEqual(service._connection.info.user, self.runtime.user)
        self.assertFalse(hasattr(service._namespace, "_operator"))

    def test_lost_owner_connection_does_not_allow_overlapping_replacement(self):
        service = self.namespace.start_service()
        self.addCleanup(service.close)
        with self.provider.session() as session, service.admission(session):
            service._connection.close()
            with self.assertRaises(NamespaceAdmissionError):
                self.namespace.start_service()
        with (
            self.provider.session() as session,
            self.assertRaises(NamespaceAdmissionError),
            service.admission(session),
        ):
            self.fail("Lost owner admitted work")
        replacement = self.namespace.start_service()
        self.addCleanup(replacement.close)

    def test_startup_cannot_overwrite_concurrent_drain(self):
        append = self.namespace._append
        attempts = []

        def append_with_competing_drain(connection, stamp, phase):
            if phase == "ready" and stamp.generation == 1:
                with self.assertRaises(NamespaceAdmissionError):
                    self.namespace.drain()
                attempts.append("denied")
            append(connection, stamp, phase)

        with patch.object(self.namespace, "_append", side_effect=append_with_competing_drain):
            service = self.namespace.start_service()
        self.addCleanup(service.close)
        self.assertEqual(attempts, ["denied"])
        self.namespace.drain()
        self.assertEqual(self.namespace.inspect()[1], "draining")

    def test_overprivileged_runtime_role_is_rejected(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.operator) as connection:
            connection.execute(
                sql.SQL("GRANT CREATE ON SCHEMA {} TO {}").format(
                    sql.Identifier(self.operator.namespace), sql.Identifier(self.role)
                )
            )
        with self.assertRaises(NamespaceAdmissionError):
            self.namespace.start_service()

    def test_schema_owner_without_create_is_still_rejected(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.operator) as connection:
            connection.execute(
                sql.SQL("ALTER SCHEMA {} OWNER TO {}").format(
                    sql.Identifier(self.operator.namespace), sql.Identifier(self.role)
                )
            )
            connection.execute(
                sql.SQL("REVOKE CREATE ON SCHEMA {} FROM {}").format(
                    sql.Identifier(self.operator.namespace), sql.Identifier(self.role)
                )
            )
        with self.assertRaises(NamespaceAdmissionError):
            self.namespace.start_service()

    def test_table_trigger_privilege_is_rejected(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.operator) as connection:
            connection.execute(
                sql.SQL("GRANT TRIGGER ON events TO {}").format(sql.Identifier(self.role))
            )
        with self.assertRaises(NamespaceAdmissionError):
            self.namespace.start_service()

    def test_store_identity_write_privilege_is_rejected(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.operator) as connection:
            connection.execute(
                sql.SQL("GRANT UPDATE ON core_storage_identity TO {}").format(
                    sql.Identifier(self.role)
                )
            )
        with self.assertRaises(NamespaceAdmissionError):
            self.namespace.start_service()

    def test_startup_refuses_changed_core_schema_history(self):
        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.operator) as connection:
            connection.execute("UPDATE core_storage_identity SET migration_checksum = 'changed'")
        with self.assertRaises(self.migration_error):
            self.namespace.start_service()
        with self.assertRaises(self.migration_error):
            self.namespace.operator_admission()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"),
    "requires disposable TLS PostgreSQL fixture",
)
class ManagedStoragePackageTests(tls.PostgreSQLTLSFixture, unittest.TestCase):
    """The managed namespace lifecycle through separately captured adapter code."""

    cli = packages.NativePostgreSQLPackageTests.cli

    def setUp(self):
        from importlib.metadata import version

        from branespace.data_layer.postgresql.runtime.setup import SETUP_FIELDS
        from tests.integration.governance.managed_service.test_configuration import (
            configuration_payload,
        )

        super().setUp()
        self.provider_source = self.root / "provider"
        self.package = packages.copy_storage_package(self.provider_source, "postgresql")
        self.marker = self.root / "factory-imported"
        entry = self.package / "postgresql/runtime/provider.py"
        entry.write_text(
            entry.read_text()
            + f"\nfrom pathlib import Path\nPath({str(self.marker)!r}).write_text('imported')\n"
        )
        host = json.loads(self.cli("storage-provider", "host", home=False).stdout)
        self.manifest = {
            "schema": "branespace.core-storage-package.v1",
            "provider_id": "fixture.storage.managed.postgresql",
            "engine": "postgresql",
            "profile": "managed-core.model-only.v1",
            "contract_id": host["contract_id"],
            "api_digest": host["api_digest"],
            "factory": "packaged_storage.postgresql.runtime.provider:compose_managed_core_storage",
            "destination_kind": "coordinates",
            "destination": "config/core-storage.destination.json",
            "dependencies": {"psycopg": version("psycopg")},
            "setup": {
                "label": "Private managed PostgreSQL",
                "fields": [field.to_payload() for field in SETUP_FIELDS],
            },
        }
        fixture = Path(os.environ["BRANESPACE_TEST_POSTGRES_TLS_ROOT"])
        payload = configuration_payload()
        payload.update(
            certificate_file=str(fixture / "server.crt"),
            private_key_file=str(fixture / "server.key"),
        )
        self.configuration = self.root / "service.json"
        self.configuration.write_text(json.dumps(payload))
        self.configuration.chmod(0o600)

    def admit(self, *, expected=0):
        self.manifest["artifacts"] = sorted(
            str(path.relative_to(self.provider_source))
            for path in self.provider_source.rglob("*")
            if path.is_file() and path.name != "storage-provider.json"
        )
        (self.provider_source / "storage-provider.json").write_text(
            json.dumps(self.manifest) + "\n"
        )
        inspected = json.loads(
            self.cli(
                "storage-provider", "inspect", "--package", str(self.provider_source), home=False
            ).stdout
        )
        self.assertEqual(inspected["profile"], self.manifest["profile"])
        self.cli(
            "storage-provider",
            "admit",
            "--package",
            str(self.provider_source),
            "--artifact",
            inspected["artifact_digest"],
            expected=expected,
        )
        return inspected["artifact_digest"]

    def initialize(self, *, expected=0, provider_id=None):
        return self.cli(
            "managed-service",
            "init",
            "--destination",
            str(self.setup_file),
            "--storage-provider",
            provider_id or self.manifest["provider_id"],
            expected=expected,
        )

    def test_packaged_namespace_service_restart_and_explicit_forward_maintenance(self):
        from branespace.bootstrap.storage.files import read_bindings

        digest = self.admit()
        self.assertFalse(self.marker.exists())
        self.initialize()
        self.assertTrue(self.marker.exists())
        before = read_bindings(self.home)[1]
        self.assertEqual(before.artifact_digest, digest)
        self.assertEqual(before.provider_id, self.manifest["provider_id"])
        provisioned = self.cli(
            "managed-service",
            "identity",
            "provision",
            "--configuration",
            str(self.configuration),
            "--subject",
            "alice",
        )
        self.assertIn("principal_id", json.loads(provisioned.stdout))
        self.python("""
import json,sys
from pathlib import Path
from branespace.app.runtime.storage.managed import select_managed_core_storage
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
home=Path(sys.argv[1]); selected=select_managed_core_storage(home,vault=default_secret_vault_registry())
handle=selected.operator_namespace().start_service()
try:
    with (
        selected.runtime_storage().session() as session, handle.admission(session),
        session.transactions.transaction() as scope,
    ):
        handle.validate_transaction(session,scope)
        event=session.events.append(event_type='test.managed.package',source='fixture',actor_id=None,payload={})
finally: handle.close()
(home/'proof.json').write_text(json.dumps({'event':event.id}))
""")
        self.initialize(provider_id="branespace.storage.postgresql.bundled", expected=1)
        self.assertEqual(read_bindings(self.home)[1], before)
        operator = self.env.pop("BRANESPACE_BOOT_OPERATOR")
        self.cli("managed-service", "init", "--destination", str(self.setup_file))
        readback = """
import json,sys
from pathlib import Path
from branespace.app.runtime.storage.managed import select_managed_core_storage
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
home=Path(sys.argv[1]); selected=select_managed_core_storage(home,vault=default_secret_vault_registry())
proof=json.loads((home/'proof.json').read_text())
with selected.runtime_storage().session(readonly=True) as session, session.read_snapshot():
    assert session.events.get_event(proof['event']).event_type=='test.managed.package'
"""
        self.python(readback)
        # Ordinary storage reopening is runtime-only. Service bootstrap also
        # advances privileged namespace generation under its operator credential.
        self.env["BRANESPACE_BOOT_OPERATOR"] = operator
        service_readback = (
            readback
            + """
from fastapi.testclient import TestClient
from branespace.app.runtime.managed_service.composition import compose_managed_service
with compose_managed_service(home=home,configuration_file=home.parent/'service.json') as (app,configuration):
    with TestClient(app,base_url=configuration.public_origin) as client:
        response=client.get('/api/managed/v1/deployment')
        assert response.status_code==200,response.text
        assert selected.identity.store_id in response.text,response.text
        assert client.get('/api/v1/identity/local').status_code==404
"""
        )
        self.python(service_readback)
        self.cli("managed-service", "drain", "--configuration", str(self.configuration))
        (self.package / "postgresql/migrations/substrate/9999_package_probe.sql").write_text(
            "CREATE TABLE managed_package_probe (value TEXT NOT NULL);\n"
        )
        self.admit()
        self.initialize(expected=1)
        self.cli("storage-maintain", expected=1)
        self.cli("managed-service", "maintain")
        after = read_bindings(self.home)[1]
        self.assertEqual(after.identity, before.identity)
        self.assertEqual(after.selection_revision, 2)
        self.cli("managed-service", "maintain")
        self.assertEqual(read_bindings(self.home)[1], after)
        self.env.pop("BRANESPACE_BOOT_OPERATOR")
        self.python(readback)
        self.env["BRANESPACE_BOOT_OPERATOR"] = operator
        self.python(service_readback)

    def test_profile_and_factory_mismatch_cannot_enter_initialization(self):
        from branespace.bootstrap.storage.files import read_bindings

        self.manifest["factory"] = (
            "packaged_storage.postgresql.runtime.provider:compose_core_storage"
        )
        self.admit()
        self.cli(
            "managed-service",
            "init",
            "--destination",
            str(self.setup_file),
            "--storage-provider",
            "",
            expected=1,
        )
        self.assertEqual(read_bindings(self.home), (None, None))
        self.cli(
            "init",
            "--storage-provider",
            self.manifest["provider_id"],
            "--destination",
            str(self.setup_file),
            expected=1,
        )
        self.assertEqual(read_bindings(self.home), (None, None))
        self.python("""
import sys
from pathlib import Path
from branespace.app.runtime.storage.packages import admitted_package
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.plugin_api.infrastructure.core_storage_v1 import CoreStorageContext
_,factory=admitted_package(Path(sys.argv[1]),'fixture.storage.managed.postgresql')
try: factory(CoreStorageContext(None,None,None))
except CoreStorageUnavailable: pass
else: raise AssertionError('wrong profile context accepted')
""")
        self.assertFalse(self.marker.exists())
        self.initialize(expected=1)
        self.assertIsNone(read_bindings(self.home)[0])
        self.assertIsNone(read_bindings(self.home)[1])
        self.assertFalse((self.home / "config/core-storage.destination.json").exists())
        before = json.loads(self.cli("storage-provider", "list").stdout)
        self.manifest["profile"] = "personal-core.v1"
        self.admit(expected=1)
        self.assertEqual(json.loads(self.cli("storage-provider", "list").stdout), before)

    @unittest.skipUnless(
        sys.platform == "darwin" and os.environ.get("BRANESPACE_TEST_BOOT_KEYCHAIN") == "1",
        "requires explicit disposable native Keychain proof",
    )
    def test_packaged_profile_native_password_setup_and_runtime_only_restart(self):
        from contextlib import suppress

        from branespace.app.runtime.storage.managed import select_managed_core_storage
        from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
        from branespace.bootstrap.adapters.secrets.boot_credentials import (
            default_boot_credential_vault,
        )
        from branespace.bootstrap.storage.credential_intents import read_setup_custody
        from branespace.kernel.ports.substrate.secrets import SecretNotFound

        digest = self.admit()
        vault = default_boot_credential_vault()
        owner = StorageSetupOwner(self.home, generation_id=str(uuid4()), owned_vault=vault)
        self.addCleanup(owner.close)
        choice = next(
            item
            for item in owner.inspect()["profiles"]
            if item["provider_id"] == self.manifest["provider_id"]
        )
        self.assertFalse(self.marker.exists())
        self.assertEqual(choice["id"], "managed-core.model-only.v1")
        self.assertEqual(choice["artifact_digest"], digest)
        owner.dispatch(
            "prepare",
            {
                "profile": choice["id"],
                "provider_id": choice["provider_id"],
                "artifact_digest": choice["artifact_digest"],
                "destination": {
                    key: value
                    for key, value in self.destination.items()
                    if not key.endswith("secret_ref")
                },
            },
        )
        owner._thread.join(15)
        prepared = owner.inspect()
        self.assertEqual(prepared["intent"]["state"], "planned", prepared)
        claims = tuple(row.claim for row in read_setup_custody(self.home).active.credentials)

        def cleanup():
            for claim in claims:
                with suppress(SecretNotFound):
                    vault.delete_owned(claim)

        self.addCleanup(cleanup)
        owner.dispatch(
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
        self.assertEqual(ready["state"], "managed_storage_ready", ready)
        owner.close()
        operator = next(claim for claim in claims if claim.role == "operator")
        vault.delete_owned(operator)
        with (
            select_managed_core_storage(self.home, vault=None)
            .runtime_storage()
            .session(readonly=True)
        ):
            pass
        reopened = StorageSetupOwner(self.home, generation_id=str(uuid4()))
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.inspect()["state"], "managed_storage_ready")
        for path in (self.home / "config").iterdir():
            if path.is_file():
                for password in (
                    self.env["BRANESPACE_BOOT_RUNTIME"],
                    self.env["BRANESPACE_BOOT_OPERATOR"],
                ):
                    self.assertNotIn(password.encode(), path.read_bytes())
