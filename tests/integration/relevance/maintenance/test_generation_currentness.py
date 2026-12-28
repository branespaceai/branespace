from __future__ import annotations

import tempfile
import threading
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from branespace.app.services.relevance.maintenance.contracts import (
    PreparedRelevanceHostProjection,
    PreparedRelevanceHostProjectionRecovery,
    RelevanceHostProjectionBatch,
    RelevanceHostProjectionMaintenanceState,
    RelevanceHostProjectionRouteDrifted,
)
from branespace.app.services.relevance.maintenance.planning import (
    RelevanceHostProjectionPlanner,
)
from branespace.app.services.relevance.maintenance.service import (
    RelevanceHostProjectionMaintenanceService,
)
from branespace.app.services.relevance.maintenance.worker_protocol import (
    RelevanceHostProjectionWorkerInvoker,
    build_relevance_host_projection_worker_request,
    core_effect_unresolved_digest,
)
from branespace.app.services.relevance.persistence.projections import (
    RelevanceProjectionStorage,
)
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState,
)
from tests.integration.relevance.maintenance._fixtures import (
    NOW,
    _not_committed_outcome,
    _receipt,
    digest,
    metadata,
)
from tests.integration.relevance.maintenance.test_service import (
    _MaintenanceHarness,
    create_coordination,
)
from tests.integration.relevance.storage.test_message_vectors import vector_space
from tests.support.substrate.home import initialized_home, sqlite_storage_provider
from tests.unit.app.services.relevance._route_fixtures import mounted_runtime


class _Worker:
    worker_facet_id = "relevance.projection.host_local.worker.v1"

    def __init__(self, response=None) -> None:
        self.calls = 0
        self._response = response

    def invoke(self, *args: object) -> object:
        self.calls += 1
        if self._response is not None:
            return self._response(*args)
        raise AssertionError("stale recovery worker must not run")


class _EmbeddingGuardContext:
    """Isolate embedding-guard wiring after material admission."""

    def __init__(self, database, *, embed_documents) -> None:
        self.projection_storage = database
        self._embed_documents = embed_documents

    def embed_documents(self, *, text_inputs):
        return self._embed_documents(text_inputs=text_inputs, before_dispatch=lambda: None)

    def _revoke(self) -> None:
        self.projection_storage.revoke()


class _Scope:
    def _run_while_active(self, callback):
        return callback()

    def revoke(self) -> None:
        return None


class _MountedRuntime:
    def open_operation_scope(self) -> _Scope:
        return _Scope()


class _BlockedExecutionHarness(_MaintenanceHarness):
    def __init__(self, *, home: Path, entered: threading.Event, release: threading.Event) -> None:
        super().__init__(home=home, current_revision=1)
        self._entered = entered
        self._release = release
        self.execute_calls = 0

    def _invoke_worker(self, **values):
        if values["request"].payload["phase"] == "execute":
            self.execute_calls += 1
            self._entered.set()
            if not self._release.wait(timeout=10):
                raise RuntimeError("blocked relevance worker was not released")
        return super()._invoke_worker(**values)


class HostProjectionRecoveryCurrentnessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        try:
            self.home = initialized_home(self.temporary_directory.name)
            self.storage = RelevanceProjectionStorage(
                self.home,
                storage_provider=sqlite_storage_provider(self.home),
            )
        except BaseException:
            self.temporary_directory.cleanup()
            raise

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_route_and_worker_drift_after_preparation_freezes_without_private_mutation(
        self,
    ) -> None:
        record = self._open_unresolved_operation()
        operation = record.inflight_operation
        assert operation is not None
        prepared, stale_worker = _recovery_prepared(route_marker="route-a")
        current, _ = _recovery_prepared(route_marker="route-b")
        service = self._recovery_service(current=current)

        with (
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "SelectedProjectionStateController"
            ) as open_storage,
        ):
            result = service._recover_operation(
                record=record,
                prepared=prepared,
            )

        self.assertIs(result.state, RelevanceHostProjectionMaintenanceState.OUTCOME_UNKNOWN)
        self.assertFalse(result.more_work)
        open_storage.assert_not_called()
        self.assertEqual(stale_worker.calls, 0)
        frozen = self._record(record.job_id)
        self.assertIs(
            frozen.lifecycle_state,
            RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN,
        )
        self.assertEqual(frozen.inflight_operation, operation)
        self.assertEqual(frozen.terminal_provider_outcome, "outcome_unknown")
        self.assertEqual(
            frozen.terminal_provider_outcome_digest,
            core_effect_unresolved_digest(record=record, operation=operation),
        )
        self.assertIs(self._job(record.job_id).state, JobState.RUNNING)
        self.assertIs(service.run_once().state, RelevanceHostProjectionMaintenanceState.IDLE)

    def test_concurrent_unknown_recovery_freezes_blocked_dispatch_without_redispatch(
        self,
    ) -> None:
        created = _create_coordination(self.home, target=1)
        entered = threading.Event()
        release = threading.Event()
        first = _BlockedExecutionHarness(home=self.home, entered=entered, release=release)
        first_result = []
        first_error = []

        def run_first() -> None:
            try:
                first_result.append(first.run_once())
            except BaseException as exc:  # pragma: no cover - asserted below
                first_error.append(exc)

        thread = threading.Thread(target=run_first)
        thread.start()
        try:
            self.assertTrue(entered.wait(timeout=10))
            opened = self._record(created.job_id)
            operation = opened.inflight_operation
            assert operation is not None

            recovery = _MaintenanceHarness(home=self.home, current_revision=1)
            recovery.unknown_on_recovery = True
            recovered = recovery.run_once()
        finally:
            release.set()
            thread.join(timeout=10)

        self.assertFalse(thread.is_alive())
        self.assertEqual(first_error, [])
        self.assertEqual(len(first_result), 1)
        self.assertIs(first_result[0].state, RelevanceHostProjectionMaintenanceState.RETRY)
        self.assertIs(recovered.state, RelevanceHostProjectionMaintenanceState.OUTCOME_UNKNOWN)
        self.assertEqual(first.execute_calls, 1)
        self.assertEqual(
            tuple(request["phase"] for request in recovery.requests),
            ("recover_receipt",),
        )
        frozen = self._record(created.job_id)
        self.assertIs(
            frozen.lifecycle_state,
            RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN,
        )
        self.assertEqual(frozen.inflight_operation, operation)
        self.assertIsNone(frozen.checkpoint.provider_receipt_digest)
        self.assertIs(first.run_once().state, RelevanceHostProjectionMaintenanceState.IDLE)
        self.assertIs(recovery.run_once().state, RelevanceHostProjectionMaintenanceState.IDLE)

    def test_embedding_guard_does_not_repeat_full_plan_resolution(self) -> None:
        record = self._open_unresolved_operation()
        operation = record.inflight_operation
        assert operation is not None

        def response(_request, context):
            context.embed_documents(text_inputs=())
            return dict(_receipt(record=record, operation=operation).payload)

        prepared = _ordinary_prepared(response=response)
        request = self._execute_request(record, prepared, operation)
        planner = _ordinary_planner(self.storage, prepared)
        invoker = self._worker_invoker(planner)

        def invoke_embedding(**values):
            self.assertEqual(planner.revalidate_prepared.call_count, 2)  # Worker and model entry.
            self.assertIsNone(values["pre_provider_revalidation"]())
            self.assertIsNone(values["pre_provider_revalidation"]())
            self.assertIsNone(values["before_provider_dispatch"]())
            return SimpleNamespace(invocation_state="succeeded", response=object())

        with (
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "_seal_relevance_host_projection_worker_context",
                side_effect=lambda **values: _EmbeddingGuardContext(
                    values["projection_storage"],
                    embed_documents=values["embed_documents"],
                ),
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "_invoke_presealed_model_embedding",
                side_effect=invoke_embedding,
            ) as embedding,
            patch(
                "branespace.app.services.relevance.maintenance.authorization."
                "require_relevance_host_projection_maintenance_authorization"
            ),
        ):
            invoker.invoke(
                record=record,
                prepared=prepared,
                operation=operation,
                request=request,
                require_exact_target=True,
            )

        self.assertEqual(planner.revalidate_prepared.call_count, 3)  # Plus receipt release.
        embedding.assert_called_once()

    def test_receipt_recovery_database_effect_remains_grant_free(self) -> None:
        record = self._open_unresolved_operation()
        operation = record.inflight_operation
        assert operation is not None

        def response(request, context):
            self.assertEqual(planner.revalidate_recovery.call_count, 1)  # Recovery entry.
            context.projection_storage.with_transaction(lambda _database: None)
            return _not_committed_outcome(
                record=record,
                operation=operation,
                request=request,
            )

        prepared, _worker = _recovery_prepared(
            route_marker="route-a",
            corpus_revision=1,
            response=response,
        )
        request = build_relevance_host_projection_worker_request(
            storage=self.storage,
            record=record,
            prepared=prepared,
            operation=operation,
            phase="recover_receipt",
            batch=None,
        )
        planner = MagicMock(_storage=self.storage)
        planner.revalidate_recovery.return_value = prepared
        invoker = self._worker_invoker(planner)

        with (
            patch(
                "branespace.app.services.relevance.maintenance.authorization."
                "require_relevance_host_projection_maintenance_authorization"
            ) as require_authorization,
        ):
            invoker.invoke(
                record=record,
                prepared=prepared,
                operation=operation,
                request=request,
                require_exact_target=False,
            )

        self.assertEqual(planner.revalidate_recovery.call_count, 2)  # Plus receipt release.
        require_authorization.assert_not_called()

    def test_durable_drift_during_dispatch_stops_next_database_callback(self) -> None:
        record = self._open_unresolved_operation()
        original_job = self._job(record.job_id)
        changed, effects = [], []

        def response(_request, context):
            # A second owner acquires after dispatch, before the provider's
            # database callback. Pure controller construction is not a boundary.
            with self.storage.write() as selected:
                changed.append(
                    selected.projections.acquire(
                        job_id=record.job_id,
                        authorization_digest=record.authorization_digest,
                        expected_lifecycle_state=record.lifecycle_state,
                        expected_acquisition_generation=record.acquisition_generation,
                        now=NOW,
                    )
                )
            context.projection_storage.with_transaction(
                lambda _state: effects.append("must-not-run")
            )
            raise AssertionError("Stale provider database callback returned")

        prepared, worker = _recovery_prepared(route_marker="route-a", response=response)
        service = self._recovery_service(current=prepared)
        result = service._recover_operation(record=record, prepared=prepared)

        self.assertIs(result.state, RelevanceHostProjectionMaintenanceState.RETRY)
        self.assertEqual(worker.calls, 1)
        self.assertEqual(effects, [])
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0].acquisition_generation, record.acquisition_generation + 1)
        self.assertEqual(self._record(record.job_id), changed[0])
        self.assertEqual(self._job(record.job_id), original_job)

    def test_drift_after_worker_response_rejects_stale_proof_and_freezes(self) -> None:
        record = self._open_unresolved_operation()
        operation = record.inflight_operation
        assert operation is not None

        def response(request, _context):
            return _not_committed_outcome(
                record=record,
                operation=operation,
                request=request,
            )

        prepared, stale_worker = _recovery_prepared(
            route_marker="route-a",
            response=response,
        )
        current, _ = _recovery_prepared(route_marker="route-b")
        service = self._recovery_service(current=(prepared, current))
        result = service._recover_operation(record=record, prepared=prepared)

        self.assertIs(result.state, RelevanceHostProjectionMaintenanceState.OUTCOME_UNKNOWN)
        self.assertEqual(stale_worker.calls, 1)
        frozen = self._record(record.job_id)
        self.assertEqual(frozen.inflight_operation, operation)
        self.assertEqual(frozen.checkpoint.revision, record.checkpoint.revision)
        self.assertIsNone(frozen.checkpoint.provider_receipt_digest)
        self.assertEqual(
            frozen.terminal_provider_outcome_digest,
            core_effect_unresolved_digest(record=record, operation=operation),
        )

    def test_recovery_revalidation_ignores_only_the_mutable_corpus_watermark(self) -> None:
        prepared, _ = _recovery_prepared(route_marker="route-a", corpus_revision=3)
        current = replace(
            prepared,
            source_coordinate=SimpleNamespace(
                authority_binding_digest=digest("a"),
                stable_identity_digest=digest("b"),
                corpus_revision=4,
            ),
        )
        planner = object.__new__(RelevanceHostProjectionPlanner)
        planner.prepare_recovery_for_record = lambda _record: current

        self.assertIs(
            planner.revalidate_recovery(record=object(), prepared=prepared),
            current,
        )

    def test_successful_lifecycle_read_proves_provider_deactivation_is_route_drift(
        self,
    ) -> None:
        planner, sealed_route = self._planner_and_sealed_route()

        with self.assertRaises(RelevanceHostProjectionRouteDrifted):
            planner._activated_provider_for_route(sealed_route)

    def _planner_and_sealed_route(self):
        runtime = mounted_runtime(app_home=self.home, source_roots=())
        planner = object.__new__(RelevanceHostProjectionPlanner)
        planner._storage = self.storage
        planner._app_home = self.home
        planner._plugin_source_roots = ()
        planner._mounted_runtime = runtime
        facet = runtime.loading_result.relevance_provider_runtime_facets[0]
        sealed_route = SimpleNamespace(
            provider=SimpleNamespace(
                provider_plugin_id=facet.provider_plugin_id,
                provider_plugin_version=facet.provider_plugin_version,
                provider_manifest_digest=facet.activated_manifest_digest,
                provider_runtime_artifact_revision=facet.runtime_artifact_revision,
                provider_runtime_artifact_digest=facet.provider_artifact_digest,
            )
        )
        return planner, sealed_route

    def _execute_request(self, record, prepared, operation):
        return build_relevance_host_projection_worker_request(
            storage=self.storage,
            record=record,
            prepared=prepared,
            operation=operation,
            phase="execute",
            batch=RelevanceHostProjectionBatch(
                from_revision=operation.from_revision,
                through_revision=operation.through_revision,
                items=(),
                tombstones=(),
                batch_digest=operation.batch_digest,
            ),
        )

    def _worker_invoker(self, planner):
        return RelevanceHostProjectionWorkerInvoker(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=_MountedRuntime(),
            planner=planner,
            vault=None,
        )

    def _open_unresolved_operation(self):
        created = _create_coordination(self.home, target=1)
        first = _MaintenanceHarness(home=self.home, current_revision=1)
        first.fail_next_execute = True
        self.assertIs(first.run_once().state, RelevanceHostProjectionMaintenanceState.RETRY)
        opened = self._record(created.job_id)
        self.assertIsNotNone(opened.inflight_operation)
        return opened

    def _recovery_service(self, *, current):
        planner = object.__new__(RelevanceHostProjectionPlanner)
        planner._storage = self.storage
        current_values = iter(current) if isinstance(current, tuple) else None

        def prepare_recovery_for_record(_record):
            if isinstance(current, Exception):
                raise current
            return current if current_values is None else next(current_values)

        planner.prepare_recovery_for_record = prepare_recovery_for_record
        invoker = self._worker_invoker(planner)
        service = object.__new__(RelevanceHostProjectionMaintenanceService)
        service._app_home = self.home
        service._database_sessions = SQLiteDatabaseSessionFactory(database_path(self.home))
        service._clock = lambda: datetime(2026, 9, 4, 12, tzinfo=UTC)
        service._worker_invoker = invoker
        service._storage = self.storage
        return service

    def _record(self, job_id: str):
        with closing(connect_existing_database(database_path(self.home))) as connection:
            record = SQLiteRelevanceHostProjectionCoordinationStore(connection).get(job_id)
        assert record is not None
        return record

    def _job(self, job_id: str):
        with closing(connect_existing_database(database_path(self.home))) as connection:
            job = SQLiteRuntimeStore(connection).get_job(job_id)
        assert job is not None
        return job


def _recovery_prepared(
    *,
    route_marker: str,
    corpus_revision: int = 3,
    response=None,
) -> tuple[PreparedRelevanceHostProjectionRecovery, _Worker]:
    worker = _Worker(response)
    return (
        PreparedRelevanceHostProjectionRecovery(
            source=SimpleNamespace(source_plugin_id="crm.records", semantic_facets=()),
            selected_authority=SimpleNamespace(mode=SimpleNamespace(id="local")),
            sealed_route=SimpleNamespace(marker=route_marker),
            source_coordinate=SimpleNamespace(
                authority_binding_digest=digest("a"),
                stable_identity_digest=digest("b"),
                corpus_revision=corpus_revision,
            ),
            activated_provider=SimpleNamespace(marker=route_marker),
            worker=worker,
        ),
        worker,
    )


def _ordinary_planner(storage, prepared):
    """Supply fixture plan facts while preserving the host-owned currentness check."""
    planner = MagicMock(_storage=storage)

    def revalidate(*, require_current_facts, **_values):
        with storage.read() as selected:
            require_current_facts(selected, prepared)
        return prepared

    planner.revalidate_prepared.side_effect = revalidate
    return planner


def _ordinary_prepared(*, response):
    prepared = object.__new__(PreparedRelevanceHostProjection)
    values = {
        "source": SimpleNamespace(source_plugin_id="crm.records", semantic_facets=()),
        "activated_records": (),
        "selected_authority": SimpleNamespace(mode=SimpleNamespace(id="local")),
        "sealed_route": object(),
        "source_coordinate": SimpleNamespace(
            authority_binding_digest=digest("a"),
            corpus_revision=1,
        ),
        "maintenance_authority_scope": object(),
        "provider_plan": SimpleNamespace(
            activated_provider=object(),
            document_embedding_child=SimpleNamespace(
                binding=SimpleNamespace(vector_space=vector_space())
            ),
        ),
        "worker": _Worker(response),
    }
    for name, value in values.items():
        object.__setattr__(prepared, name, value)
    return prepared


def _create_coordination(home: Path, *, target: int):
    return create_coordination(home, metadata(1), target=target)


if __name__ == "__main__":
    unittest.main()
