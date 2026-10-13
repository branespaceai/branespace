"""Selected worker failures, startup reconciliation and completion notices."""

import unittest
from contextlib import nullcontext
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.notifications import completions
from branespace.app.services.operational_failures import commands
from branespace.app.services.operational_failures.relevance import (
    problem_key,
    reconcile_existing_indexing_failures,
)
from tests.integration.relevance.runtime import test_selected_worker as worker
from tests.integration.relevance.runtime.test_selected_worker import SelectedWorkerContract
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


class SelectedWorkerReportingContract:
    arrange = SelectedWorkerContract.arrange
    message = SelectedWorkerContract.message
    prepare = SelectedWorkerContract.prepare
    route = SelectedWorkerContract.route
    authorize = SelectedWorkerContract.authorize
    start = SelectedWorkerContract.start
    finish = SelectedWorkerContract.finish

    def restart(self, service):
        return worker.RelevanceHostProjectionMaintenanceService(
            app_home=self.home,
            plugin_source_roots=(self.catalog,),
            mounted_runtime=self.mounted,
            resolve_embedding_preplan=service._planner._resolve_embedding_preplan,
            complete_provider_plan=service._planner._complete_provider_plan,
        )

    def foreign_history(self):
        return replace(self.history, identity=replace(self.history.identity, store_id=str(uuid4())))

    def lose_response(self, service, *, suppress_report=False):
        invoke = service._invoke_worker

        def lose(**values):
            invoke(**values)
            raise RuntimeError("synthetic lost response")

        with (
            patch.object(service, "_invoke_worker", side_effect=lose),
            patch(
                "branespace.app.services.operational_failures.relevance.report_maintenance_attempt"
            )
            if suppress_report
            else nullcontext(),
        ):
            attempt = service.run_once()
        self.assertEqual(attempt.reason_code, "relevance.maintenance.provider_outcome_unresolved")
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.relevance_projections.get(attempt.job_id)

    def failure(self, record):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.operational_failures.get_active(problem_key(record))

    def test_lost_response_is_reported_and_exact_receipt_recovery_resolves_it(self):
        service, authorization = self.start()
        record = self.lose_response(service)
        failure = self.failure(record)
        self.assertIsNotNone(failure)
        self.assertEqual(failure.outcome, "outcome_unknown")
        self.assertEqual(str(service.run_once().state), "recovered")
        self.assertIsNotNone(self.failure(record))
        self.finish(service, authorization)
        self.assertIsNone(self.failure(record))
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.operational_failures.history(failure.failure_id)
        self.assertTrue(any(event.event_type.endswith("resolved") for event in history))

    def test_startup_observes_unreported_inflight_operation_without_replaying_it(self):
        service, _authorization = self.start()
        record = self.lose_response(service, suppress_report=True)
        self.assertIsNone(self.failure(record))
        calls = self.call_log.read_text()
        self.assertTrue(reconcile_existing_indexing_failures(self.restart(service)))
        failure = self.failure(record)
        self.assertIsNotNone(failure)
        self.assertEqual(failure.outcome, "outcome_unknown")
        self.assertEqual(self.call_log.read_text(), calls)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(record.job_id), record)

    def test_promoted_job_publishes_once_and_rejects_foreign_history(self):
        service, authorization = self.start()
        with patch.object(completions, "publish_core_notification"):
            self.finish(service, authorization)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            record = session.relevance_projections.get_promoted_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
        completions.publish_index_completion(
            record.job_id,
            storage_provider=self.storage,
            expected_history=self.foreign_history(),
        )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.notifications.list_page().items, ())
        for _ in range(2):
            completions.publish_index_completion(
                record.job_id,
                storage_provider=self.storage,
                expected_history=self.history,
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            notices = session.notifications.list_page().items
        matched = [notice for notice in notices if notice.source_id == "relevance.host_local.index"]
        self.assertEqual(len(matched), 1)

    def test_startup_resolves_missed_promotion_report_without_dispatch(self):
        service, authorization = self.start()
        record = self.lose_response(service)
        with patch("branespace.app.services.operational_failures.relevance._resolve_promotion"):
            self.finish(service, authorization)
        self.assertIsNotNone(self.failure(record))
        calls = self.call_log.read_text()
        restarted = self.restart(service)
        with patch.object(
            restarted, "_invoke_worker", side_effect=AssertionError("observation only")
        ):
            self.assertTrue(reconcile_existing_indexing_failures(restarted))
        self.assertIsNone(self.failure(record))
        self.assertEqual(self.call_log.read_text(), calls)

    def test_new_source_commit_between_proof_and_resolution_keeps_incident(self):
        service, authorization = self.start()
        record = self.lose_response(service)
        prove = service.current_promotion_is_complete
        interventions = []

        def advance_source(current):
            result = prove(current)
            self.assertTrue(result)
            self.message(self.focus, text="Synthetic newer message before resolution")
            interventions.append(True)
            return result

        with patch.object(service, "current_promotion_is_complete", advance_source):
            self.finish(service, authorization)
        self.assertEqual(interventions, [True])
        self.assertIsNotNone(self.failure(record))
        self.assertTrue(reconcile_existing_indexing_failures(service))
        self.assertIsNotNone(self.failure(record))
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_new_observation_between_proof_and_resolution_is_not_cleared(self):
        service, authorization = self.start()
        record = self.lose_response(service)
        prove = service.current_promotion_is_complete
        observations = []

        def newer_observation(current):
            result = prove(current)
            self.assertTrue(result)
            failure = self.failure(record)
            observations.append(
                commands.record_observation(
                    self.home,
                    replace(
                        failure.observation,
                        evidence=(replace(failure.evidence[0], revision="newer"),),
                    ),
                    storage_provider=self.storage,
                    expected_history=self.history,
                )
            )
            return result

        with patch.object(service, "current_promotion_is_complete", newer_observation):
            self.finish(service, authorization)
        self.assertEqual(len(observations), 1)
        self.assertIsNotNone(observations[0])
        self.assertEqual(self.failure(record), observations[0])

    def test_foreign_history_cannot_publish_startup_observations(self):
        service, _authorization = self.start()
        record = self.lose_response(service, suppress_report=True)
        with patch.object(service._storage, "_history", self.foreign_history()):
            self.assertFalse(reconcile_existing_indexing_failures(service))
        self.assertIsNone(self.failure(record))
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_uncertain_model_effect_remains_frozen_across_startup(self):
        service, _authorization = self.start()
        invoke = worker.worker_protocol._invoke_presealed_model_embedding

        def lose_model_response(**values):
            invoke(**values)
            raise RuntimeError("Synthetic lost model response")

        with patch.object(
            worker.worker_protocol, "_invoke_presealed_model_embedding", lose_model_response
        ):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "retry")
        self.assertEqual(str(service.run_once().state), "outcome_unknown")
        record = service.read_recovery_record(attempt.job_id)
        self.assertEqual(str(record.lifecycle_state), "outcome_unknown")
        self.assertEqual(self.failure(record).outcome, "outcome_unknown")
        restarted = self.restart(service)
        with patch.object(restarted, "_invoke_worker", side_effect=AssertionError("frozen work")):
            self.assertTrue(reconcile_existing_indexing_failures(restarted))
            self.assertEqual(str(restarted.run_once().state), "idle")
        self.assertEqual(self.failure(record).outcome, "outcome_unknown")
        self.assertEqual(restarted.read_recovery_record(record.job_id), record)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])


class SQLiteSelectedWorkerReportingTests(SelectedWorkerReportingContract, unittest.TestCase):
    def setUp(self):
        worker.SQLiteSelectedWorkerTests.setUp(self)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()


class PostgreSQLSelectedWorkerReportingTests(
    SelectedWorkerReportingContract, PostgreSQLRestoreFixture
):
    def setUp(self):
        # Keep the native fixture's cooperative super() chain in this concrete class.
        super().setUp()
        import tempfile
        from pathlib import Path

        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
