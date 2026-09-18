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

from branespace.app.services.relevance.host_projection_contracts import (
    PreparedRelevanceHostProjection,
    PreparedRelevanceHostProjectionRecovery,
    RelevanceHostProjectionBatch,
    RelevanceHostProjectionMaintenanceState,
    RelevanceHostProjectionMaintenanceUnavailable,
    RelevanceHostProjectionRouteDrifted,
)
from branespace.app.services.relevance.host_projection_maintenance import (
    RelevanceHostProjectionMaintenanceService,
)
from branespace.app.services.relevance.host_projection_planning import (
    RelevanceHostProjectionPlanner,
)
from branespace.app.services.relevance.host_projection_worker_protocol import (
    RelevanceHostProjectionWorkerInvoker,
    build_relevance_host_projection_worker_request,
    core_effect_unresolved_digest,
)
from branespace.app.services.relevance.preparation import (
    ProductionRelevanceQueryService,
    RelevanceLanePreparationState,
    _LaneUnavailable,
)
from branespace.app.services.relevance.provider_context import (
    RelevanceQueryLocalExecutionBinding,
)
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    connect_database,
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relevance_projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionValidationError,
)
from branespace.kernel.services.runtime.service import RuntimeService
from tests.integration.relevance._host_projection_fixtures import (
    NOW,
    digest,
    metadata,
)
from tests.integration.relevance.test_host_projection_maintenance_service import (
    _MaintenanceHarness,
    _not_committed_outcome,
    _receipt,
)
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


class _Context:
    def _revoke(self) -> None:
        return None


class _DatabaseContext:
    def __init__(self, database, *, embed_documents=None) -> None:
        self.provider_database = database
        self._embed_documents = embed_documents

    def embed_documents(self, *, text_inputs):
        if self._embed_documents is None:
            raise AssertionError("embedding callback is unavailable")
        return self._embed_documents(text_inputs=text_inputs)

    def _revoke(self) -> None:
        self.provider_database.interrupt_and_revoke()


class _RevalidatingDatabase:
    def __init__(self, revalidate) -> None:
        self._revalidate = revalidate
        self.revoked = False

    def with_transaction(self, work):
        self._revalidate()
        result = work(object())
        self._revalidate()
        return result

    def interrupt_and_revoke(self) -> None:
        self.revoked = True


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
        self.home = Path(self.temporary_directory.name)
        initialize_database(self.home)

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
            closing(connect_existing_database(database_path(self.home))) as connection,
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "prepare_relevance_provider_database_binding"
            ) as prepare_database,
        ):
            result = service._recover_operation(
                store=SQLiteRelevanceHostProjectionCoordinationStore(connection),
                record=record,
                prepared=prepared,
            )

        self.assertIs(result.state, RelevanceHostProjectionMaintenanceState.OUTCOME_UNKNOWN)
        self.assertFalse(result.more_work)
        prepare_database.assert_not_called()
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
        self.assertTrue(entered.wait(timeout=10))
        opened = self._record(created.job_id)
        operation = opened.inflight_operation
        assert operation is not None

        recovery = _MaintenanceHarness(home=self.home, current_revision=1)
        recovery.unknown_on_recovery = True
        recovered = recovery.run_once()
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

    def test_transient_revalidation_failure_retries_exact_operation_without_mutation(
        self,
    ) -> None:
        record = self._open_unresolved_operation()
        operation = record.inflight_operation
        assert operation is not None
        prepared, stale_worker = _recovery_prepared(route_marker="route-a")
        service = self._recovery_service(
            current=RelevanceHostProjectionMaintenanceUnavailable(
                "transient activation registry failure"
            )
        )

        with (
            closing(connect_existing_database(database_path(self.home))) as connection,
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "prepare_relevance_provider_database_binding"
            ) as prepare_database,
        ):
            result = service._recover_operation(
                store=SQLiteRelevanceHostProjectionCoordinationStore(connection),
                record=record,
                prepared=prepared,
            )

        self.assertIs(result.state, RelevanceHostProjectionMaintenanceState.RETRY)
        self.assertEqual(result.reason_code, "relevance.maintenance.receipt_recovery_unavailable")
        prepare_database.assert_not_called()
        self.assertEqual(stale_worker.calls, 0)
        retained = self._record(record.job_id)
        self.assertIs(retained.lifecycle_state, RelevanceHostProjectionLifecycleState.ACTIVE)
        self.assertEqual(retained.inflight_operation, operation)
        self.assertIsNone(retained.terminal_provider_outcome_digest)

    def test_worker_currentness_revalidation_uses_readonly_core_session(self) -> None:
        record = self._open_unresolved_operation()
        operation = record.inflight_operation
        assert operation is not None
        prepared, _worker = _recovery_prepared(route_marker="route-a")
        planner = MagicMock()
        planner.revalidate_recovery.return_value = prepared
        real_sessions = SQLiteDatabaseSessionFactory(database_path(self.home))
        sessions = MagicMock()
        sessions.readonly.side_effect = real_sessions.readonly
        sessions.existing.side_effect = AssertionError(
            "currentness revalidation must not negotiate writable database state"
        )
        invoker = RelevanceHostProjectionWorkerInvoker(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=_MountedRuntime(),
            database_sessions=sessions,
            planner=planner,
            vault=None,
        )

        invoker._require_operation_current(
            record=record,
            prepared=prepared,
            operation=operation,
            require_exact_target=False,
        )

        sessions.readonly.assert_called_once_with()
        sessions.existing.assert_not_called()
        planner.revalidate_recovery.assert_called_once_with(
            record=record,
            prepared=prepared,
        )

    def test_provider_database_effects_do_not_repeat_full_plan_resolution(self) -> None:
        record = self._open_unresolved_operation()
        operation = record.inflight_operation
        assert operation is not None
        prepared = _ordinary_prepared(
            response=lambda _request, context: _database_worker_response(
                context=context,
                record=record,
                operation=operation,
                transaction_count=2,
            )
        )
        request = build_relevance_host_projection_worker_request(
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
        planner = MagicMock()
        planner.revalidate_prepared.return_value = prepared
        invoker = RelevanceHostProjectionWorkerInvoker(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=_MountedRuntime(),
            database_sessions=SQLiteDatabaseSessionFactory(database_path(self.home)),
            planner=planner,
            vault=None,
        )
        databases = []

        def open_database(*, binding, revalidate):
            del binding
            database = _RevalidatingDatabase(revalidate)
            databases.append(database)
            return database

        with (
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "prepare_relevance_provider_database_binding",
                return_value=object(),
            ),
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "open_relevance_provider_database_controller",
                side_effect=open_database,
            ),
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "_seal_relevance_host_projection_worker_context",
                side_effect=lambda **values: _DatabaseContext(values["provider_database"]),
            ),
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "require_relevance_host_projection_maintenance_authorization"
            ) as require_authorization,
        ):
            invoker.invoke(
                record=record,
                prepared=prepared,
                operation=operation,
                request=request,
                require_exact_target=True,
            )

        self.assertEqual(planner.revalidate_prepared.call_count, 3)
        self.assertEqual(require_authorization.call_count, 7)
        self.assertEqual(len(databases), 1)
        self.assertTrue(databases[0].revoked)

    def test_revoked_maintenance_grant_stops_before_next_database_effect(self) -> None:
        record = self._open_unresolved_operation()
        operation = record.inflight_operation
        assert operation is not None
        effects = []
        authority = {"active": True}

        def response(_request, context):
            context.provider_database.with_transaction(lambda _database: effects.append("first"))
            authority["active"] = False
            context.provider_database.with_transaction(
                lambda _database: effects.append("must-not-run")
            )
            raise AssertionError("revoked database effect unexpectedly returned")

        prepared = _ordinary_prepared(response=response)
        request = build_relevance_host_projection_worker_request(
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
        planner = MagicMock()
        planner.revalidate_prepared.return_value = prepared
        invoker = RelevanceHostProjectionWorkerInvoker(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=_MountedRuntime(),
            database_sessions=SQLiteDatabaseSessionFactory(database_path(self.home)),
            planner=planner,
            vault=None,
        )

        def require_authorization(*, app_home, authority_scope) -> None:
            del app_home, authority_scope
            if not authority["active"]:
                raise RelevanceHostProjectionMaintenanceUnavailable(
                    "maintenance permission revoked"
                )

        with (
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "prepare_relevance_provider_database_binding",
                return_value=object(),
            ),
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "open_relevance_provider_database_controller",
                side_effect=lambda *, binding, revalidate: _RevalidatingDatabase(revalidate),
            ),
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "_seal_relevance_host_projection_worker_context",
                side_effect=lambda **values: _DatabaseContext(values["provider_database"]),
            ),
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "require_relevance_host_projection_maintenance_authorization",
                side_effect=require_authorization,
            ),
            self.assertRaisesRegex(
                RelevanceHostProjectionMaintenanceUnavailable,
                "maintenance permission revoked",
            ),
        ):
            invoker.invoke(
                record=record,
                prepared=prepared,
                operation=operation,
                request=request,
                require_exact_target=True,
            )

        self.assertEqual(effects, ["first"])
        self.assertEqual(planner.revalidate_prepared.call_count, 2)

    def test_embedding_guard_does_not_repeat_full_plan_resolution(self) -> None:
        record = self._open_unresolved_operation()
        operation = record.inflight_operation
        assert operation is not None

        def response(_request, context):
            context.embed_documents(text_inputs=("bounded semantic material",))
            return dict(_receipt(record=record, operation=operation).payload)

        prepared = _ordinary_prepared(response=response)
        request = build_relevance_host_projection_worker_request(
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
        planner = MagicMock()
        planner.revalidate_prepared.return_value = prepared
        invoker = RelevanceHostProjectionWorkerInvoker(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=_MountedRuntime(),
            database_sessions=SQLiteDatabaseSessionFactory(database_path(self.home)),
            planner=planner,
            vault=None,
        )

        def invoke_embedding(**values):
            self.assertIsNone(values["pre_provider_revalidation"]())
            self.assertIsNone(values["pre_provider_revalidation"]())
            return SimpleNamespace(invocation_state="succeeded", response=object())

        with (
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "prepare_relevance_provider_database_binding",
                return_value=object(),
            ),
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "open_relevance_provider_database_controller",
                side_effect=lambda *, binding, revalidate: _RevalidatingDatabase(revalidate),
            ),
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "_seal_relevance_host_projection_worker_context",
                side_effect=lambda **values: _DatabaseContext(
                    values["provider_database"],
                    embed_documents=values["embed_documents"],
                ),
            ),
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "_invoke_presealed_model_embedding",
                side_effect=invoke_embedding,
            ),
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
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

        self.assertEqual(planner.revalidate_prepared.call_count, 4)

    def test_receipt_recovery_database_effect_remains_grant_free(self) -> None:
        record = self._open_unresolved_operation()
        operation = record.inflight_operation
        assert operation is not None

        def response(request, context):
            context.provider_database.with_transaction(lambda _database: None)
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
            record=record,
            prepared=prepared,
            operation=operation,
            phase="recover_receipt",
            batch=None,
        )
        planner = MagicMock()
        planner.revalidate_recovery.return_value = prepared
        invoker = RelevanceHostProjectionWorkerInvoker(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=_MountedRuntime(),
            database_sessions=SQLiteDatabaseSessionFactory(database_path(self.home)),
            planner=planner,
            vault=None,
        )

        with (
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "prepare_relevance_provider_database_binding",
                return_value=object(),
            ),
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "open_relevance_provider_database_controller",
                side_effect=lambda *, binding, revalidate: _RevalidatingDatabase(revalidate),
            ),
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "_seal_relevance_host_projection_worker_context",
                side_effect=lambda **values: _DatabaseContext(values["provider_database"]),
            ),
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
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

        self.assertEqual(planner.revalidate_recovery.call_count, 3)
        require_authorization.assert_not_called()

    def test_drift_after_database_open_stops_before_stale_worker(self) -> None:
        record = self._open_unresolved_operation()
        prepared, stale_worker = _recovery_prepared(route_marker="route-a")
        current, _ = _recovery_prepared(route_marker="route-b")
        service = self._recovery_service(current=(prepared, current))

        with (
            closing(connect_existing_database(database_path(self.home))) as connection,
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "prepare_relevance_provider_database_binding",
                return_value=object(),
            ) as prepare_database,
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "open_relevance_provider_database_controller",
                return_value=object(),
            ) as open_database,
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "_seal_relevance_host_projection_worker_context",
                return_value=_Context(),
            ),
        ):
            result = service._recover_operation(
                store=SQLiteRelevanceHostProjectionCoordinationStore(connection),
                record=record,
                prepared=prepared,
            )

        self.assertIs(result.state, RelevanceHostProjectionMaintenanceState.OUTCOME_UNKNOWN)
        prepare_database.assert_called_once()
        open_database.assert_called_once()
        self.assertEqual(stale_worker.calls, 0)
        self.assertIs(
            self._record(record.job_id).lifecycle_state,
            RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN,
        )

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
        service = self._recovery_service(current=(prepared, prepared, current))

        with (
            closing(connect_existing_database(database_path(self.home))) as connection,
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "prepare_relevance_provider_database_binding",
                return_value=object(),
            ),
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "open_relevance_provider_database_controller",
                return_value=object(),
            ),
            patch(
                "branespace.app.services.relevance.host_projection_worker_protocol."
                "_seal_relevance_host_projection_worker_context",
                return_value=_Context(),
            ),
        ):
            result = service._recover_operation(
                store=SQLiteRelevanceHostProjectionCoordinationStore(connection),
                record=record,
                prepared=prepared,
            )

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
        runtime = mounted_runtime(app_home=self.home, source_roots=())
        planner = object.__new__(RelevanceHostProjectionPlanner)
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

        with self.assertRaises(RelevanceHostProjectionRouteDrifted):
            planner._activated_provider_for_route(sealed_route)

    def test_unreadable_lifecycle_registry_remains_transient(self) -> None:
        runtime = mounted_runtime(app_home=self.home, source_roots=())
        planner = object.__new__(RelevanceHostProjectionPlanner)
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

        with (
            patch(
                "branespace.app.services.relevance.host_projection_planning."
                "lifecycle_records_for_home",
                return_value=((), "unreadable"),
            ),
            self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable) as raised,
        ):
            planner._activated_provider_for_route(sealed_route)

        self.assertNotIsInstance(raised.exception, RelevanceHostProjectionRouteDrifted)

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
        current_values = iter(current) if isinstance(current, tuple) else None

        def prepare_recovery_for_record(_record):
            if isinstance(current, Exception):
                raise current
            return current if current_values is None else next(current_values)

        planner.prepare_recovery_for_record = prepare_recovery_for_record
        mounted_runtime = _MountedRuntime()
        invoker = RelevanceHostProjectionWorkerInvoker(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=mounted_runtime,
            database_sessions=SQLiteDatabaseSessionFactory(database_path(self.home)),
            planner=planner,
            vault=None,
        )
        service = object.__new__(RelevanceHostProjectionMaintenanceService)
        service._app_home = self.home
        service._database_sessions = SQLiteDatabaseSessionFactory(database_path(self.home))
        service._clock = lambda: datetime(2026, 9, 4, 12, tzinfo=UTC)
        service._worker_invoker = invoker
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


class HostProjectionGenerationCurrentnessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.home = Path(self.temporary_directory.name)
        initialize_database(self.home)
        self.connection = connect_database(database_path(self.home))
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.runtime = SQLiteRuntimeStore(self.connection)
        self.store = SQLiteRelevanceHostProjectionCoordinationStore(
            self.connection,
            transactions=self.transactions,
        )
        self.operation_ordinal = 300

    def tearDown(self) -> None:
        self.connection.close()
        self.temporary_directory.cleanup()

    def test_same_provider_a_b_a_selects_only_newest_promoted_route(self) -> None:
        first_a = self._promote(metadata(1, privacy_character="3", runtime_character="2"))
        route_a = first_a.maintenance_route_digest
        route_b = metadata(
            2,
            privacy_character="6",
            runtime_character="6",
        ).target_generation.maintenance_route_digest
        second_b = self._promote(metadata(2, privacy_character="6", runtime_character="6"))

        self.assertNotEqual(route_a, route_b)
        self.assertIs(
            self.store.get(first_a.job_id).lifecycle_state,
            RelevanceHostProjectionLifecycleState.INVALIDATED,
        )
        self.assertIsNone(self.store.get_promoted_for_route(route_a))
        with self.assertRaises(_LaneUnavailable) as unavailable:
            self._resolve_projection(route_a)
        self.assertIs(
            unavailable.exception.state,
            RelevanceLanePreparationState.RANKING_UNAVAILABLE,
        )

        third_a = self._promote(metadata(3, privacy_character="3", runtime_character="2"))
        projection = self._resolve_projection(route_a)

        self.assertEqual(third_a.authorization.target_generation.generation, 3)
        self.assertIs(
            self.store.get(second_b.job_id).lifecycle_state,
            RelevanceHostProjectionLifecycleState.INVALIDATED,
        )
        self.assertEqual(projection["promoted_record"].job_id, third_a.job_id)
        self.assertNotEqual(projection["promoted_record"].job_id, first_a.job_id)

    def test_cross_provider_a_b_a_retires_source_wide_without_ordinal_resurrection(
        self,
    ) -> None:
        first_a = self._promote(metadata(1))
        first_b = self._promote(
            metadata(
                1,
                provider_id="relevance.alternate_vector",
                provider_plugin_id="relevance.alternate_provider",
            )
        )
        self.assertEqual(
            self.store.get_promoted_for_route(first_b.maintenance_route_digest),
            first_b,
        )
        with self.assertRaises(RelevanceHostProjectionValidationError):
            self._create(metadata(1))
        second_a = self._promote(metadata(2))

        self.assertIs(
            self.store.get(first_a.job_id).lifecycle_state,
            RelevanceHostProjectionLifecycleState.INVALIDATED,
        )
        self.assertIs(
            self.store.get(first_b.job_id).lifecycle_state,
            RelevanceHostProjectionLifecycleState.INVALIDATED,
        )
        self.assertEqual(second_a.authorization.target_generation.generation, 2)
        self.assertEqual(
            self.store.get_latest_for_source_provider(
                source_authority_id="kernel.domain_records/core_local",
                source_corpus_id="kernel.domain_records",
                source_plugin_id="crm.records",
                provider_id="relevance.local_vector",
                provider_plugin_id="relevance.provider",
            ),
            second_a,
        )
        self.assertEqual(
            self.store.get_promoted_for_route(second_a.maintenance_route_digest),
            second_a,
        )
        self.assertIsNone(self.store.get_promoted_for_route(first_b.maintenance_route_digest))

    def test_crm_and_erp_share_corpus_without_sharing_generation_identity(self) -> None:
        crm = self._promote(metadata(1, source_plugin_id="crm.records"))
        erp = self._promote(metadata(1, source_plugin_id="erp.records"))

        self.assertEqual(crm.authorization.payload["source_corpus_id"], "kernel.domain_records")
        self.assertEqual(erp.authorization.payload["source_corpus_id"], "kernel.domain_records")
        self.assertEqual(crm.authorization.target_generation.generation, 1)
        self.assertEqual(erp.authorization.target_generation.generation, 1)
        self.assertEqual(
            self.store.get_promoted_for_route(crm.maintenance_route_digest),
            crm,
        )
        self.assertEqual(
            self.store.get_promoted_for_route(erp.maintenance_route_digest),
            erp,
        )

    def _resolve_projection(self, maintenance_route_digest: str):
        service = object.__new__(ProductionRelevanceQueryService)
        service._app_home = self.home
        service._database_sessions = SQLiteDatabaseSessionFactory(database_path(self.home))
        binding = object.__new__(RelevanceQueryLocalExecutionBinding)
        selected_records = []
        selected_coordinates = []

        def resolve_binding(*, promoted_record, source_coordinate, **_kwargs):
            selected_records.append(promoted_record)
            selected_coordinates.append(source_coordinate)
            return binding

        service._resolve_host_local_execution_binding = resolve_binding

        def scoped_coordinate(scope_digest=None):
            return SimpleNamespace(
                source_authority_id="kernel.domain_records/core_local",
                source_corpus_id="kernel.domain_records",
                corpus_revision=1,
                maintenance_authority_scope_digest=scope_digest,
                maintenance_route_digest=lambda _route: maintenance_route_digest,
                with_maintenance_authority_scope_digest=scoped_coordinate,
            )

        coordinate = scoped_coordinate()
        discovered = SimpleNamespace(scope_facts=SimpleNamespace(host_source_coordinate=coordinate))
        route = SimpleNamespace(dataset=SimpleNamespace(source_plugin_id="crm.records"))

        def matches_promoted_scope(record, *, coordinate, **_kwargs):
            return (
                getattr(coordinate, "maintenance_authority_scope_digest", None)
                == (record.authorization.payload["maintenance_authority_scope_digest"])
            )

        with (
            patch(
                "branespace.app.services.relevance.preparation.promoted_record_matches_route",
                side_effect=matches_promoted_scope,
            ),
            patch(
                "branespace.app.services.relevance.preparation.RelevanceHostLocalQueryProjection",
                side_effect=lambda **values: values,
            ),
        ):
            projection = service._resolve_host_local_projection(
                discovered,
                sealed_route=route,
            )
        self.assertEqual(selected_records, [projection["promoted_record"]])
        self.assertEqual(
            selected_coordinates[0].maintenance_authority_scope_digest,
            projection["promoted_record"].authorization.payload[
                "maintenance_authority_scope_digest"
            ],
        )
        self.assertIs(projection["source_coordinate"], selected_coordinates[0])
        return projection

    def _create(self, job_metadata):
        with self.transactions.transaction() as scope:
            job = self.runtime.create_job(
                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                payload=job_metadata.payload,
            )
            return self.store.create(
                scope=scope,
                authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                    job_id=job.id,
                    metadata=job_metadata,
                ),
                target_corpus_revision=1,
                now=NOW,
            )

    def _promote(self, job_metadata):
        record = self.store.acquire(
            job_id=(created := self._create(job_metadata)).job_id,
            authorization_digest=created.authorization_digest,
            expected_lifecycle_state=RelevanceHostProjectionLifecycleState.ACTIVE,
            expected_acquisition_generation=0,
            now=NOW,
        )
        record = self._operate(
            record,
            kind=RelevanceHostProjectionOperationKind.APPLY,
            batch=digest("1"),
        )
        record = self._operate(
            record,
            kind=RelevanceHostProjectionOperationKind.FINALIZE,
            batch=None,
        )
        reserved = self.store.reserve_promotion(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_acquisition_generation=record.acquisition_generation,
            expected_checkpoint_revision=record.checkpoint.revision,
            expected_target_revision=record.checkpoint.target_revision,
            now=NOW,
        )
        return self.store.promote(
            job_id=reserved.job_id,
            authorization_digest=reserved.authorization_digest,
            expected_acquisition_generation=reserved.acquisition_generation,
            expected_checkpoint_revision=reserved.checkpoint.revision,
            expected_target_revision=reserved.checkpoint.target_revision,
            now=NOW,
        )

    def _operate(self, record, *, kind, batch):
        self.operation_ordinal += 1
        operation_id = f"00000000-0000-4000-8000-{self.operation_ordinal:012d}"
        opened = self.store.begin_operation(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_acquisition_generation=record.acquisition_generation,
            expected_checkpoint_revision=record.checkpoint.revision,
            expected_target_revision=record.checkpoint.target_revision,
            operation_id=operation_id,
            operation_kind=kind,
            from_revision=1,
            through_revision=1,
            batch_digest=batch,
            now=NOW,
        )
        return self.store.advance_checkpoint(
            job_id=opened.job_id,
            authorization_digest=opened.authorization_digest,
            expected_acquisition_generation=opened.acquisition_generation,
            expected_checkpoint_revision=opened.checkpoint.revision,
            expected_target_revision=opened.checkpoint.target_revision,
            operation_id=operation_id,
            operation_kind=kind,
            batch_digest=batch,
            indexed_through_revision=1,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
            ranking_descriptor=opened.ranking_descriptor,
            provider_receipt_digest=digest(operation_id[-1]),
            now=NOW,
        )


def _recovery_prepared(
    *,
    route_marker: str,
    corpus_revision: int = 3,
    response=None,
) -> tuple[PreparedRelevanceHostProjectionRecovery, _Worker]:
    worker = _Worker(response)
    return (
        PreparedRelevanceHostProjectionRecovery(
            source=SimpleNamespace(source_plugin_id="crm.records"),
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


def _ordinary_prepared(*, response):
    prepared = object.__new__(PreparedRelevanceHostProjection)
    values = {
        "source": SimpleNamespace(source_plugin_id="crm.records"),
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
                binding=SimpleNamespace(vector_space=object())
            ),
        ),
        "worker": _Worker(response),
    }
    for name, value in values.items():
        object.__setattr__(prepared, name, value)
    return prepared


def _database_worker_response(*, context, record, operation, transaction_count):
    for _ in range(transaction_count):
        context.provider_database.with_transaction(lambda _database: None)
    return dict(_receipt(record=record, operation=operation).payload)


def _create_coordination(home: Path, *, target: int):
    job_metadata = metadata(1)
    with closing(connect_existing_database(database_path(home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        runtime = RuntimeService(
            runtime=SQLiteRuntimeStore(connection),
            events=SQLiteEventStore(connection),
            transactions=transactions,
        )
        store = SQLiteRelevanceHostProjectionCoordinationStore(
            connection,
            transactions=transactions,
        )
        with transactions.transaction() as scope:
            job = runtime.create_job_in_current_transaction(
                scope=scope,
                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                payload=job_metadata.payload,
                actor_id="test",
            )
            return store.create(
                scope=scope,
                authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                    job_id=job.id,
                    metadata=job_metadata,
                ),
                target_corpus_revision=target,
                now=NOW,
            )


if __name__ == "__main__":
    unittest.main()
