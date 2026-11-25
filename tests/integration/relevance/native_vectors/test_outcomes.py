"""Native DDL uncertainty stays distinct from a retryable maintenance failure."""

import os
import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.operational_failures import commands, relevance
from branespace.app.services.relevance.maintenance import diagnostics
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceState as State,
)
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorLayoutOutcomeUnknown,
    NativeVectorLayoutUnavailable,
)
from tests.integration.relevance.maintenance import test_service as maintenance
from tests.integration.relevance.maintenance._fixtures import metadata
from tests.integration.relevance.native_vectors.postgresql_fixture import (
    NativePostgreSQLVectorFixture,
)
from tests.integration.relevance.runtime import test_selected_planner as planner
from tests.integration.relevance.runtime.test_selected_retrieval import SelectedRetrievalContract
from tests.integration.relevance.storage.fixture import (
    IsolatedOracleVectorFixture,
    select_initialized_native_provider,
)
from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.integration.substrate.operational_failures import test_relevance as operational
from tests.support.substrate.home import sqlite_storage_provider
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED


class NativeOutcomeReportingTests(unittest.TestCase):
    setUp = operational.RelevanceOperationalFailureTests.setUp
    _create = operational.RelevanceOperationalFailureTests._create
    _record = operational.RelevanceOperationalFailureTests._record

    def test_retained_native_uncertainty_is_not_retry_or_embedding_uncertainty(self):
        record = self._create(metadata(1), target=1)
        owner = maintenance._MaintenanceHarness(home=self.home, current_revision=1)
        with (
            patch.object(owner, "_drive_acquired", side_effect=NativeVectorLayoutOutcomeUnknown()),
            self.assertNoLogs(diagnostics._LOGGER, level="WARNING"),
        ):
            attempt = owner.run_once()
        self.assertEqual(attempt.state, State.OUTCOME_UNKNOWN)
        self.assertEqual(attempt.reason_code, "relevance.maintenance.native_layout_outcome_unknown")
        self.assertFalse(attempt.more_work)
        current = self._record(record.job_id)
        self.assertEqual(current.lifecycle_state, record.lifecycle_state)
        self.assertIsNone(current.inflight_operation)
        self.assertEqual(owner.requests, [])
        failure = commands.read_active_failure(
            relevance.problem_key(record), storage_provider=sqlite_storage_provider(self.home)
        )
        self.assertEqual(failure.outcome, "outcome_unknown")
        self.assertEqual(failure.diagnostic_code, "indexing_outcome_unknown")
        self.assertEqual([action.mode for action in failure.actions], ["reconcile"])
        with patch.object(owner, "run_exact", side_effect=AssertionError("Recovery dispatched")):
            status, resolved, _ = relevance.execute_indexing_action(
                owner, failure, failure.actions[0]
            )
        self.assertEqual((status, resolved), ("inconclusive", False))

    def test_later_read_failure_cannot_downgrade_retained_uncertainty(self):
        record = self._create(metadata(1), target=1)
        owner = maintenance._MaintenanceHarness(home=self.home, current_revision=1)
        with patch.object(owner, "_drive_acquired", side_effect=NativeVectorLayoutOutcomeUnknown()):
            self.assertEqual(owner.run_once().state, State.OUTCOME_UNKNOWN)
        with (
            patch.object(owner, "_drive_acquired", side_effect=RuntimeError("private read error")),
            self.assertLogs(diagnostics._LOGGER, level="WARNING"),
        ):
            self.assertEqual(owner.run_once().state, State.RETRY)
        failure = commands.read_active_failure(
            relevance.problem_key(record), storage_provider=sqlite_storage_provider(self.home)
        )
        self.assertEqual(failure.outcome, "outcome_unknown")
        self.assertEqual([action.mode for action in failure.actions], ["reconcile"])

    def test_unavailable_layout_without_retained_intent_remains_a_known_failure(self):
        record = self._create(metadata(1), target=1)
        owner = maintenance._MaintenanceHarness(home=self.home, current_revision=1)
        with (
            patch.object(owner, "_drive_acquired", side_effect=NativeVectorLayoutUnavailable()),
            self.assertLogs(diagnostics._LOGGER, level="WARNING"),
        ):
            self.assertEqual(owner.run_once().state, State.RETRY)
        failure = commands.read_active_failure(
            relevance.problem_key(record), storage_provider=sqlite_storage_provider(self.home)
        )
        self.assertEqual(failure.outcome, "failed")
        self.assertEqual([action.mode for action in failure.actions], ["retry"])


class NativeIndexOutcomeContract:
    arrange = SelectedRetrievalContract.arrange
    message = SelectedRetrievalContract.message
    route = SelectedRetrievalContract.route
    authorize = SelectedRetrievalContract.authorize
    finish = SelectedRetrievalContract.finish
    conversation = SelectedRetrievalContract.conversation
    require_maintenance = planner.SelectedPlannerContract.require_maintenance

    def prepare(self):
        self.storage = self.provider
        planner.SelectedPlannerContract.prepare(self, native_vector_layouts=self.provisioner)

    def fail_index(self, *, lost_acknowledgement):
        self.prepare()
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        entered = []
        execute = self.native.execute_ddl

        def fail(connection, statement):
            text = statement if isinstance(statement, str) else statement.as_string(connection)
            if not text.startswith("CREATE VECTOR INDEX") and not text.startswith("CREATE INDEX"):
                return execute(connection, statement)
            entered.append(True)
            if lost_acknowledgement:
                execute(connection, statement)
            raise TimeoutError("private synthetic native DDL acknowledgement")

        with (
            patch.object(self.native, "execute_ddl", side_effect=fail),
            self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured,
        ):
            for _ in range(6):
                outcome = service.run_once()
                if entered:
                    break
            else:
                self.fail("Native index creation was not reached")
        self.assertEqual(entered, [True])
        self.assertEqual(outcome.state, State.OUTCOME_UNKNOWN)
        self.assertFalse(outcome.more_work)
        self.assertNotIn("private synthetic", "\n".join(captured.output))
        self.assertEqual(len(captured.output), 1)
        record = service.read_recovery_record(outcome.job_id)
        self.assertIsNone(record.inflight_operation)
        step = next(item for item in self.steps(record) if item["step"] == "index")
        self.assertIsNotNone(step["intent_event_id"])
        self.assertIsNone(step["completion_event_id"])
        failure = commands.read_active_failure(
            relevance.problem_key(record), storage_provider=self.storage
        )
        self.assertEqual(failure.outcome, "outcome_unknown")
        self.assertEqual([action.mode for action in failure.actions], ["reconcile"])
        return service, authorization, record, failure

    def test_absent_index_retains_uncertainty_without_ddl_replay_or_repeated_diagnostics(self):
        service, _, record, failure = self.fail_index(lost_acknowledgement=False)
        before = self.steps(record)
        with (
            patch.object(self.native, "execute_ddl", side_effect=AssertionError("DDL repeated")),
            self.assertNoLogs(diagnostics._LOGGER, level="WARNING"),
        ):
            for _ in range(2):
                attempt = service.run_once()
                self.assertEqual(attempt.state, State.OUTCOME_UNKNOWN)
                self.assertFalse(attempt.more_work)
        self.assertEqual(self.steps(record), before)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=self.storage
            ).outcome,
            "outcome_unknown",
        )

    def test_lost_index_acknowledgement_recovers_exact_catalog_without_ddl_or_embedding_replay(
        self,
    ):
        service, authorization, record, failure = self.fail_index(lost_acknowledgement=True)
        with patch.object(self.native, "execute_ddl", side_effect=AssertionError("DDL repeated")):
            self.finish(service, authorization)
        step = next(item for item in self.steps(record) if item["step"] == "index")
        self.assertIsNotNone(step["completion_event_id"])
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        self.assertIsNone(
            commands.read_active_failure(failure.problem_key, storage_provider=self.storage)
        )

    def test_failed_catalog_read_preserves_native_uncertainty_without_prior_failure_capture(self):
        service, _, record, _ = self.fail_index(lost_acknowledgement=False)
        before = self.steps(record)
        with (
            patch.object(
                self.native, "execute_ddl", side_effect=AssertionError("DDL repeated")
            ) as ddl,
            patch.object(self.native, "inspect_index", side_effect=RuntimeError("private catalog")),
            patch.object(relevance, "capture_active_failure", return_value=None),
            self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured,
        ):
            attempt = service.run_once()
        ddl.assert_not_called()
        self.assertEqual(attempt.state, State.OUTCOME_UNKNOWN)
        self.assertEqual(self.steps(record), before)
        self.assertNotIn("private catalog", "\n".join(captured.output))
        failure = commands.read_active_failure(
            relevance.problem_key(record), storage_provider=self.storage
        )
        self.assertEqual(failure.outcome, "outcome_unknown")


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "Disposable PostgreSQL required."
)
class PostgreSQLIndexOutcomeTests(
    NativeIndexOutcomeContract, NativePostgreSQLVectorFixture, unittest.TestCase
):
    def setUp(self):
        super().setUp()
        from branespace.data_layer.postgresql.models import native_vector_provisioning

        self.native = native_vector_provisioning


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleIndexOutcomeTests(
    NativeOracleVectorFixture,
    IsolatedOracleVectorFixture,
    unittest.TestCase,
):
    arrange = SelectedRetrievalContract.arrange
    message = SelectedRetrievalContract.message
    route = SelectedRetrievalContract.route
    authorize = SelectedRetrievalContract.authorize
    finish = SelectedRetrievalContract.finish
    conversation = SelectedRetrievalContract.conversation
    require_maintenance = planner.SelectedPlannerContract.require_maintenance

    def setUp(self):
        super().setUp()
        self.provider = select_initialized_native_provider(
            self,
            replace(self.provider, expected_revision=self.revision),
            engine="oracle",
            identity=self.initialization_identity,
        )

    def test_explicit_authorization_sets_up_space_before_first_worker_dispatch(self):
        from branespace.data_layer.oracle.models import embedding_space_setup

        self.storage = self.provider
        planner.SelectedPlannerContract.prepare(
            self, text_only_source=True, native_vector_layouts=self.provisioner
        )
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        with patch.object(
            embedding_space_setup,
            "configure_space",
            side_effect=AssertionError("chat initiated Oracle DDL"),
        ):
            self.assertEqual(service.reconcile().created, 1)
            self.finish(service, authorization)
