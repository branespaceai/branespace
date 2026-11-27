"""Matching admitted indexing receipts with failure reports, including after restart."""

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
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy
from tests.integration.relevance.runtime import test_selected_worker as worker


class WorkerReceiptRecoveryContract:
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

    def test_busy_verification_of_returned_receipt_waits_without_repeating_the_embedding(self):
        service, authorization = self.start()
        check = service._worker_invoker._require_operation_current
        checked = []

        def busy_after_receipt(**values):
            if not values["require_exact_target"] and "require_material_authority" not in values:
                checked.append(values["operation"].operation_id)
                busy = TransactionAdmissionBusy("receipt check waiting for storage")
                with (
                    patch.object(type(self.storage), "phase_session") as general_read,
                    patch.object(
                        type(self.storage), "projection_operation_session"
                    ) as operation_read,
                ):
                    general_read.return_value.__enter__.side_effect = busy
                    operation_read.return_value.__enter__.side_effect = busy
                    return check(**values)
            return check(**values)

        with patch.object(
            service._worker_invoker, "_require_operation_current", busy_after_receipt
        ):
            for _ in range(2):
                waiting = service.run_once()
                self.assertEqual(waiting.reason_code, "relevance.maintenance.database_busy")
                self.assertFalse(waiting.more_work)
                record = service.read_recovery_record(waiting.job_id)
                self.assertIsNotNone(record.inflight_operation)
                self.assertIsNone(record.checkpoint.provider_receipt_digest)
                self.assertIsNone(self.failure(record))

        self.assertEqual(checked, [record.inflight_operation.operation_id] * 2)
        self.assertEqual(str(service.run_once().state), "recovered")
        self.finish(service, authorization, calls=1)

    def test_incremental_receipt_waits_for_a_connection_to_recheck_the_provider_plan(self):
        from branespace.data_layer.common.transactions.connections import ConnectionOwner

        service, authorization = self.start()
        self.finish(service, authorization)
        self.message(self.focus, text="Another message to index")
        self.assertEqual(service.reconcile().created, 1)
        self.assertEqual(str(service.run_once().state), "seeded")
        check = service._worker_invoker._require_operation_current
        complete_plan = service._planner._complete_provider_plan

        def busy_plan(**coordinates):
            with patch.object(ConnectionOwner, "_reserve", side_effect=TransactionAdmissionBusy()):
                return complete_plan(**coordinates)

        def recheck_after_receipt(**values):
            if not values["require_exact_target"] and "require_material_authority" not in values:
                # A plan without a reusable observation must reread the selected store.
                with (
                    patch.object(service._planner, "_revalidate_provider_plan", None),
                    patch.object(service._planner, "_complete_provider_plan", busy_plan),
                ):
                    return check(**values)
            return check(**values)

        with patch.object(
            service._worker_invoker, "_require_operation_current", recheck_after_receipt
        ):
            waiting = service.run_once()
        self.assertEqual(waiting.reason_code, "relevance.maintenance.database_busy")
        self.assertIsNone(self.failure(service.read_recovery_record(waiting.job_id)))
        self.assertEqual(str(service.run_once().state), "recovered")
        self.finish(service, authorization, calls=2)

    def test_busy_provider_without_returned_receipt_reports_unknown_outcome(self):
        service, authorization = self.start()
        invoke = service._invoke_worker

        def lose_receipt(**values):
            invoke(**values)
            raise TransactionAdmissionBusy("provider did not return its receipt")

        with patch.object(service, "_invoke_worker", lose_receipt):
            attempt = service.run_once()
        self.assertEqual(attempt.reason_code, "relevance.maintenance.provider_outcome_unresolved")
        record = service.read_recovery_record(attempt.job_id)
        self.assertEqual(self.failure(record).outcome, "outcome_unknown")
        self.assertEqual(str(service.run_once().state), "recovered")
        self.finish(service, authorization, calls=1)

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

    def test_promoted_job_stays_quiet_and_preserves_its_owner_evidence(self):
        service, authorization = self.start()
        with patch.object(
            completions,
            "notification_storage",
            side_effect=AssertionError("routine indexing must not open the inbox"),
        ) as inbox:
            self.finish(service, authorization)
        inbox.assert_not_called()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            record = session.relevance_projections.get_promoted_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
            self.assertIsNotNone(record.promotion.promoted_at)
            self.assertEqual(session.runtime.get_job(record.job_id).state, JobState.COMPLETED)
            self.assertEqual(session.notifications.list_page().items, ())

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
