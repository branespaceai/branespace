"""The maintenance worker repairs one local index without replaying its old effect."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.relevance.maintenance import abandonment as automatic
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from tests.integration.relevance.runtime import test_selected_worker as worker
from tests.integration.relevance.runtime import test_selected_worker_recovery as recovery
from tests.integration.relevance.runtime import test_selected_worker_reporting as reporting


class AutomaticIndexRecoveryTests(unittest.TestCase):
    setUp = reporting.SQLiteSelectedWorkerReportingTests.setUp
    arrange = recovery.SelectedWorkerRecoveryContract.arrange
    message = recovery.SelectedWorkerRecoveryContract.message
    prepare = recovery.SelectedWorkerRecoveryContract.prepare
    route = recovery.SelectedWorkerRecoveryContract.route
    authorize = recovery.SelectedWorkerRecoveryContract.authorize
    start = recovery.SelectedWorkerRecoveryContract.start
    finish = recovery.SelectedWorkerRecoveryContract.finish
    frozen = recovery.SelectedWorkerRecoveryContract.frozen
    failure = recovery.SelectedWorkerRecoveryContract.failure
    assert_retired = recovery.SelectedWorkerRecoveryContract.assert_retired
    revoke = worker.SelectedWorkerContract.revoke

    def restart(self, service):
        planner = service._planner
        return type(service)(
            app_home=self.home,
            plugin_source_roots=(self.catalog,),
            mounted_runtime=self.mounted,
            resolve_embedding_preplan=planner._resolve_embedding_preplan,
            complete_provider_plan=planner._complete_provider_plan,
            revalidate_provider_plan=planner._revalidate_provider_plan,
            provider_planning_scope=service._provider_planning_scope,
            projection_storage=service._storage,
            inspection_configuration=planner._inspection_configuration,
        )

    def schedule(self, service, record):
        service.reconcile()
        self.assertIn(record.job_id, service._automatic_recovery_jobs)

    def test_existing_worker_retires_once_and_admits_fresh_successor(self):
        service, authorization, record, failure = self.frozen()
        self.schedule(service, record)
        self.assertTrue(service.run_once_more_work())
        self.assert_retired(service, record, failure)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            event = session.relevance_projections.read_abandonment(record)
            self.assertIn("automatic_recovery_claim_id", event.payload)
            self.assertNotEqual(event.actor_id, "kernel.operational.operator")
            latest = session.relevance_projections.get_latest_for_source(
                source_plugin_id=record.authorization.payload["source_plugin_id"],
            )
            self.assertNotEqual(latest.job_id, record.job_id)
        self.finish(service, authorization, calls=2)

    def test_lost_retirement_response_reuses_receipt_without_second_entry(self):
        service, _authorization, record, failure = self.frozen()
        self.schedule(service, record)
        invoke = service._worker_invoker.invoke
        modes = []

        def lose_response(**values):
            modes.append(values["retirement_lookup"])
            invoke(**values)
            raise ConnectionError("synthetic lost retirement response")

        with patch.object(service._worker_invoker, "invoke", lose_response):
            self.assertFalse(automatic.recover_scheduled_frozen_index(service))
        service = self.restart(service)
        invoke = service._worker_invoker.invoke
        self.schedule(service, record)

        def recover(**values):
            modes.append(values["retirement_lookup"])
            return invoke(**values)

        with patch.object(service._worker_invoker, "invoke", recover):
            self.assertTrue(automatic.recover_scheduled_frozen_index(service))
        self.assertEqual(modes, [False, True])
        self.assert_retired(service, record, failure)

    def test_claimed_but_unentered_retirement_is_never_dispatched_after_restart(self):
        service, _authorization, record, _failure = self.frozen()
        self.schedule(service, record)
        with patch.object(service._worker_invoker, "invoke", side_effect=ConnectionError("lost")):
            self.assertFalse(automatic.recover_scheduled_frozen_index(service))
        service = self.restart(service)
        self.schedule(service, record)
        invoke = service._worker_invoker.invoke
        modes = []

        def inspect(**values):
            modes.append(values["retirement_lookup"])
            return invoke(**values)

        with patch.object(service._worker_invoker, "invoke", inspect):
            self.assertFalse(automatic.recover_scheduled_frozen_index(service))
        self.assertEqual(modes, [True])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.relevance_projections.read_abandonment(record))
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_current_maintenance_and_model_grants_are_checked_after_warm_plan(self):
        for grant in ("maintenance", "model"):
            with self.subTest(grant=grant):
                self.setUp()
                service, authorization, record, _failure = self.frozen()
                self.schedule(service, record)
                warm = automatic._AutomaticRetirementAuthority.warm

                def revoke_after_warm(guard, warm=warm, grant=grant, authorization=authorization):
                    warm(guard)
                    if grant == "maintenance":
                        self.revoke(authorization)
                        return
                    scope = authorization.embedding_preplan.document_embedding_child.authority_scope
                    with self.storage.session() as session, session.transaction() as transaction:
                        worker.ScopedPermissionGrantService(
                            grants=session.scoped_permissions,
                            events=session.events,
                            transactions=session,
                        ).revoke_in_current_transaction(
                            scope=transaction,
                            caller_plugin_id=authorization.sealed_route.provider.provider_plugin_id,
                            capability_name=MODEL_EMBED_CAPABILITY_NAME,
                            risk_class=MODEL_EMBED_REQUIRED_RISK_CLASS,
                            authority_scope_schema_id=scope.schema_id,
                            authority_scope_digest=scope.digest,
                            actor_id=None,
                        )

                with (
                    patch.object(
                        automatic._AutomaticRetirementAuthority, "warm", revoke_after_warm
                    ),
                    patch.object(service._worker_invoker, "invoke") as invoke,
                ):
                    self.assertFalse(automatic.recover_scheduled_frozen_index(service))
                    invoke.assert_not_called()

    def test_external_recipient_is_not_automatically_rebuilt(self):
        service, _authorization, record, _failure = self.frozen()
        self.schedule(service, record)
        external = SimpleNamespace(
            embedding_preplan=SimpleNamespace(
                document_embedding_child=SimpleNamespace(
                    binding=SimpleNamespace(
                        data_egress_class="external_network",
                    )
                ),
            ),
            source_coordinate=None,
        )
        with (
            patch.object(service._planner, "prepare_authorization_route", return_value=external),
            patch.object(service._worker_invoker, "invoke") as invoke,
        ):
            self.assertFalse(automatic.recover_scheduled_frozen_index(service))
            invoke.assert_not_called()

    def test_revocation_after_claim_blocks_retirement_entry(self):
        service, authorization, record, _failure = self.frozen()
        self.schedule(service, record)
        invoke = service._worker_invoker.invoke

        def revoke_before_entry(**values):
            self.revoke(authorization)
            return invoke(**values)

        with patch.object(service._worker_invoker, "invoke", revoke_before_entry):
            self.assertFalse(automatic.recover_scheduled_frozen_index(service))
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.relevance_generations.get_retirement(job_id=record.job_id))
            self.assertIsNone(session.relevance_projections.read_abandonment(record))

    def test_selected_retirement_writer_rechecks_revocation(self):
        from branespace.app.services.relevance.persistence.provider_state import (
            SelectedProjectionStateController,
        )

        service, authorization, record, _failure = self.frozen()
        self.schedule(service, record)
        transaction = SelectedProjectionStateController.with_transaction
        entered = []

        def revoke_before_writer(controller, callback):
            entered.append(True)
            self.revoke(authorization)
            return transaction(controller, callback)

        with patch.object(
            SelectedProjectionStateController, "with_transaction", revoke_before_writer
        ):
            self.assertFalse(automatic.recover_scheduled_frozen_index(service))
        self.assertTrue(entered)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.relevance_generations.get_retirement(job_id=record.job_id))

    def test_automatic_successor_inherits_promoted_base_and_keeps_unknown_apply(self):
        service, authorization = self.start()
        self.finish(service, authorization)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            base = session.relevance_projections.get_promoted_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
        self.message(self.focus, text="One later source update")
        self.assertEqual(service.reconcile().created, 1)
        invoke = worker.worker_protocol._invoke_presealed_model_embedding

        def lose_response(**values):
            invoke(**values)
            raise ConnectionError("synthetic lost incremental embedding response")

        with patch.object(
            worker.worker_protocol, "_invoke_presealed_model_embedding", lose_response
        ):
            for _ in range(8):
                attempt = service.run_once()
                if str(attempt.state) == "retry":
                    break
            else:
                self.fail("incremental model request was not reached")
        self.assertEqual(str(service.run_once().state), "outcome_unknown")
        frozen = service.read_recovery_record(attempt.job_id)
        self.assertEqual(frozen.base_generation.job_id, base.job_id)
        self.assertEqual(len(self.call_log.read_text().splitlines()), 2)
        self.schedule(service, frozen)
        self.assertTrue(service.run_once_more_work())
        self.assertEqual(len(self.call_log.read_text().splitlines()), 2)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            successor = session.relevance_projections.get_latest_for_source(
                source_plugin_id=frozen.authorization.payload["source_plugin_id"]
            )
            self.assertNotEqual(successor.job_id, frozen.job_id)
            self.assertEqual(successor.base_generation.job_id, base.job_id)
            self.assertEqual(session.relevance_projections.get(frozen.job_id), frozen)
        self.finish(service, authorization, calls=3)

    def test_no_frozen_hint_adds_no_automatic_reads(self):
        owner = SimpleNamespace(_automatic_recovery_jobs=())
        self.assertFalse(automatic.recover_scheduled_frozen_index(owner))

    def test_exhausted_source_allowance_skips_planning_on_next_wake(self):
        service, _authorization, record, _failure = self.frozen()
        self.schedule(service, record)
        self.assertTrue(service.run_once_more_work())
        invoke = worker.worker_protocol._invoke_presealed_model_embedding

        def lose_response(**values):
            invoke(**values)
            raise ConnectionError("synthetic successor response loss")

        with patch.object(
            worker.worker_protocol, "_invoke_presealed_model_embedding", lose_response
        ):
            self.assertEqual(str(service.run_once().state), "retry")
        self.assertEqual(str(service.run_once().state), "outcome_unknown")
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            successor = session.relevance_projections.get_latest_for_source(
                source_plugin_id=record.authorization.payload["source_plugin_id"]
            )
        self.schedule(service, successor)
        with patch.object(automatic._AutomaticRetirementAuthority, "warm") as warm:
            self.assertFalse(automatic.recover_scheduled_frozen_index(service))
            warm.assert_not_called()
        self.assertEqual(len(self.call_log.read_text().splitlines()), 2)

    def test_provider_settings_revision_change_after_claim_blocks_retirement(self):
        service, _authorization, record, _failure = self.frozen()
        self.schedule(service, record)
        invoke = service._worker_invoker.invoke
        changed = []

        def change_before_entry(**values):
            worker.replace_plugin_settings(
                home=self.home,
                plugin_source_roots=(self.catalog,),
                plugin_id=worker.VECTOR,
                settings=self.settings.settings,
                expected_revision=self.settings.revision,
                command_origin="local.cli",
                storage_provider=self.storage,
            )
            changed.append(True)
            return invoke(**values)

        with patch.object(service._worker_invoker, "invoke", change_before_entry):
            self.assertFalse(automatic.recover_scheduled_frozen_index(service))
        self.assertEqual(changed, [True])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.relevance_generations.get_retirement(job_id=record.job_id))
            self.assertIsNone(session.relevance_projections.read_abandonment(record))
            self.assertEqual(session.relevance_projections.get(record.job_id), record)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_operator_request_after_automatic_claim_blocks_competing_retirement(self):
        from uuid import uuid4

        from branespace.app.services.operational_failures import commands

        service, _authorization, record, failure = self.frozen()
        self.schedule(service, record)
        invoke = service._worker_invoker.invoke
        request_id = str(uuid4())
        requested = []

        def operator_before_entry(**values):
            with self.storage.session() as session:
                operational, transactions, _ = commands.service_for_session(
                    session,
                    expected_history=self.history,
                )
                with transactions.transaction() as scope:
                    operational.request_recovery(
                        failure_id=failure.failure_id,
                        action_id="rebuild_index",
                        expected_revision=failure.revision,
                        request_id=request_id,
                        operation_id=record.job_id,
                        scope=scope,
                    )
            requested.append(True)
            return invoke(**values)

        with patch.object(service._worker_invoker, "invoke", operator_before_entry):
            self.assertFalse(automatic.recover_scheduled_frozen_index(service))
        self.assertEqual(requested, [True])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.relevance_generations.get_retirement(job_id=record.job_id))
            self.assertIsNone(session.relevance_projections.read_abandonment(record))
            current = session.operational_failures.get(failure.failure_id)
            self.assertTrue(current.active)
            self.assertEqual(current.last_request.request_id, request_id)
            self.assertEqual(current.last_request.status, "pending")
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
