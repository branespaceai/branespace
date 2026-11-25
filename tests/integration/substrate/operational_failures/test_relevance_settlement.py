"""Exact settled attempts must resolve indexing incidents after current promotion."""

import sqlite3
from dataclasses import replace
from types import SimpleNamespace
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
    DatabaseSessionError,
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
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.relevance.maintenance import test_service as fixtures
from tests.integration.relevance.maintenance._fixtures import metadata
from tests.integration.substrate.operational_failures import test_relevance as operational_fixtures
from tests.support.substrate.home import sqlite_storage_provider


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

    def test_raw_database_failure_diagnostic_before_session_exit_is_content_free(self):
        native = sqlite3.OperationalError("private SQL, account, path and credential")
        native.sqlite_errorcode = sqlite3.SQLITE_BUSY
        native.sqlite_errorname = "private forged error name"
        with self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured:
            diagnostics.report_maintenance_failure(None, native, stage="settle_receipt")
        self.assertIn("database_errors=unavailable", captured.output[0])
        self.assertNotIn("SQLITE_BUSY", captured.output[0])
        self.assertNotIn("private", captured.output[0])
        self.assertIsNone(captured.records[0].exc_info)

    def test_raw_database_lookalikes_are_not_trusted_for_diagnostics(self):
        custom = type("private_sqlite_error", (sqlite3.OperationalError,), {})
        for error in (RuntimeError("private text"), custom("private text")):
            error.sqlite_errorcode = sqlite3.SQLITE_BUSY
            error.sqlite_errorname = "SQLITE_BUSY"
            with self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured:
                diagnostics.report_maintenance_failure(None, error, stage="settle_receipt")
            self.assertIn("database_errors=unavailable", captured.output[0])
            self.assertNotIn("private", captured.output[0])

    def test_database_diagnostic_prints_only_closed_storage_port_labels(self):
        native = sqlite3.OperationalError("private SQL, account, path and credential")
        native.sqlite_errorcode = sqlite3.SQLITE_BUSY
        native.sqlite_errorname = "private forged error name"
        backend = DatabaseSessionError("private backend wrapper", sqlite_cause=native)
        backend.__cause__ = native
        wrapped = CoreStorageUnavailable("private storage wrapper")
        wrapped.__cause__ = backend
        with self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured:
            diagnostics.report_maintenance_failure(None, wrapped, stage="acquire")
        self.assertIn("database_errors=storage_unavailable", captured.output[0])
        self.assertNotIn("SQLITE_BUSY", captured.output[0])
        self.assertNotIn("private", captured.output[0])
        self.assertIsNone(captured.records[0].exc_info)
        lookalike = RuntimeError("private external exception")
        lookalike.sqlite_error_name = "private attribute"
        lookalike.sqlite_error_code = "private attribute"
        with self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured:
            diagnostics.report_maintenance_failure(None, lookalike, stage="acquire")
        self.assertIn("database_errors=unavailable", captured.output[0])
        self.assertNotIn("private", captured.output[0])

    def test_unexpected_acquisition_failure_has_content_free_diagnostic_and_no_dispatch(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        original = self._create(metadata(1), target=1)
        with (
            patch.object(owner, "_acquire_job", side_effect=RuntimeError("secret local path")),
            self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured,
        ):
            result = owner.run_once()
        self.assertEqual(result.state, State.RETRY)
        self.assertEqual(result.reason_code, "relevance.maintenance.retry")
        self.assertEqual(self._record(original.job_id), original)
        self.assertEqual(owner.requests, [])
        message = captured.records[0].getMessage()
        self.assertIn(f"indexing_maintenance_failure job={original.job_id} operation=None", message)
        self.assertIn("stage=acquire exception_families=RuntimeError", message)
        self.assertIn("host_sites=app.services.relevance.maintenance.runtime:", message)
        self.assertNotIn("secret", message)
        self.assertIsNone(captured.records[0].exc_info)

    def test_unexpected_inflight_failure_logs_exact_identity_and_keeps_uncertainty(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        original = self._create(metadata(1), target=1)
        owner.fail_next_execute = True
        self.assertEqual(owner.run_once().state, State.RETRY)
        inflight = self._record(original.job_id).inflight_operation
        with (
            patch.object(owner, "_drive_acquired", side_effect=ValueError("private model text")),
            self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured,
        ):
            result = owner.run_once()
        self.assertEqual(result.state, State.OUTCOME_UNKNOWN)
        self.assertEqual(self._record(original.job_id).inflight_operation, inflight)
        message = captured.records[0].getMessage()
        self.assertIn(f"operation={inflight.operation_id}", message)
        self.assertIn("stage=drive exception_families=ValueError", message)
        self.assertNotIn("private", message)

    def test_missing_selection_record_is_diagnosed_even_when_logging_fails(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        with (
            patch.object(
                type(owner._database_sessions), "readonly", side_effect=OSError("private home")
            ),
            self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured,
        ):
            result = owner.run_once()
        self.assertEqual(result.state, State.RETRY)
        self.assertIsNone(result.job_id)
        self.assertIn("job=None operation=None stage=select", captured.output[0])
        self.assertNotIn("private", captured.output[0])
        with (
            patch.object(
                type(owner._database_sessions), "readonly", side_effect=OSError("private home")
            ),
            patch.object(diagnostics._LOGGER, "warning", side_effect=OSError("sink failed")),
        ):
            self.assertEqual(owner.run_once(), result)

    def test_receipt_settlement_failure_reports_diagnostic_and_recovers_exact_receipt(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        original = self._create(metadata(1), target=1)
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
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        original = self._create(metadata(1), target=1)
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

    def test_receipt_lookup_failure_preserves_exact_operation_when_logger_fails(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        original = self._create(metadata(1), target=1)
        owner.fail_next_settlement = True
        self.assertEqual(owner.run_once().state, State.RETRY)
        operation = self._record(original.job_id).inflight_operation
        owner.fail_next_recover = True
        with self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured:
            result = owner.run_once()
        self.assertEqual(result.reason_code, "relevance.maintenance.receipt_recovery_unavailable")
        self.assertIn(
            f"operation={operation.operation_id} stage=recover_receipt", captured.output[0]
        )
        owner.fail_next_recover = True
        with patch.object(diagnostics._LOGGER, "warning", side_effect=OSError("sink failed")):
            self.assertEqual(owner.run_once().reason_code, result.reason_code)
        self.assertEqual(self._record(original.job_id).inflight_operation, operation)
        self.assertEqual(owner.run_once().state, State.RECOVERED)
        self.assertEqual(
            [item["phase"] for item in owner.requests], ["execute"] + ["recover_receipt"] * 3
        )

    def test_maintenance_diagnostics_follow_cause_without_leaking_plugin_type_or_paths(self):
        namespace = {}
        exec(
            compile(
                "def fail():\n    raise ValueError('private request and credential')\n",
                diagnostics._CORE_PREFIX + "app/services/relevance/example.py",
                "exec",
            ),
            namespace,
        )
        private_exception = type("private_account_error", (Exception,), {})
        try:
            try:
                namespace["fail"]()
            except ValueError as cause:
                raise private_exception("private response") from cause
        except Exception as error:
            with self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured:
                diagnostics.report_maintenance_failure(None, error, stage="drive")
        message = captured.records[0].getMessage()
        self.assertIn("exception_families=Exception,ValueError", message)
        self.assertIn("host_sites=unavailable", message)
        self.assertNotIn("private", message)
        self.assertNotIn(diagnostics._CORE_PREFIX, message)
        self.assertIsNone(captured.records[0].exc_info)
        with patch.object(diagnostics._LOGGER, "warning") as warning:
            diagnostics.report_maintenance_failure(None, ValueError(), stage="private stage")
            warning.assert_not_called()
        with self.assertLogs(diagnostics._LOGGER, level="WARNING") as captured:
            diagnostics.report_maintenance_failure(
                SimpleNamespace(job_id="job", inflight_operation=None),
                private_exception(),
                stage="drive",
            )
        self.assertIn("host_sites=unavailable", captured.output[0])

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
        failure = commands.read_active_failure(
            problem_key(record), storage_provider=sqlite_storage_provider(self.home)
        )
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
        failure = commands.read_active_failure(
            problem_key(original), storage_provider=sqlite_storage_provider(self.home)
        )
        self.assertEqual(failure.outcome, "outcome_unknown")
        owner.abort_on_recovery = True
        self.assertEqual(owner.run_once().state, State.INVALIDATED)
        aborted = self._record(original.job_id)
        self.assertEqual(aborted.terminal_provider_outcome, "not_committed")
        self.assertIsNotNone(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )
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
        failure = commands.read_active_failure(
            problem_key(aborted), storage_provider=sqlite_storage_provider(self.home)
        )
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
        failure = commands.read_active_failure(
            problem_key(aborted), storage_provider=sqlite_storage_provider(self.home)
        )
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
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        original = self._create(metadata(1), target=1)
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
        failure = commands.read_active_failure(
            problem_key(prior), storage_provider=sqlite_storage_provider(self.home)
        )
        self.assertEqual(failure.outcome, "outcome_unknown")
        return owner, prior, failure

    def test_current_promotion_resolves_settled_job_that_fell_behind(self):
        owner, prior, failure = self._finalize_while_source_grows()
        self._promote(owner, 2, target=2)
        self.assertIsNone(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )
        self.assertEqual(self._record(prior.job_id), prior)

    def test_startup_resolves_settled_job_that_fell_behind_without_replaying_work(self):
        owner, prior, failure = self._finalize_while_source_grows()
        with patch.object(relevance, "_resolve_promotion"):
            self._promote(owner, 2, target=2)
        restarted = fixtures._MaintenanceHarness(home=self.home, current_revision=2)
        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))
        self.assertEqual(restarted.requests, [])
        self.assertIsNone(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )
        self.assertEqual(self._record(prior.job_id), prior)

    def test_proved_abort_and_current_successor_resolve_original_incident(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        aborted, original = self._abort(owner, 1)
        self._promote(owner, 2)
        self.assertEqual(self._record(original.job_id), aborted)
        self.assertIsNone(
            commands.read_active_failure(
                problem_key(aborted), storage_provider=sqlite_storage_provider(self.home)
            )
        )

    def test_current_promotion_resolves_abort_finalized_and_previously_promoted_attempts(self):
        owner, originals, _, promoted, failure = self._retained_mixed_settlements()
        self.assertEqual(originals[0].terminal_provider_outcome, "not_committed")
        self.assertIsNone(originals[1].promotion)
        self.assertIsNotNone(originals[2].promotion.promoted_at)
        with SQLiteDatabaseSessionFactory(database_path(self.home)).readonly() as connection:
            before = SQLiteOperationalFailureStore(connection).history(failure.failure_id)

        self._report_promotion(owner, promoted, failure)

        self.assertIsNone(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )
        self.assertEqual(tuple(self._record(item.job_id) for item in originals), originals)
        with SQLiteDatabaseSessionFactory(database_path(self.home)).readonly() as connection:
            after = SQLiteOperationalFailureStore(connection).history(failure.failure_id)
        self.assertEqual(after[:-1], before)
        self.assertEqual(after[-1].event_type, "core.operational_failure.resolved")

    def test_startup_repairs_missed_resolution_after_exact_receipt_recovery_and_promotion(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        original, _ = self._recover_and_finalize(owner, 1)
        with patch.object(relevance, "_resolve_promotion"):
            self.assertEqual(owner.run_once().state, State.PROMOTION_RESERVED)
            self.assertEqual(owner.run_once().state, State.PROMOTED)
        promoted = self._record(original.job_id)
        failure = commands.read_active_failure(
            problem_key(original), storage_provider=sqlite_storage_provider(self.home)
        )
        restarted = fixtures._MaintenanceHarness(home=self.home, current_revision=1)

        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))

        self.assertIsNone(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )
        self.assertEqual(restarted.requests, [])
        self.assertEqual(self._record(promoted.job_id), promoted)

    def test_startup_repairs_missed_resolution_after_mixed_historical_settlements(self):
        _, originals, _, promoted, failure = self._retained_mixed_settlements()
        restarted = fixtures._MaintenanceHarness(home=self.home, current_revision=1)

        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))

        self.assertIsNone(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )
        self.assertEqual(restarted.requests, [])
        self.assertEqual(tuple(self._record(item.job_id) for item in originals), originals)
        self.assertEqual(self._record(promoted.job_id), promoted)

    def test_historical_finalization_requires_complete_exact_settlement_proof(self):
        owner, originals, unresolved, promoted, failure = self._retained_mixed_settlements()
        finalized = originals[1]
        partial = replace(
            finalized,
            checkpoint=replace(
                finalized.checkpoint,
                coverage=Coverage.PARTIAL,
            ),
        )
        no_receipt = replace(
            finalized,
            checkpoint=replace(
                finalized.checkpoint,
                settled_operation_id=None,
                settled_operation_kind=None,
                provider_receipt_digest=None,
            ),
        )
        foreign = self._create(metadata(1, source_plugin_id="another.source"), target=1)
        self.assertEqual(owner.run_once().state, State.APPLIED)
        self.assertEqual(owner.run_once().state, State.FINALIZED)
        owner._drifted = True
        self.assertEqual(owner.run_once().state, State.INVALIDATED)
        owner._drifted = False
        foreign = self._record(foreign.job_id)
        read = ProjectionStore.get
        for name, unproved in (
            ("missing", None),
            ("inflight", unresolved),
            ("partial", partial),
            ("absent_receipt", no_receipt),
            ("wrong_scope", foreign),
        ):
            with (
                self.subTest(proof=name),
                patch.object(
                    ProjectionStore,
                    "get",
                    autospec=True,
                    side_effect=(
                        lambda connection, job_id, unproved=unproved: (
                            unproved if job_id == finalized.job_id else read(connection, job_id)
                        )
                    ),
                ),
            ):
                self._report_promotion(owner, promoted, failure)
            self.assertEqual(
                commands.read_active_failure(
                    failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
                ),
                failure,
            )
        self._report_promotion(owner, promoted, failure)
        self.assertIsNone(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )

    def test_historical_receipt_is_rechecked_inside_resolution_transaction(self):
        owner, originals, unresolved, promoted, failure = self._retained_mixed_settlements()
        read, resolve = ProjectionStore.get, relevance._resolve_promotion
        checked = []

        def unproved_in_writer(store, job_id):
            if job_id == originals[1].job_id:
                self.assertTrue(store._connection.in_transaction)
                checked.append(job_id)
                return unresolved
            return read(store, job_id)

        def resolve_with_missing_proof(*args):
            with patch.object(
                ProjectionStore, "get", autospec=True, side_effect=unproved_in_writer
            ):
                return resolve(*args)

        with patch.object(relevance, "_resolve_promotion", resolve_with_missing_proof):
            self._report_promotion(owner, promoted, failure)
        self.assertEqual(checked, [originals[1].job_id])
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ),
            failure,
        )

    def test_historical_receipt_resolution_cannot_clear_a_newer_observation(self):
        owner, _, _, promoted, failure = self._retained_mixed_settlements()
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
            self._report_promotion(owner, promoted, failure)
        self.assertEqual(len(newer), 1)
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ),
            newer[0],
        )

    def test_startup_repairs_retained_incident_without_dispatch_and_preserves_history(self):
        _, aborted, _, promoted, failure = self._retained_incident()
        restarted = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))
        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))
        self.assertEqual(restarted.requests, [])
        self.assertEqual(self._record(aborted.job_id), aborted)
        self.assertEqual(self._record(promoted.job_id), promoted)
        self.assertIsNone(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )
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
        self.assertIsNone(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )
        with SQLiteDatabaseSessionFactory(database_path(self.home)).readonly() as connection:
            history = SQLiteOperationalFailureStore(connection).history(failure.failure_id)
        self.assertEqual(history[0].payload["observation"]["outcome"], "outcome_unknown")
        self.assertEqual(history[-1].event_type, "core.operational_failure.resolved")
        self.assertEqual(len(history), 3)

    def test_startup_release_change_cannot_resolve_different_privacy_scope(self):
        _, aborted, _, promoted, failure = self._retained_incident(
            runtime_character="6", privacy_character="7"
        )
        self.assertNotEqual(problem_key(aborted), problem_key(promoted))
        restarted = fixtures._MaintenanceHarness(home=self.home, current_revision=1)

        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))

        self.assertEqual(restarted.requests, [])
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ),
            failure,
        )

    def test_startup_release_change_cannot_resolve_unsettled_historical_effect(self):
        _, aborted, unresolved, _, failure = self._retained_incident(runtime_character="6")
        restarted = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        read = ProjectionStore.get
        with patch.object(
            ProjectionStore,
            "get",
            autospec=True,
            side_effect=lambda store, job_id: (
                unresolved if job_id == aborted.job_id else read(store, job_id)
            ),
        ):
            self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))

        self.assertEqual(restarted.requests, [])
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ),
            failure,
        )

    def test_successor_does_not_resolve_a_missing_or_unsettled_original_proof(self):
        owner, aborted, unresolved, promoted, failure = self._retained_incident()
        read = ProjectionStore.get
        for unproved in (None, unresolved):
            with (
                self.subTest(unproved=unproved is None),
                patch.object(
                    ProjectionStore,
                    "get",
                    autospec=True,
                    side_effect=lambda connection, job_id, unproved=unproved: (
                        unproved if job_id == aborted.job_id else read(connection, job_id)
                    ),
                ),
            ):
                self._report_promotion(owner, promoted, failure)
            self.assertEqual(
                commands.read_active_failure(
                    failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
                ),
                failure,
            )

    def test_abort_proof_is_rechecked_inside_resolution_transaction(self):
        owner, aborted, _, promoted, failure = self._retained_incident()
        read, resolve = ProjectionStore.get, relevance._resolve_promotion
        checked = []

        def unproved_in_writer(store, job_id):
            if job_id == aborted.job_id:
                self.assertTrue(store._connection.in_transaction)
                checked.append(job_id)
                return None
            return read(store, job_id)

        def resolve_with_missing_proof(*args):
            with patch.object(
                ProjectionStore, "get", autospec=True, side_effect=unproved_in_writer
            ):
                return resolve(*args)

        with patch.object(relevance, "_resolve_promotion", resolve_with_missing_proof):
            self._report_promotion(owner, promoted, failure)
        self.assertEqual(checked, [aborted.job_id])
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ),
            failure,
        )

    def test_every_historic_unknown_job_needs_proof_after_observation_changes(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        first, first_unresolved = self._abort(owner, 1)
        second, _ = self._abort(owner, 2)
        with patch.object(relevance, "_resolve_promotion"):
            promoted = self._promote(owner, 3)
        failure = commands.read_active_failure(
            problem_key(second), storage_provider=sqlite_storage_provider(self.home)
        )
        self.assertEqual([item.target_id for item in failure.evidence], [second.job_id])
        read = ProjectionStore.get
        with patch.object(
            ProjectionStore,
            "get",
            autospec=True,
            side_effect=lambda connection, job_id: (
                first_unresolved if job_id == first.job_id else read(connection, job_id)
            ),
        ):
            self._report_promotion(owner, promoted, failure)
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ),
            failure,
        )
        self._report_promotion(owner, promoted, failure)
        self.assertIsNone(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )

    def test_startup_requires_current_source_and_authority(self):
        owner, _, _, _, failure = self._retained_incident()
        self.source_revision = owner.current_revision = 2
        self.assertTrue(relevance.reconcile_existing_indexing_failures(owner))
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ),
            failure,
        )
        self.source_revision = owner.current_revision = 1
        with patch.object(
            owner,
            "_require_authorization",
            side_effect=RelevanceHostProjectionMaintenanceUnavailable,
        ):
            self.assertTrue(relevance.reconcile_existing_indexing_failures(owner))
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ),
            failure,
        )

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
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ),
            failure,
        )
        return owner, original, promoted, failure

    def test_startup_repairs_missed_known_failure_resolution_without_dispatch(self):
        _, original, promoted, failure = self._retained_known_failure()
        self.assertEqual(original.job_id, promoted.job_id)
        restarted = fixtures._MaintenanceHarness(home=self.home, current_revision=1)

        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))
        self.assertTrue(relevance.reconcile_existing_indexing_failures(restarted))

        self.assertIsNone(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )
        self.assertEqual(restarted.requests, [])
        self.assertEqual(self._record(promoted.job_id), promoted)
        with SQLiteDatabaseSessionFactory(database_path(self.home)).readonly() as connection:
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

        self.assertIsNone(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )
        self.assertEqual(restarted.requests, [])
        self.assertEqual(self._record(original.job_id), invalidated)
        self.assertEqual(self._record(promoted.job_id), promoted)

    def test_known_failure_startup_repair_keeps_current_source_and_authority_fences(self):
        owner, _, _, failure = self._retained_known_failure()
        self.source_revision = owner.current_revision = 2
        self.assertTrue(relevance.reconcile_existing_indexing_failures(owner))
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ),
            failure,
        )
        self.source_revision = owner.current_revision = 1
        with patch.object(
            owner,
            "_require_authorization",
            side_effect=RelevanceHostProjectionMaintenanceUnavailable,
        ):
            self.assertTrue(relevance.reconcile_existing_indexing_failures(owner))
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ),
            failure,
        )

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
                    storage_provider=sqlite_storage_provider(self.home),
                )
            )
            return result

        with patch.object(owner, "current_promotion_is_complete", side_effect=observe_after_proof):
            self.assertTrue(relevance.reconcile_existing_indexing_failures(owner))

        self.assertEqual(len(newer), 1)
        self.assertGreater(newer[0].revision, failure.revision)
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ),
            newer[0],
        )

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

        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ),
            failure,
        )
