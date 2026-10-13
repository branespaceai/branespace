from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.relevance.maintenance.custody import (
    RelevanceHostProjectionJobCustody,
)
from branespace.app.services.relevance.maintenance.service import (
    RelevanceHostProjectionBatch,
    RelevanceHostProjectionMaintenanceService,
    RelevanceHostProjectionMaintenanceState,
    RelevanceHostProjectionRouteDrifted,
)
from branespace.app.services.relevance.maintenance.worker_protocol import (
    RelevanceHostProjectionWorkerRequest,
    build_relevance_host_projection_worker_request,
    validate_relevance_host_projection_worker_recovery,
)
from branespace.app.services.relevance.maintenance.worker_protocol import (
    validate_relevance_host_projection_worker_receipt as _validate_worker_receipt,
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
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionRankingDescriptor,
    RelevanceHostProjectionValidationError,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.relevance.maintenance._authorization_harness import (
    LegacyAuthorizedMaintenanceHarness,
)
from tests.integration.relevance.maintenance._fixtures import NOW
from tests.integration.relevance.maintenance._fixtures import (
    digest as _digest,
)
from tests.integration.relevance.maintenance._fixtures import (
    metadata as _metadata,
)
from tests.support.substrate.home import sqlite_storage_provider


class _MaintenanceHarness(
    LegacyAuthorizedMaintenanceHarness,
    RelevanceHostProjectionMaintenanceService,
):
    def __init__(
        self,
        *,
        home: Path,
        current_revision: int,
        recovered_receipts: dict[str, object] | None = None,
    ) -> None:
        self._app_home = home
        self._database_sessions = SQLiteDatabaseSessionFactory(database_path(home))
        self._job_custody = RelevanceHostProjectionJobCustody(
            home, storage_provider=sqlite_storage_provider(home)
        )
        self._clock = lambda: datetime(2026, 9, 4, 12, tzinfo=UTC)
        self._operation_counter = 0
        self._new_operation_id = self._next_operation_id
        self.current_revision = current_revision
        self.recovered_receipts = {} if recovered_receipts is None else recovered_receipts
        self.requests: list[dict[str, object]] = []
        self.batches_built = 0
        self.fail_next_execute = False
        self.fail_next_execute_uncommitted = False
        self.fail_next_recover = False
        self.fail_next_settlement = False
        self.abort_on_recovery = False
        self.unknown_on_recovery = False
        self.invalid_recovery_proof = False
        self.finalize_unavailable = False
        self.drift_after_dispatch = False
        self._drifted = False
        self.full_preparations = 0
        self.recovery_preparations = 0
        self._planner = self

    def _next_operation_id(self) -> str:
        self._operation_counter += 1
        return f"00000000-0000-4000-8000-{self._operation_counter:012d}"

    def prepare_for_record(self, record, *, require_maintenance_authorization):
        self.full_preparations += 1
        prepared = self._prepared(record)
        require_maintenance_authorization(prepared.maintenance_authority_scope)
        return prepared

    def prepare_recovery_for_record(self, record):
        self.recovery_preparations += 1
        return self._prepared(record)

    def _prepared(self, record):
        del record
        if self._drifted:
            raise RelevanceHostProjectionRouteDrifted("test route drift")
        return SimpleNamespace(
            source_coordinate=SimpleNamespace(
                corpus_revision=self.current_revision,
                authority_binding_digest=_digest("a"),
            ),
            maintenance_authority_scope=SimpleNamespace(),
            target_authority_id="crm.records/local",
        )

    def revalidate_prepared(self, *, record, prepared, require_maintenance_authorization):
        del record, prepared
        return self.prepare_for_record(
            None,
            require_maintenance_authorization=require_maintenance_authorization,
        )

    def require_supported_facets(self, prepared) -> None:
        del prepared

    def _build_batch(self, *, record, prepared):
        del prepared
        self.batches_built += 1
        return RelevanceHostProjectionBatch(
            from_revision=record.checkpoint.indexed_through_revision + 1,
            through_revision=record.checkpoint.target_corpus_revision,
            items=(),
            tombstones=(),
            batch_digest=_digest("e"),
        )

    def _invoke_worker(
        self,
        *,
        record,
        prepared,
        operation,
        request,
        require_exact_target,
    ):
        del prepared, require_exact_target
        payload = dict(request.payload)
        self.requests.append(payload)
        if payload["phase"] == "recover_receipt":
            if self.fail_next_recover:
                self.fail_next_recover = False
                raise RuntimeError("simulated unavailable receipt lookup")
            if self.abort_on_recovery:
                return validate_relevance_host_projection_worker_recovery(
                    _not_committed_outcome(
                        record=record,
                        operation=operation,
                        request=request,
                    ),
                    request=request,
                    record=record,
                    operation=operation,
                )
            if self.unknown_on_recovery:
                return validate_relevance_host_projection_worker_recovery(
                    _unknown_effect_outcome(
                        record=record,
                        operation=operation,
                        request=request,
                    ),
                    request=request,
                    record=record,
                    operation=operation,
                )
            if self.invalid_recovery_proof:
                return validate_relevance_host_projection_worker_recovery(
                    {}, request=request, record=record, operation=operation
                )
            return self.recovered_receipts[operation.operation_id]
        if self.fail_next_execute_uncommitted:
            self.fail_next_execute_uncommitted = False
            raise RuntimeError("simulated failure before provider commit")
        receipt = _receipt(
            record=record,
            operation=operation,
            finalize_unavailable=self.finalize_unavailable,
        )
        self.recovered_receipts[operation.operation_id] = receipt
        if self.fail_next_execute:
            self.fail_next_execute = False
            raise RuntimeError("simulated lost response")
        if self.drift_after_dispatch:
            self._drifted = True
        return receipt

    def _settle_receipt(self, **values):
        if self.fail_next_settlement:
            self.fail_next_settlement = False
            raise RuntimeError("simulated Core settlement failure")
        return super()._settle_receipt(**values)


class _ReconciliationHarness(_MaintenanceHarness):
    def __init__(
        self,
        *,
        home: Path,
        route_digest: str,
        descriptor: RelevanceHostProjectionRankingDescriptor,
        embedding_target_digest: str,
        embedding_binding_digest: str,
    ) -> None:
        super().__init__(home=home, current_revision=1)
        self._source = SimpleNamespace(
            source_plugin_id="crm.records",
            semantic_facets=(object(),),
        )
        self._route = SimpleNamespace(
            source_coordinate=SimpleNamespace(
                corpus_revision=1,
                source_authority_id="kernel.domain_records/core_local",
                source_corpus_id="kernel.domain_records",
                maintenance_route_digest=lambda _sealed_route: route_digest,
            ),
            sealed_route=object(),
            maintenance_authority_scope=SimpleNamespace(),
            provider_plan=SimpleNamespace(
                ranking_descriptor=descriptor,
                embedding_target_digest=embedding_target_digest,
                embedding_binding_digest=embedding_binding_digest,
            ),
        )
        self._route.embedding_preplan = self._route.provider_plan
        self.created_routes: list[object] = []
        self._job_custody = self

    def source_catalogs(self):
        return (self._source,), {self._source.source_plugin_id: (object(),)}

    def prepare_authorization_route(self, *, source, records, generation, admit_route=None):
        del admit_route
        del source, records
        if generation is not None:
            raise AssertionError("reconciliation unexpectedly found an active build")
        return self._route

    def complete_authorization_route(self, *, authorization, require_maintenance_authorization):
        require_maintenance_authorization(authorization.maintenance_authority_scope)
        return authorization

    def create_job(self, *, route, promoted, now):
        del promoted, now
        self.created_routes.append(route)
        return object()


class HostProjectionMaintenanceServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.home = Path(self.temporary_directory.name)
        initialize_selected_core(self.home)

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_promotes_shadow_generation_and_keeps_old_generation_until_cutover(
        self,
    ) -> None:
        first = self._create(_metadata(1), target=2)
        service = _MaintenanceHarness(home=self.home, current_revision=2)

        self.assertEqual(
            [service.run_once().state for _ in range(4)],
            [
                RelevanceHostProjectionMaintenanceState.APPLIED,
                RelevanceHostProjectionMaintenanceState.FINALIZED,
                RelevanceHostProjectionMaintenanceState.PROMOTION_RESERVED,
                RelevanceHostProjectionMaintenanceState.PROMOTED,
            ],
        )
        promoted_first = self._record(first.job_id)
        self.assertIs(
            promoted_first.lifecycle_state,
            RelevanceHostProjectionLifecycleState.PROMOTED,
        )
        base = promoted_first.as_promoted_base_generation()

        second = self._create(_metadata(2, base=base), target=3)
        service.current_revision = 3
        self.assertIs(service.run_once().state, RelevanceHostProjectionMaintenanceState.SEEDED)
        self.assertEqual(self._promoted().job_id, first.job_id)
        self.assertIs(service.run_once().state, RelevanceHostProjectionMaintenanceState.APPLIED)
        self.assertEqual(self._promoted().job_id, first.job_id)
        self.assertIs(service.run_once().state, RelevanceHostProjectionMaintenanceState.FINALIZED)
        self.assertEqual(self._promoted().job_id, first.job_id)
        self.assertIs(
            service.run_once().state,
            RelevanceHostProjectionMaintenanceState.PROMOTION_RESERVED,
        )
        self.assertEqual(self._promoted().job_id, first.job_id)
        self.assertIs(service.run_once().state, RelevanceHostProjectionMaintenanceState.PROMOTED)

        self.assertEqual(self._promoted().job_id, second.job_id)
        self.assertIs(
            self._record(first.job_id).lifecycle_state,
            RelevanceHostProjectionLifecycleState.INVALIDATED,
        )
        self.assertIs(self._job(second.job_id).state, JobState.COMPLETED)

    def test_lost_finalize_response_recovers_after_target_coalesces(self) -> None:
        record = self._create(_metadata(1), target=1)
        first_process = _MaintenanceHarness(home=self.home, current_revision=1)
        self.assertIs(
            first_process.run_once().state,
            RelevanceHostProjectionMaintenanceState.APPLIED,
        )
        first_process.fail_next_execute = True
        self.assertIs(
            first_process.run_once().state,
            RelevanceHostProjectionMaintenanceState.RETRY,
        )
        opened = self._record(record.job_id)
        self.assertIsNotNone(opened.inflight_operation)

        with closing(connect_existing_database(database_path(self.home))) as connection:
            store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
            store.coalesce_target(
                job_id=opened.job_id,
                authorization_digest=opened.authorization_digest,
                expected_target_revision=opened.checkpoint.target_revision,
                target_corpus_revision=2,
                now=NOW,
            )

        restarted = _MaintenanceHarness(
            home=self.home,
            current_revision=2,
            recovered_receipts=first_process.recovered_receipts,
        )
        recovered = restarted.run_once()

        self.assertIs(
            recovered.state,
            RelevanceHostProjectionMaintenanceState.RECOVERED,
        )
        self.assertEqual(restarted.batches_built, 0)
        self.assertEqual(restarted.requests[0]["phase"], "recover_receipt")
        self.assertNotIn("items", restarted.requests[0])
        self.assertNotIn("tombstones", restarted.requests[0])
        checkpoint = self._record(record.job_id).checkpoint
        self.assertEqual(checkpoint.indexed_through_revision, 1)
        self.assertEqual(checkpoint.target_corpus_revision, 2)
        self.assertIs(checkpoint.coverage, RelevanceHostProjectionCoverageState.LAGGING)
        self.assertIs(
            restarted.run_once().state,
            RelevanceHostProjectionMaintenanceState.INVALIDATED,
        )

    def test_unavailable_receipt_lookup_retries_the_exact_inflight_operation(self) -> None:
        record = self._create(_metadata(1), target=1)
        first_process = _MaintenanceHarness(home=self.home, current_revision=1)
        self.assertIs(
            first_process.run_once().state,
            RelevanceHostProjectionMaintenanceState.APPLIED,
        )
        first_process.fail_next_execute = True
        self.assertIs(
            first_process.run_once().state,
            RelevanceHostProjectionMaintenanceState.RETRY,
        )
        opened = self._record(record.job_id)
        operation = opened.inflight_operation
        assert operation is not None

        restarted = _MaintenanceHarness(
            home=self.home,
            current_revision=1,
            recovered_receipts=first_process.recovered_receipts,
        )
        restarted.fail_next_recover = True
        unavailable = restarted.run_once()

        self.assertIs(
            unavailable.state,
            RelevanceHostProjectionMaintenanceState.RETRY,
        )
        self.assertEqual((restarted.full_preparations, restarted.recovery_preparations), (0, 1))
        retained = self._record(record.job_id)
        self.assertEqual(retained.inflight_operation, operation)
        self.assertIs(
            retained.lifecycle_state,
            RelevanceHostProjectionLifecycleState.ACTIVE,
        )
        self.assertIs(self._job(record.job_id).state, JobState.RUNNING)
        self.assertEqual(restarted.requests[0]["phase"], "recover_receipt")
        self.assertNotIn("items", restarted.requests[0])
        self.assertNotIn("tombstones", restarted.requests[0])

        recovered = restarted.run_once()

        self.assertIs(
            recovered.state,
            RelevanceHostProjectionMaintenanceState.RECOVERED,
        )
        self.assertEqual(
            [request["operation_id"] for request in restarted.requests],
            [operation.operation_id, operation.operation_id],
        )
        self.assertEqual(
            [request["phase"] for request in restarted.requests],
            ["recover_receipt", "recover_receipt"],
        )
        self.assertEqual((restarted.full_preparations, restarted.recovery_preparations), (0, 2))
        self.assertIsNone(self._record(record.job_id).inflight_operation)

    def test_known_receipt_settlement_failure_recovers_without_unknown_effect(self) -> None:
        record = self._create(_metadata(1), target=1)
        service = _MaintenanceHarness(home=self.home, current_revision=1)
        service.fail_next_settlement = True

        retry = service.run_once()

        self.assertIs(retry.state, RelevanceHostProjectionMaintenanceState.RETRY)
        self.assertEqual(
            retry.reason_code,
            "relevance.maintenance.provider_receipt_settlement_retry",
        )
        opened = self._record(record.job_id)
        operation = opened.inflight_operation
        assert operation is not None
        self.assertIsNone(opened.terminal_provider_outcome)

        recovered = service.run_once()

        self.assertIs(recovered.state, RelevanceHostProjectionMaintenanceState.RECOVERED)
        settled = self._record(record.job_id)
        self.assertIsNone(settled.inflight_operation)
        self.assertEqual(settled.checkpoint.settled_operation_id, operation.operation_id)
        self.assertIsNotNone(settled.checkpoint.provider_receipt_digest)
        self.assertIsNone(settled.terminal_provider_outcome)

    def test_unavailable_finalize_receipt_is_settled_before_invalidation(self) -> None:
        record = self._create(_metadata(1), target=1)
        service = _MaintenanceHarness(home=self.home, current_revision=1)
        self.assertIs(
            service.run_once().state,
            RelevanceHostProjectionMaintenanceState.APPLIED,
        )
        service.finalize_unavailable = True

        result = service.run_once()

        self.assertIs(result.state, RelevanceHostProjectionMaintenanceState.INVALIDATED)
        self.assertEqual(
            result.reason_code,
            "relevance.maintenance.provider_finalization_unavailable",
        )
        invalidated = self._record(record.job_id)
        self.assertIs(
            invalidated.lifecycle_state,
            RelevanceHostProjectionLifecycleState.INVALIDATED,
        )
        self.assertIsNone(invalidated.inflight_operation)
        self.assertIs(
            invalidated.checkpoint.coverage,
            RelevanceHostProjectionCoverageState.PARTIAL,
        )
        self.assertIs(
            invalidated.checkpoint.settled_operation_kind,
            RelevanceHostProjectionOperationKind.FINALIZE,
        )
        self.assertIsNotNone(invalidated.checkpoint.provider_receipt_digest)
        self.assertIsNone(invalidated.terminal_provider_outcome)
        self.assertIs(self._job(record.job_id).state, JobState.FAILED)

    def test_restart_invalidates_a_durably_settled_partial_finalize(self) -> None:
        record = self._create(_metadata(1), target=1)
        service = _MaintenanceHarness(home=self.home, current_revision=1)
        self.assertIs(
            service.run_once().state,
            RelevanceHostProjectionMaintenanceState.APPLIED,
        )
        with closing(connect_existing_database(database_path(self.home))) as connection:
            store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
            current = store.get(record.job_id)
            assert current is not None
            acquired = store.acquire(
                job_id=current.job_id,
                authorization_digest=current.authorization_digest,
                expected_lifecycle_state=current.lifecycle_state,
                expected_acquisition_generation=current.acquisition_generation,
                now=NOW,
            )
            opened = store.begin_operation(
                job_id=acquired.job_id,
                authorization_digest=acquired.authorization_digest,
                expected_acquisition_generation=acquired.acquisition_generation,
                expected_checkpoint_revision=acquired.checkpoint.revision,
                expected_target_revision=acquired.checkpoint.target_revision,
                operation_id="00000000-0000-4000-8000-000000000191",
                operation_kind=RelevanceHostProjectionOperationKind.FINALIZE,
                from_revision=1,
                through_revision=1,
                batch_digest=None,
                now=NOW,
            )
            assert opened.inflight_operation is not None
            partial = store.advance_checkpoint(
                job_id=opened.job_id,
                authorization_digest=opened.authorization_digest,
                expected_acquisition_generation=opened.acquisition_generation,
                expected_checkpoint_revision=opened.checkpoint.revision,
                expected_target_revision=opened.checkpoint.target_revision,
                operation_id=opened.inflight_operation.operation_id,
                operation_kind=RelevanceHostProjectionOperationKind.FINALIZE,
                batch_digest=None,
                indexed_through_revision=1,
                coverage=RelevanceHostProjectionCoverageState.PARTIAL,
                ranking_descriptor=opened.ranking_descriptor,
                provider_receipt_digest=_digest("6"),
                now=NOW,
            )
        self.assertIsNone(partial.inflight_operation)

        restarted = _MaintenanceHarness(home=self.home, current_revision=1)
        result = restarted.run_once()

        self.assertIs(result.state, RelevanceHostProjectionMaintenanceState.INVALIDATED)
        self.assertEqual(restarted.requests, [])
        invalidated = self._record(record.job_id)
        self.assertIs(
            invalidated.lifecycle_state,
            RelevanceHostProjectionLifecycleState.INVALIDATED,
        )
        self.assertIs(
            invalidated.checkpoint.coverage,
            RelevanceHostProjectionCoverageState.PARTIAL,
        )
        self.assertIsNotNone(invalidated.checkpoint.provider_receipt_digest)
        self.assertIs(self._job(record.job_id).state, JobState.FAILED)

    def test_terminal_not_committed_recovery_invalidates_without_checkpoint_advance(
        self,
    ) -> None:
        record = self._create(_metadata(1), target=1)
        first_process = _MaintenanceHarness(home=self.home, current_revision=1)
        first_process.fail_next_execute_uncommitted = True

        self.assertIs(
            first_process.run_once().state,
            RelevanceHostProjectionMaintenanceState.RETRY,
        )
        opened = self._record(record.job_id)
        operation = opened.inflight_operation
        assert operation is not None

        restarted = _MaintenanceHarness(home=self.home, current_revision=1)
        restarted.abort_on_recovery = True
        result = restarted.run_once()

        self.assertIs(result.state, RelevanceHostProjectionMaintenanceState.INVALIDATED)
        self.assertEqual(
            result.reason_code,
            "relevance.maintenance.provider_operation_not_committed",
        )
        invalidated = self._record(record.job_id)
        self.assertIs(
            invalidated.lifecycle_state,
            RelevanceHostProjectionLifecycleState.INVALIDATED,
        )
        self.assertEqual(invalidated.inflight_operation, operation)
        self.assertEqual(invalidated.terminal_provider_outcome, "not_committed")
        self.assertIsNotNone(invalidated.terminal_provider_outcome_digest)
        self.assertEqual(invalidated.checkpoint.revision, 0)
        self.assertEqual(invalidated.checkpoint.indexed_through_revision, 0)
        self.assertIsNone(invalidated.checkpoint.provider_receipt_digest)
        self.assertIs(self._job(record.job_id).state, JobState.FAILED)
        self.assertEqual(
            [request["phase"] for request in restarted.requests],
            ["recover_receipt"],
        )

    def test_unknown_embedding_effect_freezes_generation_without_automatic_retry(
        self,
    ) -> None:
        record = self._create(_metadata(1), target=1)
        first_process = _MaintenanceHarness(home=self.home, current_revision=1)
        first_process.fail_next_execute = True
        self.assertIs(
            first_process.run_once().state,
            RelevanceHostProjectionMaintenanceState.RETRY,
        )
        opened = self._record(record.job_id)
        operation = opened.inflight_operation
        assert operation is not None

        restarted = _MaintenanceHarness(home=self.home, current_revision=1)
        restarted.unknown_on_recovery = True
        result = restarted.run_once()

        self.assertIs(result.state, RelevanceHostProjectionMaintenanceState.OUTCOME_UNKNOWN)
        self.assertFalse(result.more_work)
        frozen = self._record(record.job_id)
        self.assertIs(
            frozen.lifecycle_state,
            RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN,
        )
        self.assertEqual(frozen.inflight_operation, operation)
        self.assertEqual(frozen.terminal_provider_outcome, "outcome_unknown")
        self.assertIsNotNone(frozen.terminal_provider_outcome_digest)
        self.assertEqual(frozen.checkpoint.revision, 0)
        self.assertIsNone(frozen.checkpoint.provider_receipt_digest)
        self.assertIs(self._job(record.job_id).state, JobState.RUNNING)
        self.assertIs(
            restarted.run_once().state,
            RelevanceHostProjectionMaintenanceState.IDLE,
        )
        drifted_route = _ReconciliationHarness(
            home=self.home,
            route_digest=_digest("0"),
            descriptor=frozen.ranking_descriptor,
            embedding_target_digest=_digest("0"),
            embedding_binding_digest=_digest("1"),
        )
        reconciliation = drifted_route.reconcile()
        self.assertEqual(reconciliation.created, 0)
        self.assertEqual(reconciliation.unavailable, 1)
        self.assertEqual(drifted_route.created_routes, [])

    def test_malformed_recovery_proof_freezes_instead_of_retrying_forever(self) -> None:
        record = self._create(_metadata(1), target=1)
        first_process = _MaintenanceHarness(home=self.home, current_revision=1)
        first_process.fail_next_execute = True
        self.assertIs(first_process.run_once().state, RelevanceHostProjectionMaintenanceState.RETRY)
        opened = self._record(record.job_id)
        operation = opened.inflight_operation
        assert operation is not None

        restarted = _MaintenanceHarness(home=self.home, current_revision=1)
        restarted.invalid_recovery_proof = True
        result = restarted.run_once()

        self.assertIs(result.state, RelevanceHostProjectionMaintenanceState.OUTCOME_UNKNOWN)
        self.assertFalse(result.more_work)
        frozen = self._record(record.job_id)
        self.assertEqual(frozen.inflight_operation, operation)
        self.assertEqual(frozen.terminal_provider_outcome, "outcome_unknown")
        self.assertIsNotNone(frozen.terminal_provider_outcome_digest)

    def test_route_drift_with_inflight_operation_freezes_instead_of_invalidating(
        self,
    ) -> None:
        record = self._create(_metadata(1), target=1)
        service = _MaintenanceHarness(home=self.home, current_revision=1)
        service.fail_next_execute = True
        self.assertIs(
            service.run_once().state,
            RelevanceHostProjectionMaintenanceState.RETRY,
        )
        operation = self._record(record.job_id).inflight_operation
        assert operation is not None
        request_count = len(service.requests)
        service._drifted = True

        result = service.run_once()

        self.assertIs(result.state, RelevanceHostProjectionMaintenanceState.OUTCOME_UNKNOWN)
        self.assertFalse(result.more_work)
        frozen = self._record(record.job_id)
        self.assertIs(
            frozen.lifecycle_state,
            RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN,
        )
        self.assertEqual(frozen.inflight_operation, operation)
        self.assertEqual(frozen.terminal_provider_outcome, "outcome_unknown")
        self.assertIsNone(frozen.invalidated_at)
        self.assertEqual(len(service.requests), request_count)
        self.assertIs(self._job(record.job_id).state, JobState.RUNNING)

    def test_terminal_recovery_proof_requires_every_exact_operation_fence(self) -> None:
        record = self._create(_metadata(1), target=1)
        first_process = _MaintenanceHarness(home=self.home, current_revision=1)
        first_process.fail_next_execute_uncommitted = True
        self.assertIs(
            first_process.run_once().state,
            RelevanceHostProjectionMaintenanceState.RETRY,
        )
        opened = self._record(record.job_id)
        operation = opened.inflight_operation
        assert operation is not None
        request = build_relevance_host_projection_worker_request(
            storage=first_process._storage,
            record=opened,
            prepared=first_process.prepare_for_record(
                opened, require_maintenance_authorization=lambda _scope: None
            ),
            operation=operation,
            phase="recover_receipt",
            batch=None,
        )
        self.assertEqual(
            {
                field: request.payload[field]
                for field in (
                    "privacy_scope_digest",
                    "tenant_scope_digest",
                    "authority_binding_digest",
                    "provider_runtime_artifact_digest",
                )
            },
            {
                "privacy_scope_digest": _digest("3"),
                "tenant_scope_digest": _digest("4"),
                "authority_binding_digest": _digest("a"),
                "provider_runtime_artifact_digest": _digest("2"),
            },
        )
        valid = _not_committed_outcome(
            record=opened,
            operation=operation,
            request=request,
        )

        drifted_payloads: list[tuple[str, dict[str, object]]] = []
        for label, field_name, changed in (
            ("request", "recovery_request_digest", _digest("1")),
            ("operation route", "operation_route_digest", _digest("2")),
            ("maintenance route", "maintenance_route_digest", _digest("3")),
            ("generation", "target_generation_digest", _digest("4")),
            ("ranking", "ranking_descriptor_digest", _digest("5")),
            ("operation digest", "operation_digest", _digest("6")),
        ):
            payload = deepcopy(valid)
            payload[field_name] = changed
            drifted_payloads.append((label, payload))
        for label, field_name, changed in (
            ("operation id", "operation_id", "00000000-0000-4000-8000-999999999999"),
            ("operation kind", "operation_kind", "finalize"),
            ("corpus", "canonical_corpus_revision", 2),
            ("batch", "batch_digest", _digest("7")),
        ):
            request_payload = dict(request.payload)
            request_payload[field_name] = changed
            drifted_request = RelevanceHostProjectionWorkerRequest(request_payload)
            with (
                self.subTest(label=label),
                self.assertRaisesRegex(RuntimeError, "recovery outcome is invalid"),
            ):
                validate_relevance_host_projection_worker_recovery(
                    valid,
                    request=drifted_request,
                    record=opened,
                    operation=operation,
                )

        for label, payload in drifted_payloads:
            with (
                self.subTest(label=label),
                self.assertRaisesRegex(RuntimeError, "recovery outcome is invalid"),
            ):
                validate_relevance_host_projection_worker_recovery(
                    payload,
                    request=request,
                    record=opened,
                    operation=operation,
                )
        retained = self._record(record.job_id)
        self.assertIs(
            retained.lifecycle_state,
            RelevanceHostProjectionLifecycleState.ACTIVE,
        )
        self.assertEqual(retained.inflight_operation, operation)
        self.assertIsNone(retained.terminal_provider_outcome_digest)

    def test_route_drift_after_provider_receipt_invalidates_generation(self) -> None:
        record = self._create(_metadata(1), target=1)
        service = _MaintenanceHarness(home=self.home, current_revision=1)
        service.drift_after_dispatch = True

        result = service.run_once()

        self.assertIs(
            result.state,
            RelevanceHostProjectionMaintenanceState.INVALIDATED,
        )
        self.assertIs(
            self._record(record.job_id).lifecycle_state,
            RelevanceHostProjectionLifecycleState.INVALIDATED,
        )
        self.assertIs(self._job(record.job_id).state, JobState.FAILED)

    def test_reconciliation_defers_changed_target_or_binding_until_explicit_reindex(
        self,
    ) -> None:
        self._create(_metadata(1), target=1)
        promoter = _MaintenanceHarness(home=self.home, current_revision=1)
        self.assertEqual(
            [promoter.run_once().state for _ in range(4)],
            [
                RelevanceHostProjectionMaintenanceState.APPLIED,
                RelevanceHostProjectionMaintenanceState.FINALIZED,
                RelevanceHostProjectionMaintenanceState.PROMOTION_RESERVED,
                RelevanceHostProjectionMaintenanceState.PROMOTED,
            ],
        )
        promoted = self._promoted()
        candidate_descriptor = replace(
            promoted.ranking_descriptor,
            index_generation=2,
        )

        unchanged = _ReconciliationHarness(
            home=self.home,
            route_digest=promoted.maintenance_route_digest,
            descriptor=candidate_descriptor,
            embedding_target_digest=promoted.authorization.payload["embedding_target_digest"],
            embedding_binding_digest=promoted.authorization.payload["embedding_binding_digest"],
        )
        self.assertEqual(unchanged.reconcile().created, 0)

        for field_name, changed_digest in (
            ("embedding_target_digest", _digest("0")),
            ("embedding_binding_digest", _digest("1")),
        ):
            with self.subTest(field_name=field_name):
                values = {
                    "embedding_target_digest": promoted.authorization.payload[
                        "embedding_target_digest"
                    ],
                    "embedding_binding_digest": promoted.authorization.payload[
                        "embedding_binding_digest"
                    ],
                }
                values[field_name] = changed_digest
                drifted = _ReconciliationHarness(
                    home=self.home,
                    route_digest=promoted.maintenance_route_digest,
                    descriptor=candidate_descriptor,
                    **values,
                )
                self.assertEqual(drifted.reconcile().created, 0)
                self.assertEqual(drifted.created_routes, [])
                self.assertEqual(self._promoted().job_id, promoted.job_id)

    def test_generic_invalidation_cannot_erase_an_inflight_operation(self) -> None:
        record = self._create(_metadata(1), target=1)
        service = _MaintenanceHarness(home=self.home, current_revision=1)
        service.fail_next_execute = True
        self.assertIs(
            service.run_once().state,
            RelevanceHostProjectionMaintenanceState.RETRY,
        )
        opened = self._record(record.job_id)
        operation = opened.inflight_operation
        assert operation is not None
        with closing(connect_existing_database(database_path(self.home))) as connection:
            store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
            with self.assertRaisesRegex(
                RelevanceHostProjectionValidationError,
                "requires an exact recovery outcome",
            ):
                store.invalidate(
                    job_id=opened.job_id,
                    authorization_digest=opened.authorization_digest,
                    expected_lifecycle_state=opened.lifecycle_state,
                    expected_acquisition_generation=opened.acquisition_generation,
                    expected_checkpoint_revision=opened.checkpoint.revision,
                    expected_target_revision=opened.checkpoint.target_revision,
                    now=NOW,
                )

        retained = self._record(record.job_id)
        self.assertIs(retained.lifecycle_state, RelevanceHostProjectionLifecycleState.ACTIVE)
        self.assertEqual(retained.inflight_operation, operation)

    def _create(self, metadata, *, target: int):
        with closing(connect_existing_database(database_path(self.home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            runtime_store = SQLiteRuntimeStore(connection)
            runtime = RuntimeService(
                runtime=runtime_store,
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
                    payload=metadata.payload,
                    actor_id="test",
                )
                return store.create(
                    scope=scope,
                    authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                        job_id=job.id,
                        metadata=metadata,
                    ),
                    target_corpus_revision=target,
                    now=NOW,
                )

    def _record(self, job_id: str):
        with closing(connect_existing_database(database_path(self.home))) as connection:
            record = SQLiteRelevanceHostProjectionCoordinationStore(connection).get(job_id)
        assert record is not None
        return record

    def _promoted(self):
        with closing(connect_existing_database(database_path(self.home))) as connection:
            record = SQLiteRelevanceHostProjectionCoordinationStore(
                connection
            ).get_promoted_for_route(_metadata(1).target_generation.maintenance_route_digest)
        assert record is not None
        return record

    def _job(self, job_id: str):
        with closing(connect_existing_database(database_path(self.home))) as connection:
            job = SQLiteRuntimeStore(connection).get_job(job_id)
        assert job is not None
        return job


def _receipt(*, record, operation, finalize_unavailable: bool = False):
    if operation.operation_kind is RelevanceHostProjectionOperationKind.SEED:
        assert record.base_generation is not None
        indexed = record.base_generation.indexed_through_revision
        readiness = "indexing"
    elif operation.operation_kind is RelevanceHostProjectionOperationKind.APPLY:
        indexed = operation.through_revision
        readiness = "indexing"
    else:
        indexed = operation.through_revision
        readiness = "unavailable" if finalize_unavailable else "ready"
    coverage = (
        "partial"
        if finalize_unavailable
        else ("complete" if indexed == operation.target_corpus_revision else "lagging")
    )
    return _validate_worker_receipt(
        {
            "schema_id": "relevance.projection.host_local.provider_receipt.v1",
            "schema_version": 1,
            "operation_id": operation.operation_id,
            "operation_kind": operation.operation_kind.value,
            "batch_digest": operation.batch_digest,
            "target_generation": dict(record.authorization.target_generation.payload),
            "target_generation_digest": record.target_generation_digest,
            "canonical_corpus_revision": operation.target_corpus_revision,
            "indexed_through_revision": indexed,
            "coverage": coverage,
            "readiness": readiness,
            "ranking_descriptor": dict(record.ranking_descriptor.payload),
        },
        record=record,
        operation=operation,
    )


def _not_committed_outcome(*, record, operation, request):
    return {
        "schema_id": "relevance.projection.host_local.provider_recovery_outcome.v1",
        "schema_version": 1,
        "outcome": "not_committed",
        "operation_state": "aborted",
        "recovery_request_digest": request.digest,
        "operation_digest": operation.digest,
        "operation_route_digest": record.operation_route_digest,
        "maintenance_route_digest": record.maintenance_route_digest,
        "target_generation_digest": record.target_generation_digest,
        "ranking_descriptor_digest": record.ranking_descriptor.digest,
    }


def _unknown_effect_outcome(*, record, operation, request):
    payload = _not_committed_outcome(
        record=record,
        operation=operation,
        request=request,
    )
    payload["outcome"] = "outcome_unknown"
    payload["operation_state"] = "effect_unresolved"
    return payload
