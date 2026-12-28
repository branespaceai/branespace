"""ADR-167 owner semantics on the actual selected SQLite/PostgreSQL session."""

import os
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.operational_failures.commands import (
    service_for_session,
)
from branespace.app.services.operational_failures.fallback import (
    capture_bound_invocation,
    observe_provider_invocation,
)
from branespace.kernel.domain.substrate.operational_failures import (
    OPERATIONAL_FAILURE_SOURCE,
    FailureEvidence,
    FailureObservation,
    OperationalFailureConflict,
    RecoveryAction,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.support.substrate.home import initialized_home

ACTION = RecoveryAction(
    "inspect",
    "operational.recovery.v1",
    "fixture.provider",
    "binding-a",
    "target-a",
    "check_request_outcome",
    mode="reconcile",
)
OBSERVATION = FailureObservation(
    "problem-a",
    "fixture.provider",
    "plugin.runtime.load",
    "scope-a",
    "plugin_unavailable",
    (FailureEvidence("object", "fact-a"),),
    (ACTION,),
)
PROOF = (FailureEvidence("event", "proof-a"),)


class OperationalStorageContract:
    def setUp(self):
        self._session_lease = ExitStack()
        self.addCleanup(self._session_lease.close)
        self.session = self._session_lease.enter_context(self.provider.session())
        self.service, self.transactions, self.store = service_for_session(self.session)

    def events(self):
        return tuple(
            event
            for event in self.session.events.list_events()
            if event.source == OPERATIONAL_FAILURE_SOURCE
        )

    def observe(self, observation=OBSERVATION):
        with self.transactions.transaction() as scope:
            return self.service.observe_failure(observation, scope=scope)

    def claim(self, failure, request_id="request-a"):
        with self.transactions.transaction() as scope:
            return self.service.request_recovery(
                failure_id=failure.failure_id,
                expected_revision=failure.revision,
                action_id=ACTION.action_id,
                request_id=request_id,
                operation_id="operation-a",
                scope=scope,
            )

    def result(self, status, **kwargs):
        with self.transactions.transaction() as scope:
            return self.service.record_recovery_result(
                request_id="request-a", status=status, evidence=PROOF, scope=scope, **kwargs
            )

    def test_observation_idempotency_graph_history_and_reopen(self):
        first = self.observe()
        self.assertEqual(self.observe(), first)
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(self.store.active_count(), 1)
        self.assertEqual(
            self.session.branes.get_brane(first.failure_id).brane_type, "core.operational_failure"
        )
        self.assertEqual(len(self.session.relations.list_relations_for_brane(first.failure_id)), 2)
        with self.provider.session(readonly=True) as reopened, reopened.read_snapshot():
            store = reopened.operational_failures
            self.assertEqual(store.get(first.failure_id), first)
            self.assertEqual(store.observation_receipt(OBSERVATION.receipt_id), first)
            self.assertEqual(store.history(first.failure_id), self.events())
            self.assertEqual(store.list_active(), (first,))

    def test_late_recovery_cannot_resolve_newer_observation(self):
        first = self.observe()
        self.assertTrue(self.claim(first).claimed)
        newer = self.observe(replace(OBSERVATION, evidence=(FailureEvidence("object", "fact-b"),)))
        result = self.result("succeeded", resolves=True)
        self.assertTrue(result.active)
        self.assertEqual(result.observation_revision, newer.observation_revision)
        self.assertFalse(result.last_request.resolution_applied)
        with (
            self.transactions.transaction() as scope,
            self.assertRaises(OperationalFailureConflict),
        ):
            self.service.resolve_failure(
                failure_id=first.failure_id,
                expected_revision=first.revision,
                evidence=PROOF,
                scope=scope,
            )

    def test_unknown_recovery_survives_reopen_and_cannot_be_retried(self):
        first = self.observe()
        claim = self.claim(first)
        self.assertTrue(claim.claimed)
        self.assertFalse(self.claim(first).claimed)
        unknown = self.result("outcome_unknown")
        with self.provider.session(readonly=True) as reopened, reopened.read_snapshot():
            self.assertEqual(reopened.operational_failures.get(first.failure_id), unknown)
            self.assertEqual(
                reopened.operational_failures.request("request-a").status, "outcome_unknown"
            )
        retry = replace(ACTION, action_id="retry", mode="retry")
        updated = self.observe(replace(OBSERVATION, actions=(retry,)))
        self.assertEqual(updated.outcome, "outcome_unknown")
        with (
            self.transactions.transaction() as scope,
            self.assertRaises(OperationalFailureConflict),
        ):
            self.service.request_recovery(
                failure_id=first.failure_id,
                expected_revision=updated.revision,
                action_id="retry",
                request_id="new-request",
                operation_id="new-operation",
                scope=scope,
            )

    def test_failed_rebuild_keeps_existing_projection_and_history(self):
        before = self.observe()
        event = self.events()[0]
        with self.assertRaises(ValueError), self.transactions.transaction():
            self.store.rebuild((event, event))
        self.assertEqual(self.store.get(before.failure_id), before)
        self.store.audit()

    def test_competing_recovery_requests_admit_one_owner(self):
        first = self.observe()

        def claim(index):
            with self.provider.session() as session:
                service, transactions, _ = service_for_session(session)
                try:
                    with transactions.transaction() as scope:
                        return service.request_recovery(
                            failure_id=first.failure_id,
                            expected_revision=first.revision,
                            action_id=ACTION.action_id,
                            request_id=f"request-{index}",
                            operation_id=f"operation-{index}",
                            scope=scope,
                        ).claimed
                except OperationalFailureConflict:
                    return False

        with ThreadPoolExecutor(max_workers=3) as executor:
            results = tuple(executor.map(claim, range(3)))
        self.assertEqual(sum(results), 1)
        self.assertEqual(len(self.events()), 2)


class SQLiteOperationalStorageTests(OperationalStorageContract, unittest.TestCase):
    def setUp(self):
        home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        selected = select_core_storage(home)
        self.addCleanup(selected.close)
        self.provider = selected.conversation_storage()
        super().setUp()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLOperationalStorageTests(OperationalStorageContract, unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.postgresql.agents.composition.provider import (
            PostgreSQLConversationProofProvider,
        )
        from branespace.data_layer.postgresql.database.connection import PostgreSQLDestination
        from branespace.data_layer.postgresql.database.schema import initialize_conversation_proof

        credentials = dict(
            line.split("=", 1)
            for line in Path(os.environ["BRANESPACE_TEST_POSTGRES_ENV"]).read_text().splitlines()
            if line and not line.startswith("#")
        )
        destination = PostgreSQLDestination(
            host="127.0.0.1",
            port=int(os.environ["BRANESPACE_TEST_POSTGRES_PORT"]),
            database=credentials["POSTGRES_DB"],
            user=credentials["POSTGRES_USER"],
            namespace="rd_operational_" + uuid.uuid4().hex,
            password=lambda: credentials["POSTGRES_PASSWORD"],
            local_tcp=True,
        )
        self.provider = PostgreSQLConversationProofProvider(
            destination, initialize_conversation_proof(destination)
        )
        super().setUp()

    def test_missing_and_foreign_transaction_owners_cannot_mutate(self):
        from branespace.data_layer.postgresql.operational_failures.store import (
            PostgreSQLOperationalFailureStore,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        with self.assertRaises(TransactionScopeError):
            self.store.rebuild()
        foreign = PostgreSQLOperationalFailureStore(
            self.session._connection, PostgreSQLUnitOfWork(self.session._connection)
        )
        with self.transactions.transaction(), self.assertRaises(TransactionScopeError):
            foreign.rebuild()


class PostgreSQLReportingHistoryTests(PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.history = self.enroll()
        self.storage = self.provider(self.history)
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        runtime = SimpleNamespace(
            _publication_metadata=SimpleNamespace(
                storage_provider=self.storage, history=self.history
            )
        )
        self.prepared = SimpleNamespace(
            _storage_provider=self.storage,
            runtime_loading_result=runtime,
            preparation=SimpleNamespace(
                app_home=self.home, preflight=SimpleNamespace(runtime_loading_result=runtime)
            ),
            request_envelope=SimpleNamespace(
                invocation_id="model-a",
                command_origin="local.cli",
                caller_plugin_id="fixture.caller",
                selected_provider_plugin_id="fixture.model",
                selected_provider_id="fixture.model.default",
                selected_capability_name="model.infer",
            ),
        )

    def model_report(self):
        return capture_bound_invocation(
            self.prepared,
            operation_scope_digest="sha256:" + "a" * 64,
            resolvable_diagnostics=frozenset({"response_invalid"}),
        )

    def active(self, history):
        with self.provider(history).session(readonly=True) as session, session.read_snapshot():
            return session.operational_failures.list_active()

    def test_enrolled_model_and_generic_reporting_use_published_history(self):
        self.model_report()("response_invalid")
        self.assertEqual(len(self.active(self.history)), 1)
        self.model_report()("succeeded")
        self.assertEqual(self.active(self.history), ())
        request = SimpleNamespace(**vars(self.prepared.request_envelope))
        request.selected_capability_name = "fixture.operation"
        request.invocation_id = "generic-a"
        result = SimpleNamespace(invocation_state="outcome_unknown", provider_error_reason=None)

        @observe_provider_invocation
        def invoke(**kwargs):
            return result

        self.assertIs(
            invoke(
                preparation=self.prepared.preparation,
                request_envelope=request,
                storage_provider=self.storage,
            ),
            result,
        )
        (unknown,) = self.active(self.history)
        self.assertEqual(unknown.outcome, "outcome_unknown")
        self.assertFalse((self.home / "operational-status-unavailable").exists())

    def test_captured_reporting_cannot_write_across_a_history_transition(self):
        self.model_report()("response_invalid")
        (failure,) = self.active(self.history)
        late = self.model_report()
        namespace = self.bound_namespace(self.history)
        departed = namespace.drain()
        transition = self.transition(self.history, departed)
        with (
            namespace.restoration(expected_history=self.history, departed=departed) as lease,
            lease.transaction() as (_, scope),
        ):
            current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with self.provider(current).session(readonly=True) as session, session.read_snapshot():
            events = session.events.list_events()
        late("succeeded")
        late("outcome_unknown")
        self.assertEqual(self.active(current), (failure,))
        with self.provider(current).session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.list_events(), events)
        self.assertTrue((self.home / "operational-status-unavailable").is_file())
