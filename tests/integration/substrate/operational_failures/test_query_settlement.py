"""Query owner settlement wins over a late generic provider failure."""

import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing, contextmanager, suppress
from dataclasses import replace
from pathlib import Path
from threading import Event, Lock, Thread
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
    DatabaseSessionError,
    SQLiteDatabaseSessionFactory,
    connect_existing_database,
    database_path,
    initialize_database,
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

    def operation(
        self,
        *,
        dispatched=True,
        conversation=None,
        focus="c",
        authority="d",
        route="a",
        provider="example.relevance",
    ):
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
        if captured is not None and not isinstance(captured, QueryAvailabilityCapture):
            captured = QueryAvailabilityCapture(record.operation_id, (captured,))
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
        self.assertEqual(captured.failures, (failure,))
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

    def test_availability_validation_releases_writer_and_rejects_intervening_commit(self):
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        conversation = str(uuid.uuid4())
        first = self.operation(conversation=conversation)
        self.reject(first)
        (failure,) = self.active()
        current = self.operation(conversation=conversation)
        writer_completed, writer_errors = [], []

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
            # A read-only owner validation can overlap unrelated writes; it
            # must not reserve Core's sole writer while doing discovery work.
            writer = Thread(target=write)
            writer.start()
            writer.join(3)
            self.assertFalse(writer.is_alive())
            return True

        self.owner._settle_query_operation(
            current,
            succeeded=True,
            failure_code="relevance.query_failed",
            completion_proven=True,
            completion_required=True,
            response=SimpleNamespace(
                payload={"state": "ready", "coverage": "complete", "freshness": "current"}
            ),
            captured=QueryAvailabilityCapture(current.operation_id, (failure,)),
            availability_is_current=revalidate,
            provider_plugin_id="example.relevance",
        )
        self.assertEqual(writer_completed, [True], writer_errors)
        with self.sessions.readonly() as connection:
            receipt = SQLiteRelevanceQueryOperationStore(connection).get(current.operation_id)
        self.assertEqual(receipt.state, RelevanceQueryOperationState.SUCCEEDED)
        self.assertFalse(receipt.availability_proven)
        self.assertEqual(self.active(), (failure,))
        # The next independently admitted complete query can restore the same
        # availability incident; the rejected proof did not poison that route.
        subsequent = self.operation(conversation=conversation)
        self.available(subsequent, captured=capture_query_failure(self.home, subsequent))
        self.assertEqual(self.active(), ())
        self.assertEqual(AppOperationalEndpoint(app_home=self.home).status()["mode"], "normal")

    def test_commit_after_availability_check_before_begin_cannot_resolve_incident(self):
        conversation = str(uuid.uuid4())
        first = self.operation(conversation=conversation)
        self.reject(first)
        (failure,) = self.active()
        current = self.operation(conversation=conversation)
        original = settlement.service_for_connection
        checked = []

        def interleave(connection):
            service, transactions, store = original(connection)

            @contextmanager
            def transaction():
                # The proof finished, but the write fence has not been acquired.
                self.assertEqual(checked, [True])
                with self.sessions.existing() as other:
                    other.execute(
                        "UPDATE relevance_query_operations SET updated_at = ? WHERE operation_id = ?",
                        ("2026-09-25T10:00:01.000Z", first.operation_id),
                    )
                with transactions.transaction() as scope:
                    yield scope

            return service, SimpleNamespace(transaction=transaction), store

        with patch.object(settlement, "service_for_connection", side_effect=interleave):
            self.owner._settle_query_operation(
                current,
                succeeded=True,
                failure_code="relevance.query_failed",
                completion_proven=True,
                completion_required=True,
                response=SimpleNamespace(
                    payload={
                        "state": "ready",
                        "coverage": "complete",
                        "freshness": "current",
                    }
                ),
                captured=QueryAvailabilityCapture(current.operation_id, (failure,)),
                availability_is_current=lambda: checked.append(True) or True,
                provider_plugin_id="example.relevance",
            )
        with self.sessions.readonly() as connection:
            receipt = SQLiteRelevanceQueryOperationStore(connection).get(current.operation_id)
        self.assertEqual(receipt.state, RelevanceQueryOperationState.SUCCEEDED)
        self.assertFalse(receipt.availability_proven)
        self.assertEqual(self.active(), (failure,))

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
        native = sqlite3.OperationalError("private SQL and account credential")
        native.sqlite_errorcode = sqlite3.SQLITE_IOERR
        wrapped = DatabaseSessionError("private database path", sqlite_cause=native)
        wrapped.__cause__ = native
        private_exception = type("private_account_error", (Exception,), {})
        error = private_exception("private provider content")
        error.__cause__ = wrapped
        with (
            patch.object(settlement, "publish_query_settlement", side_effect=error),
            self.assertLogs(settlement._LOGGER, level="WARNING") as logs,
        ):
            self.available(record, captured=failure)
        message = logs.records[0].getMessage()
        self.assertIn(
            f"relevance_query_settlement_failure operation={record.operation_id}", message
        )
        self.assertIn("stage=settle exception_families=Exception,RuntimeError,Exception", message)
        self.assertIn("host_sites=app.services.relevance.query.settlement:", message)
        self.assertIn("database_errors=SQLITE_IOERR:10", message)
        self.assertNotIn("private", message)
        self.assertNotIn(str(self.home), message)
        self.assertIsNone(logs.records[0].exc_info)
        self.assertEqual(self.active(), (failure,))
        with self.sessions.readonly() as connection:
            receipt = SQLiteRelevanceQueryOperationStore(connection).get(record.operation_id)
            self.assertEqual(receipt.state, RelevanceQueryOperationState.IN_FLIGHT)
            self.assertFalse(receipt.availability_proven)
        with self.assertRaises(OperationalStatusUnavailable):
            AppOperationalEndpoint(app_home=self.home).status()

    def test_busy_settlement_preserves_receipt_and_route_without_replaying_query(self):
        class ImmediateSessions(SQLiteDatabaseSessionFactory):
            @contextmanager
            def existing(self):
                yield from self._session(
                    lambda path: connect_existing_database(path, busy_timeout_ms=0)
                )

        record = self.operation()
        self.owner._database_sessions = ImmediateSessions(database_path(self.home))
        with closing(connect_existing_database(database_path(self.home))) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            try:
                with self.assertLogs(settlement._LOGGER, level="WARNING") as logs:
                    self.settle(record, succeeded=True)
            finally:
                blocker.execute("ROLLBACK")
        self.assertIn("database_errors=SQLITE_BUSY:5", logs.records[0].getMessage())
        self.assertIn(f"operation={record.operation_id}", logs.records[0].getMessage())
        self.owner._runtime_generation = record.runtime_generation
        self.owner._recovery_lock = Lock()
        self.owner._recovered = False
        self.owner._recover_prior_runtime_once()
        with self.sessions.readonly() as connection:
            self.assertEqual(
                SQLiteRelevanceQueryOperationStore(connection).get(record.operation_id), record
            )
        with self.assertRaises(RelevanceQueryRouteBusy):
            self.operation()

    def test_diagnostic_failure_cannot_override_receipt_preservation(self):
        record = self.operation()
        with (
            patch.object(settlement, "publish_query_settlement", side_effect=ValueError("private")),
            patch.object(settlement._LOGGER, "warning", side_effect=RuntimeError("logger failed")),
        ):
            self.settle(record, succeeded=True)
        with self.sessions.readonly() as connection:
            self.assertEqual(
                SQLiteRelevanceQueryOperationStore(connection).get(record.operation_id), record
            )
        with self.assertRaises(OperationalStatusUnavailable):
            AppOperationalEndpoint(app_home=self.home).status()

    def test_diagnostic_ignores_non_uuid_operation_identity(self):
        with self.assertLogs(settlement._LOGGER, level="WARNING") as logs:
            settlement._report_settlement_failure(
                SimpleNamespace(operation_id="private request content"), ValueError("private")
            )
        self.assertIn("operation=unavailable stage=settle", logs.records[0].getMessage())
        self.assertNotIn("private", logs.records[0].getMessage())

    def enable_recovery(self, **options):
        recovery = QuerySettlementRecovery(**options)
        self.owner._settlement_recovery = recovery
        self.addCleanup(recovery.stop)
        return recovery

    def immediate_sessions(self):
        class ImmediateSessions(SQLiteDatabaseSessionFactory):
            @contextmanager
            def existing(self):
                yield from self._session(
                    lambda path: connect_existing_database(path, busy_timeout_ms=0)
                )

        self.owner._database_sessions = ImmediateSessions(database_path(self.home))

    def receipt(self, record):
        with self.sessions.readonly() as connection:
            return SQLiteRelevanceQueryOperationStore(connection).get(record.operation_id)

    def reserve_receipt(self, recovery, record):
        with recovery.reserve(record.operation_id):
            pass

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
        )

    def test_full_receipt_capacity_rejects_before_durable_create_or_provider_dispatch(self):
        recovery = self.enable_recovery(capacity=1)
        with recovery.reserve("occupied"):
            pass
        with (
            patch.object(SQLiteRelevanceQueryOperationStore, "create") as create,
            patch(
                "branespace.app.services.relevance.query.preparation.coordinate_relevance_query"
            ) as invoke,
            self.assertRaises(RelevanceQueryRouteBusy),
        ):
            self.create_with_admission()
        create.assert_not_called()
        invoke.assert_not_called()
        with self.sessions.readonly() as connection:
            self.assertEqual(
                connection.execute("SELECT count(*) FROM relevance_query_operations").fetchone()[0],
                0,
            )

    def test_durable_create_failure_releases_reserved_receipt_capacity(self):
        self.enable_recovery(capacity=1)
        with (
            patch.object(
                SQLiteRelevanceQueryOperationStore,
                "create",
                side_effect=RuntimeError("create failed"),
            ),
            self.assertRaisesRegex(RuntimeError, "create failed"),
        ):
            self.create_with_admission()
        record = self.create_with_admission()
        self.assertEqual(self.receipt(record).state, RelevanceQueryOperationState.PREPARED)
        self.settle(record)
        self.assertEqual(self.receipt(record).state, RelevanceQueryOperationState.FAILED)
        replacement = self.create_with_admission()
        self.assertNotEqual(replacement.operation_id, record.operation_id)

    def test_held_writer_receipt_recovers_and_releases_route_without_provider_replay(self):
        recovery = self.enable_recovery()
        record = self.operation()
        self.reserve_receipt(recovery, record)
        self.immediate_sessions()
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

    def test_retained_unknown_cannot_be_replaced_by_a_late_success(self):
        recovery = self.enable_recovery()
        record = self.operation()
        self.reserve_receipt(recovery, record)
        with (
            patch.object(
                settlement,
                "publish_query_settlement",
                side_effect=RuntimeError("retry publication"),
            ),
            self.assertLogs(settlement._LOGGER, level="WARNING"),
        ):
            self.settle(record)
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
        recovery = self.enable_recovery()
        record = self.operation()
        self.reserve_receipt(recovery, record)
        original = settlement.service_for_connection

        def lost_ack(connection):
            service, transactions, store = original(connection)

            @contextmanager
            def transaction():
                with transactions.transaction() as scope:
                    yield scope
                raise RuntimeError("commit acknowledgement lost")

            return service, SimpleNamespace(transaction=transaction), store

        with (
            patch.object(settlement, "service_for_connection", side_effect=lost_ack),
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

        conversation = str(uuid.uuid4())
        self.reject(self.operation(conversation=conversation))
        (failure,) = self.active()
        recovery = self.enable_recovery()
        record = self.operation(conversation=conversation)
        self.reserve_receipt(recovery, record)
        self.immediate_sessions()
        current = [True]
        check_current = Mock(side_effect=lambda: current[0])
        with closing(connect_existing_database(database_path(self.home))) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            try:
                with self.assertLogs(settlement._LOGGER, level="WARNING"):
                    self.owner._settle_query_operation(
                        record,
                        succeeded=True,
                        failure_code="relevance.query_failed",
                        provider_plugin_id="example.relevance",
                        completion_proven=True,
                        completion_required=True,
                        response=SimpleNamespace(
                            payload={
                                "state": "ready",
                                "coverage": "complete",
                                "freshness": "current",
                            }
                        ),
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
        with self.assertRaises(OperationalStatusUnavailable):
            AppOperationalEndpoint(app_home=self.home).status()

    def test_missing_or_foreign_durable_receipt_keeps_continuation_custody(self):
        for mutation in ("missing", "foreign"):
            with self.subTest(mutation=mutation):
                recovery = self.enable_recovery()
                record = self.operation(route="e" if mutation == "missing" else "f")
                self.reserve_receipt(recovery, record)
                with self.sessions.existing() as connection:
                    if mutation == "missing":
                        connection.execute(
                            "DELETE FROM relevance_query_operations WHERE operation_id = ?",
                            (record.operation_id,),
                        )
                    else:
                        connection.execute(
                            "UPDATE relevance_query_operations SET runtime_generation = ? WHERE operation_id = ?",
                            (str(uuid.uuid4()), record.operation_id),
                        )
                with self.assertLogs(settlement._LOGGER, level="WARNING"):
                    self.settle(record, succeeded=True)
                self.assertEqual(recovery.pending, 1)
                with self.assertLogs(settlement._LOGGER, level="WARNING"):
                    recovery.retry_pending()
                self.assertEqual(recovery.pending, 1)
                self.assertEqual(self.active(), ())

    def test_status_reads_never_drain_retained_query_work(self):
        recovery = self.enable_recovery()
        record = self.operation()
        self.reserve_receipt(recovery, record)
        with (
            patch.object(
                settlement,
                "publish_query_settlement",
                side_effect=RuntimeError("retry publication"),
            ),
            self.assertLogs(settlement._LOGGER, level="WARNING"),
        ):
            self.settle(record)
        before = self.receipt(record)
        with (
            patch.object(recovery, "retry_pending", wraps=recovery.retry_pending) as retry,
            suppress(OperationalStatusUnavailable),
        ):
            AppOperationalEndpoint(app_home=self.home).status()
        retry.assert_not_called()
        self.assertEqual(recovery.pending, 1)
        self.assertEqual(self.receipt(record), before)


class QuerySettlementRecoveryTests(unittest.TestCase):
    """Only retained receipt callbacks run; admission never evicts unresolved work."""

    def recovery(self, **options):
        recovery = QuerySettlementRecovery(**options)
        self.addCleanup(recovery.stop)
        return recovery

    def test_capacity_is_reserved_before_work_and_released_after_creation_failure(self):
        recovery = self.recovery(capacity=1)
        effect = Mock()
        with recovery.reserve("first"):
            pass
        with self.assertRaises(RuntimeError), recovery.reserve("second"):
            effect()
        effect.assert_not_called()
        recovery.settled("first")
        with (
            self.assertRaisesRegex(ValueError, "creation failed"),
            recovery.reserve("failed-create"),
        ):
            raise ValueError("creation failed")
        with recovery.reserve("replacement"):
            effect()
        effect.assert_called_once()

    def test_first_retained_outcome_wins_over_late_success(self):
        recovery = self.recovery()
        unknown = Mock(return_value=True)
        late_success = Mock(return_value=True)
        with recovery.reserve("operation"):
            pass
        with recovery.claim("operation") as acquired:
            self.assertTrue(acquired)
            recovery.recover("operation", unknown)
            recovery.recover("operation", late_success)
        with recovery.claim("operation") as acquired:
            self.assertFalse(acquired)
        self.assertEqual(recovery.pending, 1)
        recovery.retry_pending()
        unknown.assert_called_once()
        late_success.assert_not_called()
        self.assertEqual(recovery.pending, 0)

    def test_concurrent_drains_cannot_run_same_receipt_twice(self):
        recovery = self.recovery()
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        calls = []

        def receipt():
            calls.append("receipt")
            entered.set()
            if not release.wait(3):
                raise TimeoutError("fixture release missing")
            return True

        with recovery.reserve("operation"):
            pass
        recovery.recover("operation", receipt)
        worker = Thread(target=recovery.retry_pending)
        worker.start()
        self.addCleanup(worker.join, 3)
        try:
            self.assertTrue(entered.wait(3))
            recovery.retry_pending()
            self.assertEqual(calls, ["receipt"])
            self.assertEqual(recovery.pending, 1)
        finally:
            release.set()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(recovery.pending, 0)

    def test_failed_retry_keeps_exact_callback_until_proven_success(self):
        recovery = self.recovery(max_batch=2)
        receipt = Mock(side_effect=[RuntimeError("temporary"), False, 1, True])
        with recovery.reserve("operation"):
            pass
        recovery.recover("operation", receipt)
        for expected_calls in range(1, 4):
            recovery.retry_pending()
            self.assertEqual(receipt.call_count, expected_calls)
            self.assertEqual(recovery.pending, 1)
        recovery.retry_pending()
        self.assertEqual(receipt.call_count, 4)
        self.assertEqual(recovery.pending, 0)

    def test_drain_is_bounded_and_stops_after_persistence_failure(self):
        recovery = self.recovery(max_batch=2)
        callbacks = [Mock(return_value=True) for _ in range(4)]
        callbacks[1].return_value = False
        for index, callback in enumerate(callbacks):
            with recovery.reserve(str(index)):
                pass
            recovery.recover(str(index), callback)
        recovery.retry_pending()
        self.assertEqual([callback.call_count for callback in callbacks], [1, 1, 0, 0])
        self.assertEqual(recovery.pending, 3)
        callbacks[1].return_value = True
        recovery.retry_pending()
        self.assertEqual(sum(callback.call_count for callback in callbacks), 4)
        self.assertEqual(recovery.pending, 1)
        recovery.retry_pending()
        self.assertEqual(recovery.pending, 0)

    def test_owner_worker_retries_receipt_and_stop_prevents_restart_or_replay(self):
        recovery = self.recovery(poll_interval_seconds=0.01)
        completed = Event()
        attempts = []

        def receipt():
            attempts.append("receipt")
            if len(attempts) == 1:
                return False
            completed.set()
            return True

        with recovery.reserve("operation"):
            pass
        recovery.recover("operation", receipt)
        recovery.start()
        recovery.start()
        self.assertTrue(completed.wait(3))
        recovery.stop()
        self.assertEqual(attempts, ["receipt", "receipt"])
        self.assertEqual(recovery.pending, 0)
        recovery.retry_pending()
        self.assertEqual(attempts, ["receipt", "receipt"])
        with self.assertRaises(RuntimeError):
            recovery.start()
        with self.assertRaises(RuntimeError), recovery.reserve("after-stop"):
            self.fail("stopped owner admitted work")

    def test_stopping_an_unstarted_owner_keeps_pending_evidence_without_running_it(self):
        recovery = self.recovery()
        receipt = Mock(return_value=True)
        with recovery.reserve("operation"):
            pass
        recovery.recover("operation", receipt)
        recovery.stop()
        recovery.retry_pending()
        receipt.assert_not_called()
        self.assertEqual(recovery.pending, 1)
        with recovery.claim("operation") as acquired:
            self.assertFalse(acquired)

    def test_stop_timeout_is_explicit_and_later_join_cleans_up_owned_worker(self):
        recovery = self.recovery(poll_interval_seconds=0.01)
        entered, release = Event(), Event()
        self.addCleanup(release.set)

        def receipt():
            entered.set()
            if not release.wait(3):
                raise TimeoutError("fixture release missing")
            return True

        with recovery.reserve("operation"):
            pass
        recovery.recover("operation", receipt)
        recovery.start()
        try:
            self.assertTrue(entered.wait(3))
            with self.assertRaisesRegex(RuntimeError, "did not stop"):
                recovery.stop(timeout_seconds=0)
            with self.assertRaises(RuntimeError), recovery.reserve("new"):
                self.fail("stopping worker admitted new operation")
        finally:
            release.set()
            recovery.stop()
        self.assertEqual(recovery.pending, 0)

    def test_already_reserved_completion_keeps_custody_after_owner_stop(self):
        recovery = self.recovery()
        with recovery.reserve("operation"):
            pass
        recovery.stop()
        receipt = Mock(return_value=True)
        with recovery.claim("operation") as acquired:
            self.assertTrue(acquired)
            recovery.recover("operation", receipt)
        recovery.retry_pending()
        self.assertEqual(recovery.pending, 1)
        receipt.assert_not_called()

    def test_failed_receipt_cannot_starve_an_unrelated_retained_receipt(self):
        recovery = self.recovery(max_batch=1)
        failed = Mock(return_value=False)
        successful = Mock(return_value=True)
        for identity, receipt in (("failed", failed), ("successful", successful)):
            with recovery.reserve(identity):
                pass
            recovery.recover(identity, receipt)
        recovery.retry_pending()
        self.assertEqual(recovery.pending, 2)
        successful.assert_not_called()
        recovery.retry_pending()
        successful.assert_called_once()
        self.assertEqual(recovery.pending, 1)
        failed.assert_called_once()

    def test_stop_waits_for_manual_drain_without_claiming_it_has_stopped(self):
        recovery = self.recovery()
        entered, release = Event(), Event()
        self.addCleanup(release.set)

        def receipt():
            entered.set()
            if not release.wait(3):
                raise TimeoutError("fixture release missing")
            return True

        with recovery.reserve("operation"):
            pass
        recovery.recover("operation", receipt)
        thread = Thread(target=recovery.retry_pending)
        thread.start()
        self.addCleanup(thread.join, 3)
        try:
            self.assertTrue(entered.wait(3))
            with self.assertRaisesRegex(RuntimeError, "did not stop"):
                recovery.stop(timeout_seconds=0)
        finally:
            release.set()
            thread.join(3)
            recovery.stop()
        self.assertFalse(thread.is_alive())
        self.assertEqual(recovery.pending, 0)
