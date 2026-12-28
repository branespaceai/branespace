"""Query owner settlement wins over a late generic provider failure."""

import tempfile
import unittest
import uuid
from contextlib import closing, contextmanager
from dataclasses import replace
from threading import Lock, Thread
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.server.features.operational_status import AppOperationalEndpoint
from branespace.app.services.operational_failures.commands import record_observation
from branespace.app.services.operational_failures.fallback import observe_provider_invocation
from branespace.app.services.operational_failures.query import (
    QueryAvailabilityCapture,
    capture_query_failure,
)
from branespace.app.services.relevance.query import settlement
from branespace.app.services.relevance.query.preparation import ProductionRelevanceQueryService
from branespace.app.services.relevance.query.settlement_recovery import QuerySettlementRecovery
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.data_layer.sqlite.relevance.queries.store import (
    RelevanceQueryRouteBusy,
    SQLiteRelevanceQueryOperationStore,
)
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationState,
)
from branespace.kernel.domain.substrate.operational_failures import OperationalStatusUnavailable
from tests.integration.substrate.operational_failures._query_fixtures import (
    bind_storage,
    nonblocking_queries,
    private_conversation,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


def _settle_available(
    owner, record, *, captured, availability_is_current, completion=True, **payload
):
    owner._settle_query_operation(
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
        availability_is_current=availability_is_current,
        captured=captured,
        provider_plugin_id="example.relevance",
    )


class QuerySettlementTests(unittest.TestCase):
    def setUp(self):
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.sessions = SQLiteDatabaseSessionFactory(database_path(self.home))
        self.owner = object.__new__(ProductionRelevanceQueryService)
        self.owner._app_home = self.home
        bind_storage(self.owner, self.home)
        self.owner._clock = lambda: 1_790_337_610_000

    def operation(
        self,
        *,
        dispatched=True,
        conversation="new",
        focus="c",
        authority="d",
        route="a",
        provider="example.relevance",
    ):
        if conversation is not None:
            conversation = private_conversation(
                self.owner, None if conversation == "new" else conversation
            )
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
                provider_plugin_id=provider,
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

    def endpoint(self):
        return AppOperationalEndpoint(
            storage_provider=sqlite_storage_provider(self.home), app_home=self.home
        )

    def assert_reporting_incomplete(self):
        from branespace.data_layer.sqlite.operational_failures.reporting_health import (
            require_reporting_complete,
        )

        status = self.endpoint().status()
        self.assertEqual(status["mode"], "incomplete")
        self.assertFalse(status["reporting_coverage"]["acknowledged"])
        with self.assertRaises(OperationalStatusUnavailable):
            require_reporting_complete(self.home)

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
        self.assertIs(self.receipt(record).state, RelevanceQueryOperationState.OUTCOME_UNKNOWN)
        row = self.endpoint().status()["failures"][0]
        self.assertEqual(row["title"], "Related-item query outcome unconfirmed")
        self.assertIn("not been repeated", row["detail"])

    def test_restart_corrects_old_generic_failure_without_clearing_or_replaying_it(self):
        record = self.operation(provider=None)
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
            storage_provider=sqlite_storage_provider(self.home),
        )
        unrelated = record_observation(
            self.home,
            replace(
                historical.observation,
                problem_key="unrelated",
                evidence=(FailureEvidence("object", "another-invocation"),),
            ),
            storage_provider=sqlite_storage_provider(self.home),
        )
        endpoint = self.endpoint()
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
        self.endpoint().status()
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
        if captured is not None and not isinstance(captured, QueryAvailabilityCapture):
            captured = QueryAvailabilityCapture(record.operation_id, (captured,))
        _settle_available(
            self.owner,
            record,
            captured=captured,
            availability_is_current=lambda: current,
            completion=completion,
            **payload,
        )

    def rejected_conversation(self):
        conversation = str(uuid.uuid4())
        first = self.operation(conversation=conversation)
        self.reject(first)
        (failure,) = self.active()
        return conversation, first, failure

    def test_completed_rejection_recovers_on_current_same_conversation_query(self):
        conversation, first, failure = self.rejected_conversation()
        self.assertEqual(failure.outcome, "failed")
        with self.sessions.readonly() as connection:
            self.assertEqual(
                SQLiteRelevanceQueryOperationStore(connection).get(first.operation_id).state,
                RelevanceQueryOperationState.RESPONSE_REJECTED,
            )
        # The next message changes the focus snapshot, not its conversation.
        second = self.operation(conversation=conversation, focus="e")
        captured = capture_query_failure(
            second, storage_provider=sqlite_storage_provider(self.home)
        )
        self.assertEqual(captured.failures, (failure,))
        self.available(second, captured=captured)
        self.assertEqual(self.active(), ())
        self.assertEqual(
            self.endpoint().status()["mode"],
            "normal",
        )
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

    def test_availability_validation_releases_writer_and_rejects_intervening_commit(self):
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        conversation, first, failure = self.rejected_conversation()
        current = self.operation(conversation=conversation)
        writer_completed, writer_errors = [], []
        writer_pending = True

        def write():
            try:
                with (
                    closing(
                        connect_existing_database(database_path(self.home), busy_timeout_ms=0)
                    ) as other,
                    SQLiteUnitOfWork(other).transaction(),
                ):
                    other.execute(
                        "UPDATE relevance_query_operations SET updated_at = ? WHERE operation_id = ?",
                        ("2026-09-25T10:00:01.000Z", first.operation_id),
                    )
                writer_completed.append(True)
            except Exception as error:
                writer_errors.append(type(error).__name__)

        def revalidate():
            nonlocal writer_pending

            # A read-only owner validation can overlap unrelated writes; it
            # must not reserve Core's sole writer while doing discovery work.
            writer = Thread(target=write)
            writer.start()
            self.addCleanup(writer.join, 3)
            writer.join(3)
            writer_pending = writer.is_alive()
            return not writer_pending

        _settle_available(
            self.owner,
            current,
            captured=QueryAvailabilityCapture(current.operation_id, (failure,)),
            availability_is_current=revalidate,
        )
        # Settlement suppresses callback exceptions, so check the timed join here.
        self.assertFalse(writer_pending)
        self.assertEqual(writer_completed, [True], writer_errors)
        receipt = self.receipt(current)
        self.assertEqual(receipt.state, RelevanceQueryOperationState.SUCCEEDED)
        self.assertFalse(receipt.availability_proven)
        self.assertEqual(self.active(), (failure,))
        # The next independently admitted complete query can restore the same
        # availability incident; the rejected proof did not poison that route.
        subsequent = self.operation(conversation=conversation)
        self.available(
            subsequent,
            captured=capture_query_failure(
                subsequent, storage_provider=sqlite_storage_provider(self.home)
            ),
        )
        self.assertEqual(self.active(), ())
        self.assertEqual(
            self.endpoint().status()["mode"],
            "normal",
        )

    def test_stale_partial_or_unconfirmed_success_cannot_clear_rejection(self):
        conversation, _, failure = self.rejected_conversation()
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
        conversation, _, captured = self.rejected_conversation()
        self.reject(self.operation(conversation=conversation))
        (newer,) = self.active()
        self.assertGreater(newer.revision, captured.revision)
        self.available(self.operation(conversation=conversation), captured=captured)
        self.assertEqual(self.active(), (newer,))

    def test_busy_settlement_preserves_receipt_and_route_without_replaying_query(self):
        record = self.operation()
        nonblocking_queries(self.owner)
        with closing(connect_existing_database(database_path(self.home))) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            try:
                with self.assertLogs(settlement._LOGGER, level="WARNING") as logs:
                    self.settle(record, succeeded=True)
            finally:
                blocker.execute("ROLLBACK")
        self.assertIn("database_errors=storage_admission_busy", logs.records[0].getMessage())
        self.assertIn(f"operation={record.operation_id}", logs.records[0].getMessage())
        self.owner._runtime_generation = record.runtime_generation
        self.owner._recovery_lock = Lock()
        self.owner._recovered = False
        self.owner._recover_prior_runtime_once()
        self.assertEqual(self.receipt(record), record)
        with self.assertRaises(RelevanceQueryRouteBusy):
            self.operation()

    def enable_recovery(self, **options):
        recovery = QuerySettlementRecovery(**options)
        self.owner._settlement_recovery = recovery
        self.addCleanup(recovery.stop)
        return recovery

    def receipt(self, record):
        with self.sessions.readonly() as connection:
            return SQLiteRelevanceQueryOperationStore(connection).get(record.operation_id)

    def reserved_operation(self, **options):
        recovery = self.enable_recovery()
        record = self.operation(**options)
        with recovery.reserve(record.operation_id):
            pass
        return recovery, record

    def create_with_admission(self):
        self.owner._runtime_generation = str(uuid.uuid4())
        return self.owner._create_operation(
            kind=RelevanceQueryOperationKind.QUERY,
            sealed_route=SimpleNamespace(
                operation_route_digest="sha256:" + "b" * 64,
                provider=SimpleNamespace(provider_plugin_id="example.relevance"),
                dataset=SimpleNamespace(
                    source_plugin_id="example.records",
                    authority_mode=SimpleNamespace(id="local"),
                ),
            ),
            focus_digest="sha256:" + "c" * 64,
            focus_session_id=private_conversation(self.owner),
        )

    def test_held_writer_receipt_recovers_and_releases_route_without_provider_replay(self):
        recovery, record = self.reserved_operation()
        nonblocking_queries(self.owner)
        with (
            patch(
                "branespace.app.services.relevance.query.preparation.coordinate_relevance_query"
            ) as invoke,
            closing(connect_existing_database(database_path(self.home))) as blocker,
        ):
            blocker.execute("BEGIN IMMEDIATE")
            try:
                with self.assertLogs(settlement._LOGGER, level="WARNING"):
                    self.available(record, captured=None)
                self.assertEqual(recovery.pending, 1)
                self.assertEqual(self.receipt(record).state, RelevanceQueryOperationState.IN_FLIGHT)
            finally:
                blocker.execute("ROLLBACK")
            with self.assertRaises(RelevanceQueryRouteBusy):
                self.operation()
            recovery.retry_pending()
            self.assertEqual(recovery.pending, 0)
            receipt = self.receipt(record)
            self.assertEqual(receipt.state, RelevanceQueryOperationState.SUCCEEDED)
            self.assertFalse(receipt.availability_proven)
            self.assertNotEqual(self.operation().operation_id, record.operation_id)
            invoke.assert_not_called()

    def retained_unknown(self):
        recovery, record = self.reserved_operation()
        with (
            patch.object(
                settlement,
                "publish_query_settlement",
                side_effect=RuntimeError("retry publication"),
            ),
            self.assertLogs(settlement._LOGGER, level="WARNING"),
        ):
            self.settle(record)
        return recovery, record

    def test_retained_unknown_cannot_be_replaced_by_a_late_success(self):
        recovery, record = self.retained_unknown()
        self.assertEqual(recovery.pending, 1)
        self.available(record, captured=None)
        self.assertEqual(self.receipt(record).state, RelevanceQueryOperationState.IN_FLIGHT)
        recovery.retry_pending()
        receipt = self.receipt(record)
        self.assertEqual(receipt.state, RelevanceQueryOperationState.OUTCOME_UNKNOWN)
        self.assertEqual(receipt.failure_code, "relevance.invocation.deadline_exceeded")
        self.assertFalse(receipt.availability_proven)
        self.assertEqual(len(self.active()), 1)
        self.assertEqual(self.active()[0].outcome, "outcome_unknown")

    def test_lost_commit_acknowledgement_recovers_without_republishing_or_upgrading(self):
        recovery, record = self.reserved_operation()
        original = settlement._settlement_owner

        @contextmanager
        def lost_ack(owner):
            with original(owner) as (store, write):

                @contextmanager
                def writer():
                    with write() as value:
                        yield value
                    raise RuntimeError("commit acknowledgement lost")

                yield store, writer

        with (
            patch.object(settlement, "_settlement_owner", lost_ack),
            self.assertLogs(settlement._LOGGER, level="WARNING"),
        ):
            self.settle(record)
        self.assertEqual(recovery.pending, 1)
        self.assertEqual(self.receipt(record).state, RelevanceQueryOperationState.OUTCOME_UNKNOWN)
        before = self.active()
        with patch.object(settlement, "publish_query_settlement") as publish:
            recovery.retry_pending()
        publish.assert_not_called()
        self.assertEqual(recovery.pending, 0)
        self.assertEqual(self.active(), before)
        self.assertEqual(self.receipt(record).state, RelevanceQueryOperationState.OUTCOME_UNKNOWN)

    def test_recovered_receipt_does_not_reuse_availability_or_clear_shared_health_marker(self):
        from branespace.data_layer.sqlite.operational_failures.reporting_health import (
            mark_reporting_unavailable,
        )

        conversation, _, failure = self.rejected_conversation()
        recovery, record = self.reserved_operation(conversation=conversation)
        nonblocking_queries(self.owner)
        current = [True]
        check_current = Mock(side_effect=lambda: current[0])
        with closing(connect_existing_database(database_path(self.home))) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            try:
                with self.assertLogs(settlement._LOGGER, level="WARNING"):
                    _settle_available(
                        self.owner,
                        record,
                        captured=failure,
                        availability_is_current=check_current,
                    )
            finally:
                blocker.execute("ROLLBACK")
        current[0] = False
        # This negative marker may belong to another owner; receipt recovery
        # must not remove it or make the shared projection healthy by itself.
        mark_reporting_unavailable(self.home)
        recovery.retry_pending()
        self.assertEqual(self.receipt(record).state, RelevanceQueryOperationState.SUCCEEDED)
        self.assertFalse(self.receipt(record).availability_proven)
        self.assertEqual(self.active(), (failure,))
        self.assert_reporting_incomplete()
