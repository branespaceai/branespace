"""Query owner settlement wins over a late generic provider failure."""

import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.server.features.operational_status import AppOperationalEndpoint
from branespace.app.services.operational_failures.commands import record_observation
from branespace.app.services.operational_failures.fallback import observe_provider_invocation
from branespace.app.services.operational_failures.query import capture_query_failure
from branespace.app.services.relevance.query.preparation import ProductionRelevanceQueryService
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    initialize_database,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.data_layer.sqlite.relevance.queries.store import SQLiteRelevanceQueryOperationStore
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationState,
)
from branespace.kernel.domain.substrate.operational_failures import OperationalStatusUnavailable


class QuerySettlementTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.sessions = SQLiteDatabaseSessionFactory(initialize_database(self.home))
        self.owner = object.__new__(ProductionRelevanceQueryService)
        self.owner._app_home = self.home
        self.owner._database_sessions = self.sessions
        self.owner._clock = lambda: 1_790_337_610_000

    def operation(self, *, dispatched=True, conversation=None, focus="c", authority="d", route="a"):
        with self.sessions.existing() as connection:
            store = SQLiteRelevanceQueryOperationStore(connection)
            record = store.create(
                operation_id=str(uuid.uuid4()),
                operation_nonce=str(uuid.uuid4()),
                operation_kind=RelevanceQueryOperationKind.QUERY,
                runtime_generation=str(uuid.uuid4()),
                route_key_digest="sha256:" + route * 64,
                operation_route_digest="sha256:" + "b" * 64,
                source_plugin_id="example.records",
                authority_id="example.records/local",
                caller_plugin_id="ai.branespace.shell.spatial",
                purpose_id="spatial.conversation.relevance.v1",
                focus_digest="sha256:" + focus * 64,
                focus_session_id=conversation,
                now="2026-09-25T10:00:00.000Z",
            )
            if dispatched:
                store.bind_authority_scope(
                    operation_id=record.operation_id,
                    operation_nonce=record.operation_nonce,
                    authority_scope_digest="sha256:" + authority * 64,
                    now=record.created_at,
                )
                record = store.consume_nonce(
                    operation_id=record.operation_id,
                    operation_nonce=record.operation_nonce,
                    operation_kind=record.operation_kind,
                    authority_scope_digest="sha256:" + authority * 64,
                    now=record.created_at,
                )
            return record

    def settle(self, record, *, succeeded=False):
        self.owner._settle_query_operation(
            record,
            succeeded=succeeded,
            failure_code="relevance.invocation.deadline_exceeded",
            provider_plugin_id="example.relevance",
        )

    def active(self):
        with self.sessions.readonly() as connection:
            return SQLiteOperationalFailureStore(connection).list_active()

    def test_deadline_late_failure_and_new_success_preserve_one_exact_unknown(self):
        record = self.operation()
        self.settle(record)
        failures = self.active()
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0].outcome, "outcome_unknown")
        self.assertEqual(failures[0].diagnostic_code, "outcome_unconfirmed")
        invocation = observe_provider_invocation(
            lambda **_: SimpleNamespace(
                invocation_state="provider_failed", provider_error_reason=None
            )
        )
        invocation(request_envelope=SimpleNamespace(selected_capability_name="relevance.query"))
        self.settle(record, succeeded=True)
        self.settle(self.operation(), succeeded=True)
        self.assertEqual(self.active(), failures)
        with self.sessions.readonly() as connection:
            self.assertIs(
                SQLiteRelevanceQueryOperationStore(connection).get(record.operation_id).state,
                RelevanceQueryOperationState.OUTCOME_UNKNOWN,
            )
        row = AppOperationalEndpoint(app_home=self.home).status()["failures"][0]
        self.assertEqual(row["title"], "Related-item query outcome unconfirmed")
        self.assertIn("not been repeated", row["detail"])

    def test_restart_corrects_old_generic_failure_without_clearing_or_replaying_it(self):
        record = self.operation()
        # Reproduce a historical generic membrane observation against the exact
        # owner operation after its timeout; there is no new-style observation.
        self.owner._settle_query_operation(
            record,
            succeeded=False,
            failure_code="relevance.invocation.deadline_exceeded",
        )
        from branespace.kernel.domain.substrate.operational_failures import (
            FailureEvidence,
            FailureObservation,
        )

        historical = record_observation(
            self.home,
            FailureObservation(
                problem_key="legacy-query",
                plugin_id="example.relevance",
                operation="relevance.query",
                scope_id="legacy-scope",
                diagnostic_code="operation_failed",
                outcome="failed",
                evidence=(
                    FailureEvidence("object", f"capability-invocation:{record.operation_id}"),
                ),
            ),
        )
        unrelated = record_observation(
            self.home,
            replace(
                historical.observation,
                problem_key="unrelated",
                evidence=(FailureEvidence("object", "another-invocation"),),
            ),
        )
        endpoint = AppOperationalEndpoint(app_home=self.home)
        active = {failure.failure_id: failure for failure in self.active()}
        self.assertEqual(active[historical.failure_id].outcome, "outcome_unknown")
        self.assertEqual(active[historical.failure_id].evidence[:1], historical.evidence)
        self.assertEqual(
            active[historical.failure_id].evidence[1].target_id,
            f"relevance-query:{record.operation_id}",
        )
        self.assertEqual(active[unrelated.failure_id], unrelated)
        self.assertEqual(len(active), 2)
        before = self.active()
        endpoint.status()
        AppOperationalEndpoint(app_home=self.home).status()
        self.assertEqual(self.active(), before)

    def test_predispatch_rejection_creates_no_uncertain_effect_episode(self):
        self.settle(self.operation(dispatched=False))
        self.assertEqual(self.active(), ())

    def reject(self, record):
        self.owner._settle_query_operation(
            record,
            succeeded=False,
            completion_proven=True,
            completion_required=True,
            failure_code="relevance.invocation.response_claims_unavailable",
            provider_plugin_id="example.relevance",
        )

    def available(self, record, *, captured, current=True, completion=True, **payload):
        self.owner._settle_query_operation(
            record,
            succeeded=True,
            failure_code="relevance.query_failed",
            completion_proven=completion,
            completion_required=True,
            response=SimpleNamespace(
                payload={
                    "state": "ready",
                    "coverage": "complete",
                    "freshness": "current",
                    **payload,
                }
            ),
            availability_is_current=lambda: current,
            captured=captured,
            provider_plugin_id="example.relevance",
        )

    def test_completed_rejection_recovers_on_current_same_conversation_query(self):
        conversation = str(uuid.uuid4())
        first = self.operation(conversation=conversation)
        self.reject(first)
        (failure,) = self.active()
        self.assertEqual(failure.outcome, "failed")
        with self.sessions.readonly() as connection:
            self.assertEqual(
                SQLiteRelevanceQueryOperationStore(connection).get(first.operation_id).state,
                RelevanceQueryOperationState.RESPONSE_REJECTED,
            )
        # The next message changes the focus snapshot, not its conversation.
        second = self.operation(conversation=conversation, focus="e")
        captured = capture_query_failure(self.home, second)
        self.assertEqual(captured, failure)
        self.available(second, captured=captured)
        self.assertEqual(self.active(), ())
        self.assertEqual(AppOperationalEndpoint(app_home=self.home).status()["mode"], "normal")
        with self.sessions.readonly() as connection:
            store = SQLiteOperationalFailureStore(connection)
            history = store.history(failure.failure_id)
            self.assertEqual(len(history), 2)
            self.assertTrue(history[-1].event_type.endswith("resolved"))
            self.assertTrue(
                SQLiteRelevanceQueryOperationStore(connection)
                .get(second.operation_id)
                .availability_proven
            )
        self.reject(self.operation(conversation=conversation))
        (recurrence,) = self.active()
        self.assertNotEqual(recurrence.failure_id, failure.failure_id)

    def test_other_conversation_route_or_authority_cannot_clear_rejection(self):
        conversation = str(uuid.uuid4())
        self.reject(self.operation(conversation=conversation))
        (failure,) = self.active()
        for changes in (
            {"conversation": str(uuid.uuid4())},
            {"authority": "e"},
            {"route": "e"},
        ):
            with self.subTest(changes=changes):
                record = self.operation(**{"conversation": conversation, **changes})
                self.assertIsNone(capture_query_failure(self.home, record))
                self.available(record, captured=failure)
                self.assertEqual(self.active(), (failure,))

    def test_stale_partial_or_unconfirmed_success_cannot_clear_rejection(self):
        conversation = str(uuid.uuid4())
        self.reject(self.operation(conversation=conversation))
        (failure,) = self.active()
        for changes in ({"current": False}, {"coverage": "partial"}, {"state": "unavailable"}):
            with self.subTest(changes=changes):
                self.available(
                    self.operation(conversation=conversation), captured=failure, **changes
                )
                self.assertEqual(self.active(), (failure,))
        record = self.operation(conversation=conversation)
        self.available(record, captured=failure, completion=False)
        active = self.active()
        self.assertEqual(len(active), 2)
        self.assertIn(failure, active)
        self.assertEqual(sum(item.outcome == "outcome_unknown" for item in active), 1)

    def test_late_resolution_cannot_clear_newer_observation(self):
        conversation = str(uuid.uuid4())
        self.reject(self.operation(conversation=conversation))
        (captured,) = self.active()
        self.reject(self.operation(conversation=conversation))
        (newer,) = self.active()
        self.assertGreater(newer.revision, captured.revision)
        self.available(self.operation(conversation=conversation), captured=captured)
        self.assertEqual(self.active(), (newer,))

    def test_success_and_unknown_remain_separate_even_for_same_conversation(self):
        conversation = str(uuid.uuid4())
        self.settle(self.operation(conversation=conversation))
        (unknown,) = self.active()
        self.reject(self.operation(conversation=conversation))
        record = self.operation(conversation=conversation)
        self.available(record, captured=capture_query_failure(self.home, record))
        self.assertEqual(self.active(), (unknown,))

    def test_failed_resolution_publication_rolls_back_receipt_and_withholds_normal(self):
        conversation = str(uuid.uuid4())
        self.reject(self.operation(conversation=conversation))
        (failure,) = self.active()
        record = self.operation(conversation=conversation)
        with patch(
            "branespace.app.services.relevance.query.settlement.publish_query_settlement",
            side_effect=RuntimeError("injected publication failure"),
        ):
            self.available(record, captured=failure)
        self.assertEqual(self.active(), (failure,))
        with self.sessions.readonly() as connection:
            receipt = SQLiteRelevanceQueryOperationStore(connection).get(record.operation_id)
            self.assertEqual(receipt.state, RelevanceQueryOperationState.IN_FLIGHT)
            self.assertFalse(receipt.availability_proven)
        with self.assertRaises(OperationalStatusUnavailable):
            AppOperationalEndpoint(app_home=self.home).status()
