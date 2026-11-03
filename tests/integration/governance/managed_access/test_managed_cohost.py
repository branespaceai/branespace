"""ID and Core share PostgreSQL, with separate schema and migration authority.

HTTP uses disposable verified TLS. Database links explicitly use plaintext
numeric loopback development mode; this does not qualify production database TLS.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import unittest
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote, urlencode
from uuid import uuid4

import psycopg
from psycopg import sql

from branespace.app.runtime.managed.client import (
    ManagedClientError,
    ManagedMetadataClient,
    ManagedServiceConfiguration,
)
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.data_layer.postgresql.agents.composition.provider import (
    PostgreSQLConversationProofProvider,
)
from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLDestination,
    open_connection,
)
from branespace.data_layer.postgresql.database.schema import initialize_conversation_proof
from branespace.data_layer.postgresql.runtime.namespace import PostgreSQLManagedNamespace

from . import test_managed_native_flow as native_flow


@unittest.skipUnless(
    os.environ.get("BRANESPACE_ID_SOURCE_ROOT")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicit ID source and disposable PostgreSQL configuration",
)
class ManagedPostgreSQLCohostTests(native_flow.ManagedNativeFlowTests):
    def setUp(self):
        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if "=" in line
        )
        self.administrator = PostgreSQLDestination(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            database=settings["POSTGRES_DB"],
            user=settings["POSTGRES_USER"],
            namespace="cohost_control_" + uuid4().hex,
            password=lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.roles = []
        self.schemas = []
        # Registered first: cleanup follows HTTP/process shutdown and handle close.
        self.addCleanup(self._cleanup_database)
        super().setUp()

    def _administrator(self):
        return open_connection(self.administrator, namespace_required=False)

    def _cleanup_database(self):
        with self._administrator() as connection:
            for name in reversed(self.schemas):
                connection.execute(
                    sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(name))
                )
            for name in reversed(self.roles):
                connection.execute(
                    sql.SQL("REVOKE CREATE ON DATABASE {} FROM {}").format(
                        sql.Identifier(self.administrator.database), sql.Identifier(name)
                    )
                )
                connection.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(name)))

    def _role(self, kind, namespace):
        role, credential = "cohost_" + kind + "_" + uuid4().hex, secrets.token_urlsafe(32)
        with self._administrator() as connection:
            connection.execute(
                sql.SQL(
                    "CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}"
                ).format(sql.Identifier(role), sql.Literal(credential))
            )
        self.roles.append(role)
        return replace(
            self.administrator, user=role, namespace=namespace, password=lambda: credential
        )

    def _identity_input(self):
        namespace = "cohost_identity_" + uuid4().hex
        self.identity_owner = self._role("id_owner", namespace)
        self.identity_runtime = self._role("id_runtime", namespace)
        self.schemas.append(namespace)
        with self._administrator() as connection:
            connection.execute(
                sql.SQL("CREATE SCHEMA {} AUTHORIZATION {}").format(
                    sql.Identifier(namespace), sql.Identifier(self.identity_owner.user)
                )
            )
        files = []
        for label, destination in (
            ("owner", self.identity_owner),
            ("runtime", self.identity_runtime),
        ):
            path = self.directory / f"identity-{label}.url"
            query = urlencode({"options": f"-c search_path={namespace},pg_catalog,pg_temp"})
            path.write_text(
                f"postgresql://{quote(destination.user, safe='')}:{quote(destination.password(), safe='')}"
                f"@127.0.0.1:{destination.port}/{quote(destination.database, safe='')}?{query}"
            )
            path.chmod(0o600)
            files.append(str(path))
        return {
            "postgres": {
                "owner_url_file": files[0],
                "runtime_url_file": files[1],
                "schema": namespace,
                "runtime_role": self.identity_runtime.user,
            }
        }

    def _storage(self, home):
        # The independent local home supplies only the synthetic operator identity.
        initialize_selected_core(home)
        namespace = "cohost_core_" + uuid4().hex
        owner, runtime = self._role("core_owner", namespace), self._role("core_runtime", namespace)
        self.schemas.append(namespace)
        with self._administrator() as connection:
            connection.execute(
                sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(
                    sql.Identifier(owner.database), sql.Identifier(owner.user)
                )
            )
        try:
            store_id = initialize_conversation_proof(owner)
        finally:
            with self._administrator() as connection:
                connection.execute(
                    sql.SQL("REVOKE CREATE ON DATABASE {} FROM {}").format(
                        sql.Identifier(owner.database), sql.Identifier(owner.user)
                    )
                )
        lifecycle = PostgreSQLManagedNamespace(owner, runtime, expected_store_id=store_id)
        lifecycle.provision()
        with open_connection(owner) as connection:
            connection.execute(
                sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                    sql.Identifier(namespace), sql.Identifier(runtime.user)
                )
            )
            connection.execute(
                sql.SQL(
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {} TO {}"
                ).format(sql.Identifier(namespace), sql.Identifier(runtime.user))
            )
            connection.execute(
                sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {} TO {}").format(
                    sql.Identifier(namespace), sql.Identifier(runtime.user)
                )
            )
            for table in (
                "core_storage_identity",
                "core_schema_migrations",
                "core_storage_history_receipts",
                "core_history_deletion_exclusions",
                "managed_namespace_history",
                "managed_migration_steps",
            ):
                connection.execute(
                    sql.SQL("REVOKE INSERT, UPDATE, DELETE ON {} FROM {}").format(
                        sql.Identifier(table), sql.Identifier(runtime.user)
                    )
                )
        handle = lifecycle.start_service()
        self.addCleanup(handle.close)
        self.core_owner, self.core_runtime = owner, runtime
        return PostgreSQLConversationProofProvider(runtime, store_id), lifecycle, handle

    def _denied(self, destination, statement):
        with open_connection(destination) as connection:
            try:
                connection.execute(statement)
            except psycopg.Error as failure:
                self.assertEqual(
                    failure.sqlstate, "42501", "Expected PostgreSQL permission denial."
                )
            else:
                self.fail("Cross-domain or runtime maintenance access was admitted.")

    def _assert_role_and_schema_isolation(self):
        core, identity = self.core_owner.namespace, self.identity_owner.namespace
        self.assertEqual(self.core_owner.database, self.identity_owner.database)
        self.assertNotEqual(core, identity)
        for destination in (self.identity_owner, self.identity_runtime):
            self._denied(
                destination, sql.SQL("SELECT * FROM {}.events LIMIT 1").format(sql.Identifier(core))
            )
        for destination in (self.core_owner, self.core_runtime):
            self._denied(
                destination,
                sql.SQL('SELECT * FROM {}."user" LIMIT 1').format(sql.Identifier(identity)),
            )
        for destination, table in ((self.core_runtime, "events"), (self.identity_runtime, "user")):
            self._denied(
                destination,
                sql.SQL("CREATE TABLE {}.unauthorized (id INTEGER)").format(
                    sql.Identifier(destination.namespace)
                ),
            )
            self._denied(
                destination,
                sql.SQL("ALTER TABLE {} ADD COLUMN unauthorized INTEGER").format(
                    sql.Identifier(table)
                ),
            )
        self._denied(self.identity_runtime, "UPDATE id_schema_migrations SET version=version")
        self._denied(self.core_runtime, "DELETE FROM managed_migration_steps WHERE false")
        with self._administrator() as connection:
            cross = connection.execute(
                "SELECT count(*) AS count FROM pg_constraint c "
                "JOIN pg_class source ON source.oid=c.conrelid "
                "JOIN pg_class target ON target.oid=c.confrelid "
                "JOIN pg_namespace sn ON sn.oid=source.relnamespace "
                "JOIN pg_namespace tn ON tn.oid=target.relnamespace "
                "WHERE c.contype='f' AND sn.nspname=ANY(%s) AND tn.nspname=ANY(%s) "
                "AND sn.nspname<>tn.nspname",
                ([core, identity], [core, identity]),
            ).fetchone()["count"]
            self.assertEqual(cross, 0, "The applications must not share database foreign keys.")
            for destination in (self.core_owner, self.identity_owner):
                rows = connection.execute(
                    "SELECT DISTINCT pg_get_userbyid(c.relowner) AS owner FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE n.nspname=%s AND c.relkind='r'",
                    (destination.namespace,),
                ).fetchall()
                self.assertEqual([row["owner"] for row in rows], [destination.user])

    def _identity_migrations(self):
        with open_connection(self.identity_owner) as connection:
            return connection.execute(
                "SELECT version, applied_at FROM id_schema_migrations ORDER BY version"
            ).fetchall()

    async def test_identity_authority_and_migrations_remain_independent_while_core_is_closed(self):
        await asyncio.to_thread(self._assert_role_and_schema_isolation)
        original_migrations = self._identity_migrations()
        self.assertEqual([row["version"] for row in original_migrations], ["0001_identity"])
        account = self.fixture["accounts"][0]
        # Account email can change while the explicit issuer/subject binding stays stable.
        replacement_email = "changed-address@example.invalid"
        with open_connection(self.identity_owner) as connection:
            connection.execute(
                'UPDATE "user" SET email=%s WHERE id=%s', (replacement_email, account["subject"])
            )
        account["email"] = replacement_email
        with open_connection(self.core_owner) as connection:
            binding = connection.execute(
                "SELECT issuer, subject, principal_id FROM managed_identity_bindings WHERE subject=%s",
                (account["subject"],),
            ).fetchone()
            self.assertEqual(binding["issuer"], self.fixture["issuer"])
            self.assertEqual(
                binding["principal_id"],
                self.memberships[account["subject"]].principal_scope.principal_id,
            )
            self.assertFalse(
                connection.execute(
                    "SELECT EXISTS (SELECT 1 FROM events WHERE payload_json LIKE '%@example.invalid%') AS found"
                ).fetchone()["found"]
            )
        client = ManagedMetadataClient(
            ManagedServiceConfiguration(
                self.origin,
                self.handle.stamp.store_id,
                self.handle.stamp.history_id,
                self.configurations[0],
                tls_ca_file=str(self.certificate),
            )
        )
        self.addCleanup(client.sign_out)
        await asyncio.to_thread(client.authenticate, self._browser(account))
        self.assertEqual((await client.profile()).principal_id, binding["principal_id"])
        self.namespace.drain()
        await asyncio.to_thread(client.authenticate, self._browser(account))
        with self.assertRaises(ManagedClientError) as denied:
            await client.profile()
        self.assertEqual(denied.exception.code, "unavailable")
        with self.namespace.maintenance() as maintenance:
            maintenance.apply_sql(
                "cohost-domain-proof-v1",
                "CREATE TABLE cohost_domain_proof (id INTEGER PRIMARY KEY);",
            )
            self.assertEqual(self.namespace.inspect()[1], "migrating")
            await asyncio.to_thread(client.authenticate, self._browser(account))
            with self.assertRaises(ManagedClientError) as denied:
                await client.profile()
            self.assertEqual(denied.exception.code, "unavailable")
            self.assertEqual(self._identity_migrations(), original_migrations)
        self.assertEqual(self.namespace.inspect()[1], "ready")
        with open_connection(self.core_owner) as connection:
            steps = connection.execute(
                "SELECT outcome FROM managed_migration_steps WHERE step_id=%s ORDER BY revision",
                ("cohost-domain-proof-v1",),
            ).fetchall()
            self.assertEqual([row["outcome"] for row in steps], ["started", "applied"])
        self.assertEqual(self._identity_migrations(), original_migrations)
