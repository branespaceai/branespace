"""Shared real SQLite and PostgreSQL authority transactions; the synthetic operation owner is explicit.

This foundation does not qualify TLS, vault custody or an actual remote Engine.
The test owner records dispatched facts and validates exact retained bindings;
mere operation UUIDs never supply the required dispatch-owner proof.
"""

import hashlib
import os
import secrets
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.identity.managed import SQLiteManagedIdentityStore
from branespace.data_layer.sqlite.substrate.identity.nodes import SQLiteEnrolledNodeStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.managed_identity import (
    NODE_CHANGED,
    EnrolledNodeDenied,
    EnrolledNodeError,
    ExternalIdentityKey,
    NodeAuthorityScope,
    PriorAttemptBinding,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.branes.enrolled_nodes import EnrolledNodeRegistry
from branespace.kernel.services.branes.managed_identity import ManagedIdentityRegistry
from branespace.kernel.services.branes.service import BraneRegistryService


def identifier():
    return str(uuid4())


def credential():
    # Synthetic secret remains in process memory, never an assertion or fixture.
    return identifier(), hashlib.sha256(secrets.token_bytes(32)).hexdigest()


class SyntheticDispatchedAttemptOwner:
    """Test-only contract owner checking a real canonical fact in the same UoW."""

    def __init__(self, events, transactions, event_id, *, disposition=None):
        self.events = events
        self.transactions = transactions
        self.event_id = event_id
        self.disposition = disposition

    def require_dispatched_attempt(self, binding, *, scope):
        self.transactions.require_active(scope)
        event = self.events.get_event(self.event_id)
        if (
            event is None
            or event.event_type != "test.owner.dispatched"
            or event.source != "test.owner"
            or event.payload != binding.payload()
        ):
            raise EnrolledNodeDenied("Test contract owner has no exact dispatched attempt.")

    def require_custody_disposition(self, binding, *, disposition, scope):
        self.require_dispatched_attempt(binding, scope=scope)
        if disposition != self.disposition:
            raise EnrolledNodeDenied("Test contract owner has not admitted disposition.")


class EnrolledNodeContract:
    def setUp(self):
        self.initialize_storage()
        self.key = ExternalIdentityKey("work", "https://id.example.test", "alice")
        self.actor = "local.node.operator"
        with self.transaction() as tx:
            member = tx.memberships.provision(self.key, actor_id=self.actor, scope=tx.scope)
        self.authority_scope = NodeAuthorityScope(
            identifier(), identifier(), self.key.context_id, member.principal_scope
        )
        self.credential_id, self.digest = credential()
        self.node = self.enroll()
        self.binding = PriorAttemptBinding(
            self.authority_scope,
            self.node.node_id,
            identifier(),
            identifier(),
            identifier(),
            "test.evidence.v1",
        )
        self.evidence_id, self.evidence_digest = credential()
        with self.transaction() as tx:
            self.dispatch_id = tx.events.append(
                event_type="test.owner.dispatched",
                source="test.owner",
                actor_id=self.actor,
                payload=self.binding.payload(),
            ).id

    @contextmanager
    def transaction(self, connection=None):
        if connection is None:
            with self.open_connection() as opened, self.transaction(opened) as tx:
                yield tx
            return
        transactions, events, branes, relations, nodes, identities = self.participants(connection)
        registry = BraneRegistryService(
            branes=branes,
            relations=relations,
            events=events,
            transactions=transactions,
        )
        memberships = ManagedIdentityRegistry(
            identities=identities,
            registry=registry,
            events=events,
            transactions=transactions,
        )
        service = EnrolledNodeRegistry(
            nodes=nodes, registry=registry, events=events, transactions=transactions
        )
        with transactions.transaction() as scope:
            yield SimpleNamespace(
                connection=connection,
                transactions=transactions,
                scope=scope,
                events=events,
                nodes=nodes,
                service=service,
                memberships=memberships,
            )

    def enroll(self, *, credential_id=None, digest=None):
        with self.transaction() as tx:
            return tx.service.enroll(
                self.authority_scope,
                credential_id=credential_id or self.credential_id,
                verifier_digest=digest or self.digest,
                actor_id=self.actor,
                scope=tx.scope,
            )

    def owner(self, tx, *, disposition=None):
        return SyntheticDispatchedAttemptOwner(
            tx.events, tx.transactions, self.dispatch_id, disposition=disposition
        )

    def retain(self, *, binding=None, credential_id=None, digest=None):
        with self.transaction() as tx:
            return tx.service.retain_attempt_authority(
                binding or self.binding,
                owner=self.owner(tx),
                credential_id=credential_id or self.evidence_id,
                verifier_digest=digest or self.evidence_digest,
                actor_id=self.actor,
                scope=tx.scope,
            )

    def authenticate_node(
        self, *, node=None, authority_scope=None, credential_id=None, digest=None
    ):
        node = node or self.node
        with self.transaction() as tx:
            return tx.service.authenticate_new_work(
                node.node_id,
                authority_scope=authority_scope or self.authority_scope,
                credential_id=credential_id or node.credential_id,
                presented_digest=digest or node.verifier_digest,
                expected_revision=node.revision,
                scope=tx.scope,
            )

    def authenticate_evidence(self, authority, *, binding=None, credential_id=None, digest=None):
        with self.transaction() as tx:
            return tx.service.authenticate_prior_attempt(
                authority.authority_id,
                binding=binding or self.binding,
                credential_id=credential_id or authority.credential_id,
                presented_digest=digest or authority.verifier_digest,
                expected_revision=authority.revision,
                scope=tx.scope,
            )

    def counts(self):
        with self.open_connection() as connection:
            return tuple(
                connection.execute(f"SELECT count(*) AS count FROM {table}").fetchone()["count"]
                for table in (
                    "events",
                    "branes",
                    "relations",
                    "enrolled_nodes",
                    "prior_attempt_authorities",
                    "enrolled_node_credentials",
                )
            )

    def test_enrollment_survives_restart_and_is_canonical_graph(self):
        self.assertEqual(self.authenticate_node(), self.node)
        self.assertNotIn(self.digest, repr(self.node))
        with self.transaction() as tx:
            event = tx.events.get_event(self.node.enrollment_event_id)
            self.assertEqual(event.payload, self.node.payload())
            self.assertEqual(tx.nodes.get_node(self.node.node_id, scope=tx.scope), self.node)

    def test_authentication_is_exact_purpose_context_history_and_revision(self):
        for scope in (
            replace(self.authority_scope, store_id=identifier()),
            replace(self.authority_scope, history_id=identifier()),
            replace(self.authority_scope, context_id="Work"),
        ):
            with self.subTest(scope=scope), self.assertRaises(EnrolledNodeDenied):
                self.authenticate_node(authority_scope=scope)
        with self.assertRaises(EnrolledNodeDenied):
            self.authenticate_node(credential_id=identifier())
        with self.assertRaises(EnrolledNodeDenied):
            self.authenticate_node(digest=credential()[1])
        with self.assertRaises(EnrolledNodeDenied):
            self.authenticate_node(node=replace(self.node, revision=2))
        with self.assertRaises(EnrolledNodeError):
            self.authenticate_node(digest="not-a-verifier")

    def test_rotation_fences_old_revision_and_forbids_credential_reuse(self):
        new_id, new_digest = credential()
        with self.transaction() as tx:
            rotated = tx.service.rotate(
                self.node.node_id,
                credential_id=new_id,
                verifier_digest=new_digest,
                expected_revision=1,
                actor_id=self.actor,
                scope=tx.scope,
            )
        with self.assertRaises(EnrolledNodeDenied):
            self.authenticate_node()
        with self.assertRaises(EnrolledNodeDenied):
            self.authenticate_node(
                node=rotated, credential_id=self.credential_id, digest=self.digest
            )
        self.assertEqual(self.authenticate_node(node=rotated), rotated)
        before = self.counts()
        with self.assertRaises(EnrolledNodeError), self.transaction() as tx:
            tx.service.rotate(
                self.node.node_id,
                credential_id=self.credential_id,
                verifier_digest=self.digest,
                expected_revision=2,
                actor_id=self.actor,
                scope=tx.scope,
            )
        self.assertEqual(self.counts(), before)

    def test_membership_and_node_revocation_keep_prior_attempt_custody(self):
        authority = self.retain()
        with self.transaction() as tx:
            tx.memberships.set_state(
                self.key, state="revoked", expected_revision=1, actor_id=self.actor, scope=tx.scope
            )
            revoked = tx.service.revoke(
                self.node.node_id, expected_revision=1, actor_id=self.actor, scope=tx.scope
            )
        with self.assertRaises(EnrolledNodeDenied):
            self.authenticate_node(node=revoked)
        self.assertEqual(self.authenticate_evidence(authority), authority)
        with self.assertRaises(EnrolledNodeDenied):
            self.authenticate_node(
                credential_id=authority.credential_id, digest=authority.verifier_digest
            )

    def test_membership_revocation_alone_denies_live_new_work(self):
        with self.transaction() as tx:
            tx.memberships.set_state(
                self.key, state="revoked", expected_revision=1, actor_id=self.actor, scope=tx.scope
            )
        with self.assertRaises(EnrolledNodeDenied):
            self.authenticate_node()

    def test_evidence_requires_actual_owner_proof_and_distinct_credential(self):
        before = self.counts()
        with self.assertRaises(EnrolledNodeDenied):
            self.retain(binding=replace(self.binding, operation_id=identifier()))
        self.assertEqual(self.counts(), before)
        with self.assertRaises(EnrolledNodeError):
            self.retain(credential_id=self.credential_id, digest=self.digest)
        self.assertEqual(self.counts(), before)
        with self.assertRaises(EnrolledNodeError):
            self.retain(digest=self.digest)
        self.assertEqual(self.counts(), before)

    def test_prior_attempt_is_exact_and_cannot_be_new_work_or_other_attempt(self):
        authority = self.retain()
        self.assertNotIn(self.evidence_digest, repr(authority))
        for changed in (
            replace(self.binding, operation_id=identifier()),
            replace(self.binding, attempt_id=identifier()),
            replace(self.binding, origin_generation=identifier()),
            replace(self.binding, evidence_contract="test.evidence.v2"),
            replace(
                self.binding, authority_scope=replace(self.authority_scope, history_id=identifier())
            ),
        ):
            with self.subTest(binding=changed), self.assertRaises(EnrolledNodeDenied):
                self.authenticate_evidence(authority, binding=changed)
        with self.assertRaises(EnrolledNodeDenied):
            self.authenticate_evidence(
                authority, credential_id=self.credential_id, digest=self.digest
            )
        with self.assertRaises(EnrolledNodeDenied):
            self.authenticate_node(
                credential_id=authority.credential_id, digest=authority.verifier_digest
            )

    def test_compromise_revocation_denies_evidence_and_preserves_unknown_facts(self):
        authority = self.retain()
        with self.transaction() as tx:
            unknown = tx.events.append(
                event_type="test.owner.outcome_unknown",
                source="test.owner",
                actor_id=self.actor,
                payload={"attempt_id": self.binding.attempt_id, "state": "outcome_unknown"},
            )
            revoked = tx.service.revoke_evidence(
                authority.authority_id, expected_revision=1, actor_id=self.actor, scope=tx.scope
            )
        self.assertEqual(revoked.custody_state, "unresolved")
        with self.assertRaises(EnrolledNodeDenied):
            self.authenticate_evidence(revoked)
        with self.assertRaises(EnrolledNodeDenied), self.transaction() as tx:
            tx.service.dispose_custody(
                authority.authority_id,
                disposition="disposed",
                owner=self.owner(tx),
                expected_revision=2,
                actor_id=self.actor,
                scope=tx.scope,
            )
        with self.transaction() as tx:
            disposed = tx.service.dispose_custody(
                authority.authority_id,
                disposition="disposed",
                owner=self.owner(tx, disposition="disposed"),
                expected_revision=2,
                actor_id=self.actor,
                scope=tx.scope,
            )
            self.assertEqual(tx.events.get_event(unknown.id), unknown)
        self.assertEqual(disposed.custody_state, "disposed")
        self.assertEqual(disposed.intake_state, "revoked")
        with self.assertRaises(EnrolledNodeDenied):
            self.authenticate_evidence(disposed)

    def test_settlement_is_explicit_and_cannot_reopen_disposed_custody(self):
        authority = self.retain()
        with self.transaction() as tx:
            settled = tx.service.dispose_custody(
                authority.authority_id,
                disposition="settled",
                owner=self.owner(tx, disposition="settled"),
                expected_revision=1,
                actor_id=self.actor,
                scope=tx.scope,
            )
        self.assertEqual(settled.custody_state, "settled")
        with self.assertRaises(EnrolledNodeDenied), self.transaction() as tx:
            tx.service.dispose_custody(
                authority.authority_id,
                disposition="disposed",
                owner=self.owner(tx, disposition="disposed"),
                expected_revision=2,
                actor_id=self.actor,
                scope=tx.scope,
            )

    def test_projection_rollback_or_missing_canonical_projection_fails_closed(self):
        with self.transaction() as tx:
            tx.service.revoke(
                self.node.node_id, expected_revision=1, actor_id=self.actor, scope=tx.scope
            )
        with self.open_connection() as connection:
            connection.execute(
                f"UPDATE enrolled_nodes SET state = 'active', revision = 1, source_event_id = {self.parameter}",
                (self.node.source_event_id,),
            )
        with self.assertRaisesRegex(EnrolledNodeError, "canonical history"):
            self.authenticate_node()

    def test_evidence_projection_cannot_resurrect_revoked_authority(self):
        authority = self.retain()
        with self.transaction() as tx:
            tx.service.revoke_evidence(
                authority.authority_id, expected_revision=1, actor_id=self.actor, scope=tx.scope
            )
        with self.open_connection() as connection:
            connection.execute(
                "UPDATE prior_attempt_authorities SET intake_state = 'active', revision = 1, "
                f"source_event_id = {self.parameter}",
                (authority.source_event_id,),
            )
        with self.assertRaisesRegex(EnrolledNodeError, "canonical history"):
            self.authenticate_evidence(authority)

    def test_missing_projection_and_corrupted_credential_registry_fail_closed(self):
        authority = self.retain()
        with self.open_connection() as connection:
            connection.execute("DELETE FROM prior_attempt_authorities")
        with self.assertRaisesRegex(EnrolledNodeError, "needs repair"):
            self.authenticate_evidence(authority)
        with self.open_connection() as connection:
            connection.execute("DELETE FROM enrolled_node_credentials WHERE purpose = 'new_work'")
        with self.assertRaisesRegex(EnrolledNodeError, "registration"):
            self.authenticate_node()

    def test_foreign_or_expired_transaction_is_rejected_before_reads(self):
        with self.open_connection() as foreign, self.transaction() as tx:
            foreign_store = self.node_store_type(foreign, transactions=tx.transactions)
            with self.assertRaises(TransactionScopeError):
                foreign_store.get_node(self.node.node_id, scope=tx.scope)
        with self.assertRaises(TransactionScopeError):
            tx.nodes.get_node(self.node.node_id, scope=tx.scope)

    def test_projection_failure_rolls_back_credential_and_all_graph_facts(self):
        with self.open_connection() as connection:
            self.install_projection_failure(connection)
        before = self.counts()
        with self.assertRaises(self.projection_error):
            self.retain()
        self.assertEqual(self.counts(), before)

    def test_concurrent_rotation_has_one_winner_and_no_orphan_event(self):
        barrier = Barrier(2)
        before = self.counts()

        def rotate(_):
            next_id, next_digest = credential()
            barrier.wait(timeout=5)
            try:
                with self.transaction() as tx:
                    return tx.service.rotate(
                        self.node.node_id,
                        credential_id=next_id,
                        verifier_digest=next_digest,
                        expected_revision=1,
                        actor_id=self.actor,
                        scope=tx.scope,
                    )
            except EnrolledNodeDenied:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = tuple(pool.map(rotate, range(2)))
        self.assertEqual(sum(result is not None for result in results), 1)
        after = self.counts()
        self.assertEqual(
            tuple(new - old for new, old in zip(after, before, strict=True)), (1, 0, 0, 0, 0, 1)
        )

    def test_lost_commit_acknowledgement_preserves_fact_without_retry(self):
        with (
            self.lost_commit_connection() as connection,
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            self.transaction(connection) as tx,
        ):
            tx.service.revoke(
                self.node.node_id, expected_revision=1, actor_id=self.actor, scope=tx.scope
            )
        with self.transaction() as tx:
            current = tx.nodes.get_node(self.node.node_id, scope=tx.scope)
            self.assertEqual((current.state, current.revision), ("revoked", 2))

    def test_credential_lookup_recovers_lost_enrollment_response_without_replay(self):
        credential_id, digest = credential()
        with (
            self.lost_commit_connection() as connection,
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            self.transaction(connection) as tx,
        ):
            tx.service.enroll(
                self.authority_scope,
                credential_id=credential_id,
                verifier_digest=digest,
                actor_id=self.actor,
                scope=tx.scope,
            )
        before = self.counts()
        with self.transaction() as tx:
            found = tx.nodes.find_node_by_credential(credential_id, scope=tx.scope)
            self.assertEqual(
                (found.credential_id, found.verifier_digest, found.revision),
                (credential_id, digest, 1),
            )
            self.assertIsNone(tx.nodes.find_node_by_credential(identifier(), scope=tx.scope))
        self.assertEqual(self.counts(), before)

    def test_credential_lookup_preserves_retired_identity_after_rotation_and_revocation(self):
        next_id, next_digest = credential()
        with self.transaction() as tx:
            rotated = tx.service.rotate(
                self.node.node_id,
                credential_id=next_id,
                verifier_digest=next_digest,
                expected_revision=1,
                actor_id=self.actor,
                scope=tx.scope,
            )
        with self.transaction() as tx:
            self.assertEqual(
                tx.nodes.find_node_by_credential(self.credential_id, scope=tx.scope), rotated
            )
            self.assertEqual(tx.nodes.find_node_by_credential(next_id, scope=tx.scope), rotated)
            revoked = tx.service.revoke(
                rotated.node_id, expected_revision=2, actor_id=self.actor, scope=tx.scope
            )
        with self.transaction() as tx:
            self.assertEqual(
                tx.nodes.find_node_by_credential(self.credential_id, scope=tx.scope), revoked
            )

    def test_credential_lookup_rejects_missing_projection(self):
        with self.open_connection() as connection:
            connection.execute("DELETE FROM enrolled_nodes")
        with self.assertRaises(EnrolledNodeError), self.transaction() as tx:
            tx.nodes.find_node_by_credential(self.credential_id, scope=tx.scope)

    def test_credential_lookup_rejects_historical_cross_node_reuse(self):
        other_id, other_digest = credential()
        other = self.enroll(credential_id=other_id, digest=other_digest)
        with self.transaction() as tx:
            tx.events.append(
                event_type=NODE_CHANGED,
                source="kernel.identity",
                actor_id=self.actor,
                payload=other.payload() | {"credential_id": self.credential_id, "revision": 2},
            )
        with self.assertRaisesRegex(EnrolledNodeError, "conflicting"), self.transaction() as tx:
            tx.nodes.find_node_by_credential(self.credential_id, scope=tx.scope)


class EnrolledNodeIntegrationTests(EnrolledNodeContract, unittest.TestCase):
    parameter = "?"
    node_store_type = SQLiteEnrolledNodeStore
    projection_error = sqlite3.IntegrityError

    def initialize_storage(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = ensure_home(Path(directory.name) / "managed")
        initialize_database(self.home)
        self.path = database_path(self.home)

    def open_connection(self):
        return closing(connect_database(self.path))

    def participants(self, connection):
        transactions = SQLiteUnitOfWork(connection)
        return (
            transactions,
            SQLiteEventStore(connection),
            SQLiteBraneStore(connection),
            SQLiteRelationStore(connection),
            SQLiteEnrolledNodeStore(connection, transactions=transactions),
            SQLiteManagedIdentityStore(connection, transactions=transactions),
        )

    def install_projection_failure(self, connection):
        connection.execute("""CREATE TRIGGER fail_attempt BEFORE INSERT ON prior_attempt_authorities
            BEGIN SELECT RAISE(ABORT, 'disposable test failure'); END""")

    @contextmanager
    def lost_commit_connection(self):
        class LostAcknowledgement(sqlite3.Connection):
            def execute(self, statement, parameters=()):
                result = super().execute(statement, parameters)
                if statement == "COMMIT":
                    raise sqlite3.OperationalError("disposable lost acknowledgement")
                return result

        with closing(
            sqlite3.connect(self.path, isolation_level=None, factory=LostAcknowledgement)
        ) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            yield connection


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLEnrolledNodeIntegrationTests(EnrolledNodeContract, unittest.TestCase):
    parameter = "%s"

    def initialize_storage(self):
        from branespace.data_layer.postgresql.database.connection import PostgreSQLDestination
        from branespace.data_layer.postgresql.database.schema import initialize_conversation_proof
        from branespace.data_layer.postgresql.governance.identity.enrolled_nodes import (
            PostgreSQLEnrolledNodeStore,
        )
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        credentials = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if line and not line.startswith("#")
        )
        self.destination = PostgreSQLDestination(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            database=credentials["POSTGRES_DB"],
            user=credentials["POSTGRES_USER"],
            namespace="rd_nodes_" + uuid4().hex,
            password=lambda: credentials["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        initialize_conversation_proof(self.destination)
        self.addCleanup(self.drop_namespace)
        self.node_store_type = PostgreSQLEnrolledNodeStore
        # The connection boundary deliberately hides native row/credential details.
        self.projection_error = ConversationStorageError

    def open_connection(self):
        from branespace.data_layer.postgresql.database.connection import open_connection

        return open_connection(self.destination)

    def drop_namespace(self):
        from psycopg import sql

        with self.open_connection() as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.destination.namespace))
            )

    def participants(self, connection):
        from branespace.data_layer.postgresql.governance.identity.enrolled_nodes import (
            PostgreSQLEnrolledNodeStore,
        )
        from branespace.data_layer.postgresql.governance.identity.managed_identity import (
            PostgreSQLManagedIdentityStore,
        )
        from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
        from branespace.data_layer.postgresql.substrate.graph import (
            PostgreSQLBraneStore,
            PostgreSQLRelationStore,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        transactions = PostgreSQLUnitOfWork(connection)
        return (
            transactions,
            PostgreSQLEventStore(connection, transactions),
            PostgreSQLBraneStore(connection, transactions),
            PostgreSQLRelationStore(connection, transactions),
            PostgreSQLEnrolledNodeStore(connection, transactions=transactions),
            PostgreSQLManagedIdentityStore(connection, transactions=transactions),
        )

    def install_projection_failure(self, connection):
        connection.execute("""CREATE FUNCTION fail_attempt() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'disposable test failure'; END; $$;
            CREATE TRIGGER fail_attempt BEFORE INSERT ON prior_attempt_authorities
                FOR EACH ROW EXECUTE FUNCTION fail_attempt();""")

    @contextmanager
    def lost_commit_connection(self):
        from psycopg import OperationalError

        class LostAcknowledgement:
            def __init__(self, connection):
                self.connection = connection

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def execute(self, statement, *args, **kwargs):
                result = self.connection.execute(statement, *args, **kwargs)
                if statement == "COMMIT":
                    raise OperationalError("disposable lost acknowledgement")
                return result

        with self.open_connection() as connection:
            yield LostAcknowledgement(connection)
