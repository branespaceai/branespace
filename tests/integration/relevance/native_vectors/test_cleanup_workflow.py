"""Selected storage cleanup through the operator owner, without model execution."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.operational_status.composition import AppOperationalEndpoint
from branespace.app.services.operational_failures import native_cleanup
from branespace.app.services.operational_failures import relevance as indexing
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceUnavailable,
)
from branespace.app.services.relevance.maintenance.service import (
    RelevanceHostProjectionMaintenanceService,
)
from branespace.app.services.relevance.persistence.projections import RelevanceProjectionStorage
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable
from tests.integration.relevance.native_vectors.postgresql_fixture import (
    NativePostgreSQLVectorFixture,
)
from tests.integration.relevance.native_vectors.test_cleanup import NativeCleanupContract
from tests.integration.relevance.storage.fixture import IsolatedOracleVectorFixture
from tests.integration.relevance.storage.native_oracle_fixture import NativeOracleVectorFixture
from tests.integration.substrate.operational.test_http_operational import (
    AUTHORIZATION,
    STATUS,
    _client,
)
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED


class NativeCleanupWorkflowContract:
    retired_native = NativeCleanupContract.retired_native
    drop_fault = NativeCleanupContract.drop_fault

    def maintenance_owner(self):
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )

        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        owner = RelevanceHostProjectionMaintenanceService.__new__(
            RelevanceHostProjectionMaintenanceService
        )
        owner._app_home = self.home
        owner._storage = RelevanceProjectionStorage(self.home, storage_provider=self.provider)
        owner._native_vector_layouts = self.provisioner
        return owner

    def endpoint(self, owner):
        return AppOperationalEndpoint(
            app_home=self.home,
            storage_provider=self.provider,
            expected_history=owner._storage.history,
            maintenance_service=owner,
        )

    def failure(self, owner):
        with owner.recovery_snapshot() as storage:
            _, _, store = storage.operational_failure_services()
            failures = store.list_active()
        self.assertEqual(len(failures), 1)
        return failures[0]

    def test_http_cleanup_after_interruption_and_read_only_status(self):
        _, _, frozen, _, _ = self.retired_native()
        owner = self.maintenance_owner()
        with self.drop_fault(refuse=True):
            self.assertTrue(native_cleanup.reconcile_native_cleanup(owner))
        endpoint = self.endpoint(owner)
        with (
            _client(endpoint) as client,
            self.drop_fault(refuse=True),
            patch.object(
                self.provisioner,
                "inspect_message_retirement",
                side_effect=AssertionError("status invoked adapter"),
            ),
        ):
            first = client.get(STATUS, headers=AUTHORIZATION)
            self.assertEqual(first.status_code, 200, first.text)
            failure = first.json()["failures"][0]
            self.assertEqual(failure["title"], "Unused index cleanup needs attention")
            self.assertTrue(failure["actions"][0]["available"])
            self.assertEqual(failure["actions"][0]["id"], "clean_unused_index")
            self.assertEqual(client.get(STATUS, headers=AUTHORIZATION).status_code, 200)
        command = dict(
            action_id="clean_unused_index",
            expected_revision=failure["revision"],
            request_id=str(uuid4()),
        )
        path = "/api/v1/operational-failures/" + failure["id"] + "/actions"
        with _client(endpoint) as client:
            denied = client.post(path, json=command)
            self.assertEqual(denied.status_code, 401)
            stale = client.post(
                path,
                headers=AUTHORIZATION,
                json={**command, "expected_revision": failure["revision"] + 1},
            )
            self.assertEqual(stale.status_code, 409, stale.text)
            result = client.post(path, headers=AUTHORIZATION, json=command)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertTrue(result.json()["resolved"], result.text)
            with self.drop_fault(refuse=True):
                duplicate = client.post(path, headers=AUTHORIZATION, json=command)
                self.assertTrue(duplicate.json()["resolved"], duplicate.text)
            self.assertEqual(client.get(STATUS, headers=AUTHORIZATION).json()["mode"], "normal")
        self.assertEqual(owner.read_recovery_record(frozen.job_id), frozen)

    def test_rebuild_remains_successful_when_cleanup_loses_reply(self):
        request, retirement, frozen, event, _ = self.retired_native()
        owner = self.maintenance_owner()
        action = indexing._recovery_action(frozen, unknown=True, rebuild=True)
        failure = SimpleNamespace(problem_key=indexing.problem_key(frozen))
        with (
            patch.object(indexing, "preflight_indexing_action", return_value=frozen),
            patch(
                "branespace.app.services.relevance.maintenance.abandonment.abandon_frozen_index",
                return_value=event,
            ),
            self.drop_fault(after=True),
        ):
            status, resolved, _ = indexing.execute_indexing_action(owner, failure, action)
        self.assertEqual(status, "succeeded")
        self.assertTrue(resolved)
        cleanup = self.failure(owner)
        self.assertEqual(cleanup.operation, native_cleanup.OPERATION)
        self.assertEqual(cleanup.outcome, "outcome_unknown")
        self.assertEqual(cleanup.actions[0].action_id, "check_index_cleanup")
        with self.drop_fault(refuse=True):
            self.assertTrue(native_cleanup.reconcile_native_cleanup(owner))
        self.assertEqual(self.endpoint(owner).status()["mode"], "normal")
        self.assertIsNotNone(
            self.provisioner.inspect_message_retirement(retirement).completion_event_id
        )
        self.assertEqual(owner.read_recovery_record(request.job_id), frozen)

    def test_unexecuted_drop_intent_is_never_replayed_by_recovery(self):
        _, _, frozen, event, _ = self.retired_native()
        owner = self.maintenance_owner()
        with self.drop_fault():
            native_cleanup.cleanup_after_abandonment(owner, frozen, event)
        with self.drop_fault(refuse=True):
            self.assertTrue(native_cleanup.reconcile_native_cleanup(owner))
            failure = self.failure(owner)
            endpoint = self.endpoint(owner)
            outcome = endpoint.recover(
                failure_id=failure.failure_id,
                action_id="check_index_cleanup",
                expected_revision=failure.revision,
                request_id=str(uuid4()),
            )
        self.assertFalse(outcome["resolved"])
        self.assertEqual(self.failure(owner).outcome, "outcome_unknown")

    def test_startup_publishes_missed_cleanup_resolution(self):
        _, retirement, _, _, _ = self.retired_native()
        owner = self.maintenance_owner()
        self.assertTrue(native_cleanup.reconcile_native_cleanup(owner))
        captured = self.failure(owner)
        self.provisioner.retire_message_layout(retirement)
        self.assertEqual(self.provisioner.list_pending_message_retirements(), ())
        with self.drop_fault(refuse=True):
            self.assertTrue(native_cleanup.reconcile_native_cleanup(owner))
        with owner.recovery_snapshot() as storage:
            _, _, store = storage.operational_failure_services()
            self.assertFalse(store.get(captured.failure_id).active)

    def test_repeated_http_request_reconciles_lost_reply_without_another_drop(self):
        _, _, _, _, _ = self.retired_native()
        owner = self.maintenance_owner()
        self.assertTrue(native_cleanup.reconcile_native_cleanup(owner))
        failure = self.failure(owner)
        endpoint = self.endpoint(owner)
        command = dict(
            action_id="clean_unused_index",
            expected_revision=failure.revision,
            request_id=str(uuid4()),
        )
        path = "/api/v1/operational-failures/" + failure.failure_id + "/actions"
        with _client(endpoint) as client:
            with self.drop_fault(after=True):
                result = client.post(path, headers=AUTHORIZATION, json=command)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertFalse(result.json()["resolved"], result.text)
            with self.drop_fault(refuse=True):
                result = client.post(path, headers=AUTHORIZATION, json=command)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertTrue(result.json()["resolved"], result.text)

    def test_receipt_identity_and_late_resolution_are_fenced(self):
        _, retirement, _, _, _ = self.retired_native()
        owner = self.maintenance_owner()
        self.assertTrue(native_cleanup.reconcile_native_cleanup(owner))
        captured = self.failure(owner)
        action = captured.actions[0]
        receipt = self.provisioner.retire_message_layout(retirement)
        for bad in (
            replace(receipt, job_id=str(uuid4())),
            replace(receipt, request_digest="sha256:" + "e" * 64),
            replace(receipt, completion_event_id=str(uuid4())),
        ):
            with self.subTest(receipt=bad):
                with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable) as rejected:
                    native_cleanup._completion(owner, action, bad)
                self.assertIsInstance(rejected.exception.__cause__, NativeVectorLayoutUnavailable)
        evidence = native_cleanup._completion(owner, action, receipt)
        with owner.recovery_transaction() as (_, service, scope):
            newer = service.observe_failure(
                replace(
                    captured.observation,
                    evidence=(replace(captured.evidence[0], revision="newer-observation"),),
                ),
                scope=scope,
            )
        native_cleanup._resolve(owner, captured, action, evidence)
        self.assertEqual(self.failure(owner), newer)

    def test_inspection_and_reconciliation_cannot_start_cleanup(self):
        request, retirement, _, _, _ = self.retired_native()
        previous = self.steps(request)
        self.assertEqual(self.provisioner.list_pending_message_retirements(), (retirement,))
        with self.drop_fault(refuse=True):
            state = self.provisioner.inspect_message_retirement(retirement)
            self.assertTrue(state.object_present)
            self.assertIsNone(state.intent_event_id)
            with self.assertRaises(NativeVectorLayoutUnavailable):
                self.provisioner.retire_message_layout(retirement, reconcile_only=True)
        self.assertEqual(self.steps(request), previous)
        receipt = self.provisioner.retire_message_layout(retirement)
        state = self.provisioner.inspect_message_retirement(retirement)
        self.assertFalse(state.object_present)
        self.assertEqual(state.completion_event_id, receipt.completion_event_id)
        self.assertEqual(self.provisioner.list_pending_message_retirements(), ())


class PostgreSQLNativeCleanupWorkflowTests(
    NativeCleanupWorkflowContract, NativePostgreSQLVectorFixture, unittest.TestCase
):
    engine_module = "branespace.data_layer.postgresql"


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleNativeCleanupWorkflowTests(
    NativeCleanupWorkflowContract,
    NativeOracleVectorFixture,
    IsolatedOracleVectorFixture,
    unittest.TestCase,
):
    engine_module = "branespace.data_layer.oracle"
