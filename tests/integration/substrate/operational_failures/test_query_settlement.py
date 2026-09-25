"""Query owner settlement wins over a late generic provider failure."""

import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from branespace.app.server.features.operational_status import AppOperationalEndpoint
from branespace.app.services.operational_failures.commands import record_observation
from branespace.app.services.operational_failures.fallback import observe_provider_invocation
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

    def operation(self, *, dispatched=True):
        with self.sessions.existing() as connection:
            store = SQLiteRelevanceQueryOperationStore(connection)
            record = store.create(
                operation_id=str(uuid.uuid4()),
                operation_nonce=str(uuid.uuid4()),
                operation_kind=RelevanceQueryOperationKind.QUERY,
                runtime_generation=str(uuid.uuid4()),
                route_key_digest="sha256:" + "a" * 64,
                operation_route_digest="sha256:" + "b" * 64,
                source_plugin_id="example.records",
                authority_id="example.records/local",
                caller_plugin_id="ai.branespace.shell.spatial",
                purpose_id="spatial.conversation.relevance.v1",
                focus_digest="sha256:" + "c" * 64,
                now="2026-09-25T10:00:00.000Z",
            )
            if dispatched:
                store.bind_authority_scope(
                    operation_id=record.operation_id,
                    operation_nonce=record.operation_nonce,
                    authority_scope_digest="sha256:" + "d" * 64,
                    now=record.created_at,
                )
                record = store.consume_nonce(
                    operation_id=record.operation_id,
                    operation_nonce=record.operation_nonce,
                    operation_kind=record.operation_kind,
                    authority_scope_digest="sha256:" + "d" * 64,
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
