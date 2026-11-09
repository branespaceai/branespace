"""Native prerequisites fail before new DDL intent and retain exact recovery."""

import importlib.util
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.operational_failures import commands, relevance
from branespace.app.services.relevance.maintenance import diagnostics
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceAttempt,
    RelevanceHostProjectionPermissionUnavailable,
)
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceState as State,
)
from branespace.kernel.domain.substrate.operational_failures import RecoveryAction
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorLayoutOutcomeUnknown,
    NativeVectorLayoutPreconditionUnavailable,
)
from tests.integration.relevance.maintenance import test_service as maintenance
from tests.integration.relevance.maintenance._fixtures import metadata
from tests.integration.relevance.native_vectors import test_outcomes as workflows
from tests.integration.relevance.storage.fixture import select_initialized_native_provider
from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.support.substrate.home import sqlite_storage_provider
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED


class NativePreconditionReportingTests(unittest.TestCase):
    setUp = workflows.NativeOutcomeReportingTests.setUp
    _create = workflows.NativeOutcomeReportingTests._create
    _record = workflows.NativeOutcomeReportingTests._record

    def test_failed_prerequisite_has_known_retry_without_console_repetition(self):
        record = self._create(metadata(1), target=1)
        owner = maintenance._MaintenanceHarness(home=self.home, current_revision=1)
        failures = []
        with (
            patch.object(
                owner, "_drive_acquired", side_effect=NativeVectorLayoutPreconditionUnavailable()
            ),
            self.assertNoLogs(diagnostics._LOGGER, level="WARNING"),
        ):
            for revision in (1, 2):
                attempt = owner.run_once()
                self.assertEqual(attempt.state, State.RETRY)
                self.assertEqual(
                    attempt.reason_code,
                    "relevance.maintenance.native_layout_precondition_unavailable",
                )
                self.assertFalse(attempt.more_work)
                current = self._record(record.job_id)
                self.assertEqual(current.checkpoint, record.checkpoint)
                self.assertEqual(current.lifecycle_state, record.lifecycle_state)
                self.assertIsNone(current.inflight_operation)
                failure = commands.read_active_failure(
                    relevance.problem_key(record),
                    storage_provider=sqlite_storage_provider(self.home),
                )
                self.assertEqual(failure.diagnostic_code, "resource_unavailable")
                self.assertEqual(failure.outcome, "failed")
                self.assertEqual(failure.revision, revision)
                self.assertEqual(failure.observation_revision, revision)
                self.assertTrue(failure.active)
                self.assertEqual(failure.evidence, relevance.evidence_for_record(current))
                self.assertEqual(
                    failure.actions,
                    (
                        RecoveryAction(
                            action_id="retry_indexing",
                            capability_id="operational.recovery.indexing.v1",
                            plugin_id=record.authorization.payload["provider_plugin_id"],
                            binding_id=record.authorization_digest,
                            target_id=record.job_id,
                            label_key="retry_indexing",
                            mode="retry",
                            expected_revision=current.acquisition_generation,
                        ),
                    ),
                )
                self.assertEqual(
                    replace(failure.observation, diagnostic_code="indexing_failed"),
                    relevance._observation(current, "relevance.maintenance.retry"),
                )
                failures.append(failure)
        self.assertEqual(owner.requests, [])
        self.assertEqual(failures[0].failure_id, failures[1].failure_id)
        self.assertEqual(failures[0].first_observed_at, failures[1].first_observed_at)

    def test_later_prerequisite_cannot_downgrade_captured_native_uncertainty(self):
        record = self._create(metadata(1), target=1)
        owner = maintenance._MaintenanceHarness(home=self.home, current_revision=1)
        with patch.object(owner, "_drive_acquired", side_effect=NativeVectorLayoutOutcomeUnknown()):
            self.assertEqual(owner.run_once().state, State.OUTCOME_UNKNOWN)
        previous = commands.read_active_failure(
            relevance.problem_key(record), storage_provider=sqlite_storage_provider(self.home)
        )
        with (
            patch.object(
                owner, "_drive_acquired", side_effect=NativeVectorLayoutPreconditionUnavailable()
            ),
            self.assertNoLogs(diagnostics._LOGGER, level="WARNING"),
        ):
            self.assertEqual(owner.run_once().state, State.RETRY)
        failure = commands.read_active_failure(
            relevance.problem_key(record), storage_provider=sqlite_storage_provider(self.home)
        )
        self.assertEqual(failure.failure_id, previous.failure_id)
        self.assertEqual(failure.revision, previous.revision + 1)
        self.assertEqual(failure.diagnostic_code, "indexing_outcome_unknown")
        self.assertEqual(failure.outcome, "outcome_unknown")
        self.assertEqual([action.mode for action in failure.actions], ["reconcile"])
        self.assertEqual(
            replace(failure.actions[0], expected_revision=previous.actions[0].expected_revision),
            previous.actions[0],
        )
        self.assertEqual(owner.requests, [])

    def test_inflight_prerequisite_observation_preserves_uncertain_operation(self):
        record = self._create(metadata(1), target=1)
        owner = maintenance._MaintenanceHarness(home=self.home, current_revision=1)
        owner.fail_next_execute = True
        with self.assertLogs(diagnostics._LOGGER, level="WARNING"):
            self.assertEqual(owner.run_once().state, State.RETRY)
        opened = self._record(record.job_id)
        self.assertIsNotNone(opened.inflight_operation)
        requests = list(owner.requests)
        # Exercise the owner reporting boundary without using a captured failure:
        # the durable in-flight operation itself must preserve uncertainty.
        relevance.report_maintenance_attempt(
            owner,
            RelevanceHostProjectionMaintenanceAttempt(
                State.RETRY,
                "relevance.maintenance.native_layout_precondition_unavailable",
                record.job_id,
            ),
        )
        failure = commands.read_active_failure(
            relevance.problem_key(record), storage_provider=sqlite_storage_provider(self.home)
        )
        self.assertEqual(failure.diagnostic_code, "indexing_outcome_unknown")
        self.assertEqual(failure.outcome, "outcome_unknown")
        self.assertEqual([action.mode for action in failure.actions], ["reconcile"])
        self.assertEqual(failure.evidence, relevance.evidence_for_record(opened))
        self.assertEqual(self._record(record.job_id), opened)
        self.assertEqual(owner.requests, requests)

    def test_permission_and_unrelated_retry_diagnostics_remain_unchanged(self):
        record = self._create(metadata(1), target=1)
        owner = maintenance._MaintenanceHarness(home=self.home, current_revision=1)
        for error, expected in (
            (RelevanceHostProjectionPermissionUnavailable(), "permission_unavailable"),
            (RuntimeError("private synthetic diagnostic"), "indexing_failed"),
        ):
            with (
                self.subTest(diagnostic=expected),
                patch.object(owner, "_drive_acquired", side_effect=error),
                patch.object(diagnostics._LOGGER, "warning"),
            ):
                attempt = owner.run_once()
                self.assertEqual(attempt.state, State.RETRY)
                failure = commands.read_active_failure(
                    relevance.problem_key(record),
                    storage_provider=sqlite_storage_provider(self.home),
                )
                self.assertEqual(failure.diagnostic_code, expected)
                self.assertEqual(failure.outcome, "failed")
                self.assertEqual([action.mode for action in failure.actions], ["retry"])
                self.assertNotIn("private synthetic diagnostic", str(failure.payload()))
        self.assertEqual(owner.requests, [])
        self.assertEqual(
            relevance._observation(
                self._record(record.job_id),
                "relevance.maintenance.native_layout_precondition_unavailable.other",
            ).diagnostic_code,
            "indexing_failed",
        )


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "Optional Oracle driver required.")
class OracleResourceConfigurationTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.oracle.models import native_vector_indexes

        self.native = native_vector_indexes

    def settings(self, vector, sga, *, container=3):
        return [
            {"name": "vector_memory_size", "value": vector, "con_id": container},
            {"name": "sga_target", "value": sga, "con_id": 3},
        ]

    def test_fixed_pool_and_positive_auto_growth_target_are_admitted(self):
        for values in (self.settings("134217728", "0"), self.settings("0", "536870912")):
            with (
                self.subTest(values=values),
                patch.object(self.native, "rows", return_value=values),
            ):
                self.native.require_hnsw_resource_configuration(object())

    def test_disabled_global_pool_and_both_zero_local_targets_are_rejected(self):
        for values in (
            self.settings("0", "536870912", container=0),
            self.settings("0", "0"),
        ):
            with (
                self.subTest(values=values),
                patch.object(self.native, "rows", return_value=values),
                self.assertRaises(NativeVectorLayoutPreconditionUnavailable),
            ):
                self.native.require_hnsw_resource_configuration(object())

    def test_missing_duplicate_or_malformed_configuration_cannot_admit_intent(self):
        values = self.settings("134217728", "0")
        invalid = [[], values[:1], values + values[:1]]
        for field, value in (
            ("value", "-1"),
            ("value", "1.0"),
            ("value", "١"),
            ("value", "9223372036854775808"),
            ("value", 128),
            ("con_id", True),
            ("con_id", -1),
            ("name", "unknown"),
        ):
            invalid.append([{**values[0], field: value}, values[1]])
        for rows in invalid:
            with (
                self.subTest(rows=rows),
                patch.object(self.native, "rows", return_value=rows),
                self.assertRaises(NativeVectorLayoutPreconditionUnavailable),
            ):
                self.native.require_hnsw_resource_configuration(object())

    def test_only_known_configuration_read_denials_become_preconditions(self):
        import oracledb

        for code in (942, 1031, 3113):
            error = oracledb.DatabaseError(SimpleNamespace(code=code))
            expected = NativeVectorLayoutPreconditionUnavailable if code != 3113 else oracledb.Error
            with (
                self.subTest(code=code),
                patch.object(self.native, "rows", side_effect=error),
                self.assertRaises(expected),
            ):
                self.native.require_hnsw_resource_configuration(object())


class OraclePreconditionFixture(NativeOracleVectorFixture):
    arrange = workflows.NativeIndexOutcomeContract.arrange
    message = workflows.NativeIndexOutcomeContract.message
    route = workflows.NativeIndexOutcomeContract.route
    authorize = workflows.NativeIndexOutcomeContract.authorize
    finish = workflows.NativeIndexOutcomeContract.finish
    conversation = workflows.NativeIndexOutcomeContract.conversation
    require_maintenance = workflows.NativeIndexOutcomeContract.require_maintenance
    prepare = workflows.NativeIndexOutcomeContract.prepare

    def setUp(self):
        super().setUp()
        from branespace.data_layer.oracle.models import native_vector_provisioning

        self.native = native_vector_provisioning
        self.provider = select_initialized_native_provider(
            self,
            replace(self.provider, expected_revision=self.revision),
            engine="oracle",
            identity=self.initialization_identity,
        )

    def pool(self, enabled):
        with self.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                "ALTER SYSTEM SET vector_memory_size="
                + ("128M" if enabled else "0")
                + " SCOPE=BOTH"
            )

    def assert_precondition(self, service, attempt):
        self.assertEqual(attempt.state, State.RETRY)
        self.assertEqual(
            attempt.reason_code, "relevance.maintenance.native_layout_precondition_unavailable"
        )
        self.assertFalse(attempt.more_work)
        record = service.read_recovery_record(attempt.job_id)
        self.assertIsNone(record.inflight_operation)
        failure = commands.read_active_failure(
            relevance.problem_key(record), storage_provider=self.storage
        )
        self.assertEqual(failure.outcome, "failed")
        self.assertEqual([action.mode for action in failure.actions], ["retry"])
        return record, failure

    def assert_resumed(self, service, authorization, record, failure):
        self.pool(True)
        self.finish(service, authorization)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        self.assertTrue(all(step["completion_event_id"] for step in self.steps(record)))
        self.assertIsNone(
            commands.read_active_failure(failure.problem_key, storage_provider=self.storage)
        )


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleLayoutPreflightTests(OraclePreconditionFixture, unittest.TestCase):
    def test_disabled_pool_defers_layout_and_embedding_then_same_job_promotes(self):
        self.pool(False)
        self.addCleanup(self.pool, True)
        self.prepare()
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        with (
            patch.object(
                self.native, "execute_ddl", side_effect=AssertionError("DDL entered")
            ) as ddl,
            self.assertNoLogs(diagnostics._LOGGER, level="WARNING"),
        ):
            for _ in range(2):
                record, failure = self.assert_precondition(service, service.run_once())
                self.assertFalse(self.steps(record))
        ddl.assert_not_called()
        self.assertFalse(self.call_log.exists())
        self.assert_resumed(service, authorization, record, failure)


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleRetainedIndexPreflightTests(OraclePreconditionFixture, unittest.TestCase):
    fail_index = workflows.NativeIndexOutcomeContract.fail_index

    def test_retained_index_completion_does_not_require_new_resource_admission(self):
        service, authorization, record, failure = self.fail_index(lost_acknowledgement=True)
        with (
            patch.object(self.native, "require_hnsw_resource_configuration") as preflight,
            patch.object(self.native, "execute_ddl") as ddl,
        ):
            preflight.side_effect = AssertionError("New resource admission entered")
            ddl.side_effect = AssertionError("DDL repeated")
            self.finish(service, authorization)
        preflight.assert_not_called()
        ddl.assert_not_called()
        self.assertTrue(all(step["completion_event_id"] for step in self.steps(record)))
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        self.assertIsNone(
            commands.read_active_failure(failure.problem_key, storage_provider=self.storage)
        )


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleIndexPreflightTests(OraclePreconditionFixture, unittest.TestCase):
    def test_resource_loss_before_index_defers_its_intent_and_keeps_completed_embedding(self):
        self.addCleanup(self.pool, True)
        self.prepare()
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        build = self.provisioner.build_message_index
        entered = []

        def unavailable(request):
            self.pool(False)
            entered.append(True)
            return build(request)

        with (
            patch.object(self.provisioner, "build_message_index", side_effect=unavailable),
            self.assertNoLogs(diagnostics._LOGGER, level="WARNING"),
        ):
            for _ in range(6):
                attempt = service.run_once()
                if entered:
                    break
        self.assertEqual(entered, [True])
        record, failure = self.assert_precondition(service, attempt)
        steps = self.steps(record)
        self.assertEqual({step["step"] for step in steps}, {"table", "grant"})
        self.assertTrue(all(step["completion_event_id"] for step in steps))
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        self.assert_resumed(service, authorization, record, failure)
