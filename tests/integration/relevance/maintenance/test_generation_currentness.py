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
    RelevanceHostProjectionMaintenanceUnavailable,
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
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionLifecycleState,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.relevance.maintenance._fixtures import (
    NOW,
    digest,
    metadata,
)
from tests.integration.relevance.maintenance.test_service import (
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
                "branespace.app.services.relevance.maintenance.worker_protocol."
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
                "branespace.app.services.relevance.maintenance.worker_protocol."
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

    def test_source_growth_after_dispatch_keeps_the_validated_receipt(self) -> None:
        record = self._open_unresolved_operation()
        operation = record.inflight_operation
        assert operation is not None

        def complete_after_source_growth(_request, _context):
            prepared.source_coordinate.corpus_revision = 2
            return dict(_receipt(record=record, operation=operation).payload)

        prepared = _ordinary_prepared(response=complete_after_source_growth)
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
        prefix = "branespace.app.services.relevance.maintenance.worker_protocol."
        with (
            patch(prefix + "prepare_relevance_provider_database_binding", return_value=object()),
            patch(prefix + "open_relevance_provider_database_controller", return_value=object()),
            patch(
                prefix + "_seal_relevance_host_projection_worker_context", return_value=_Context()
            ),
            patch(prefix + "require_relevance_host_projection_maintenance_authorization"),
        ):
            receipt = invoker.invoke(
                record=record,
                prepared=prepared,
                operation=operation,
                request=request,
                require_exact_target=True,
            )
            self.assertEqual(receipt.indexed_through_revision, 1)
            self.assertEqual(prepared.worker.calls, 1)
            # Growth was allowed only after the known receipt, never before
            # a new dispatch sealed to an obsolete source target.
            with self.assertRaises(RelevanceHostProjectionMaintenanceUnavailable):
                invoker.invoke(
                    record=record,
                    prepared=prepared,
                    operation=operation,
                    request=request,
                    require_exact_target=True,
                )
            self.assertEqual(prepared.worker.calls, 1)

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
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "prepare_relevance_provider_database_binding",
                return_value=object(),
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "open_relevance_provider_database_controller",
                side_effect=open_database,
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "_seal_relevance_host_projection_worker_context",
                side_effect=lambda **values: _DatabaseContext(values["provider_database"]),
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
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
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "prepare_relevance_provider_database_binding",
                return_value=object(),
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "open_relevance_provider_database_controller",
                side_effect=lambda *, binding, revalidate: _RevalidatingDatabase(revalidate),
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "_seal_relevance_host_projection_worker_context",
                side_effect=lambda **values: _DatabaseContext(values["provider_database"]),
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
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
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "prepare_relevance_provider_database_binding",
                return_value=object(),
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "open_relevance_provider_database_controller",
                side_effect=lambda *, binding, revalidate: _RevalidatingDatabase(revalidate),
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "_seal_relevance_host_projection_worker_context",
                side_effect=lambda **values: _DatabaseContext(
                    values["provider_database"],
                    embed_documents=values["embed_documents"],
                ),
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "_invoke_presealed_model_embedding",
                side_effect=invoke_embedding,
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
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
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "prepare_relevance_provider_database_binding",
                return_value=object(),
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "open_relevance_provider_database_controller",
                side_effect=lambda *, binding, revalidate: _RevalidatingDatabase(revalidate),
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "_seal_relevance_host_projection_worker_context",
                side_effect=lambda **values: _DatabaseContext(values["provider_database"]),
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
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
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "prepare_relevance_provider_database_binding",
                return_value=object(),
            ) as prepare_database,
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "open_relevance_provider_database_controller",
                return_value=object(),
            ) as open_database,
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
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
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "prepare_relevance_provider_database_binding",
                return_value=object(),
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
                "open_relevance_provider_database_controller",
                return_value=object(),
            ),
            patch(
                "branespace.app.services.relevance.maintenance.worker_protocol."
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
                "branespace.app.services.relevance.maintenance.planning.lifecycle_records_for_home",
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
