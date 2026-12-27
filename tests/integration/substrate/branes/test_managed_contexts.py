"""Actual local SQLite context custody after a synthetic caller-verified join.

Identity protocol and TLS are the app owner's separate integration proof. These
tests store only exact non-secret configuration and remote stable identities.
"""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.identity.contexts import SQLiteManagedContextStore
from branespace.data_layer.sqlite.substrate.identity.store import SQLiteLocalIdentityStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.identity import LOCAL_OPERATOR_BINDING, PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    MANAGED_CONTEXT_JOINED,
    MANAGED_CONTEXT_LEFT,
    MANAGED_CONTEXT_OWNER_RELATION,
    MANAGED_CONTEXT_REJOINED,
    ManagedContextConfiguration,
    ManagedContextError,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.branes.local_identity import LocalIdentityBootstrap
from branespace.kernel.services.branes.managed_contexts import ManagedContextRegistry
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.support.substrate.home import sqlite_schema_home


def identifier():
    return str(uuid4())


class ManagedContextStorageTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.path = database_path(sqlite_schema_home(root, directory="."))
        with closing(connect_database(self.path)) as connection:
            participants = self.participants(connection)
            self.local = LocalIdentityBootstrap(
                identities=SQLiteLocalIdentityStore(
                    connection, transactions=participants.transactions
                ),
                registry=participants.registry,
                events=participants.events,
                transactions=participants.transactions,
            ).ensure()
        self.configuration = ManagedContextConfiguration(
            service_origin="https://core.example.test",
            store_id=identifier(),
            history_id=identifier(),
            context_id="Work",
            issuer="https://id.example.test/enterprise",
            discovery_url="https://id.example.test/enterprise/.well-known/openid-configuration",
            client_id="native-client",
            redirect_uri="http://127.0.0.1:8765/callback",
            signing_algorithm="RS256",
            resource="https://core.example.test/api",
            issuer_ca_file="/private/test/issuer-ca.pem",
            service_ca_file="/private/test/service-ca.pem",
        )
        self.remote = PrincipalScope(identifier(), identifier())

    def participants(self, connection):
        transactions = SQLiteUnitOfWork(connection)
        events = SQLiteEventStore(connection)
        registry = BraneRegistryService(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            events=events,
            transactions=transactions,
        )
        contexts = SQLiteManagedContextStore(connection, transactions=transactions)
        service = ManagedContextRegistry(
            contexts=contexts, registry=registry, events=events, transactions=transactions
        )
        return SimpleNamespace(
            connection=connection,
            transactions=transactions,
            events=events,
            registry=registry,
            contexts=contexts,
            service=service,
        )

    @contextmanager
    def transaction(self):
        with closing(connect_database(self.path)) as connection:
            participants = self.participants(connection)
            with participants.transactions.transaction() as scope:
                participants.scope = scope
                yield participants

    def join(self, *, configuration=None, remote=None):
        with self.transaction() as tx:
            return tx.service.join(
                self.local.principal_id,
                self.configuration if configuration is None else configuration,
                self.remote if remote is None else remote,
                actor_id=LOCAL_OPERATOR_BINDING,
                scope=tx.scope,
            )

    def test_restart_idempotency_graph_and_personal_identity_remain_distinct(self):
        first = self.join()
        self.assertEqual(self.join(), first)
        with self.transaction() as tx:
            self.assertEqual(tx.contexts.list(self.local.principal_id), (first,))
            self.assertEqual(
                tx.contexts.get(first.context_id, local_principal_id=self.local.principal_id), first
            )
            self.assertEqual(
                SQLiteLocalIdentityStore(tx.connection, transactions=tx.transactions).read(),
                self.local,
            )
            self.assertIsNone(SQLiteBraneStore(tx.connection).get_brane(self.remote.principal_id))
            facts = tuple(
                event
                for event in tx.events.list_events()
                if event.event_type == MANAGED_CONTEXT_JOINED
            )
            self.assertEqual(len(facts), 1)
            self.assertEqual(dict(facts[0].payload), first.payload())
            self.assertEqual(
                set(first.configuration.payload()),
                {
                    "service_origin",
                    "store_id",
                    "history_id",
                    "context_id",
                    "issuer",
                    "discovery_url",
                    "client_id",
                    "redirect_uri",
                    "signing_algorithm",
                    "resource",
                    "issuer_ca_file",
                    "service_ca_file",
                },
            )

    def test_readonly_snapshot_works_and_unsnapshotted_read_fails(self):
        context = self.join()
        with closing(
            sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, isolation_level=None)
        ) as connection:
            connection.row_factory = sqlite3.Row
            store = self.participants(connection).contexts
            with self.assertRaises(ManagedContextError):
                store.list(self.local.principal_id)
            connection.execute("BEGIN")
            try:
                self.assertEqual(
                    store.get(context.context_id, local_principal_id=self.local.principal_id),
                    context,
                )
            finally:
                connection.execute("ROLLBACK")

    def test_leave_and_explicit_exact_rejoin_keep_identity_and_increment_revision(self):
        initial = self.join()
        with self.transaction() as tx:
            left = tx.service.leave(
                initial.context_id,
                local_principal_id=self.local.principal_id,
                expected_revision=1,
                actor_id=LOCAL_OPERATOR_BINDING,
                scope=tx.scope,
            )
        self.assertEqual((left.state, left.revision), ("left", 2))
        with self.assertRaises(ManagedContextError):
            self.join()
        with self.transaction() as tx:
            active = tx.service.rejoin(
                initial.context_id,
                local_principal_id=self.local.principal_id,
                configuration=self.configuration,
                remote_scope=self.remote,
                expected_revision=2,
                actor_id=LOCAL_OPERATOR_BINDING,
                scope=tx.scope,
            )
        self.assertEqual(
            (active.context_id, active.state, active.revision), (initial.context_id, "active", 3)
        )
        with self.transaction() as tx:
            self.assertEqual(tx.contexts.list(self.local.principal_id), (active,))
            self.assertEqual(
                sum(event.event_type == MANAGED_CONTEXT_LEFT for event in tx.events.list_events()),
                1,
            )
            self.assertEqual(
                sum(
                    event.event_type == MANAGED_CONTEXT_REJOINED
                    for event in tx.events.list_events()
                ),
                1,
            )

    def test_stale_revision_foreign_owner_and_changed_rejoin_identity_deny(self):
        initial = self.join()
        for changes in (
            {"expected_revision": 0},
            {"expected_revision": True},
            {"configuration": replace(self.configuration, history_id=identifier())},
            {"configuration": replace(self.configuration, context_id="work")},
            {"remote_scope": PrincipalScope(identifier(), identifier())},
            {"local_principal_id": identifier()},
        ):
            with (
                self.subTest(changes=tuple(changes)),
                self.assertRaises(ValueError),
                self.transaction() as tx,
            ):
                tx.service.rejoin(
                    initial.context_id,
                    **(
                        {
                            "local_principal_id": self.local.principal_id,
                            "configuration": self.configuration,
                            "remote_scope": self.remote,
                            "expected_revision": 1,
                            "actor_id": LOCAL_OPERATOR_BINDING,
                            "scope": tx.scope,
                        }
                        | changes
                    ),
                )
        with self.transaction() as tx:
            self.assertEqual(tx.contexts.list(self.local.principal_id), (initial,))

    def test_personal_and_distinct_remote_contexts_never_merge(self):
        first = self.join()
        second = self.join(configuration=replace(self.configuration, context_id="Personal"))
        third = self.join(remote=PrincipalScope(identifier(), identifier()))
        self.assertEqual(len({first.context_id, second.context_id, third.context_id}), 3)
        with self.transaction() as tx:
            self.assertEqual(len(tx.contexts.list(self.local.principal_id)), 3)

    def test_deleted_projection_is_not_adopted_or_recreated(self):
        context = self.join()
        with self.transaction() as tx:
            tx.connection.execute(
                "DELETE FROM local_managed_contexts WHERE context_id = ?", (context.context_id,)
            )
        with self.assertRaises(ManagedContextError):
            self.join()
        with self.assertRaises(ManagedContextError), self.transaction() as tx:
            tx.contexts.list(self.local.principal_id)

    def test_modified_configuration_projection_fails_canonical_comparison(self):
        context = self.join()
        with self.transaction() as tx:
            tx.connection.execute(
                "UPDATE local_managed_contexts SET client_id = ? WHERE context_id = ?",
                ("different", context.context_id),
            )
        with self.assertRaises(ManagedContextError), self.transaction() as tx:
            tx.contexts.get(context.context_id, local_principal_id=self.local.principal_id)

    def test_competing_typed_owner_relation_fails_closed(self):
        context = self.join()
        with self.transaction() as tx:
            tx.registry.create_relation_in_current_transaction(
                scope=tx.scope,
                relation_type=MANAGED_CONTEXT_OWNER_RELATION,
                participants=(
                    RelationParticipant(
                        "owner", RelationTargetType.BRANE, self.local.private_space_id, 1
                    ),
                    RelationParticipant("context", RelationTargetType.BRANE, context.context_id, 2),
                ),
                actor_id=LOCAL_OPERATOR_BINDING,
            )
        with self.assertRaises(ManagedContextError), self.transaction() as tx:
            tx.contexts.get(context.context_id, local_principal_id=self.local.principal_id)

    def test_stale_projection_cannot_resurrect_left_context(self):
        context = self.join()
        with self.transaction() as tx:
            tx.service.leave(
                context.context_id,
                local_principal_id=self.local.principal_id,
                expected_revision=1,
                actor_id=LOCAL_OPERATOR_BINDING,
                scope=tx.scope,
            )
        with self.transaction() as tx:
            tx.connection.execute(
                "UPDATE local_managed_contexts SET state = 'active', revision = 1, "
                "source_event_id = ? WHERE context_id = ?",
                (context.source_event_id, context.context_id),
            )
        with self.assertRaises(ManagedContextError):
            self.join()

    def test_projection_failure_rolls_back_complete_context_graph(self):
        with self.transaction() as tx:
            before = tx.events.list_events()
            tx.connection.execute(
                "CREATE TRIGGER fail_context BEFORE INSERT ON local_managed_contexts "
                "BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.join()
        with self.transaction() as tx:
            self.assertEqual(tx.contexts.list(self.local.principal_id), ())
            self.assertEqual(tx.events.list_events(), before)

    def test_foreign_transaction_is_rejected_before_context_facts(self):
        with self.transaction() as left, closing(connect_database(self.path)) as connection:
            right = self.participants(connection)
            with self.assertRaises(TransactionScopeError):
                right.service.join(
                    self.local.principal_id,
                    self.configuration,
                    self.remote,
                    actor_id=LOCAL_OPERATOR_BINDING,
                    scope=left.scope,
                )

    def test_concurrent_exact_join_keeps_one_canonical_context(self):
        barrier = Barrier(2)

        def joined():
            barrier.wait(timeout=10)
            return self.join()

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(joined) for _ in range(2)]
            contexts = [future.result(timeout=15) for future in futures]
        self.assertEqual(contexts[0], contexts[1])

    def test_lost_commit_acknowledgement_retains_join_without_retry(self):
        class LostAcknowledgement(sqlite3.Connection):
            def execute(self, statement, parameters=()):
                result = super().execute(statement, parameters)
                if statement == "COMMIT":
                    raise sqlite3.OperationalError("synthetic lost acknowledgement")
                return result

        with closing(
            sqlite3.connect(self.path, isolation_level=None, factory=LostAcknowledgement)
        ) as connection:
            connection.row_factory = sqlite3.Row
            tx = self.participants(connection)
            with (
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                tx.transactions.transaction() as scope,
            ):
                pending = tx.service.join(
                    self.local.principal_id,
                    self.configuration,
                    self.remote,
                    actor_id=LOCAL_OPERATOR_BINDING,
                    scope=scope,
                )
        with self.transaction() as tx:
            self.assertEqual(tx.contexts.list(self.local.principal_id), (pending,))

    def test_configuration_is_closed_exact_and_rejects_untrusted_protocols(self):
        self.assertEqual(
            ManagedContextConfiguration.from_payload(self.configuration.payload()),
            self.configuration,
        )
        changes = (
            {"issuer": "http://127.0.0.1/issuer"},
            {"service_origin": "http://localhost"},
            {"service_origin": "https://@core.example.test"},
            {"service_origin": "https://core.example.test/path"},
            {"discovery_url": "https://other.example.test/discovery"},
            {"redirect_uri": "http://localhost:8765/callback"},
            {"redirect_uri": "http://192.168.1.2:8765/callback"},
            {"redirect_uri": "http://127.0.0.1:0/callback"},
            {"resource": "https://core.example.test?token=not-a-real-token"},
            {"issuer_ca_file": "relative.pem"},
            {"signing_algorithm": "none"},
            {"signing_algorithm": []},
        )
        for item in changes:
            with self.subTest(item=tuple(item)), self.assertRaises(ValueError):
                replace(self.configuration, **item)
        with self.assertRaises(ManagedContextError):
            ManagedContextConfiguration.from_payload(
                self.configuration.payload() | {"access_token": "synthetic"}
            )
