"""Exact settled attempts must resolve indexing incidents after current promotion."""

from contextlib import contextmanager
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from branespace.app.services.operational_failures import commands, relevance
from branespace.app.services.operational_failures.relevance import problem_key
from branespace.app.services.relevance.maintenance import diagnostics
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceAttempt,
    RelevanceHostProjectionMaintenanceUnavailable,
)
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceState as State,
)
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore as ProjectionStore,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionCoverageState as Coverage,
)
from tests.integration.relevance.maintenance import test_service as fixtures
from tests.integration.relevance.maintenance._fixtures import metadata
from tests.integration.substrate.operational_failures import test_relevance as operational_fixtures
from tests.support.substrate.home import sqlite_storage_provider


class MaintenanceDiagnosticTests(TestCase):
    pass


class IndexingSettlementTests(TestCase):
    setUp = operational_fixtures.RelevanceOperationalFailureTests.setUp
    _create = operational_fixtures.RelevanceOperationalFailureTests._create
    _record = operational_fixtures.RelevanceOperationalFailureTests._record
    _fail_before_dispatch = (
        operational_fixtures.RelevanceOperationalFailureTests._fail_before_dispatch
    )

    def _owner_and_first_job(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        return owner, self._create(metadata(1), target=1)

    def _active_failure(self, key):
        return commands.read_active_failure(
            key, storage_provider=sqlite_storage_provider(self.home)
        )

    def test_receipt_settlement_failure_reports_diagnostic_and_recovers_exact_receipt(self):
        owner, original = self._owner_and_first_job()
        owner.fail_next_settlement = True
        with self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured:
            result = owner.run_once()
        self.assertEqual(
            result.reason_code, "relevance.maintenance.provider_receipt_settlement_retry"
        )
        operation = self._record(original.job_id).inflight_operation
        self.assertIsNotNone(operation)
        self.assertIn(
            f"operation={operation.operation_id} stage=settle_receipt", captured.output[0]
        )
        self.assertEqual(owner.run_once().state, State.RECOVERED)
        self.assertEqual(
            [request["phase"] for request in owner.requests], ["execute", "recover_receipt"]
        )

    def test_post_settlement_failure_reports_original_operation_without_replaying_it(self):
        owner, original = self._owner_and_first_job()
        revalidate = owner.revalidate_prepared

        def fail_after_settlement(**values):
            if values["record"].checkpoint.provider_receipt_digest is not None:
                raise RuntimeError("private model or provider response")
            return revalidate(**values)

        with (
            patch.object(owner, "revalidate_prepared", side_effect=fail_after_settlement),
            self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured,
        ):
            result = owner.run_once()
        self.assertEqual(
            result.reason_code, "relevance.maintenance.provider_receipt_settlement_retry"
        )
        settled = self._record(original.job_id)
        self.assertIsNone(settled.inflight_operation)
        operation_id = settled.checkpoint.settled_operation_id
        self.assertIn(f"operation={operation_id} stage=settle_receipt", captured.output[0])
        self.assertNotIn("private", captured.output[0])
        self.assertEqual(owner.run_once().state, State.FINALIZED)
        self.assertEqual(
            sum(request["operation_id"] == operation_id for request in owner.requests), 1
        )

    def test_diagnostic_sink_failure_cannot_replace_operation_recovery(self):
        owner, record = self._owner_and_first_job()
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
        failure = self._active_failure(problem_key(original))
        self.assertEqual(failure.outcome, "outcome_unknown")
        owner.abort_on_recovery = True
        self.assertEqual(owner.run_once().state, State.INVALIDATED)
        aborted = self._record(original.job_id)
        self.assertEqual(aborted.terminal_provider_outcome, "not_committed")
        self.assertIsNotNone(self._active_failure(failure.problem_key))
        owner.abort_on_recovery = False
        return aborted, unresolved

    def _promote(self, owner, generation, *, target=1, **metadata_changes):
        successor = self._create(metadata(generation, **metadata_changes), target=target)
        for _ in range(4):
            result = owner.run_once()
            if result.state is State.PROMOTED:
                break
        self.assertEqual(result.state, State.PROMOTED)
        self.assertEqual(result.job_id, successor.job_id)
        return self._record(successor.job_id)

    def _retained_incident(self, **metadata_changes):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        aborted, unresolved = self._abort(owner, 1)
        with patch.object(relevance, "_resolve_promotion"):
            promoted = self._promote(owner, 2, **metadata_changes)
        failure = self._active_failure(problem_key(aborted))
        return owner, aborted, unresolved, promoted, failure

    def _recover_and_finalize(self, owner, generation):
        original = self._create(metadata(generation), target=1)
        owner.fail_next_execute = True
        self.assertEqual(owner.run_once().state, State.RETRY)
        unresolved = self._record(original.job_id)
        self.assertEqual(owner.run_once().state, State.RECOVERED)
        self.assertEqual(owner.run_once().state, State.FINALIZED)
        settled = self._record(original.job_id)
        self.assertIsNone(settled.inflight_operation)
        self.assertIsNone(settled.promotion)
        return settled, unresolved

    def _retained_mixed_settlements(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        aborted, _ = self._abort(owner, 1)
        finalized, unresolved = self._recover_and_finalize(owner, 2)
        owner._drifted = True
        self.assertEqual(owner.run_once().state, State.INVALIDATED)
        owner._drifted = False
        finalized = self._record(finalized.job_id)
        previous, _ = self._recover_and_finalize(owner, 3)
        with patch.object(relevance, "_resolve_promotion"):
            self.assertEqual(owner.run_once().state, State.PROMOTION_RESERVED)
            self.assertEqual(owner.run_once().state, State.PROMOTED)
            promoted = self._promote(owner, 4)
        previous = self._record(previous.job_id)
        failure = self._active_failure(problem_key(aborted))
        return owner, (aborted, finalized, previous), unresolved, promoted, failure

    def _report_promotion(self, owner, promoted, failure):
        relevance.report_maintenance_attempt(
            owner,
            RelevanceHostProjectionMaintenanceAttempt(
                State.PROMOTED, "relevance.maintenance.promoted", promoted.job_id
            ),
            captured=failure,
        )

    def _finalize_while_source_grows(self):
        owner, original = self._owner_and_first_job()
        owner.fail_next_execute = True
        self.assertEqual(owner.run_once().state, State.RETRY)
        self.assertEqual(owner.run_once().state, State.RECOVERED)
        invoke = owner._invoke_worker

        def grow_after_receipt(**values):
            receipt = invoke(**values)
            owner.current_revision = self.source_revision = 2
            return receipt

        with patch.object(owner, "_invoke_worker", side_effect=grow_after_receipt):
            self.assertEqual(owner.run_once().state, State.FINALIZED)
        self.assertEqual(
            owner.run_once().reason_code, "relevance.maintenance.target_advanced_before_promotion"
        )
        prior = self._record(original.job_id)
        self.assertEqual(prior.checkpoint.coverage, Coverage.LAGGING)
        self.assertIsNotNone(prior.checkpoint.provider_receipt_digest)
        failure = self._active_failure(problem_key(prior))
        self.assertEqual(failure.outcome, "outcome_unknown")
        return owner, prior, failure

    def test_current_promotion_resolves_settled_job_that_fell_behind(self):
        owner, prior, failure = self._finalize_while_source_grows()
        self._promote(owner, 2, target=2)
        self.assertIsNone(self._active_failure(failure.problem_key))
        self.assertEqual(self._record(prior.job_id), prior)

    def test_startup_resolves_settled_job_that_fell_behind_without_replaying_work(self):
        owner, prior, failure = self._finalize_while_source_grows()
        with patch.object(relevance, "_resolve_promotion"):
            self._promote(owner, 2, target=2)
        restarted = fixtures._MaintenanceHarness(home=self.home, current_revision=2)
        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))
        self.assertEqual(restarted.requests, [])
        self.assertIsNone(self._active_failure(failure.problem_key))
        self.assertEqual(self._record(prior.job_id), prior)

    def test_startup_repairs_missed_resolution_after_exact_receipt_recovery_and_promotion(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        original, _ = self._recover_and_finalize(owner, 1)
        with patch.object(relevance, "_resolve_promotion"):
            self.assertEqual(owner.run_once().state, State.PROMOTION_RESERVED)
            self.assertEqual(owner.run_once().state, State.PROMOTED)
        promoted = self._record(original.job_id)
        failure = self._active_failure(problem_key(original))
        restarted = fixtures._MaintenanceHarness(home=self.home, current_revision=1)

        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))

        self.assertIsNone(self._active_failure(failure.problem_key))
        self.assertEqual(restarted.requests, [])
        self.assertEqual(self._record(promoted.job_id), promoted)

    def _substitute_job(self, original, replacement):
        read = ProjectionStore.get

        def get(store, job_id):
            return replacement if job_id == original.job_id else read(store, job_id)

        return patch.object(ProjectionStore, "get", autospec=True, side_effect=get)

    def _assert_unproved_in_writer(self, owner, promoted, failure, original, replacement):
        read, resolve = ProjectionStore.get, relevance._resolve_promotion
        checked = []

        def unproved_in_writer(store, job_id):
            if job_id == original.job_id:
                checked.append((job_id, store._connection.in_transaction))
                return replacement
            return read(store, job_id)

        def resolve_with_missing_proof(*args):
            with patch.object(
                ProjectionStore, "get", autospec=True, side_effect=unproved_in_writer
            ):
                return resolve(*args)

        with patch.object(relevance, "_resolve_promotion", resolve_with_missing_proof):
            self._report_promotion(owner, promoted, failure)
        self.assertEqual(checked, [(original.job_id, True)])
        self.assertEqual(self._active_failure(failure.problem_key), failure)

    @contextmanager
    def _newer_observation_after_proof(self, owner, failure):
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
                    storage_provider=sqlite_storage_provider(self.home),
                )
            )
            return result

        with patch.object(owner, "current_promotion_is_complete", side_effect=observe_after_proof):
            yield newer

    def test_historical_receipt_resolution_cannot_clear_a_newer_observation(self):
        owner, _, _, promoted, failure = self._retained_mixed_settlements()
        with self._newer_observation_after_proof(owner, failure) as newer:
            self._report_promotion(owner, promoted, failure)
        self.assertEqual(len(newer), 1)
        self.assertEqual(self._active_failure(failure.problem_key), newer[0])

    def test_startup_repairs_retained_incident_without_dispatch_and_preserves_history(self):
        _, aborted, _, promoted, failure = self._retained_incident()
        restarted = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))
        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))
        self.assertEqual(restarted.requests, [])
        self.assertEqual(self._record(aborted.job_id), aborted)
        self.assertEqual(self._record(promoted.job_id), promoted)
        self.assertIsNone(self._active_failure(failure.problem_key))
        with SQLiteDatabaseSessionFactory(database_path(self.home)).readonly() as connection:
            store = SQLiteOperationalFailureStore(connection)
            history = store.history(failure.failure_id)
            self.assertEqual(history[0].payload["observation"]["outcome"], "outcome_unknown")
            self.assertEqual(history[-1].event_type, "core.operational_failure.resolved")
            self.assertEqual(len(history), 3)

    def test_startup_repairs_missed_resolution_across_compatible_provider_release(self):
        _, aborted, _, promoted, failure = self._retained_incident(runtime_character="6")
        self.assertNotEqual(aborted.maintenance_route_digest, promoted.maintenance_route_digest)
        self.assertEqual(problem_key(aborted), problem_key(promoted))
        restarted = fixtures._MaintenanceHarness(home=self.home, current_revision=1)

        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))
        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))

        self.assertEqual(restarted.requests, [])
        self.assertEqual(self._record(aborted.job_id), aborted)
        self.assertEqual(self._record(promoted.job_id), promoted)
        self.assertIsNone(self._active_failure(failure.problem_key))
        with SQLiteDatabaseSessionFactory(database_path(self.home)).readonly() as connection:
            history = SQLiteOperationalFailureStore(connection).history(failure.failure_id)
        self.assertEqual(history[0].payload["observation"]["outcome"], "outcome_unknown")
        self.assertEqual(history[-1].event_type, "core.operational_failure.resolved")
        self.assertEqual(len(history), 3)

    def test_successor_does_not_resolve_a_missing_or_unsettled_original_proof(self):
        owner, aborted, unresolved, promoted, failure = self._retained_incident()
        self._assert_unproved_in_writer(owner, promoted, failure, aborted, None)
        for unproved in (None, unresolved):
            with (
                self.subTest(unproved=unproved is None),
                self._substitute_job(aborted, unproved),
            ):
                self._report_promotion(owner, promoted, failure)
            self.assertEqual(self._active_failure(failure.problem_key), failure)

    def _assert_source_and_authority_required(self, owner, failure):
        self.source_revision = owner.current_revision = 2
        self.assertTrue(relevance.reconcile_existing_indexing_failures(owner))
        self.assertEqual(self._active_failure(failure.problem_key), failure)
        self.source_revision = owner.current_revision = 1
        with patch.object(
            owner,
            "_require_authorization",
            side_effect=RelevanceHostProjectionMaintenanceUnavailable,
        ):
            self.assertTrue(relevance.reconcile_existing_indexing_failures(owner))
        self.assertEqual(self._active_failure(failure.problem_key), failure)

    def test_startup_requires_current_source_and_authority(self):
        owner, _, _, _, failure = self._retained_incident()
        self._assert_source_and_authority_required(owner, failure)

    def _retained_known_failure(self, *, successor=False):
        owner, original = self._owner_and_first_job()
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
        self.assertEqual(self._active_failure(failure.problem_key), failure)
        return owner, original, promoted, failure
