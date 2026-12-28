from __future__ import annotations

import tempfile
import threading
import unittest

from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionJobMetadata,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperationKind,
    RelevanceHostProjectionValidationError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionScopeError,
)
from tests.integration.relevance.maintenance._fixtures import (
    NOW,
)
from tests.integration.relevance.maintenance._fixtures import (
    authorization_for as _authorization_for,
)
from tests.integration.relevance.maintenance._fixtures import (
    digest as _digest,
)
from tests.integration.relevance.maintenance._fixtures import (
    metadata as _metadata,
)
from tests.support.substrate.home import sqlite_schema_home


class SQLiteHostProjectionCoordinationTests(unittest.TestCase):
    def setUp(self) -> None:
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.home = sqlite_schema_home(root, directory=".")
        self.connection = connect_database(database_path(self.home))
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.runtime = SQLiteRuntimeStore(self.connection)
        self.store = SQLiteRelevanceHostProjectionCoordinationStore(
            self.connection,
            transactions=self.transactions,
        )

    def tearDown(self) -> None:
        self.connection.close()

    def test_recoverable_work_rotates_to_the_least_recently_acquired_job(self):
        self._create(_metadata(1, source_plugin_id="example.first"), target=1)
        self._create(_metadata(1, source_plugin_id="example.second"), target=1)
        order = [record.job_id for record in self.store.list_recoverable(limit=2)]
        acquired = []
        for tick in range(6):
            record = self.store.list_recoverable(limit=1)[0]
            acquired.append(record.job_id)
            self.store.acquire(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_lifecycle_state=record.lifecycle_state,
                expected_acquisition_generation=record.acquisition_generation,
                now=f"2026-09-04T12:00:00.{tick:03d}Z",
            )
        self.assertEqual(acquired, order * 3)

    def test_create_is_atomic_and_acquisition_has_one_cas_winner(self) -> None:
        metadata = _metadata(1)
        with self.assertRaises(TransactionScopeError):
            self.store.create(  # type: ignore[arg-type]
                scope=None,
                authorization=_authorization_for(metadata),
                target_corpus_revision=2,
                now=NOW,
            )
        record = self._create(metadata, target=2)
        before = self.connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_type = ?",
            (RELEVANCE_HOST_PROJECTION_JOB_TYPE,),
        ).fetchone()[0]
        with (
            self.assertRaises(RelevanceHostProjectionValidationError),
            self.transactions.transaction() as scope,
        ):
            job = self.runtime.create_job(
                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                payload=_metadata(2).payload,
            )
            self.store.create(
                scope=scope,
                authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                    job_id=job.id,
                    metadata=_metadata(2),
                ),
                target_corpus_revision=2,
                now=NOW,
            )
        after = self.connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_type = ?",
            (RELEVANCE_HOST_PROJECTION_JOB_TYPE,),
        ).fetchone()[0]
        self.assertEqual(after, before)

        barrier = threading.Barrier(2)
        outcomes: list[str] = []

        def acquire() -> None:
            connection = connect_database(database_path(self.home))
            try:
                store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
                barrier.wait()
                try:
                    acquired = store.acquire(
                        job_id=record.job_id,
                        authorization_digest=record.authorization_digest,
                        expected_lifecycle_state=(RelevanceHostProjectionLifecycleState.ACTIVE),
                        expected_acquisition_generation=0,
                        now=NOW,
                    )
                except RelevanceHostProjectionValidationError:
                    outcomes.append("lost")
                else:
                    outcomes.append(f"won:{acquired.acquisition_generation}")
            finally:
                connection.close()

        threads = [threading.Thread(target=acquire) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertCountEqual(outcomes, ["won:1", "lost"])

    def test_concurrent_route_drift_cannot_reuse_one_source_provider_generation(self) -> None:
        barrier = threading.Barrier(2)
        outcomes: list[str] = []

        def create(runtime_character: str) -> None:
            connection = connect_database(database_path(self.home))
            try:
                transactions = SQLiteUnitOfWork(connection)
                runtime = SQLiteRuntimeStore(connection)
                store = SQLiteRelevanceHostProjectionCoordinationStore(
                    connection,
                    transactions=transactions,
                )
                metadata = _metadata(1, runtime_character=runtime_character)
                barrier.wait()
                try:
                    with transactions.transaction() as scope:
                        job = runtime.create_job(
                            job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                            payload=metadata.payload,
                        )
                        store.create(
                            scope=scope,
                            authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                                job_id=job.id,
                                metadata=metadata,
                            ),
                            target_corpus_revision=1,
                            now=NOW,
                        )
                except RelevanceHostProjectionValidationError:
                    outcomes.append("lost")
                else:
                    outcomes.append("won")
            finally:
                connection.close()

        threads = [threading.Thread(target=create, args=(character,)) for character in ("2", "6")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertCountEqual(outcomes, ["won", "lost"])

    def test_inflight_apply_survives_restart_coalescing_and_exact_replay(self) -> None:
        record = self._create(_metadata(1), target=2)
        acquired = self._acquire(record)
        operation_id = "00000000-0000-4000-8000-000000000162"
        opened = self._begin_first_apply(
            acquired,
            operation_id=operation_id,
            through=2,
            batch=_digest("e"),
        )
        coalesced = self.store.coalesce_target(
            job_id=opened.job_id,
            authorization_digest=opened.authorization_digest,
            expected_target_revision=0,
            target_corpus_revision=3,
            now=NOW,
        )
        self.assertEqual(coalesced.checkpoint.revision, 0)
        self.assertEqual(coalesced.checkpoint.target_revision, 1)
        self.assertEqual(coalesced.inflight_operation, opened.inflight_operation)

        self.connection.close()
        self.connection = connect_database(database_path(self.home))
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.runtime = SQLiteRuntimeStore(self.connection)
        self.store = SQLiteRelevanceHostProjectionCoordinationStore(
            self.connection,
            transactions=self.transactions,
        )
        recovered = self.store.list_recoverable(limit=10)[0]
        reacquired = self.store.acquire(
            job_id=recovered.job_id,
            authorization_digest=recovered.authorization_digest,
            expected_lifecycle_state=RelevanceHostProjectionLifecycleState.ACTIVE,
            expected_acquisition_generation=1,
            now=NOW,
        )
        self.assertEqual(reacquired.inflight_operation, opened.inflight_operation)

        def advance(record, *, indexed: int, coverage: RelevanceHostProjectionCoverageState):
            return self.store.advance_checkpoint(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_acquisition_generation=2,
                expected_checkpoint_revision=0,
                expected_target_revision=1,
                operation_id=operation_id,
                operation_kind=RelevanceHostProjectionOperationKind.APPLY,
                batch_digest=_digest("e"),
                indexed_through_revision=indexed,
                coverage=coverage,
                ranking_descriptor=record.ranking_descriptor,
                provider_receipt_digest=_digest("f"),
                now=NOW,
            )

        with self.assertRaisesRegex(
            RelevanceHostProjectionValidationError,
            "entire sealed batch",
        ):
            advance(
                reacquired,
                indexed=1,
                coverage=RelevanceHostProjectionCoverageState.LAGGING,
            )
        settled = advance(
            reacquired,
            indexed=2,
            coverage=RelevanceHostProjectionCoverageState.LAGGING,
        )
        replay = advance(
            settled,
            indexed=2,
            coverage=RelevanceHostProjectionCoverageState.LAGGING,
        )
        self.assertEqual(replay, settled)
        with self.assertRaises(RelevanceHostProjectionValidationError):
            advance(
                settled,
                indexed=2,
                coverage=RelevanceHostProjectionCoverageState.PARTIAL,
            )

    def test_unknown_effect_freeze_blocks_successor_but_not_another_route(self) -> None:
        record = self._acquire(self._create(_metadata(1), target=1))
        opened = self._begin_first_apply(
            record,
            operation_id="00000000-0000-4000-8000-000000000186",
            through=1,
            batch=_digest("4"),
        )
        operation = opened.inflight_operation
        assert operation is not None

        def freeze():
            return self.store.freeze_after_unknown_provider_effect(
                job_id=opened.job_id,
                authorization_digest=opened.authorization_digest,
                expected_lifecycle_state=RelevanceHostProjectionLifecycleState.ACTIVE,
                expected_acquisition_generation=1,
                expected_checkpoint_revision=0,
                expected_target_revision=0,
                expected_inflight_operation=operation,
                terminal_provider_outcome_digest=_digest("6"),
                now=NOW,
            )

        frozen = freeze()

        self.assertIs(
            frozen.lifecycle_state,
            RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN,
        )
        self.assertEqual(frozen.inflight_operation, operation)
        self.assertEqual(frozen.terminal_provider_outcome, "outcome_unknown")
        self.assertIsNone(frozen.invalidated_at)
        self.assertEqual(frozen.checkpoint.revision, 0)
        self.assertIsNone(frozen.checkpoint.provider_receipt_digest)
        self.assertEqual(freeze(), frozen)
        self.assertEqual(self.store.get_build_for_route(frozen.maintenance_route_digest), frozen)
        self.assertEqual(
            self.store.get_build_for_source(
                source_authority_id=frozen.authorization.payload["source_authority_id"],
                source_corpus_id=frozen.authorization.payload["source_corpus_id"],
                source_plugin_id=frozen.authorization.payload["source_plugin_id"],
            ),
            frozen,
        )
        with self.assertRaises(RelevanceHostProjectionValidationError):
            self._create(_metadata(2), target=1)
        with self.assertRaises(RelevanceHostProjectionValidationError):
            self._create(_metadata(2, privacy_character="6"), target=1)

        other_route = self._create(_metadata(1, source_plugin_id="erp.records"), target=1)
        self.assertEqual(
            self.store.get_latest_for_source_provider(
                source_authority_id="kernel.domain_records/core_local",
                source_corpus_id="kernel.domain_records",
                source_plugin_id="erp.records",
                provider_id="relevance.local_vector",
                provider_plugin_id="relevance.provider",
            ),
            other_route,
        )
        recoverable = self.store.list_recoverable(limit=10)
        self.assertEqual(tuple(item.job_id for item in recoverable), (other_route.job_id,))

    def test_live_job_without_coordination_fails_recovery_closed(self) -> None:
        self.runtime.create_job(
            job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE,
            payload=_metadata(1).payload,
        )
        with self.assertRaisesRegex(
            RelevanceHostProjectionValidationError,
            "lacks exact coordination",
        ):
            self.store.list_recoverable(limit=10)

    def _create(
        self,
        metadata: RelevanceHostProjectionJobMetadata,
        *,
        target: int,
    ):
        with self.transactions.transaction() as scope:
            job = self.runtime.create_job(
                job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE,
                payload=metadata.payload,
            )
            authorization = RelevanceHostProjectionJobAuthorization.from_metadata(
                job_id=job.id,
                metadata=metadata,
            )
            return self.store.create(
                scope=scope,
                authorization=authorization,
                target_corpus_revision=target,
                now=NOW,
            )

    def _acquire(self, record):
        return self.store.acquire(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_lifecycle_state=RelevanceHostProjectionLifecycleState.ACTIVE,
            expected_acquisition_generation=0,
            now=NOW,
        )

    def _begin_first_apply(self, record, *, operation_id: str, through: int, batch: str):
        return self.store.begin_operation(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_acquisition_generation=1,
            expected_checkpoint_revision=0,
            expected_target_revision=0,
            operation_id=operation_id,
            operation_kind=RelevanceHostProjectionOperationKind.APPLY,
            from_revision=1,
            through_revision=through,
            batch_digest=batch,
            now=NOW,
        )

    def _finalize(self, record, *, operation_id: str, revision: int):
        return self._operate(
            record,
            operation_id=operation_id,
            kind=RelevanceHostProjectionOperationKind.FINALIZE,
            start=revision,
            through=revision,
            batch=None,
            indexed=revision,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
        )

    def _operate(
        self,
        record,
        *,
        operation_id: str,
        kind: RelevanceHostProjectionOperationKind,
        start: int,
        through: int,
        batch: str | None,
        indexed: int,
        coverage: RelevanceHostProjectionCoverageState,
    ):
        opened = self.store.begin_operation(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_acquisition_generation=record.acquisition_generation,
            expected_checkpoint_revision=record.checkpoint.revision,
            expected_target_revision=record.checkpoint.target_revision,
            operation_id=operation_id,
            operation_kind=kind,
            from_revision=start,
            through_revision=through,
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
            indexed_through_revision=indexed,
            coverage=coverage,
            ranking_descriptor=opened.ranking_descriptor,
            provider_receipt_digest=_digest(operation_id[-1]),
            now=NOW,
        )

    def _promote(self, record):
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


if __name__ == "__main__":
    unittest.main()
