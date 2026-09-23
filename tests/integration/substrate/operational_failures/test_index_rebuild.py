"""Explicit frozen-index retirement, canonical history, and restart reconciliation."""

import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.operational_failures import commands
from branespace.app.services.operational_failures.recovery import OperationalRecovery
from branespace.app.services.operational_failures.relevance import (
    problem_key,
    report_maintenance_attempt,
)
from branespace.app.services.relevance.maintenance.abandonment import retirement_proof
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionRouteDrifted,
)
from branespace.app.services.relevance.maintenance.worker_protocol import (
    RelevanceHostProjectionWorkerInvoker,
)
from branespace.data_layer.sqlite.database.manager import database_path, initialize_database
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.relevance.projections.provider_database import (
    RelevanceProviderDatabaseMode,
)
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionValidationError,
)
from branespace.kernel.domain.substrate.operational_failures import OperationalFailureConflict
from tests.integration.relevance.maintenance import test_service as service_fixtures
from tests.integration.relevance.maintenance._fixtures import digest, metadata
from tests.integration.relevance.maintenance.test_generation_currentness import (
    _Context,
    _MountedRuntime,
    _recovery_prepared,
)

MODULE = "branespace.app.services.relevance.maintenance.worker_protocol."


class IndexRebuildTests(TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.baseline = Path(directory.name)
        initialize_database(cls.baseline)

    _create = service_fixtures.HostProjectionMaintenanceServiceTests._create
    _record = service_fixtures.HostProjectionMaintenanceServiceTests._record

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        database_path(self.home).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(database_path(self.baseline), database_path(self.home))
        created = self._create(metadata(1), target=1)
        self.owner = service_fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        self.owner.fail_next_execute = True
        self.owner.run_once()
        self.owner.unknown_on_recovery = True
        self.attempt = self.owner.run_once()
        self.record = self._record(created.job_id)
        self.failure = commands.read_active_failure(self.home, problem_key(self.record))
        self.action = next(a for a in self.failure.actions if a.action_id == "rebuild_index")
        self.receipt = None
        self.retirements = 0
        self.lose_reply = False
        self.modes = []
        self.prepared, self.worker = _recovery_prepared(
            route_marker="current", response=self._worker
        )
        object.__setattr__(
            self.prepared,
            "sealed_route",
            SimpleNamespace(provider=SimpleNamespace(provider_runtime_artifact_digest=digest("d"))),
        )
        self.owner._planner = SimpleNamespace(
            prepare_recovery_for_record=lambda record, **kw: self.prepared,
            revalidate_recovery=lambda **kw: self.prepared,
        )
        self.owner._worker_invoker = RelevanceHostProjectionWorkerInvoker(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=_MountedRuntime(),
            database_sessions=self.owner._database_sessions,
            planner=self.owner._planner,
            vault=None,
        )
        for name, replacement in (
            ("prepare_relevance_provider_database_binding", self._binding),
            ("open_relevance_provider_database_controller", lambda **kw: object()),
            ("_seal_relevance_host_projection_worker_context", self._context),
        ):
            mock = patch(MODULE + name, side_effect=replacement)
            mock.start()
            self.addCleanup(mock.stop)
        self.recovery = OperationalRecovery(
            home=self.home, mounted_runtime=object(), maintenance_service=self.owner
        )
        self.recovery.require_current_plugin = lambda *args: object()

    def _binding(self, **values):
        self.modes.append(values["mode"])
        self.assertEqual(values["provider_runtime_artifact_digest"], digest("d"))
        return object()

    def _context(self, **values):
        self.assertIsNone(values["vector_space"])
        self.assertIsNone(values["embed_documents"])
        self.assertEqual(
            values["operation_binding_context"].operation_id,
            self.record.inflight_operation.operation_id,
        )
        return _Context()

    def _worker(self, request, context):
        self.assertEqual(request.payload["phase"], "abandon_generation")
        self.assertNotIn("items", request.payload)
        if self.receipt is None:
            if self.modes[-1] is RelevanceProviderDatabaseMode.READ:
                raise ValueError("no retirement receipt")
            self.retirements += 1
            self.receipt = {
                "schema_id": "branespace.relevance_projection.host_local.retirement_receipt.v1",
                "schema_version": 1,
                "request_digest": request.digest,
                "operation_digest": self.record.inflight_operation.digest,
                "target_generation_digest": self.record.target_generation_digest,
                "outcome": "abandoned",
                "previous_effect_outcome": "outcome_unknown",
            }
        if self.lose_reply:
            self.lose_reply = False
            raise ConnectionError("lost provider reply")
        return self.receipt

    def _request(self):
        return dict(
            failure_id=self.failure.failure_id,
            expected_revision=self.failure.revision,
            action_id=self.action.action_id,
            request_id=str(uuid4()),
        )

    def test_retirement_preserves_frozen_history_and_releases_new_generation(self):
        with self.assertRaises(RelevanceHostProjectionValidationError):
            self._create(metadata(2), target=1)
        request = self._request()
        result = self.recovery.recover(**request)
        self.assertTrue(result.resolved)
        self.assertEqual(self._record(self.record.job_id), self.record)
        self.assertEqual(
            self.record.lifecycle_state, RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN
        )
        event = retirement_proof(self.owner, self.record)
        self.assertEqual(event.payload["previous_effect_outcome"], "outcome_unknown")
        with self.owner._database_sessions.readonly() as connection:
            self.assertEqual(
                SQLiteRuntimeStore(connection).get_job(self.record.job_id).state, JobState.FAILED
            )
        successor = self._create(metadata(2), target=1)
        self.assertNotEqual(successor.job_id, self.record.job_id)
        self.assertEqual(self.owner.list_unresolved_recovery_records(), ())
        # Late observations and old worker callbacks cannot resurrect/replay it.
        report_maintenance_attempt(self.owner, self.attempt)
        self.assertIsNone(commands.read_active_failure(self.home, self.failure.problem_key))
        with self.assertRaises(RelevanceHostProjectionRouteDrifted):
            self.owner._worker_invoker._require_operation_authority_current(
                record=self.record,
                prepared=self.prepared,
                operation=self.record.inflight_operation,
                retirement=True,
            )
        self.assertTrue(self.recovery.recover(**request).resolved)
        self.assertEqual(self.retirements, 1)

    def test_lost_reply_is_reconciled_read_only_and_does_not_repeat_retirement(self):
        self.lose_reply = True
        request = self._request()
        self.assertFalse(self.recovery.recover(**request).resolved)
        self.assertIsNone(retirement_proof(self.owner, self.record))
        with self.assertRaises(RelevanceHostProjectionValidationError):
            self._create(metadata(2), target=1)
        self.assertTrue(self.recovery.recover(**request).resolved)
        self.assertEqual(
            self.modes,
            [RelevanceProviderDatabaseMode.MAINTENANCE, RelevanceProviderDatabaseMode.READ],
        )
        self.assertEqual(self.retirements, 1)

    def test_pending_request_without_dispatch_can_only_inspect(self):
        request = self._request()
        with commands.operational_connection(self.home) as connection:
            service, transactions, _ = commands.service_for_connection(connection)
            with transactions.transaction() as scope:
                service.request_recovery(**request, operation_id=self.record.job_id, scope=scope)
        self.assertFalse(self.recovery.recover(**request).resolved)
        self.assertEqual(self.retirements, 0)
        self.assertEqual(self.modes, [RelevanceProviderDatabaseMode.READ])
        self.assertIsNone(retirement_proof(self.owner, self.record))

    def test_stale_action_dispatches_nothing(self):
        request = self._request()
        request["expected_revision"] += 1
        with self.assertRaises(OperationalFailureConflict):
            self.recovery.recover(**request)
        self.assertEqual(self.worker.calls, 0)
