"""Native closed-refresh namespace admission without a separate discovery read."""

import os
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.postgresql.agents.composition.provider import (
    PostgreSQLConversationProofProvider,
)
from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLDestination,
    RefreshNamespacePin,
    open_connection,
    open_refresh_connection,
)
from branespace.data_layer.postgresql.database.migrations import load_migrations
from branespace.data_layer.postgresql.database.schema import initialize_postgresql_core
from branespace.data_layer.postgresql.runtime.history import (
    current_admission_query_parts,
    decode_current_admission_records,
    read_current_admission,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable, CoreStoreIdentity
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly supplied disposable PostgreSQL",
)
class PostgreSQLRefreshNamespaceTests(unittest.TestCase):
    def setUp(self):
        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if "=" in line
        )
        self.destination = PostgreSQLDestination(
            "127.0.0.1",
            int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            settings["POSTGRES_DB"],
            settings["POSTGRES_USER"],
            "refresh_namespace_" + uuid4().hex,
            lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        initialize_postgresql_core(self.destination, self.identity)
        self.addCleanup(self.cleanup_namespace)
        with (
            open_connection(self.destination, readonly=True) as connection,
            postgresql_read_snapshot(connection),
        ):
            self.observation = read_current_admission(connection, expected_identity=self.identity)
        self.pin = RefreshNamespacePin(self.destination.database, self.destination.namespace)
        self.provider = PostgreSQLConversationProofProvider(
            self.destination, self.identity.store_id, expected_history=self.observation.history
        )

    def cleanup_namespace(self):
        from psycopg import sql

        with open_connection(self.destination, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(self.destination.namespace)
                )
            )

    def acquire(self, connection, pin):
        ctes, keys, columns, joins, parameters = current_admission_query_parts(
            expected_history=self.observation.history, namespace_pin=pin
        )
        statement = (
            "WITH "
            + ",".join((*ctes, "observed_keys AS (" + " UNION ALL ".join(keys) + ")"))
            + " SELECT k.record_role,k.record_key,k.record_position,"
            + ",".join(columns)
            + " FROM observed_keys k "
            + " ".join(joins)
        )
        records = connection.execute(statement, parameters).fetchall()
        return decode_current_admission_records(
            records,
            expected_identity=self.identity,
            expected_history=self.observation.history,
            migrations=load_migrations(),
            namespace_pin=pin,
        )

    def test_closed_transport_joins_namespace_check_and_generic_keeps_its_probe(self):
        import psycopg

        statements = []
        execute = psycopg.Connection.execute

        def tracked(connection, statement, *args, **kwargs):
            statements.append(
                statement.as_string(connection) if hasattr(statement, "as_string") else statement
            )
            return execute(connection, statement, *args, **kwargs)

        with (
            patch.object(psycopg.Connection, "execute", tracked),
            open_refresh_connection(self.destination, readonly=True) as (connection, pin),
            postgresql_read_snapshot(connection),
        ):
            observed = self.acquire(connection, pin)
        self.assertEqual(observed.history, self.observation.history)
        reads = [
            statement
            for statement in statements
            if statement.lstrip().upper().startswith(("SELECT", "WITH"))
        ]
        self.assertEqual(len(reads), 1)
        self.assertIn("storage_namespace_pin", reads[0])
        statements.clear()
        with (
            patch.object(psycopg.Connection, "execute", tracked),
            open_connection(self.destination),
        ):
            pass
        self.assertEqual(
            sum("SELECT oid FROM pg_namespace" in statement for statement in statements), 1
        )

    def test_wrong_schema_database_or_missing_namespace_rejects_valid_canonical_facts(self):
        from psycopg import sql

        with open_refresh_connection(self.destination) as (connection, pin):
            for wrong in (
                replace(pin, database="other_database"),
                replace(pin, namespace="absent_namespace"),
            ):
                with (
                    self.subTest(pin=wrong),
                    postgresql_read_snapshot(connection),
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    self.acquire(connection, wrong)
            connection.execute(
                sql.SQL("SET search_path TO pg_catalog,{},pg_temp").format(
                    sql.Identifier(pin.namespace)
                )
            )
            with postgresql_read_snapshot(connection), self.assertRaises(CoreStorageUnavailable):
                self.acquire(connection, pin)
        missing = replace(self.destination, namespace="absent_namespace")
        with (
            self.assertRaises(ConversationStorageError),
            open_refresh_connection(missing) as (connection, pin),
            postgresql_read_snapshot(connection),
        ):
            self.acquire(connection, pin)

    def test_temporary_namespace_last_is_allowed_and_shadowing_is_rejected(self):
        from psycopg import sql

        with open_refresh_connection(self.destination) as (connection, pin):
            connection.execute("CREATE TEMP TABLE namespace_probe(value integer)")
            with postgresql_read_snapshot(connection):
                self.assertEqual(self.acquire(connection, pin).history, self.observation.history)
            connection.execute(
                sql.SQL("SET search_path TO pg_temp,{},pg_catalog").format(
                    sql.Identifier(pin.namespace)
                )
            )
            with postgresql_read_snapshot(connection), self.assertRaises(CoreStorageUnavailable):
                self.acquire(connection, pin)

    def test_closed_factory_withholds_generic_participants_and_confirmation_callbacks(self):
        with self.provider.oauth_refresh_session(readonly=True) as owner:
            self.assertFalse(hasattr(owner, "observation_phase"))
            self.assertFalse(hasattr(owner, "_session"))
        reader = self.provider.oauth_refresh_confirmation_reader()
        self.addCleanup(reader.close)
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            reader.observe_phase(
                lambda *_args, **_kwargs: self.fail("generic confirmation executed")
            )

    def test_writer_gate_uses_captured_schema_before_any_relation_open(self):
        from psycopg import sql

        with (
            open_connection(self.destination) as maintenance,
            open_refresh_connection(self.destination) as (connection, pin),
        ):
            maintenance.execute(
                "SELECT pg_advisory_lock(hashtextextended(%s,0))",
                ("branespace.core-initialization:" + pin.namespace,),
            )
            # A bogus path and missing serialization table must not preempt the
            # maintenance gate. PostgreSQL relation planning has not begun yet.
            connection.execute("SET search_path TO pg_catalog")
            maintenance.execute(
                sql.SQL("ALTER TABLE {} RENAME TO temporarily_unavailable").format(
                    sql.Identifier(pin.namespace, "core_write_serialization")
                )
            )
            try:
                manager = PostgreSQLUnitOfWork(connection, namespace_pin=pin)
                with (
                    self.assertRaises(TransactionAdmissionBusy),
                    manager.transaction(defer_unstarted=True),
                ):
                    self.fail("maintenance gate admitted writer")
            finally:
                maintenance.execute(
                    sql.SQL("ALTER TABLE {} RENAME TO core_write_serialization").format(
                        sql.Identifier(pin.namespace, "temporarily_unavailable")
                    )
                )
                maintenance.execute("SELECT pg_advisory_unlock_all()")
            # The captured namespace also owns the serialization row regardless
            # of the current path; its mandatory facts read subsequently rejects
            # this path before it releases application facts.
            connection.execute(
                sql.SQL("SET search_path TO pg_catalog,{},pg_temp").format(
                    sql.Identifier(pin.namespace)
                )
            )
            with manager.transaction(), self.assertRaises(CoreStorageUnavailable):
                self.acquire(connection, pin)

    def test_writer_admission_keeps_both_locks_in_one_call_and_restores_session_context(self):
        import psycopg

        statements = []
        execute = psycopg.Connection.execute

        def tracked(connection, statement, *args, **kwargs):
            statements.append(
                statement.as_string(connection) if hasattr(statement, "as_string") else statement
            )
            return execute(connection, statement, *args, **kwargs)

        with (
            open_refresh_connection(self.destination) as (connection, pin),
            open_connection(self.destination) as other,
        ):
            path = connection.execute("SHOW search_path").fetchone()
            manager = PostgreSQLUnitOfWork(connection, namespace_pin=pin)
            with (
                patch.object(psycopg.Connection, "execute", tracked),
                manager.transaction() as scope,
            ):
                admitted = [s for s in statements if s.lstrip().startswith("SELECT")]
                self.assertEqual(len(admitted), 1)
                self.assertIn("core_admit_refresh_writer", admitted[0])
                self.assertEqual(connection.execute("SHOW search_path").fetchone(), path)
                self.assertEqual(
                    connection.execute("SELECT pg_current_xact_id()::text AS id").fetchone()["id"],
                    scope.native_transaction_id,
                )
                gate = "branespace.core-initialization:" + pin.namespace
                self.assertFalse(
                    other.execute(
                        "SELECT pg_try_advisory_lock(hashtextextended(%s,0)) AS held",
                        (gate,),
                    ).fetchone()["held"]
                )
                # The ordinary path must contend on the same serialization row.
                other.execute("SET lock_timeout='50ms'")
                with (
                    self.assertRaises(TransactionAdmissionBusy),
                    PostgreSQLUnitOfWork(other).transaction(defer_unstarted=True),
                ):
                    self.fail("independent writer bypassed serialization")
            self.assertTrue(
                other.execute(
                    "SELECT pg_try_advisory_lock(hashtextextended(%s,0)) AS held",
                    (gate,),
                ).fetchone()["held"]
            )
            other.execute("SELECT pg_advisory_unlock_all()")
