"""The selected session owns exact consent, replay and rollback on each engine."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    ConnectionOrigin,
    connection_binding_digest,
    connection_created_payload,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthAuthorizationOperation,
    OAuthMetadataDiscoveryApproval,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    operation_reserved_event,
)
from tests.contract.authorization.ceremonies.test_ceremony_records import (
    CONNECTION_ID,
    EPOCH,
    approval_payload,
    operation_payload,
    uid,
)
from tests.integration.agents.function_tool_preparation.storage.fixture import drop_native_namespace
from tests.integration.substrate.persistence import test_conversation_storage as storage


class CeremonyStoreContract:
    def arrange(self):
        clock = patch(
            "branespace.data_layer.authorization_journal.ceremonies.time.time_ns",
            return_value=EPOCH * 1_000_000,
        )
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.calls = []
        self.failure = None
        review = approval_payload()
        fields = dict(
            connection_id=CONNECTION_ID,
            display_name="Selected journal fixture",
            connection_type_id=review["parents"]["connection_type_id"],
            declaring_plugin_id="ai.branespace.integration.mcp",
            connection_type_digest=review["parents"]["connection_type_declaration_digest"],
            settings={"endpoint": "https://resource.example/workspace"},
            secret_refs={},
        )
        with self.provider.session() as session, session.transaction():
            connection = session.connections.create(**fields)
            event = session.events.append(
                event_type=CONNECTION_CREATED_EVENT_TYPE,
                source=CONNECTION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=connection_created_payload(
                    **fields,
                    origin=ConnectionOrigin("cli", "trusted_local_command"),
                ),
            )
        self.operation = OAuthAuthorizationOperation(
            operation_payload()
            | {
                "expected_connection_revision": event.sequence,
                "connection_binding_digest": connection_binding_digest(connection),
            }
        )
        review["parents"] |= {
            "connection_revision": event.sequence,
            "connection_binding_digest": connection_binding_digest(connection),
        }
        self.approval = OAuthMetadataDiscoveryApproval(review)

    def store(self, session, *, historical=False):
        def admit(name, *args):
            if historical:
                self.fail("readback repeated admission")
            session.require_active(args[-1])
            self.calls.append(name)
            if self.failure == name:
                raise ValueError("synthetic_participant_failure")

        return session.authorization_ceremony_store(
            require_parents_current=lambda *args: admit("parents", *args),
            require_presenter_decision=lambda *args: admit("decision", *args),
            require_coordinator_start=lambda *args: admit("start", *args),
        )

    def read(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return self.store(session, historical=True).get_authorization(uid(2))

    def prepare(self, operation=None, approval=None):
        with self.provider.session() as session, session.transaction() as scope:
            return self.store(session).prepare(
                scope=scope,
                operation=operation or self.operation,
                approval=approval or self.approval,
            )

    def decide(self, expected=None, successor="approved"):
        with self.provider.session() as session, session.transaction() as scope:
            return self.store(session).decide(
                scope=scope, expected=expected or self.approval, successor=successor
            )

    def consume(self, expected):
        with self.provider.session() as session, session.transaction() as scope:
            return self.store(session).consume(scope=scope, expected=expected)

    def facts(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return tuple(
                e for e in session.events.list_events() if e.source == OPERATION_EVENT_SOURCE
            )

    def test_restart_preserves_exact_preparation_approval_consumption_and_lookup(self):
        self.assertIsNone(self.read())
        prepared = self.prepare()
        self.assertEqual(self.read(), prepared)
        self.assertEqual(self.prepare(), prepared)
        approved = self.decide()
        self.assertEqual(self.read(), approved)
        consumed = self.consume(approved.approvals[0])
        self.assertEqual(consumed.lifecycle.state, "authorizing")
        self.assertEqual(self.read(), consumed)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            journal = self.store(session, historical=True)
            self.assertEqual(journal.get_operation(uid(1)), consumed.operations[0])
            self.assertEqual(
                journal.get_for_connection(
                    CONNECTION_ID, self.operation.payload["authorization_profile_id"]
                ),
                consumed,
            )
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.consume(approved.approvals[0])
        self.assertEqual(self.read(), consumed)

    def test_no_effect_cancellation_is_durable_and_never_consumes_again(self):
        self.prepare()
        current = self.consume(self.decide().approvals[0])
        with self.provider.session() as session, session.transaction() as scope:
            result = self.store(session).cancel_before_exchange(
                scope=scope,
                expected_operation=current.operations[0],
                diagnostic_code="cancelled",
            )
        self.assertEqual(result.lifecycle.state, "absent")
        self.assertEqual(result.operations[0].state.outcome, "no_effect")
        self.assertEqual(self.read(), result)

    def test_failed_admission_and_expired_approval_preserve_exact_history(self):
        before = self.prepare()
        self.failure = "decision"
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.decide()
        self.assertEqual(self.read(), before)
        self.failure = None
        approved = self.decide()
        self.failure = "start"
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.consume(approved.approvals[0])
        self.assertEqual(self.read(), approved)
        self.failure = None
        self.clock.return_value = (EPOCH + 121_000) * 1_000_000
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.consume(approved.approvals[0])
        self.assertEqual(self.read(), approved)

    def test_partial_mutation_rolls_back_even_if_caller_catches_failure(self):
        self.prepare()
        approved = self.decide()
        with self.provider.session() as session, session.transaction() as scope:
            store = self.store(session)
            append = store._append

            def failed(kind, payload):
                result = append(kind, payload)
                if kind.endswith("lifecycle.transitioned"):
                    raise ValueError("synthetic_partial_write")
                return result

            with (
                patch.object(store, "_append", failed),
                self.assertRaises(AuthorizationCeremonyUnavailable),
            ):
                store.consume(scope=scope, expected=approved.approvals[0])
        self.assertEqual(self.read(), approved)

    def test_foreign_and_closed_scopes_cannot_write(self):
        with self.provider.session() as session:
            journal = self.store(session)
            with self.assertRaises(TransactionScopeError):
                journal.prepare(
                    scope=TransactionScope(), operation=self.operation, approval=self.approval
                )
            with session.transaction() as closed:
                pass
            with self.assertRaises(TransactionScopeError):
                journal.prepare(scope=closed, operation=self.operation, approval=self.approval)
        self.assertIsNone(self.read())

    def test_duplicate_operation_reservations_fail_closed_after_restart(self):
        self.prepare()
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=OPERATION_RESERVED_EVENT,
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=operation_reserved_event(self.operation),
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()

    def test_unknown_future_fact_is_never_treated_as_absent(self):
        self.prepare()
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type="kernel.connection_authorization.oauth.future",
                source=OPERATION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload={"authorization_id": uid(2), "operation_id": uid(1)},
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()

    def test_owned_graph_repair_preserves_all_canonical_facts(self):
        from uuid import UUID, uuid5

        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.operations import (
            OAUTH_OPERATION_RELATION,
        )

        expected = self.prepare()
        before = self.facts()
        relation_id = str(uuid5(UUID(uid(1)), OAUTH_OPERATION_RELATION))
        with self.provider.session() as session, session.transaction():
            self.erase_projection(session, relation_id)
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.read()
        with self.provider.session() as session, session.transaction() as scope:
            repaired = self.store(session, historical=True).rebuild(
                scope=scope, authorization_id=uid(2)
            )
        self.assertEqual(repaired, expected)
        self.assertEqual(self.read(), expected)
        self.assertEqual(self.facts(), before)

    def test_one_decision_wins_between_independent_connections(self):
        self.prepare()
        barrier = Barrier(2)

        def decide():
            barrier.wait(5)
            try:
                return self.decide()
            except AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: decide(), range(2)))
        self.assertEqual(sum(r is not None for r in results), 1)
        self.assertEqual(self.read().approvals[0].payload["state"], "approved")


class SQLiteCeremonyStoreTests(CeremonyStoreContract, unittest.TestCase):
    reopen = storage.SQLiteConversationStorageTests.reopen

    def erase_projection(self, session, relation_id):
        session._connection.execute("DELETE FROM relations WHERE id = ?", (relation_id,))

    def setUp(self):
        storage.SQLiteConversationStorageTests.setUp(self)
        self.arrange()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLCeremonyStoreTests(CeremonyStoreContract, unittest.TestCase):
    reopen = storage.PostgreSQLConversationStorageTests.reopen

    def erase_projection(self, session, relation_id):
        session._connection.execute("DELETE FROM relations WHERE id = %s", (relation_id,))

    def setUp(self):
        storage.PostgreSQLConversationStorageTests.setUp(self)
        self.addCleanup(drop_native_namespace, self.destination)
        self.arrange()
