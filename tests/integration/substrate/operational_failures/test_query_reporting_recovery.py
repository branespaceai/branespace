"""Operational status follows exact query receipt custody across retry and restart."""

import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.operational_status import AppOperationalEndpoint
from branespace.app.services.relevance.query import settlement, startup_recovery
from branespace.app.services.relevance.query.preparation import ProductionRelevanceQueryService
from branespace.app.services.relevance.query.settlement_recovery import QuerySettlementRecovery
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.operational_failures.reporting_health import (
    mark_reporting_unavailable,
    require_reporting_complete,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.data_layer.sqlite.relevance.queries.store import SQLiteRelevanceQueryOperationStore
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationState,
    RelevanceQueryOperationValidationError,
)
from branespace.kernel.domain.substrate.operational_failures import OperationalStatusUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.integration.substrate.operational_failures._query_fixtures import (
    bind_storage,
    nonblocking_queries,
    private_conversation,
)
from tests.support.substrate.home import sqlite_storage_provider


class QueryReportingRecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        initialize_selected_core(self.home)
        self.sessions = SQLiteDatabaseSessionFactory(database_path(self.home))
        self.owner = self.new_owner()
        self.owner._recover_prior_runtime_once()

    def new_owner(self):
        owner = object.__new__(ProductionRelevanceQueryService)
        owner._app_home = self.home
        bind_storage(owner, self.home)
        owner._clock = lambda: 1_790_337_610_000
        owner._runtime_generation = str(uuid.uuid4())
        owner._recovery_lock = Lock()
        owner._recovered = False
        owner._settlement_recovery = QuerySettlementRecovery()
        self.addCleanup(owner._settlement_recovery.stop)
        return owner

    def endpoint(self, owner=None):
        return AppOperationalEndpoint(
            storage_provider=sqlite_storage_provider(self.home),
            app_home=self.home,
            reporting_complete=(owner or self.owner).require_reporting_complete,
        )

    def operation(self, *, provider="example.relevance", dispatched=True):
        operation_id = str(uuid.uuid4())
        with (
            self.owner._settlement_recovery.reserve(operation_id),
            self.sessions.existing() as connection,
        ):
            store = SQLiteRelevanceQueryOperationStore(connection)
            record = store.create(
                operation_id=operation_id,
                operation_nonce=str(uuid.uuid4()),
                operation_kind=RelevanceQueryOperationKind.QUERY,
                runtime_generation=self.owner._runtime_generation,
                route_key_digest="sha256:" + "a" * 64,
                operation_route_digest="sha256:" + "b" * 64,
                source_plugin_id="example.records",
                provider_plugin_id=provider,
                authority_id="example.records/local",
                caller_plugin_id="ai.branespace.shell.spatial",
                purpose_id="spatial.conversation.relevance.v1",
                focus_digest="sha256:" + "c" * 64,
                focus_session_id=private_conversation(self.owner),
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

    def settle(self, record, *, succeeded=True, owner=None):
        (owner or self.owner)._settle_query_operation(
            record,
            succeeded=succeeded,
            failure_code="relevance.invocation.deadline_exceeded",
            provider_plugin_id="example.relevance",
            completion_proven=succeeded,
            completion_required=True,
            response=SimpleNamespace(
                payload={
                    "state": "ready",
                    "coverage": "complete",
                    "freshness": "current",
                }
            )
            if succeeded
            else None,
            availability_is_current=lambda: True,
        )

    def receipt(self, record):
        with self.sessions.readonly() as connection:
            return SQLiteRelevanceQueryOperationStore(connection).get(record.operation_id)

    def failures(self):
        with self.sessions.readonly() as connection:
            return SQLiteOperationalFailureStore(connection).list_active()

    def immediate_sessions(self):
        nonblocking_queries(self.owner)

    def test_claimed_first_settlement_withholds_status_before_a_callback_is_retained(self):
        record = self.operation()
        endpoint = self.endpoint()
        self.assertEqual(endpoint.status()["mode"], "normal")
        with self.owner._settlement_recovery.claim(record.operation_id) as claimed:
            self.assertTrue(claimed)
            self.assertEqual(self.owner._settlement_recovery.pending, 0)
            with self.assertRaises(OperationalStatusUnavailable):
                endpoint.status()
        self.settle(record)
        self.assertEqual(endpoint.status()["mode"], "normal")

    def test_failed_owned_write_withholds_status_then_receipt_retry_restores_normal(self):
        record = self.operation()
        endpoint = self.endpoint()
        self.immediate_sessions()
        with closing(connect_existing_database(database_path(self.home))) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            try:
                with self.assertLogs(settlement._LOGGER, level="WARNING"):
                    self.settle(record)
                self.assertEqual(self.receipt(record).state, RelevanceQueryOperationState.IN_FLIGHT)
                self.assertEqual(self.owner._settlement_recovery.pending, 1)
                require_reporting_complete(self.home)
                with self.assertRaises(OperationalStatusUnavailable):
                    endpoint.status()
            finally:
                blocker.execute("ROLLBACK")
        self.owner._settlement_recovery.retry_pending()
        self.assertEqual(self.receipt(record).state, RelevanceQueryOperationState.SUCCEEDED)
        self.assertEqual(self.owner._settlement_recovery.pending, 0)
        self.assertEqual(endpoint.status()["mode"], "normal")
        self.assertEqual(self.failures(), ())

    def test_failed_observation_rolls_back_receipt_until_exact_unknown_is_durable(self):
        record = self.operation()
        endpoint = self.endpoint()
        with (
            patch.object(
                settlement, "publish_query_settlement", side_effect=RuntimeError("publish failed")
            ),
            self.assertLogs(settlement._LOGGER, level="WARNING"),
        ):
            self.settle(record, succeeded=False)
        self.assertEqual(self.receipt(record).state, RelevanceQueryOperationState.IN_FLIGHT)
        self.assertEqual(self.failures(), ())
        require_reporting_complete(self.home)
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()
        self.owner._settlement_recovery.retry_pending()
        self.assertEqual(self.receipt(record).state, RelevanceQueryOperationState.OUTCOME_UNKNOWN)
        (failure,) = self.failures()
        self.assertEqual(failure.outcome, "outcome_unknown")
        self.assertEqual(failure.plugin_id, "example.relevance")
        self.assertEqual(endpoint.status()["mode"], "alternate")

    def test_restart_loses_ephemeral_success_and_publishes_one_unknown_without_replay(self):
        record = self.operation()
        with (
            patch.object(
                settlement, "publish_query_settlement", side_effect=RuntimeError("publish failed")
            ),
            self.assertLogs(settlement._LOGGER, level="WARNING"),
        ):
            self.settle(record)
        self.owner._settlement_recovery.stop()
        restarted = self.new_owner()
        endpoint = self.endpoint(restarted)
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()
        with patch(
            "branespace.app.services.relevance.query.preparation.coordinate_relevance_query"
        ) as invoke:
            restarted._recover_prior_runtime_once()
            restarted._recover_prior_runtime_once()
        invoke.assert_not_called()
        receipt = self.receipt(record)
        self.assertEqual(receipt.state, RelevanceQueryOperationState.OUTCOME_UNKNOWN)
        self.assertEqual(receipt.failure_code, "relevance.runtime_restarted")
        self.assertFalse(receipt.availability_proven)
        (failure,) = self.failures()
        self.assertEqual(failure.outcome, "outcome_unknown")
        self.assertEqual(
            failure.evidence[0].target_id, f"capability-invocation:{record.operation_id}"
        )
        self.assertEqual(endpoint.status()["unresolved_count"], 1)
        self.settle(record)
        self.assertEqual(self.receipt(record), receipt)
        self.assertEqual(self.failures(), (failure,))

    def test_startup_publication_failure_rolls_back_and_blocks_reporting_readiness(self):
        record = self.operation()
        self.owner._settlement_recovery.stop()
        restarted = self.new_owner()
        endpoint = self.endpoint(restarted)
        with (
            patch.object(
                startup_recovery,
                "publish_query_settlement",
                side_effect=RuntimeError("publish failed"),
            ),
            self.assertRaisesRegex(RuntimeError, "publish failed"),
        ):
            restarted._recover_prior_runtime_once()
        self.assertFalse(restarted._recovered)
        self.assertEqual(self.receipt(record).state, RelevanceQueryOperationState.IN_FLIGHT)
        self.assertEqual(self.failures(), ())
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()
        restarted._recover_prior_runtime_once()
        self.assertTrue(restarted._recovered)
        self.assertEqual(endpoint.status()["mode"], "alternate")

    def test_startup_cannot_invent_missing_legacy_provider_identity(self):
        record = self.operation(provider=None)
        self.owner._settlement_recovery.stop()
        restarted = self.new_owner()
        with (
            patch.object(
                startup_recovery, "mark_reporting_unavailable", side_effect=OSError("marker failed")
            ),
            self.assertRaises(ConversationStorageError),
        ):
            restarted._recover_prior_runtime_once()
        self.assertFalse(restarted._recovered)
        self.assertEqual(self.receipt(record).state, RelevanceQueryOperationState.IN_FLIGHT)
        with patch.object(startup_recovery, "publish_query_settlement") as publish:
            restarted._recover_prior_runtime_once()
        publish.assert_not_called()
        self.assertTrue(restarted._recovered)
        self.assertEqual(self.receipt(record).state, RelevanceQueryOperationState.OUTCOME_UNKNOWN)
        self.assertEqual(self.failures(), ())
        with self.assertRaises(OperationalStatusUnavailable):
            require_reporting_complete(self.home)
        with self.assertRaises(OperationalStatusUnavailable):
            self.endpoint(restarted).status()

    def test_anonymous_legacy_marker_is_not_cleared_by_owned_receipt_recovery(self):
        mark_reporting_unavailable(self.home)
        record = self.operation()
        with (
            patch.object(
                settlement, "publish_query_settlement", side_effect=RuntimeError("publish failed")
            ),
            self.assertLogs(settlement._LOGGER, level="WARNING"),
        ):
            self.settle(record)
        self.owner._settlement_recovery.retry_pending()
        self.assertEqual(self.receipt(record).state, RelevanceQueryOperationState.SUCCEEDED)
        self.assertEqual(self.owner._settlement_recovery.pending, 0)
        with self.assertRaises(OperationalStatusUnavailable):
            self.endpoint().status()
        with self.assertRaises(OperationalStatusUnavailable):
            require_reporting_complete(self.home)

    def test_missing_or_foreign_receipt_cannot_restore_complete_reporting(self):
        for mutation in ("missing", "foreign"):
            with self.subTest(mutation=mutation):
                record = self.operation()
                with self.sessions.existing() as connection:
                    if mutation == "missing":
                        connection.execute(
                            "DELETE FROM relevance_query_operations WHERE operation_id = ?",
                            (record.operation_id,),
                        )
                    else:
                        connection.execute(
                            "UPDATE relevance_query_operations SET provider_plugin_id = ? WHERE operation_id = ?",
                            ("other.provider", record.operation_id),
                        )
                with self.assertLogs(settlement._LOGGER, level="WARNING"):
                    self.settle(record)
                with self.assertRaises(OperationalStatusUnavailable):
                    self.endpoint().status()
                with self.assertLogs(settlement._LOGGER, level="WARNING"):
                    self.owner._settlement_recovery.retry_pending()
                self.assertGreater(self.owner._settlement_recovery.pending, 0)
                with self.assertRaises(RelevanceQueryOperationValidationError):
                    self.receipt(record)
                self.assertEqual(self.failures(), ())

    def test_status_rejects_a_completed_snapshot_if_owner_revision_changed_during_read(self):
        gate = Mock(side_effect=(1, 2, 3, 3))
        endpoint = AppOperationalEndpoint(
            storage_provider=sqlite_storage_provider(self.home),
            app_home=self.home,
            reporting_complete=gate,
        )
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()
        self.assertEqual(endpoint.status()["mode"], "normal")
        self.assertEqual(gate.call_count, 4)
