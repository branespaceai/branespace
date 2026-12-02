"""Native history fixtures and shared coherent-session contract scenarios."""

import hashlib
import os
import secrets
import unittest
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from branespace.kernel.domain.agents.sessions.deletion import permanent_exclusions_digest
from branespace.kernel.domain.substrate.storage import (
    CoreAnchorEnrollment,
    CoreHistoryTransition,
    CoreStoreIdentity,
)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


_requires_disposable_postgresql = unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly supplied disposable PostgreSQL",
)


@_requires_disposable_postgresql
class PostgreSQLRestoreFixture(unittest.TestCase):
    # Some contract cases compose this fixture and call its setup directly.
    @_requires_disposable_postgresql
    def setUp(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import (
            PostgreSQLConnectionOwner,
            PostgreSQLDestination,
            open_connection,
        )
        from branespace.data_layer.postgresql.database.schema import initialize_postgresql_core
        from branespace.data_layer.postgresql.runtime.namespace import PostgreSQLManagedNamespace

        settings = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if "=" in line
        )
        self.operator = PostgreSQLDestination(
            "127.0.0.1",
            int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            settings["POSTGRES_DB"],
            settings["POSTGRES_USER"],
            "history_test_" + uuid4().hex,
            lambda: settings["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.identity = CoreStoreIdentity(
            str(uuid4()), str(uuid4()), str(uuid4()), digest("test binding")
        )
        initialize_postgresql_core(self.operator, self.identity)
        self.role = "history_runtime_" + uuid4().hex
        password = secrets.token_urlsafe(32)
        self.runtime = replace(self.operator, user=self.role, password=lambda: password)
        with open_connection(self.operator) as connection:
            connection.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(self.role), sql.Literal(password)
                )
            )
        self.addCleanup(self._cleanup)
        self.namespace = PostgreSQLManagedNamespace(
            self.operator,
            self.runtime,
            expected_store_id=self.identity.store_id,
            expected_identity=self.identity,
        )
        self.prepare_namespace()
        self.connections = PostgreSQLConnectionOwner(self.runtime)
        self.addCleanup(self.connections.close)
        self.enrollment = CoreAnchorEnrollment(
            self.identity, str(uuid4()), digest("anchor descriptor")
        )

    def prepare_namespace(self):
        self.namespace.provision()
        self.namespace.provision_runtime_access()

    def _cleanup(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.operator, namespace_required=False) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.operator.namespace))
            )
            connection.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(self.role)))

    def provider(self, history=None, *, operator=False):
        from branespace.data_layer.postgresql.agents.composition.provider import (
            PostgreSQLConversationProofProvider,
        )

        return PostgreSQLConversationProofProvider(
            self.operator if operator else self.runtime,
            self.identity.store_id,
            expected_history=history,
            connection_owner=None if operator else self.connections,
        )

    def enroll(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.runtime.history import PostgreSQLHistoryStore
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        with open_connection(self.operator) as connection:
            transactions = PostgreSQLUnitOfWork(connection)
            with transactions.transaction() as scope:
                return PostgreSQLHistoryStore(connection, transactions).enroll_anchor(
                    self.enrollment, scope=scope
                )

    def bound_namespace(self, history):
        from branespace.data_layer.postgresql.runtime.namespace import PostgreSQLManagedNamespace

        return PostgreSQLManagedNamespace(
            self.operator,
            self.runtime,
            expected_store_id=self.identity.store_id,
            expected_identity=self.identity,
            expected_history=history,
        )

    def transition(self, history, departed):
        with self.provider(history, operator=True).session() as session, session.read_snapshot():
            head = session._connection.execute(
                "SELECT id, sequence FROM events ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
        return CoreHistoryTransition(
            self.identity,
            str(uuid4()),
            digest("intent"),
            departed.history_id,
            departed.generation,
            history.history_id,
            head["id"],
            head["sequence"],
            str(uuid4()),
            2_000_000_001,
            digest("archive"),
            digest("fingerprint"),
            digest("tail"),
            digest("review"),
            permanent_exclusions_digest(()),
            history.anchor_id,
            history.anchor_digest,
        )
