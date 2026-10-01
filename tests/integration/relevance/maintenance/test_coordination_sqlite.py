from __future__ import annotations

import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import JobState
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
    TransactionCommitOutcomeUnknownError,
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


class SQLiteHostProjectionCoordinationTests(unittest.TestCase):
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

    def tearDown(self) -> None:
        self.connection.close()
        self.temporary_directory.cleanup()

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
        opened = self.store.begin_operation(
            job_id=acquired.job_id,
            authorization_digest=acquired.authorization_digest,
            expected_acquisition_generation=1,
            expected_checkpoint_revision=0,
            expected_target_revision=0,
            operation_id=operation_id,
            operation_kind=RelevanceHostProjectionOperationKind.APPLY,
            from_revision=1,
            through_revision=2,
            batch_digest=_digest("e"),
            now=NOW,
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
        with self.assertRaisesRegex(
            RelevanceHostProjectionValidationError,
            "entire sealed batch",
        ):
            self.store.advance_checkpoint(
                job_id=reacquired.job_id,
                authorization_digest=reacquired.authorization_digest,
                expected_acquisition_generation=2,
                expected_checkpoint_revision=0,
                expected_target_revision=1,
                operation_id=operation_id,
                operation_kind=RelevanceHostProjectionOperationKind.APPLY,
                batch_digest=_digest("e"),
                indexed_through_revision=1,
                coverage=RelevanceHostProjectionCoverageState.LAGGING,
                ranking_descriptor=reacquired.ranking_descriptor,
                provider_receipt_digest=_digest("f"),
                now=NOW,
            )
        settled = self.store.advance_checkpoint(
            job_id=reacquired.job_id,
            authorization_digest=reacquired.authorization_digest,
            expected_acquisition_generation=2,
            expected_checkpoint_revision=0,
            expected_target_revision=1,
            operation_id=operation_id,
            operation_kind=RelevanceHostProjectionOperationKind.APPLY,
            batch_digest=_digest("e"),
            indexed_through_revision=2,
            coverage=RelevanceHostProjectionCoverageState.LAGGING,
            ranking_descriptor=reacquired.ranking_descriptor,
            provider_receipt_digest=_digest("f"),
            now=NOW,
        )
        replay = self.store.advance_checkpoint(
            job_id=settled.job_id,
            authorization_digest=settled.authorization_digest,
            expected_acquisition_generation=2,
            expected_checkpoint_revision=0,
            expected_target_revision=1,
            operation_id=operation_id,
            operation_kind=RelevanceHostProjectionOperationKind.APPLY,
            batch_digest=_digest("e"),
            indexed_through_revision=2,
            coverage=RelevanceHostProjectionCoverageState.LAGGING,
            ranking_descriptor=settled.ranking_descriptor,
            provider_receipt_digest=_digest("f"),
            now=NOW,
        )
        self.assertEqual(replay, settled)
        with self.assertRaises(RelevanceHostProjectionValidationError):
            self.store.advance_checkpoint(
                job_id=settled.job_id,
                authorization_digest=settled.authorization_digest,
                expected_acquisition_generation=2,
                expected_checkpoint_revision=0,
                expected_target_revision=1,
                operation_id=operation_id,
                operation_kind=RelevanceHostProjectionOperationKind.APPLY,
                batch_digest=_digest("e"),
                indexed_through_revision=2,
                coverage=RelevanceHostProjectionCoverageState.PARTIAL,
                ranking_descriptor=settled.ranking_descriptor,
                provider_receipt_digest=_digest("f"),
                now=NOW,
            )

    def test_checkpoint_and_promotion_keep_enclosing_transaction_rollback(self) -> None:
        record = self._acquire(self._create(_metadata(1), target=0))
        with (
            self.assertRaisesRegex(RuntimeError, "outer rollback"),
            self.transactions.transaction(),
        ):
            finalized = self._operate(
                record,
                operation_id="00000000-0000-4000-8000-000000000192",
                kind=RelevanceHostProjectionOperationKind.FINALIZE,
                start=0,
                through=0,
                batch=None,
                indexed=0,
                coverage=RelevanceHostProjectionCoverageState.COMPLETE,
            )
            promoted = self._promote(finalized)
            self.assertEqual(
                promoted.lifecycle_state, RelevanceHostProjectionLifecycleState.PROMOTED
            )
            raise RuntimeError("outer rollback")
        self.assertEqual(self.store.get(record.job_id), record)
        self.assertIsNone(self.store.get_promoted_for_route(record.maintenance_route_digest))

    def test_lost_checkpoint_commit_acknowledgement_is_not_safe_write_deferral(self) -> None:
        record = self._acquire(self._create(_metadata(1), target=0))

        class LostCheckpointCommit:
            settling = False

            def __getattr__(_self, name):
                return getattr(self.connection, name)

            def execute(_self, statement, *args):
                result = self.connection.execute(statement, *args)
                if "provider_receipt_digest = ?" in statement:
                    _self.settling = True
                if statement == "COMMIT" and _self.settling:
                    raise OSError("checkpoint commit acknowledgement lost")
                return result

        self.store._connection = LostCheckpointCommit()
        with self.assertRaises(TransactionCommitOutcomeUnknownError):
            self._operate(
                record,
                operation_id="00000000-0000-4000-8000-000000000193",
                kind=RelevanceHostProjectionOperationKind.FINALIZE,
                start=0,
                through=0,
                batch=None,
                indexed=0,
                coverage=RelevanceHostProjectionCoverageState.COMPLETE,
            )
        self.store._connection = self.connection
        settled = self.store.get(record.job_id)
        self.assertIsNone(settled.inflight_operation)
        self.assertEqual(settled.checkpoint.revision, 1)
        self.assertEqual(
            settled.checkpoint.settled_operation_id, "00000000-0000-4000-8000-000000000193"
        )

    def test_zero_target_still_requires_finalize_before_promotion(self) -> None:
        record = self._acquire(self._create(_metadata(1), target=0))
        with self.assertRaisesRegex(
            RelevanceHostProjectionValidationError,
            "settled finalization",
        ):
            self.store.reserve_promotion(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                expected_acquisition_generation=1,
                expected_checkpoint_revision=0,
                expected_target_revision=0,
                now=NOW,
            )
        finalized = self._operate(
            record,
            operation_id="00000000-0000-4000-8000-000000000163",
            kind=RelevanceHostProjectionOperationKind.FINALIZE,
            start=0,
            through=0,
            batch=None,
            indexed=0,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
        )
        promoted = self._promote(finalized)
        self.assertEqual(
            self.store.get_promoted_for_route(promoted.maintenance_route_digest),
            promoted,
        )

    def test_target_coalescing_during_finalize_settles_lagging_then_continues(self) -> None:
        record = self._acquire(self._create(_metadata(1), target=2))
        record = self._operate(
            record,
            operation_id="00000000-0000-4000-8000-000000000175",
            kind=RelevanceHostProjectionOperationKind.APPLY,
            start=1,
            through=2,
            batch=_digest("6"),
            indexed=2,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
        )
        operation_id = "00000000-0000-4000-8000-000000000176"
        opened = self.store.begin_operation(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_acquisition_generation=1,
            expected_checkpoint_revision=1,
            expected_target_revision=0,
            operation_id=operation_id,
            operation_kind=RelevanceHostProjectionOperationKind.FINALIZE,
            from_revision=2,
            through_revision=2,
            batch_digest=None,
            now=NOW,
        )
        opened = self.store.coalesce_target(
            job_id=opened.job_id,
            authorization_digest=opened.authorization_digest,
            expected_target_revision=0,
            target_corpus_revision=3,
            now=NOW,
        )
        lagging = self.store.advance_checkpoint(
            job_id=opened.job_id,
            authorization_digest=opened.authorization_digest,
            expected_acquisition_generation=1,
            expected_checkpoint_revision=1,
            expected_target_revision=1,
            operation_id=operation_id,
            operation_kind=RelevanceHostProjectionOperationKind.FINALIZE,
            batch_digest=None,
            indexed_through_revision=2,
            coverage=RelevanceHostProjectionCoverageState.LAGGING,
            ranking_descriptor=opened.ranking_descriptor,
            provider_receipt_digest=_digest("7"),
            now=NOW,
        )
        with self.assertRaisesRegex(
            RelevanceHostProjectionValidationError,
            "settled finalization",
        ):
            self.store.reserve_promotion(
                job_id=lagging.job_id,
                authorization_digest=lagging.authorization_digest,
                expected_acquisition_generation=1,
                expected_checkpoint_revision=2,
                expected_target_revision=1,
                now=NOW,
            )
        lagging = self._operate(
            lagging,
            operation_id="00000000-0000-4000-8000-000000000177",
            kind=RelevanceHostProjectionOperationKind.APPLY,
            start=3,
            through=3,
            batch=_digest("8"),
            indexed=3,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
        )
        lagging = self._operate(
            lagging,
            operation_id="00000000-0000-4000-8000-000000000178",
            kind=RelevanceHostProjectionOperationKind.FINALIZE,
            start=3,
            through=3,
            batch=None,
            indexed=3,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
        )
        self.assertEqual(self._promote(lagging).checkpoint.target_corpus_revision, 3)

    def test_zero_watermark_base_still_seeds_before_successor_finalization(self) -> None:
        first = self._acquire(self._create(_metadata(1), target=0))
        first = self._operate(
            first,
            operation_id="00000000-0000-4000-8000-000000000171",
            kind=RelevanceHostProjectionOperationKind.FINALIZE,
            start=0,
            through=0,
            batch=None,
            indexed=0,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
        )
        first = self._promote(first)
        second = self._acquire(
            self._create(
                _metadata(2, base=first.as_promoted_base_generation()),
                target=0,
            )
        )
        second = self._operate(
            second,
            operation_id="00000000-0000-4000-8000-000000000172",
            kind=RelevanceHostProjectionOperationKind.SEED,
            start=0,
            through=0,
            batch=None,
            indexed=0,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
        )
        second = self._operate(
            second,
            operation_id="00000000-0000-4000-8000-000000000173",
            kind=RelevanceHostProjectionOperationKind.FINALIZE,
            start=0,
            through=0,
            batch=None,
            indexed=0,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
        )
        self.assertEqual(self._promote(second).checkpoint.target_corpus_revision, 0)

    def test_invalidation_blocks_pending_replay_and_generation_reuse(self) -> None:
        record = self._acquire(self._create(_metadata(1), target=1))
        operation_id = "00000000-0000-4000-8000-000000000174"
        opened = self.store.begin_operation(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_acquisition_generation=1,
            expected_checkpoint_revision=0,
            expected_target_revision=0,
            operation_id=operation_id,
            operation_kind=RelevanceHostProjectionOperationKind.APPLY,
            from_revision=1,
            through_revision=1,
            batch_digest=_digest("4"),
            now=NOW,
        )
        operation = opened.inflight_operation
        assert operation is not None
        invalidated = self.store.invalidate_after_terminal_provider_outcome(
            job_id=opened.job_id,
            authorization_digest=opened.authorization_digest,
            expected_lifecycle_state=RelevanceHostProjectionLifecycleState.ACTIVE,
            expected_acquisition_generation=1,
            expected_checkpoint_revision=0,
            expected_target_revision=0,
            expected_inflight_operation=operation,
            terminal_provider_outcome="not_committed",
            terminal_provider_outcome_digest=_digest("5"),
            now=NOW,
        )
        self.assertIsNotNone(invalidated.inflight_operation)
        with self.assertRaisesRegex(RelevanceHostProjectionValidationError, "active"):
            self.store.begin_operation(
                job_id=invalidated.job_id,
                authorization_digest=invalidated.authorization_digest,
                expected_acquisition_generation=1,
                expected_checkpoint_revision=0,
                expected_target_revision=0,
                operation_id=operation_id,
                operation_kind=RelevanceHostProjectionOperationKind.APPLY,
                from_revision=1,
                through_revision=1,
                batch_digest=_digest("4"),
                now=NOW,
            )
        self.runtime.update_job_state(
            job_id=invalidated.job_id,
            state=JobState.FAILED,
        )
        self.assertEqual(
            self.store.get_latest_for_route(invalidated.maintenance_route_digest),
            invalidated,
        )
        with self.assertRaises(RelevanceHostProjectionValidationError):
            self._create(_metadata(1), target=1)
        with self.assertRaises(RelevanceHostProjectionValidationError):
            self._create(_metadata(1, privacy_character="6"), target=1)
        replacement = self._create(_metadata(2, runtime_character="6"), target=1)
        self.assertEqual(
            self.store.get_latest_for_route(replacement.maintenance_route_digest),
            replacement,
        )
        self.assertEqual(
            self.store.get_latest_for_source_provider(
                source_authority_id="kernel.domain_records/core_local",
                source_corpus_id="kernel.domain_records",
                source_plugin_id="crm.records",
                provider_id="relevance.local_vector",
                provider_plugin_id="relevance.provider",
            ),
            replacement,
        )

    def test_terminal_provider_outcome_invalidation_fences_exact_inflight_operation(
        self,
    ) -> None:
        record = self._acquire(self._create(_metadata(1), target=1))
        opened = self.store.begin_operation(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_acquisition_generation=1,
            expected_checkpoint_revision=0,
            expected_target_revision=0,
            operation_id="00000000-0000-4000-8000-000000000184",
            operation_kind=RelevanceHostProjectionOperationKind.APPLY,
            from_revision=1,
            through_revision=1,
            batch_digest=_digest("4"),
            now=NOW,
        )
        operation = opened.inflight_operation
        assert operation is not None
        call = {
            "job_id": opened.job_id,
            "authorization_digest": opened.authorization_digest,
            "expected_lifecycle_state": RelevanceHostProjectionLifecycleState.ACTIVE,
            "expected_acquisition_generation": 1,
            "expected_checkpoint_revision": 0,
            "expected_target_revision": 0,
            "terminal_provider_outcome": "not_committed",
            "terminal_provider_outcome_digest": _digest("5"),
            "now": NOW,
        }

        with self.assertRaisesRegex(
            RelevanceHostProjectionValidationError,
            "in-flight operation",
        ):
            self.store.invalidate_after_terminal_provider_outcome(
                expected_inflight_operation=replace(
                    operation,
                    operation_id="00000000-0000-4000-8000-000000000185",
                ),
                **call,
            )
        self.assertIs(
            self.store.get(opened.job_id).lifecycle_state,
            RelevanceHostProjectionLifecycleState.ACTIVE,
        )

        with self.assertRaisesRegex(
            RelevanceHostProjectionValidationError,
            "lost its exact fence",
        ):
            self.store.invalidate_after_terminal_provider_outcome(
                expected_inflight_operation=operation,
                **{**call, "expected_acquisition_generation": 2},
            )

        invalidated = self.store.invalidate_after_terminal_provider_outcome(
            expected_inflight_operation=operation,
            **call,
        )
        self.assertEqual(invalidated.inflight_operation, operation)
        self.assertEqual(invalidated.terminal_provider_outcome, "not_committed")
        self.assertEqual(
            invalidated.terminal_provider_outcome_digest,
            _digest("5"),
        )
        self.assertEqual(invalidated.checkpoint.revision, 0)
        self.assertIsNone(invalidated.checkpoint.provider_receipt_digest)
        self.assertEqual(
            self.store.invalidate_after_terminal_provider_outcome(
                expected_inflight_operation=operation,
                **call,
            ),
            invalidated,
        )

    def test_nondispatch_abort_preserves_a_previously_completed_checkpoint(self) -> None:
        completed = self._operate(
            self._acquire(self._create(_metadata(1), target=2)),
            operation_id="00000000-0000-4000-8000-000000000193",
            kind=RelevanceHostProjectionOperationKind.APPLY,
            start=1,
            through=1,
            batch=_digest("4"),
            indexed=1,
            coverage=RelevanceHostProjectionCoverageState.LAGGING,
        )
        opened = self.store.begin_operation(
            job_id=completed.job_id,
            authorization_digest=completed.authorization_digest,
            expected_acquisition_generation=completed.acquisition_generation,
            expected_checkpoint_revision=completed.checkpoint.revision,
            expected_target_revision=completed.checkpoint.target_revision,
            operation_id="00000000-0000-4000-8000-000000000194",
            operation_kind=RelevanceHostProjectionOperationKind.APPLY,
            from_revision=2,
            through_revision=2,
            batch_digest=_digest("5"),
            now=NOW,
        )
        invalidated = self.store.invalidate_after_terminal_provider_outcome(
            job_id=opened.job_id,
            authorization_digest=opened.authorization_digest,
            expected_lifecycle_state=opened.lifecycle_state,
            expected_acquisition_generation=opened.acquisition_generation,
            expected_checkpoint_revision=opened.checkpoint.revision,
            expected_target_revision=opened.checkpoint.target_revision,
            expected_inflight_operation=opened.inflight_operation,
            terminal_provider_outcome="not_committed",
            terminal_provider_outcome_digest=_digest("6"),
            now=NOW,
        )
        self.assertEqual(invalidated.checkpoint, completed.checkpoint)
        self.assertEqual(invalidated.inflight_operation, opened.inflight_operation)
        self.assertEqual(invalidated.terminal_provider_outcome, "not_committed")
        self.assertIs(
            invalidated.lifecycle_state, RelevanceHostProjectionLifecycleState.INVALIDATED
        )
        reopened = connect_database(database_path(self.home))
        try:
            self.assertEqual(
                SQLiteRelevanceHostProjectionCoordinationStore(reopened).get(opened.job_id),
                invalidated,
            )
        finally:
            reopened.close()

    def test_unknown_effect_freeze_blocks_successor_but_not_another_route(self) -> None:
        record = self._acquire(self._create(_metadata(1), target=1))
        opened = self.store.begin_operation(
            job_id=record.job_id,
            authorization_digest=record.authorization_digest,
            expected_acquisition_generation=1,
            expected_checkpoint_revision=0,
            expected_target_revision=0,
            operation_id="00000000-0000-4000-8000-000000000186",
            operation_kind=RelevanceHostProjectionOperationKind.APPLY,
            from_revision=1,
            through_revision=1,
            batch_digest=_digest("4"),
            now=NOW,
        )
        operation = opened.inflight_operation
        assert operation is not None

        frozen = self.store.freeze_after_unknown_provider_effect(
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

        self.assertIs(
            frozen.lifecycle_state,
            RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN,
        )
        self.assertEqual(frozen.inflight_operation, operation)
        self.assertEqual(frozen.terminal_provider_outcome, "outcome_unknown")
        self.assertIsNone(frozen.invalidated_at)
        self.assertEqual(frozen.checkpoint.revision, 0)
        self.assertIsNone(frozen.checkpoint.provider_receipt_digest)
        self.assertEqual(
            self.store.freeze_after_unknown_provider_effect(
                job_id=opened.job_id,
                authorization_digest=opened.authorization_digest,
                expected_lifecycle_state=RelevanceHostProjectionLifecycleState.ACTIVE,
                expected_acquisition_generation=1,
                expected_checkpoint_revision=0,
                expected_target_revision=0,
                expected_inflight_operation=operation,
                terminal_provider_outcome_digest=_digest("6"),
                now=NOW,
            ),
            frozen,
        )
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

    def test_promoted_base_is_seeded_before_delta_and_successor_replaces_it(self) -> None:
        first = self._acquire(self._create(_metadata(1), target=2))
        first = self._operate(
            first,
            operation_id="00000000-0000-4000-8000-000000000164",
            kind=RelevanceHostProjectionOperationKind.APPLY,
            start=1,
            through=2,
            batch=_digest("1"),
            indexed=2,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
        )
        first = self._operate(
            first,
            operation_id="00000000-0000-4000-8000-000000000165",
            kind=RelevanceHostProjectionOperationKind.FINALIZE,
            start=2,
            through=2,
            batch=None,
            indexed=2,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
        )
        first = self._promote(first)
        base = first.as_promoted_base_generation()
        second = self._acquire(self._create(_metadata(2, base=base), target=3))
        with self.assertRaisesRegex(RelevanceHostProjectionValidationError, "seed"):
            self.store.begin_operation(
                job_id=second.job_id,
                authorization_digest=second.authorization_digest,
                expected_acquisition_generation=1,
                expected_checkpoint_revision=0,
                expected_target_revision=0,
                operation_id="00000000-0000-4000-8000-000000000166",
                operation_kind=RelevanceHostProjectionOperationKind.APPLY,
                from_revision=1,
                through_revision=3,
                batch_digest=_digest("2"),
                now=NOW,
            )
        second = self._operate(
            second,
            operation_id="00000000-0000-4000-8000-000000000167",
            kind=RelevanceHostProjectionOperationKind.SEED,
            start=0,
            through=2,
            batch=None,
            indexed=2,
            coverage=RelevanceHostProjectionCoverageState.LAGGING,
        )
        second = self._operate(
            second,
            operation_id="00000000-0000-4000-8000-000000000168",
            kind=RelevanceHostProjectionOperationKind.APPLY,
            start=3,
            through=3,
            batch=_digest("3"),
            indexed=3,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
        )
        second = self._operate(
            second,
            operation_id="00000000-0000-4000-8000-000000000169",
            kind=RelevanceHostProjectionOperationKind.FINALIZE,
            start=3,
            through=3,
            batch=None,
            indexed=3,
            coverage=RelevanceHostProjectionCoverageState.COMPLETE,
        )
        second = self._promote(second)
        self.assertEqual(
            self.store.get(first.job_id).lifecycle_state,
            RelevanceHostProjectionLifecycleState.INVALIDATED,
        )
        self.runtime.update_job_state(job_id=first.job_id, state=JobState.COMPLETED)
        self.assertEqual(
            self.store.get_promoted_for_route(second.maintenance_route_digest),
            second,
        )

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
