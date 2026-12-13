from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.relevance.persistence.projections import (
    RelevanceProjectionStorage,
)
from branespace.app.services.relevance.query.preparation import (
    ProductionRelevanceQueryService,
    RelevanceLanePreparationState,
    _LaneUnavailable,
)
from branespace.app.services.relevance.runtime.context import (
    RelevanceQueryLocalExecutionBinding,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionValidationError,
)
from tests.integration.relevance.maintenance._fixtures import (
    NOW,
    digest,
    metadata,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class HostProjectionGenerationCurrentnessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.home = initialized_home(Path(self.temporary_directory.name))
        provider = sqlite_storage_provider(self.home)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.connection = connect_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.runtime = SQLiteRuntimeStore(self.connection)
        self.store = SQLiteRelevanceHostProjectionCoordinationStore(
            self.connection,
            transactions=self.transactions,
        )
        self.operation_ordinal = 300

    def test_missing_index_makes_ranking_unavailable_without_starting_work_from_a_query(
        self,
    ) -> None:
        route = metadata(1).target_generation.maintenance_route_digest
        with self.assertRaises(_LaneUnavailable) as unavailable:
            self._resolve_projection(route)
        self.assertIs(
            unavailable.exception.state, RelevanceLanePreparationState.RANKING_UNAVAILABLE
        )
        self.assertIsNone(self.store.get_build_for_route(route))
        self.assertIsNone(self.store.get_promoted_for_route(route))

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
        provider = sqlite_storage_provider(self.home, expected_history=self.history)
        service._projection_storage = RelevanceProjectionStorage(
            self.home,
            storage_provider=provider,
            expected_history=self.history,
        )
        service._host_local_maintenance_pending = None
        service._resolve_selected_query_binding = None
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
                "branespace.app.services.relevance.query.local_execution.promoted_record_matches_route",
                side_effect=matches_promoted_scope,
            ),
            patch(
                "branespace.app.services.relevance.query.local_execution.RelevanceHostLocalQueryProjection",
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


if __name__ == "__main__":
    unittest.main()
