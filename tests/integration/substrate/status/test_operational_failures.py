from __future__ import annotations

import shutil
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.operational_failures import (
    FailureEvidence,
    FailureObservation,
    OperationalFailureConflict,
    OperationalStatusUnavailable,
    RecoveryAction,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.kernel.services.status.operational import OperationalFailureService


def compose(connection):
    store = SQLiteOperationalFailureStore(connection)
    transactions = SQLiteUnitOfWork(connection)
    service = OperationalFailureService(
        store,
        SQLiteEventStore(connection),
        SQLiteBraneStore(connection),
        SQLiteRelationStore(connection),
        transactions,
    )
    return service, store, transactions


class OperationalFailureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.baseline_directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.baseline_directory.cleanup)
        cls.baseline = Path(cls.baseline_directory.name) / "baseline.sqlite3"
        connection = connect_database(cls.baseline)
        try:
            run_migrations(connection, load_migrations())
        finally:
            connection.close()

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "operational.sqlite3"
        shutil.copyfile(self.baseline, self.path)
        self.connection = connect_database(self.path)
        self.addCleanup(self.connection.close)
        self.service, self.store, self.transactions = compose(self.connection)
        self.events = SQLiteEventStore(self.connection)
        self.action = RecoveryAction(
            "recover",
            "core.indexing.recover",
            "example.plugin",
            "sha256:binding",
            "target-a",
            "retry_indexing",
        )
        self.observation = FailureObservation(
            "problem-a",
            "example.plugin",
            "indexing",
            "source-a",
            "indexing_failed",
            (FailureEvidence("job", "job-a"),),
            (self.action,),
        )
        self.proof = (FailureEvidence("event", "proof-event"),)

    def observe(self, observation=None):
        with self.transactions.transaction() as scope:
            return self.service.observe_failure(observation or self.observation, scope=scope)

    def claim(self, failure, *, request_id="request-a", action_id="recover"):
        with self.transactions.transaction() as scope:
            return self.service.request_recovery(
                failure_id=failure.failure_id,
                expected_revision=failure.revision,
                action_id=action_id,
                request_id=request_id,
                operation_id="operation-a",
                scope=scope,
            )

    def result(self, *, request_id="request-a", status="failed", resolves=False, reconciles=False):
        with self.transactions.transaction() as scope:
            return self.service.record_recovery_result(
                request_id=request_id,
                status=status,
                evidence=self.proof,
                scope=scope,
                resolves=resolves,
                reconciles=reconciles,
            )

    def test_observation_dedup_resolution_new_episode_and_history(self) -> None:
        first = self.observe()
        self.assertEqual(self.observe(), first)
        changed = self.observe(
            replace(
                self.observation,
                diagnostic_code="provider_unavailable",
                evidence=(FailureEvidence("job", "job-b"),),
            )
        )
        self.assertEqual(changed.failure_id, first.failure_id)
        self.assertEqual(changed.revision, 2)
        with self.transactions.transaction() as scope:
            resolved = self.service.resolve_failure(
                failure_id=first.failure_id,
                expected_revision=changed.revision,
                evidence=self.proof,
                scope=scope,
            )
        self.assertFalse(resolved.active)
        self.assertEqual(self.store.active_count(), 0)
        self.assertEqual(self.observe(), first)
        recurrence = self.observe(
            replace(
                self.observation,
                evidence=(FailureEvidence("job", "job-c"),),
            )
        )
        self.assertNotEqual(recurrence.failure_id, first.failure_id)
        self.assertEqual(recurrence.previous_failure_id, first.failure_id)
        self.assertEqual(len(self.store.history(first.failure_id)), 3)
        self.assertEqual(self.store.active_count(), 1)

    def test_owner_proof_resolves_only_its_exact_episode_across_restart_and_rebuild(self):
        observation = FailureObservation(
            problem_key="catalog:source-a",
            plugin_id="example.catalog",
            operation="catalog.refresh",
            scope_id="source-a",
            diagnostic_code="operation_failed",
            evidence=(FailureEvidence("object", "refresh-a", "1"),),
        )
        captured = self.observe(observation)
        independent = self.observe(
            FailureObservation(
                problem_key="delivery:operation-b",
                plugin_id="example.delivery",
                operation="delivery.submit",
                scope_id="destination-b",
                diagnostic_code="outcome_unconfirmed",
                evidence=(FailureEvidence("object", "operation-b"),),
                outcome="outcome_unknown",
            )
        )
        current = self.observe(
            replace(observation, evidence=(FailureEvidence("object", "refresh-a", "2"),))
        )
        with self.transactions.transaction() as scope:
            event = self.events.append(
                event_type="example.catalog.refresh_completed",
                actor_id=None,
                source="example.catalog",
                payload={"operation_id": "refresh-a", "revision": 2},
            )
            proof = (FailureEvidence("event", event.id, str(event.sequence)),)
            with self.assertRaises(OperationalFailureConflict):
                self.service.resolve_failure(
                    failure_id=captured.failure_id,
                    expected_revision=captured.revision,
                    evidence=proof,
                    scope=scope,
                )
            # The owner admits its completion proof; the shared service only
            # applies it to the captured episode and observation revision.
            resolved = self.service.resolve_failure(
                failure_id=current.failure_id,
                expected_revision=current.revision,
                evidence=proof,
                scope=scope,
            )
        self.assertFalse(resolved.active)
        self.assertEqual(resolved.outcome, "failed")
        self.assertEqual(self.service.list_active_failures(), (independent,))
        history = self.store.history(resolved.failure_id)
        self.assertEqual(len(history), 3)
        self.assertEqual(
            history[-1].payload["evidence"],
            [{"target_type": "event", "target_id": event.id, "revision": str(event.sequence)}],
        )

        reopened = connect_database(self.path)
        try:
            service, store, transactions = compose(reopened)
            self.assertEqual(service.list_active_failures(), (independent,))
            with transactions.transaction():
                store.rebuild()
            self.assertEqual(service.get_failure(resolved.failure_id), resolved)
            self.assertEqual(service.list_active_failures(), (independent,))
            self.assertEqual(store.history(resolved.failure_id), history)
            self.assertEqual(len(store.history(independent.failure_id)), 1)
            self.assertEqual(store.active_count(), 1)
        finally:
            reopened.close()

    def test_direct_owner_resolution_cannot_bypass_unsettled_recovery(self):
        action = RecoveryAction(
            action_id="inspect",
            capability_id="example.catalog.inspect",
            plugin_id="example.catalog",
            binding_id="binding-a",
            target_id="refresh-a",
            label_key="check_request_outcome",
            mode="reconcile",
        )
        failure = self.observe(
            FailureObservation(
                problem_key="catalog:source-a",
                plugin_id="example.catalog",
                operation="catalog.refresh",
                scope_id="source-a",
                diagnostic_code="operation_failed",
                evidence=(FailureEvidence("object", "refresh-a"),),
                actions=(action,),
            )
        )
        self.claim(failure, action_id=action.action_id)
        for status in ("pending", "outcome_unknown"):
            with self.subTest(status=status):
                if status == "outcome_unknown":
                    self.result(status=status)
                current = self.service.get_failure(failure.failure_id)
                self.assertEqual(current.last_request.status, status)
                with (
                    self.transactions.transaction() as scope,
                    self.assertRaises(OperationalFailureConflict),
                ):
                    self.service.resolve_failure(
                        failure_id=current.failure_id,
                        expected_revision=current.revision,
                        evidence=self.proof,
                        scope=scope,
                    )
                self.assertEqual(self.service.get_failure(failure.failure_id), current)

    def test_request_duplicates_and_competing_clicks_never_claim_twice(self) -> None:
        failure = self.observe()
        self.assertTrue(self.claim(failure).claimed)
        self.assertFalse(self.claim(failure).claimed)
        with self.assertRaises(OperationalFailureConflict):
            self.claim(failure, request_id="request-b")
        current = self.store.get(failure.failure_id)
        with self.assertRaises(OperationalFailureConflict):
            self.claim(current, request_id="request-b")
        self.assertEqual(len(self.store.history(failure.failure_id)), 2)

    def test_new_observation_preserves_pending_fence_and_late_success_cannot_clear_it(self) -> None:
        failure = self.observe()
        self.claim(failure)
        latest = self.observe(
            replace(
                self.observation,
                evidence=(FailureEvidence("job", "job-new"),),
            )
        )
        self.assertEqual(latest.last_request.status, "pending")
        result = self.result(status="succeeded", resolves=True)
        self.assertTrue(result.active)
        self.assertFalse(result.last_request.resolution_applied)
        self.assertEqual(result.observation_revision, 2)
        with self.transactions.transaction():
            self.store.rebuild()
        self.assertEqual(self.store.get(result.failure_id), result)

    def test_failed_recovery_stays_same_row_and_fresh_success_resolves(self) -> None:
        failure = self.observe()
        self.claim(failure)
        failed = self.result()
        self.assertEqual(failed.failure_id, failure.failure_id)
        self.assertTrue(failed.active)
        self.claim(failed, request_id="request-b")
        resolved = self.result(request_id="request-b", status="succeeded", resolves=True)
        self.assertFalse(resolved.active)
        self.assertEqual(self.store.active_count(), 0)
        self.assertEqual(len(self.store.history(failure.failure_id)), 5)
        with self.transactions.transaction():
            self.store.rebuild()
        self.assertEqual(self.store.get(failure.failure_id), resolved)

    def test_unknown_outcomes_allow_reconciliation_but_no_fresh_retry(self) -> None:
        check = replace(
            self.action, action_id="check", mode="reconcile", label_key="check_request_outcome"
        )
        failure = self.observe(
            replace(
                self.observation,
                outcome="outcome_unknown",
                actions=(self.action, check),
            )
        )
        with self.assertRaises(OperationalFailureConflict):
            self.claim(failure)
        self.claim(failure, action_id="check")
        current = self.result(status="succeeded")
        self.assertTrue(current.active)
        self.assertEqual(current.outcome, "outcome_unknown")
        with self.assertRaises(OperationalFailureConflict):
            self.claim(current, request_id="request-b")
        self.claim(current, request_id="request-c", action_id="check")
        resolved = self.result(request_id="request-c", status="succeeded", resolves=True)
        self.assertFalse(resolved.active)

    def test_unknown_request_accepts_only_explicit_terminal_proof_and_replays(self):
        failure = self.observe()
        self.claim(failure)
        self.result(status="outcome_unknown")
        with self.assertRaises(OperationalFailureConflict):
            self.result(status="succeeded", resolves=True)
        with self.assertRaises(ValueError):
            self.result(status="failed", reconciles=True)
        resolved = self.result(status="succeeded", resolves=True, reconciles=True)
        self.assertFalse(resolved.active)
        self.assertEqual(resolved.last_request.request_id, "request-a")
        with self.transactions.transaction():
            self.store.rebuild()
        self.assertEqual(self.store.get(failure.failure_id), resolved)

    def test_unknown_request_terminal_proof_cannot_clear_newer_observation(self):
        failure = self.observe()
        self.claim(failure)
        self.result(status="outcome_unknown")
        latest = self.observe(
            replace(self.observation, evidence=(FailureEvidence("job", "newer-job"),))
        )
        result = self.result(status="succeeded", resolves=True, reconciles=True)
        self.assertTrue(result.active)
        self.assertFalse(result.last_request.resolution_applied)
        self.assertEqual(result.observation_revision, latest.observation_revision)
        with self.transactions.transaction():
            self.store.rebuild()
        self.assertEqual(self.store.get(failure.failure_id), result)

    def test_unknown_recovery_and_restart_retain_dispatch_fence(self) -> None:
        failure = self.observe()
        self.claim(failure)
        connection = connect_database(self.path)
        try:
            service, store, transactions = compose(connection)
            current = store.get(failure.failure_id)
            with transactions.transaction() as scope, self.assertRaises(OperationalFailureConflict):
                service.request_recovery(
                    failure_id=current.failure_id,
                    expected_revision=current.revision,
                    action_id="recover",
                    request_id="another-request",
                    operation_id="other-op",
                    scope=scope,
                )
        finally:
            connection.close()
        unknown = self.result(status="outcome_unknown")
        self.assertEqual(unknown.outcome, "outcome_unknown")
        with self.assertRaises(OperationalFailureConflict):
            self.claim(unknown, request_id="request-b")

    def test_projection_loss_withholds_normal_and_rebuild_restores_receipts(self) -> None:
        failure = self.observe()
        self.claim(failure)
        current = self.result()
        self.connection.execute("DELETE FROM operational_failure_observations")
        with self.assertRaises(OperationalStatusUnavailable):
            self.store.audit()
        with self.transactions.transaction():
            self.store.rebuild()
        self.assertEqual(self.store.get(failure.failure_id), current)
        self.assertEqual(self.observe(), failure)
        self.assertFalse(self.claim(failure).claimed)
        self.connection.execute("DELETE FROM operational_failures")
        with self.assertRaises(OperationalStatusUnavailable):
            self.service.list_active_failures()
        with self.transactions.transaction():
            self.store.rebuild()
        self.assertEqual(self.store.active_count(), 1)

    def test_projection_corruption_is_unavailable_and_reads_perform_no_writes(self) -> None:
        failure = self.observe()
        before = self.connection.total_changes
        self.assertEqual(self.service.list_active_failures(), (failure,))
        self.store.active_count()
        self.store.history(failure.failure_id)
        self.assertEqual(self.connection.total_changes, before)
        self.connection.execute("UPDATE operational_failures SET payload_json='{}'")
        with self.assertRaises(OperationalStatusUnavailable):
            self.service.list_active_failures()

    def test_transaction_and_rollback_preserve_original_state(self) -> None:
        with self.assertRaises(TransactionScopeError):
            self.service.observe_failure(self.observation, scope=TransactionScope())
        with self.assertRaises(RuntimeError), self.transactions.transaction() as scope:
            self.service.observe_failure(self.observation, scope=scope)
            raise RuntimeError("rollback")
        self.assertEqual(self.store.active_count(), 0)
        self.assertEqual(self.events.list_events(), ())

    def test_independent_unknown_operations_and_bounded_indexed_pages(self) -> None:
        ids = []
        for index in range(3):
            failure = self.observe(
                replace(
                    self.observation,
                    problem_key=f"request-{index}",
                    outcome="outcome_unknown",
                    evidence=(FailureEvidence("object", f"invocation-{index}"),),
                )
            )
            ids.append(failure.failure_id)
        first = self.service.list_active_failures(limit=2)
        second = self.service.list_active_failures(limit=2, after=first[-1].failure_id)
        self.assertEqual([item.failure_id for item in (*first, *second)], sorted(ids))
        self.assertEqual(self.store.active_count(), 3)
        with self.assertRaises(ValueError):
            self.service.list_active_failures(limit=257)

    def test_two_connections_atomically_admit_only_one_recovery(self) -> None:
        failure = self.observe()
        barrier = threading.Barrier(2)
        results = []

        def contend(request_id):
            connection = connect_database(self.path)
            try:
                service, _, transactions = compose(connection)
                barrier.wait(timeout=5)
                try:
                    with transactions.transaction() as scope:
                        claim = service.request_recovery(
                            failure_id=failure.failure_id,
                            expected_revision=failure.revision,
                            action_id="recover",
                            request_id=request_id,
                            operation_id=request_id,
                            scope=scope,
                        )
                    results.append(claim.claimed)
                except OperationalFailureConflict:
                    results.append(False)
            finally:
                connection.close()

        threads = [threading.Thread(target=contend, args=(f"request-{i}",)) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(len(self.store.history(failure.failure_id)), 2)

    def test_diagnostics_fields_and_metadata_are_closed_and_bounded(self) -> None:
        for changes in (
            {"diagnostic_code": "secret provider error"},
            {"diagnostic_code": "/private/path"},
            {"scope_id": "scope with private prose"},
            {"evidence": ()},
            {"evidence": (FailureEvidence("job", "a"),) * 9},
            {"actions": (self.action,) * 5},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(self.observation, **changes)
        payload = self.observation.payload()
        payload["secret"] = "no"
        with self.assertRaises(TypeError):
            FailureObservation.from_payload(payload)
        with self.assertRaises(ValueError):
            replace(self.action, label_key="arbitrary prose")
