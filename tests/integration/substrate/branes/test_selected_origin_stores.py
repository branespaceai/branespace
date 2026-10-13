"""Native origin custody conformance; no network proof or vault effects occur here."""

import hashlib
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    LOCAL_NODE_PREPARED,
    LOCAL_NODE_VAULT_CONFIRMED,
    MANAGED_CONTEXT_JOINED,
    MANAGED_CONTEXT_LEFT,
    LocalNodeBindingError,
    ManagedContextConfiguration,
    ManagedContextError,
    NodeAuthorityScope,
    NodeEnrollmentManifest,
)
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.branes.local_identity import LocalIdentityBootstrap
from branespace.kernel.services.branes.local_nodes import LocalNodeBindingRegistry
from branespace.kernel.services.branes.managed_contexts import ManagedContextRegistry
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.integration.substrate.restore.native import fixture


def identifier():
    return str(uuid4())


def context_configuration():
    return ManagedContextConfiguration(
        "https://core.example.test",
        identifier(),
        identifier(),
        "Work",
        "https://id.example.test/enterprise",
        "https://id.example.test/enterprise/.well-known/openid-configuration",
        "native-client",
        "http://127.0.0.1:8765/callback",
        "RS256",
        "https://core.example.test/api",
        "/private/test/issuer-ca.pem",
        "/private/test/service-ca.pem",
    )


def registry(session):
    return BraneRegistryService(
        branes=session.branes,
        relations=session.relations,
        events=session.events,
        transactions=session.transactions,
    )


def contexts(session):
    return ManagedContextRegistry(
        contexts=session.managed_contexts,
        registry=registry(session),
        events=session.events,
        transactions=session.transactions,
    )


def nodes(session):
    return LocalNodeBindingRegistry(
        nodes=session.local_node_bindings,
        contexts=session.managed_contexts,
        registry=registry(session),
        events=session.events,
        transactions=session.transactions,
    )


class SyntheticProofOwner:
    """Test only: verify exact fixture facts, never impersonate transport authentication."""

    def __init__(self, manifest, node_id):
        self.manifest, self.node_id = manifest, node_id

    def require_verified(self, binding, *, node_id, node_revision, scope):
        if (binding.manifest, node_id, node_revision) != (self.manifest, self.node_id, 1):
            raise LocalNodeBindingError("Synthetic proof differs.")


class LostAcknowledgementConnection:
    def __init__(self, connection, statement):
        self.connection, self.statement, self.dispatches = connection, statement, 0

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def execute(self, statement, parameters=()):
        result = self.connection.execute(statement, parameters)
        if statement == self.statement:
            self.dispatches += 1
            raise OSError("Synthetic transaction acknowledgement loss")
        return result


def fault_participants(connection, *, postgresql):
    # The wrapper preserves real native effects and loses only their acknowledgement.
    if postgresql:
        from branespace.data_layer.postgresql.governance.identity.contexts import (
            PostgreSQLManagedContextStore,
        )
        from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
        from branespace.data_layer.postgresql.substrate.graph import (
            PostgreSQLBraneStore,
            PostgreSQLRelationStore,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        transactions = PostgreSQLUnitOfWork(connection)
        events = PostgreSQLEventStore(connection, transactions)
        branes = PostgreSQLBraneStore(connection, transactions)
        relations = PostgreSQLRelationStore(connection, transactions)
        store = PostgreSQLManagedContextStore(connection, transactions=transactions)
    else:
        from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
        from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
        from branespace.data_layer.sqlite.substrate.identity.contexts import (
            SQLiteManagedContextStore,
        )
        from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        transactions = SQLiteUnitOfWork(connection)
        events = SQLiteEventStore(connection)
        branes, relations = SQLiteBraneStore(connection), SQLiteRelationStore(connection)
        store = SQLiteManagedContextStore(connection, transactions=transactions)
    return SimpleNamespace(
        transactions=transactions,
        events=events,
        branes=branes,
        relations=relations,
        managed_contexts=store,
    )


class OriginStoreContract:
    def initialize_origin(self):
        with self.storage.session() as session, session.transaction() as scope:
            self.local = LocalIdentityBootstrap(
                identities=session.local_identity,
                registry=registry(session),
                events=session.events,
                transactions=session.transactions,
            ).ensure_in_current_transaction(scope=scope)
        self.configuration = context_configuration()
        self.remote = PrincipalScope(identifier(), identifier())
        self.actor = self.local.principal_id

    def join(self, *, configuration=None, remote=None):
        with self.storage.session() as session, session.transaction() as scope:
            return contexts(session).join(
                self.local.principal_id,
                configuration or self.configuration,
                remote or self.remote,
                actor_id=self.actor,
                scope=scope,
            )

    def prepare(self, context=None):
        context = context or self.join()
        manifest = NodeEnrollmentManifest(
            context.configuration.service_origin,
            NodeAuthorityScope(
                context.configuration.store_id,
                context.configuration.history_id,
                context.configuration.context_id,
                context.remote_scope,
            ),
            identifier(),
            hashlib.sha256(uuid4().bytes).hexdigest(),
        )
        with self.storage.session() as session, session.transaction() as scope:
            binding = nodes(session).prepare(
                context.context_id,
                local_principal_id=self.local.principal_id,
                expected_context_revision=context.revision,
                manifest=manifest,
                secret_ref=SecretRef.parse("os:managed-node." + identifier()),
                actor_id=self.actor,
                scope=scope,
            )
        return binding

    def read(self, binding):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.local_node_bindings.get(
                binding.binding_id, local_principal_id=self.local.principal_id
            )

    def test_restart_join_and_prepare_retain_exact_distinct_identities(self):
        context = self.join()
        self.assertEqual(self.join(), context)
        binding = self.prepare(context)
        self.assertEqual(self.read(binding), binding)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.local_identity.read(), self.local)
            self.assertEqual(session.managed_contexts.list(self.local.principal_id), (context,))
            self.assertEqual(
                session.local_node_bindings.for_context(
                    context.context_id, local_principal_id=self.local.principal_id
                ),
                binding,
            )
            self.assertIsNone(session.branes.get_brane(self.remote.principal_id))
            facts = session.events.list_events()
            self.assertEqual(sum(e.event_type == MANAGED_CONTEXT_JOINED for e in facts), 1)
            self.assertEqual(sum(e.event_type == LOCAL_NODE_PREPARED for e in facts), 1)
        self.assertNotEqual(context.context_id, context.configuration.context_id)
        self.assertNotEqual(self.local.principal_id, context.remote_scope.principal_id)

    def test_unsnapshotted_reads_and_foreign_owner_fail_closed(self):
        context, binding = self.join(), self.prepare()
        with self.storage.session() as session:
            with self.assertRaises((ManagedContextError, ConversationStorageError)):
                session.managed_contexts.list(self.local.principal_id)
            with self.assertRaises((LocalNodeBindingError, ConversationStorageError)):
                session.local_node_bindings.get(binding.binding_id, local_principal_id=self.actor)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            with self.assertRaises(ManagedContextError):
                session.managed_contexts.get(context.context_id, local_principal_id=identifier())
            with self.assertRaises(LocalNodeBindingError):
                session.local_node_bindings.get(binding.binding_id, local_principal_id=identifier())

    def test_exact_case_history_and_remote_identity_never_merge(self):
        first = self.join()
        differences = (
            replace(self.configuration, context_id="work"),
            replace(self.configuration, client_id="Native-client"),
            replace(self.configuration, history_id=identifier()),
        )
        others = tuple(self.join(configuration=value) for value in differences)
        self.assertEqual(len({first.context_id, *(v.context_id for v in others)}), 4)
        self.assertNotEqual(
            self.join(remote=PrincipalScope(identifier(), identifier())).context_id,
            first.context_id,
        )

    def test_leave_rejoin_requires_new_node_proof_and_keeps_custody(self):
        context = self.join()
        binding = self.prepare(context)
        with self.storage.session() as session, session.transaction() as scope:
            confirmed = nodes(session).confirm_vault(
                binding.binding_id,
                local_principal_id=self.actor,
                expected_revision=1,
                actor_id=self.actor,
                scope=scope,
            )
            node_id = identifier()
            proof = SyntheticProofOwner(binding.manifest, node_id)
            active = nodes(session).activate(
                binding.binding_id,
                local_principal_id=self.actor,
                expected_revision=confirmed.revision,
                expected_context_revision=1,
                node_id=node_id,
                node_revision=1,
                owner=proof,
                actor_id=self.actor,
                scope=scope,
            )
        with self.storage.session() as session, session.transaction() as scope:
            left = contexts(session).leave(
                context.context_id,
                local_principal_id=self.actor,
                expected_revision=1,
                actor_id=self.actor,
                scope=scope,
            )
        self.assertEqual(self.read(binding), active)
        with self.storage.session() as session, session.transaction() as scope:
            rejoined = contexts(session).rejoin(
                context.context_id,
                local_principal_id=self.actor,
                configuration=self.configuration,
                remote_scope=self.remote,
                expected_revision=left.revision,
                actor_id=self.actor,
                scope=scope,
            )
            renewed = nodes(session).activate(
                binding.binding_id,
                local_principal_id=self.actor,
                expected_revision=active.revision,
                expected_context_revision=rejoined.revision,
                node_id=node_id,
                node_revision=1,
                owner=proof,
                actor_id=self.actor,
                scope=scope,
            )
        self.assertEqual(renewed.context_revision, 3)
        self.assertEqual(renewed.manifest, active.manifest)
        self.assertEqual(renewed.secret_ref, active.secret_ref)

    def test_stale_cas_and_foreign_transaction_leave_no_events(self):
        context = self.join()
        binding = self.prepare(context)
        with self.storage.session() as session, session.read_snapshot():
            before = session.events.list_events()
        with self.storage.session() as session, session.transaction() as scope:
            with self.assertRaises(ManagedContextError):
                contexts(session).leave(
                    context.context_id,
                    local_principal_id=self.actor,
                    expected_revision=2,
                    actor_id=self.actor,
                    scope=scope,
                )
            with self.assertRaises(LocalNodeBindingError):
                nodes(session).confirm_vault(
                    binding.binding_id,
                    local_principal_id=self.actor,
                    expected_revision=2,
                    actor_id=self.actor,
                    scope=scope,
                )
            with self.storage.session() as foreign:
                with self.assertRaises(TransactionScopeError):
                    foreign.managed_contexts.create(context, scope=scope)
                with self.assertRaises(TransactionScopeError):
                    foreign.local_node_bindings.create(binding, scope=scope)
        with self.storage.session() as session, session.read_snapshot():
            self.assertEqual(session.events.list_events(), before)

    def test_missing_context_projection_prevents_rejoin_and_duplicate_join(self):
        context = self.join()
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "DELETE FROM local_managed_contexts WHERE context_id=" + self.placeholder,
                (context.context_id,),
            )
        with self.assertRaises((ValueError, ConversationStorageError)):
            self.join()
        with (
            self.storage.session() as session,
            session.read_snapshot(),
            self.assertRaises(ManagedContextError),
        ):
            session.managed_contexts.list(self.actor)

    def test_missing_node_projection_cannot_regenerate_custody(self):
        binding = self.prepare()
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "DELETE FROM local_node_bindings WHERE binding_id=" + self.placeholder,
                (binding.binding_id,),
            )
        with self.assertRaises((ValueError, ConversationStorageError)):
            self.prepare()

    def test_stale_context_projection_cannot_hide_latest_leave(self):
        context = self.join()
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type=MANAGED_CONTEXT_LEFT,
                source="kernel.identity",
                actor_id=self.actor,
                payload=context.payload() | {"revision": 2, "state": "left"},
            )
        with (
            self.storage.session() as session,
            session.read_snapshot(),
            self.assertRaises(ManagedContextError),
        ):
            session.managed_contexts.get(context.context_id, local_principal_id=self.actor)

    def test_stale_node_projection_cannot_hide_latest_confirmation(self):
        binding = self.prepare()
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type=LOCAL_NODE_VAULT_CONFIRMED,
                source="kernel.identity",
                actor_id=self.actor,
                payload=replace(binding, revision=2, vault_confirmed=True).payload(),
            )
        with self.assertRaises((ValueError, ConversationStorageError)):
            self.read(binding)

    def test_wrong_source_duplicate_preparation_does_not_confirm_binding(self):
        binding = self.prepare()
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type=LOCAL_NODE_PREPARED,
                source="invalid.fixture.source",
                actor_id=self.actor,
                payload=binding.payload(),
            )
        with self.assertRaises((ValueError, ConversationStorageError)):
            self.read(binding)

    def test_immutable_configuration_and_node_projection_drift_deny(self):
        context, binding = self.join(), self.prepare()
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE local_managed_contexts SET client_id="
                + self.placeholder
                + " WHERE context_id="
                + self.placeholder,
                ("changed-client", context.context_id),
            )
        with self.assertRaises((ValueError, ConversationStorageError)):
            self.read(binding)

    def test_mutation_failure_rolls_back_graph_event_and_projection(self):
        with self.storage.session() as session, session.read_snapshot():
            before = session.events.list_events()
        with (
            self.storage.session() as session,
            patch.object(session.managed_contexts, "create", side_effect=ValueError("injected")),
            self.assertRaises(ValueError),
            session.transaction() as scope,
        ):
            contexts(session).join(
                self.actor, self.configuration, self.remote, actor_id=self.actor, scope=scope
            )
        with self.storage.session() as session, session.read_snapshot():
            self.assertEqual(session.events.list_events(), before)
            self.assertEqual(session.managed_contexts.list(self.actor), ())

    def test_concurrent_exact_join_serializes_once(self):
        barrier = Barrier(2)

        def joined():
            barrier.wait(timeout=10)
            return self.join()

        with ThreadPoolExecutor(max_workers=2) as executor:
            tasks = [executor.submit(joined) for _ in range(2)]
            records = tuple(task.result(timeout=15) for task in tasks)
        self.assertEqual(records[0], records[1])

    def test_committed_join_with_lost_acknowledgement_is_not_replayed(self):
        with self.storage.session() as session:
            connection = LostAcknowledgementConnection(session._connection, "COMMIT")
            native = fault_participants(connection, postgresql=self.placeholder == "%s")
            with (
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                native.transactions.transaction() as scope,
            ):
                context = contexts(native).join(
                    self.actor, self.configuration, self.remote, actor_id=self.actor, scope=scope
                )
            self.assertEqual(connection.dispatches, 1)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.managed_contexts.list(self.actor), (context,))
            self.assertEqual(
                sum(e.event_type == MANAGED_CONTEXT_JOINED for e in session.events.list_events()), 1
            )

    def test_rollback_acknowledgement_loss_is_unknown_without_retry(self):
        with self.storage.session() as session:
            connection = LostAcknowledgementConnection(session._connection, "ROLLBACK")
            native = fault_participants(connection, postgresql=self.placeholder == "%s")
            with (
                self.assertRaises(TransactionRollbackOutcomeUnknownError),
                native.transactions.transaction() as scope,
            ):
                contexts(native).join(
                    self.actor, self.configuration, self.remote, actor_id=self.actor, scope=scope
                )
                raise ValueError("Synthetic mutation owner failure")
            self.assertEqual(connection.dispatches, 1)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.managed_contexts.list(self.actor), ())


class SQLiteOriginStoreTests(OriginStoreContract, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()
        self.initialize_origin()


class PostgreSQLOriginStoreTests(OriginStoreContract, fixture.PostgreSQLRestoreFixture):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.initial_history = session.history.current()
        self.storage = self.provider(self.initial_history)
        self.initialize_origin()

    def test_foreign_namespace_and_stale_history_pin_cannot_read_custody(self):
        self.prepare()
        with (
            self.assertRaises(ConversationStorageError),
            replace(self.storage, expected_store_id=identifier()).session(),
        ):
            self.fail("Foreign identity was admitted")
        self.enroll()
        with self.assertRaises(CoreStorageUnavailable), self.storage.session():
            self.fail("Stale history admission was accepted")

    def test_unowned_read_committed_transaction_is_not_a_coherent_snapshot(self):
        context = self.join()
        with self.storage.session() as session:
            session._connection.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
            try:
                with self.assertRaises(ManagedContextError):
                    session.managed_contexts.get(context.context_id, local_principal_id=self.actor)
                with self.assertRaises(LocalNodeBindingError):
                    session.local_node_bindings.for_context(
                        context.context_id, local_principal_id=self.actor
                    )
            finally:
                session._connection.execute("ROLLBACK")
