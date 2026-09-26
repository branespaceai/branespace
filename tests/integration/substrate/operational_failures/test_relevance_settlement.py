"""Known abort proof must settle an indexing incident after a current promotion."""

from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from branespace.app.services.operational_failures import commands, relevance
from branespace.app.services.operational_failures.relevance import problem_key
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceAttempt,
    RelevanceHostProjectionMaintenanceUnavailable,
)
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceState as State,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from tests.integration.relevance.maintenance import test_service as fixtures
from tests.integration.relevance.maintenance._fixtures import metadata
from tests.integration.substrate.operational_failures import test_relevance as operational_fixtures


class IndexingSettlementTests(TestCase):
    setUpClass = classmethod(
        operational_fixtures.RelevanceOperationalFailureTests.setUpClass.__func__
    )
    setUp = operational_fixtures.RelevanceOperationalFailureTests.setUp
    _create = operational_fixtures.RelevanceOperationalFailureTests._create
    _record = operational_fixtures.RelevanceOperationalFailureTests._record
    _fail_before_dispatch = (
        operational_fixtures.RelevanceOperationalFailureTests._fail_before_dispatch
    )

    def test_worker_diagnostic_preserves_uncertainty_and_excludes_private_errors(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        original = self._create(metadata(1), target=1)
        logger = "branespace.app.services.relevance.maintenance.diagnostics"
        with (
            patch.object(
                owner,
                "_invoke_worker",
                side_effect=RuntimeError("secret provider response /private/provider/path"),
            ),
            self.assertLogs(logger, level="WARNING") as captured,
        ):
            self.assertEqual(owner.run_once().state, State.RETRY)
        record = self._record(original.job_id)
        self.assertIsNotNone(record.inflight_operation)
        failure = commands.read_active_failure(self.home, problem_key(record))
        self.assertEqual(failure.outcome, "outcome_unknown")
        self.assertEqual(len(captured.records), 1)
        message = captured.records[0].getMessage()
        self.assertIn(record.job_id, message)
        self.assertIn(record.inflight_operation.operation_id, message)
        self.assertIn("host_sites=app.services.relevance.maintenance.service:", message)
        self.assertNotIn("secret", message)
        self.assertNotIn("/private", message)
        self.assertIsNone(captured.records[0].exc_info)
        owner.abort_on_recovery = True
        self.assertEqual(owner.run_once().state, State.INVALIDATED)
        self.assertEqual(self._record(original.job_id).terminal_provider_outcome, "not_committed")

    def test_diagnostic_sink_failure_cannot_replace_operation_recovery(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        record = self._create(metadata(1), target=1)
        owner.fail_next_execute_uncommitted = True
        with patch(
            "branespace.app.services.relevance.maintenance.diagnostics._LOGGER.warning",
            side_effect=RuntimeError("diagnostic sink unavailable"),
        ):
            self.assertEqual(owner.run_once().state, State.RETRY)
        self.assertIsNotNone(self._record(record.job_id).inflight_operation)

    def _abort(self, owner, generation):
        original = self._create(metadata(generation), target=1)
        owner.fail_next_execute_uncommitted = True
        self.assertEqual(owner.run_once().state, State.RETRY)
        unresolved = self._record(original.job_id)
        failure = commands.read_active_failure(self.home, problem_key(original))
        self.assertEqual(failure.outcome, "outcome_unknown")
        owner.abort_on_recovery = True
        self.assertEqual(owner.run_once().state, State.INVALIDATED)
        aborted = self._record(original.job_id)
        self.assertEqual(aborted.terminal_provider_outcome, "not_committed")
        self.assertIsNotNone(commands.read_active_failure(self.home, failure.problem_key))
        owner.abort_on_recovery = False
        return aborted, unresolved

    def _promote(self, owner, generation):
        successor = self._create(metadata(generation), target=1)
        for _ in range(4):
            result = owner.run_once()
            if result.state is State.PROMOTED:
                break
        self.assertEqual(result.state, State.PROMOTED)
        self.assertEqual(result.job_id, successor.job_id)
        return self._record(successor.job_id)

    def _retained_incident(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        aborted, unresolved = self._abort(owner, 1)
        with patch.object(relevance, "_resolve_promotion"):
            promoted = self._promote(owner, 2)
        failure = commands.read_active_failure(self.home, problem_key(aborted))
        return owner, aborted, unresolved, promoted, failure

    def _report_promotion(self, owner, promoted, failure):
        relevance.report_maintenance_attempt(
            owner,
            RelevanceHostProjectionMaintenanceAttempt(
                State.PROMOTED, "relevance.maintenance.promoted", promoted.job_id
            ),
            captured=failure,
        )

    def test_proved_abort_and_current_successor_resolve_original_incident(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        aborted, original = self._abort(owner, 1)
        self._promote(owner, 2)
        self.assertEqual(self._record(original.job_id), aborted)
        self.assertIsNone(commands.read_active_failure(self.home, problem_key(aborted)))

    def test_startup_repairs_retained_incident_without_dispatch_and_preserves_history(self):
        _, aborted, _, promoted, failure = self._retained_incident()
        restarted = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))
        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))
        self.assertEqual(restarted.requests, [])
        self.assertEqual(self._record(aborted.job_id), aborted)
        self.assertEqual(self._record(promoted.job_id), promoted)
        self.assertIsNone(commands.read_active_failure(self.home, failure.problem_key))
        with commands.operational_connection(self.home, readonly=True) as connection:
            store = SQLiteOperationalFailureStore(connection)
            history = store.history(failure.failure_id)
            self.assertEqual(history[0].payload["observation"]["outcome"], "outcome_unknown")
            self.assertEqual(history[-1].event_type, "core.operational_failure.resolved")
            self.assertEqual(len(history), 3)

    def test_successor_does_not_resolve_a_missing_or_unsettled_original_proof(self):
        owner, aborted, unresolved, promoted, failure = self._retained_incident()
        read = relevance.read_recovery_record
        for unproved in (None, unresolved):
            with (
                self.subTest(unproved=unproved is None),
                patch.object(
                    relevance,
                    "read_recovery_record",
                    side_effect=lambda connection, job_id, unproved=unproved: (
                        unproved if job_id == aborted.job_id else read(connection, job_id)
                    ),
                ),
            ):
                self._report_promotion(owner, promoted, failure)
            self.assertEqual(commands.read_active_failure(self.home, failure.problem_key), failure)

    def test_abort_proof_is_rechecked_inside_resolution_transaction(self):
        owner, aborted, _, promoted, failure = self._retained_incident()
        read = relevance.read_recovery_record
        with patch.object(
            relevance,
            "read_recovery_record",
            side_effect=lambda connection, job_id: (
                None
                if connection.in_transaction and job_id == aborted.job_id
                else read(connection, job_id)
            ),
        ):
            self._report_promotion(owner, promoted, failure)
        self.assertEqual(commands.read_active_failure(self.home, failure.problem_key), failure)

    def test_every_historic_unknown_job_needs_proof_after_observation_changes(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        first, first_unresolved = self._abort(owner, 1)
        second, _ = self._abort(owner, 2)
        with patch.object(relevance, "_resolve_promotion"):
            promoted = self._promote(owner, 3)
        failure = commands.read_active_failure(self.home, problem_key(second))
        self.assertEqual([item.target_id for item in failure.evidence], [second.job_id])
        read = relevance.read_recovery_record
        with patch.object(
            relevance,
            "read_recovery_record",
            side_effect=lambda connection, job_id: (
                first_unresolved if job_id == first.job_id else read(connection, job_id)
            ),
        ):
            self._report_promotion(owner, promoted, failure)
        self.assertEqual(commands.read_active_failure(self.home, failure.problem_key), failure)
        self._report_promotion(owner, promoted, failure)
        self.assertIsNone(commands.read_active_failure(self.home, failure.problem_key))

    def test_startup_requires_current_source_and_authority(self):
        owner, _, _, _, failure = self._retained_incident()
        self.source_revision = owner.current_revision = 2
        self.assertTrue(relevance.reconcile_existing_indexing_failures(owner))
        self.assertEqual(commands.read_active_failure(self.home, failure.problem_key), failure)
        self.source_revision = owner.current_revision = 1
        with patch.object(
            owner,
            "_require_authorization",
            side_effect=RelevanceHostProjectionMaintenanceUnavailable,
        ):
            self.assertTrue(relevance.reconcile_existing_indexing_failures(owner))
        self.assertEqual(commands.read_active_failure(self.home, failure.problem_key), failure)

    def _retained_known_failure(self, *, successor=False):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        original = self._create(metadata(1), target=1)
        failure = self._fail_before_dispatch(owner, original)
        self.assertEqual(failure.outcome, "failed")
        with patch.object(relevance, "_resolve_promotion"):
            if successor:
                owner._drifted = True
                self.assertEqual(owner.run_once().state, State.INVALIDATED)
                owner._drifted = False
                promoted = self._promote(owner, 2)
            else:
                for _ in range(4):
                    result = owner.run_once()
                    if result.state is State.PROMOTED:
                        break
                self.assertEqual(result.state, State.PROMOTED)
                promoted = self._record(original.job_id)
        self.assertIsNone(promoted.terminal_provider_outcome)
        self.assertEqual(commands.read_active_failure(self.home, failure.problem_key), failure)
        return owner, original, promoted, failure

    def test_startup_repairs_missed_known_failure_resolution_without_dispatch(self):
        _, original, promoted, failure = self._retained_known_failure()
        self.assertEqual(original.job_id, promoted.job_id)
        restarted = fixtures._MaintenanceHarness(home=self.home, current_revision=1)

        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))
        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))

        self.assertIsNone(commands.read_active_failure(self.home, failure.problem_key))
        self.assertEqual(restarted.requests, [])
        self.assertEqual(self._record(promoted.job_id), promoted)
        with commands.operational_connection(self.home, readonly=True) as connection:
            history = SQLiteOperationalFailureStore(connection).history(failure.failure_id)
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0].payload["observation"]["outcome"], "failed")
        self.assertEqual(history[-1].event_type, "core.operational_failure.resolved")

    def test_startup_repairs_known_failure_after_current_successor_promotion(self):
        _, original, promoted, failure = self._retained_known_failure(successor=True)
        self.assertNotEqual(original.job_id, promoted.job_id)
        invalidated = self._record(original.job_id)
        self.assertIsNone(invalidated.terminal_provider_outcome)
        restarted = fixtures._MaintenanceHarness(home=self.home, current_revision=1)

        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))

        self.assertIsNone(commands.read_active_failure(self.home, failure.problem_key))
        self.assertEqual(restarted.requests, [])
        self.assertEqual(self._record(original.job_id), invalidated)
        self.assertEqual(self._record(promoted.job_id), promoted)

    def test_known_failure_startup_repair_keeps_current_source_and_authority_fences(self):
        owner, _, _, failure = self._retained_known_failure()
        self.source_revision = owner.current_revision = 2
        self.assertTrue(relevance.reconcile_existing_indexing_failures(owner))
        self.assertEqual(commands.read_active_failure(self.home, failure.problem_key), failure)
        self.source_revision = owner.current_revision = 1
        with patch.object(
            owner,
            "_require_authorization",
            side_effect=RelevanceHostProjectionMaintenanceUnavailable,
        ):
            self.assertTrue(relevance.reconcile_existing_indexing_failures(owner))
        self.assertEqual(commands.read_active_failure(self.home, failure.problem_key), failure)

    def test_known_failure_startup_repair_cannot_clear_a_newer_observation(self):
        owner, _, _, failure = self._retained_known_failure()
        prove = owner.current_promotion_is_complete
        newer = []

        def observe_after_proof(record):
            result = prove(record)
            newer.append(
                commands.record_observation(
                    self.home,
                    replace(
                        failure.observation,
                        evidence=(replace(failure.evidence[0], revision="newer-observation"),),
                    ),
                )
            )
            return result

        with patch.object(owner, "current_promotion_is_complete", side_effect=observe_after_proof):
            self.assertTrue(relevance.reconcile_existing_indexing_failures(owner))

        self.assertEqual(len(newer), 1)
        self.assertGreater(newer[0].revision, failure.revision)
        self.assertEqual(commands.read_active_failure(self.home, failure.problem_key), newer[0])

    def test_known_failure_startup_repair_rechecks_source_inside_resolution_transaction(self):
        owner, _, _, failure = self._retained_known_failure()
        prove = owner.current_promotion_is_complete

        def change_source_after_proof(record):
            result = prove(record)
            self.source_revision = 2
            return result

        with patch.object(
            owner, "current_promotion_is_complete", side_effect=change_source_after_proof
        ):
            self.assertTrue(relevance.reconcile_existing_indexing_failures(owner))

        self.assertEqual(commands.read_active_failure(self.home, failure.problem_key), failure)
