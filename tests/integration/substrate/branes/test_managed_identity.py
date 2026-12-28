"""Real operator CLI and native selected storage for managed identity."""

import json
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Barrier

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.governance.identity.local import read_local_identity
from branespace.app.services.governance.identity.managed import (
    run_local_managed_identity_command,
    run_managed_identity_command,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.managed_identity import (
    ExternalIdentityKey,
    ManagedIdentityDenied,
    ManagedIdentityError,
    ManagedIdentityOutcomeUnknown,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
)
from branespace.kernel.services.branes.managed_identity import require_active_membership
from tests.integration.substrate.runtime.test_managed_storage_bootstrap import (
    PostgreSQLSelectedCliFixture,
)
from tests.support.substrate.cli import LocalCliTestCase


class SelectedIdentityCommandContract:
    def command(self, action, key=None, revision=None):
        key = key or self.key
        arguments = [
            "identity",
            action,
            "--home",
            str(self.home),
            "--context",
            key.context_id,
            "--issuer",
            key.issuer,
            "--subject",
            key.subject,
        ]
        if revision is not None:
            arguments.extend(("--expected-revision", str(revision)))
        return self.run_cli(arguments)

    def _select_identity(self):
        self.provider = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.key = ExternalIdentityKey("company", "https://id.example.test", "Alice")
        self.actor = read_local_identity(self.home).principal_id

    def test_local_operator_lost_acknowledgement_keeps_one_commit_without_retry(self):
        before = self.counts()
        provider = self.provider
        attempts = []

        class UncertainProvider:
            @contextmanager
            def session(self):
                with provider.session() as session:
                    transaction = session.transaction

                    @contextmanager
                    def lost_acknowledgement():
                        attempts.append(True)
                        with transaction() as scope:
                            yield scope
                        raise TransactionCommitOutcomeUnknownError(
                            "disposable lost acknowledgement"
                        )

                    session.transaction = lost_acknowledgement
                    yield session

        with self.assertRaises(ManagedIdentityOutcomeUnknown) as result:
            run_local_managed_identity_command(
                provider=UncertainProvider(),
                key=self.key,
                action="provision",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
        self.assertNotIn("disposable", str(result.exception))
        self.assertEqual(attempts, [True])
        self.assertEqual(
            tuple(after - old for after, old in zip(self.counts(), before, strict=True)),
            (2, 1, 4, 1, 1),
        )
        code, output, error = self.command("inspect")
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(output)["state"], "active")


class ManagedIdentityIntegrationTests(SelectedIdentityCommandContract, LocalCliTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.home = Path(self.directory.name) / "operator"
        self.assertEqual(self.run_cli(["init", "--home", str(self.home)])[0], 0)
        self._select_identity()

    @contextmanager
    def binding_failure(self):
        with closing(connect_database(database_path(self.home))) as connection:
            connection.execute("""CREATE TRIGGER test_binding_failure
                BEFORE INSERT ON managed_identity_bindings
                BEGIN SELECT RAISE(ABORT, 'disposable binding fault'); END""")
        try:
            yield
        finally:
            with closing(connect_database(database_path(self.home))) as connection:
                connection.execute("DROP TRIGGER test_binding_failure")

    def lookup(self, key=None):
        # Managed admission is serialized with revocation, not a stale snapshot
        # retained before it. The root surface holds this transaction through
        # its bounded materialization/dispatch authorization.
        with self.provider.session() as session, session.transactions.transaction() as scope:
            session.require_participants(scope)
            return require_active_membership(session.managed_identities, key or self.key)

    def counts(self):
        with closing(connect_database(database_path(self.home))) as connection:
            return tuple(
                connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in (
                    "branes",
                    "relations",
                    "events",
                    "managed_memberships",
                    "managed_identity_bindings",
                )
            )

    def test_revocation_is_live_and_activation_preserves_identity(self):
        self.assertEqual(self.command("provision")[0], 0)
        before = self.lookup()
        self.assertEqual(self.command("revoke", revision=1)[0], 0)
        with self.assertRaises(ManagedIdentityDenied):
            self.lookup()
        code, output, error = self.command("inspect")
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(output)["state"], "revoked")
        self.assertEqual(json.loads(output)["revision"], 2)
        count = self.counts()
        self.assertEqual(self.command("provision")[0], 1)
        self.assertEqual(self.command("activate", revision=1)[0], 1)
        self.assertEqual(self.counts(), count)
        self.assertEqual(self.command("activate", revision=2)[0], 0)
        after = self.lookup()
        self.assertEqual(after.principal_scope, before.principal_scope)
        self.assertEqual(after.binding_event_id, before.binding_event_id)
        self.assertEqual(after.revision, 3)
        count = self.counts()
        self.assertEqual(self.command("activate", revision=3)[0], 0)
        self.assertEqual(self.counts(), count)

    def test_missing_binding_projection_does_not_regenerate_a_principal(self):
        self.command("provision")
        with closing(connect_database(database_path(self.home))) as connection:
            connection.execute("DELETE FROM managed_identity_bindings")
        before = self.counts()
        self.assertEqual(self.command("provision")[0], 1)
        self.assertEqual(self.counts(), before)
        with self.assertRaises(ManagedIdentityError):
            self.lookup()

    def test_concurrent_provision_has_one_canonical_identity(self):
        barrier = Barrier(3)
        before = self.counts()

        def provision(_):
            barrier.wait(timeout=5)
            return run_managed_identity_command(
                provider=self.provider,
                key=self.key,
                action="provision",
                actor_id=self.actor,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

        with ThreadPoolExecutor(max_workers=3) as pool:
            memberships = tuple(pool.map(provision, range(3)))
        self.assertEqual(len(set(memberships)), 1)
        self.assertEqual(
            tuple(after - old for after, old in zip(self.counts(), before, strict=True)),
            (2, 1, 4, 1, 1),
        )

    def test_lost_commit_acknowledgement_reports_unknown_without_replay(self):
        class LostAcknowledgement(sqlite3.Connection):
            def execute(self, statement, parameters=()):
                result = super().execute(statement, parameters)
                if statement == "COMMIT":
                    raise sqlite3.OperationalError("disposable lost acknowledgement")
                return result

        path = database_path(self.home)

        class UncertainProvider:
            @contextmanager
            def session(self):
                with closing(
                    sqlite3.connect(
                        path,
                        factory=LostAcknowledgement,
                        isolation_level=None,
                    )
                ) as connection:
                    connection.row_factory = sqlite3.Row
                    connection.execute("PRAGMA foreign_keys = ON")
                    yield SQLiteConversationSession(connection)

        before = self.counts()
        with self.assertRaises(ManagedIdentityOutcomeUnknown):
            run_managed_identity_command(
                provider=UncertainProvider(),
                key=self.key,
                action="provision",
                actor_id=self.actor,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
        self.assertEqual(
            tuple(after - old for after, old in zip(self.counts(), before, strict=True)),
            (2, 1, 4, 1, 1),
        )
        code, output, error = self.command("inspect")
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(output)["state"], "active")


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"), "requires disposable TLS PostgreSQL"
)
class PostgreSQLManagedIdentityIntegrationTests(
    SelectedIdentityCommandContract, PostgreSQLSelectedCliFixture, unittest.TestCase
):
    def setUp(self):
        super().setUp()
        self._select_identity()

    def counts(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.operator) as connection:
            return tuple(
                connection.execute(
                    sql.SQL("SELECT count(*) AS count FROM {}").format(sql.Identifier(table))
                ).fetchone()["count"]
                for table in (
                    "branes",
                    "relations",
                    "events",
                    "managed_memberships",
                    "managed_identity_bindings",
                )
            )

    @contextmanager
    def binding_failure(self):
        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.operator) as connection:
            connection.execute("""CREATE FUNCTION test_binding_failure() RETURNS trigger
                LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'disposable binding fault'; END $$""")
            connection.execute("""CREATE TRIGGER test_binding_failure
                BEFORE INSERT ON managed_identity_bindings FOR EACH ROW
                EXECUTE FUNCTION test_binding_failure()""")
        try:
            yield
        finally:
            with open_connection(self.operator) as connection:
                connection.execute("DROP TRIGGER test_binding_failure ON managed_identity_bindings")
                connection.execute("DROP FUNCTION test_binding_failure()")
