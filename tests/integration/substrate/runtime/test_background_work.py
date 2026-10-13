from __future__ import annotations

import hashlib
import tempfile
import unittest
import uuid
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.substrate_inspection.work.dtos import (
    BackgroundWorkInvalidRequest,
    BackgroundWorkUnavailable,
)
from branespace.app.services.substrate_inspection.work.queries import read_background_work
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.memory.revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sessions.session_turns import new_worker_generation_id
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorization,
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.memory.revectorization_primitives import MEMORY_REVECTORIZE_JOB_TYPE
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionJobAuthorization,
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperationKind,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.relevance.maintenance._fixtures import NOW, metadata
from tests.support.agents.runs.session_service import configured_service, create_and_submit
from tests.support.memory.revectorization.acquisition import _parts


class BackgroundWorkTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.service, self.preset_id, self.preset_revision = configured_service(
            Path(temporary.name)
        )
        self.home = self.service.app_home
        self.path = database_path(self.home)
        self.provider = SQLiteConversationStorageProvider(self.path)

    def _job(self, *, job_type="fixture.work", payload=None, state=JobState.QUEUED):
        with closing(connect_database(self.path)) as connection:
            service = RuntimeService(
                runtime=SQLiteRuntimeStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            job = service.create_job(job_type=job_type, payload=payload or {}, actor_id=None)
            if state is not JobState.QUEUED:
                job = service.transition_job(job_id=job.id, state=JobState.RUNNING, actor_id=None)
            if state not in {JobState.QUEUED, JobState.RUNNING}:
                job = service.transition_job(job_id=job.id, state=state, actor_id=None)
            return job

    def _turn(self, suffix="one"):
        return create_and_submit(
            self.service,
            preset_id=self.preset_id,
            preset_revision=self.preset_revision,
            suffix=suffix,
        )

    def test_old_completed_history_does_not_consume_active_page_and_reads_are_read_only(self):
        for _ in range(105):
            self._job(state=JobState.COMPLETED)
        active = [self._job() for _ in range(3)]
        with closing(connect_database(self.path)) as connection:
            # Equal creation times exercise the stable identity tie-breaker.
            connection.execute("UPDATE jobs SET created_at = ?", (NOW,))
            connection.commit()
        before = hashlib.sha256(self.path.read_bytes()).hexdigest()
        first = read_background_work(self.home, storage_provider=self.provider, limit=2)
        second = read_background_work(
            self.home, storage_provider=self.provider, limit=2, cursor=first.next_cursor
        )
        self.assertEqual(first.total_count, 3)
        self.assertTrue(first.has_more)
        self.assertFalse(second.has_more)
        self.assertIsNone(second.next_cursor)
        self.assertCountEqual(
            [i.job_id for i in (*first.items, *second.items)], [j.id for j in active]
        )
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), before)
        self.assertEqual(
            read_background_work(self.home, storage_provider=self.provider).items,
            (*first.items, *second.items),
        )
        self.assertTrue(first.observed_at.endswith("Z"))

    def test_accepted_turn_exists_before_job_and_discloses_no_request_contents(self):
        turn = self._turn("private request")
        (item,) = read_background_work(self.home, storage_provider=self.provider).items
        self.assertEqual(
            (item.key, item.kind, item.owner_state),
            (f"turn:{turn.turn_id}", "agent_turn", "queued"),
        )
        self.assertEqual(item.session_id, turn.session_id)
        self.assertIsNone(item.job_id)
        self.assertIsNone(item.progress)
        self.assertNotIn("private request", repr(asdict(item)))

    def _linked_turn(
        self, *, suffix="linked", state="running", job_state=JobState.RUNNING, claimed=None
    ):
        turn = claimed
        if turn is None:
            turn = self._turn(suffix)
            self.service.claim_next_turn(generation_id=new_worker_generation_id())
        job = self._job(job_type="agent.run.v1", state=job_state)
        with closing(connect_database(self.path)) as connection:
            runtime = SQLiteRuntimeStore(connection)
            run = runtime.create_run(job_id=job.id)
            move = runtime.create_move(run_id=run.id, move_type="fixture", payload={})
            # Controlled durable-owner projection fixture: no inference/effects.
            connection.execute(
                """UPDATE conversation_agent_turns SET state = ?, job_id = ?, run_id = ?,
                   move_id = ?, agent_run_invocation_id = ?, terminal_at = ? WHERE turn_id = ?""",
                (
                    state,
                    job.id,
                    run.id,
                    move.id,
                    str(uuid.uuid4()),
                    None if state == "running" else "2099-01-01T00:00:00.000Z",
                    turn.turn_id,
                ),
            )
            connection.commit()
        return turn, job, run

    def test_exact_link_deduplicates_and_owner_uncertainty_dominates_job_running(self):
        turn, job, _ = self._linked_turn(state="outcome_unknown")
        page = read_background_work(self.home, storage_provider=self.provider)
        self.assertEqual(page.total_count, 1)
        (item,) = page.items
        self.assertEqual((item.turn_id, item.job_id), (turn.turn_id, job.id))
        self.assertEqual((item.owner_state, item.job_state), ("outcome_unknown", "running"))
        self.assertEqual(
            item, read_background_work(self.home, storage_provider=self.provider).items[0]
        )

    def test_running_turn_remains_when_its_job_already_completed(self):
        _, job, _ = self._linked_turn(job_state=JobState.COMPLETED)
        (item,) = read_background_work(self.home, storage_provider=self.provider).items
        self.assertEqual(
            (item.owner_state, item.job_state, item.job_id), ("running", "completed", job.id)
        )

    def test_live_page_completion_and_new_admission_do_not_repeat_old_items(self):
        jobs = [self._job() for _ in range(3)]
        first = read_background_work(self.home, storage_provider=self.provider, limit=1)
        pending = {job.id for job in jobs} - {first.items[0].job_id}
        with closing(connect_database(self.path)) as connection:
            connection.execute(
                "UPDATE jobs SET state='completed' WHERE id=?", (first.items[0].job_id,)
            )
            connection.commit()
        added = self._job()
        following = read_background_work(
            self.home, storage_provider=self.provider, cursor=first.next_cursor
        )
        self.assertCountEqual([item.job_id for item in following.items], [*pending, added.id])
        self.assertEqual(following.total_count, 3)

    def test_ambiguous_and_mismatched_owner_links_fail_closed(self):
        # Claim both valid owners before deliberately corrupting either projection.
        first, second = self._turn("first"), self._turn("second")
        for _ in (first, second):
            self.service.claim_next_turn(generation_id=new_worker_generation_id())
        first, job, run = self._linked_turn(claimed=first)
        second, _, _ = self._linked_turn(claimed=second)
        with closing(connect_database(self.path)) as connection:
            connection.execute(
                "UPDATE conversation_agent_turns SET job_id=? WHERE turn_id=?",
                (job.id, second.turn_id),
            )
            connection.commit()
        with self.assertRaises(BackgroundWorkUnavailable):
            read_background_work(self.home, storage_provider=self.provider, limit=1)
        with closing(connect_database(self.path)) as connection:
            connection.execute(
                "UPDATE conversation_agent_turns SET job_id=NULL, run_id=NULL, move_id=NULL WHERE turn_id=?",
                (second.turn_id,),
            )
            other = SQLiteRuntimeStore(connection).create_job(job_type="fixture", payload={})
            connection.execute("UPDATE runs SET job_id=? WHERE id=?", (other.id, run.id))
            connection.commit()
        with self.assertRaises(BackgroundWorkUnavailable):
            read_background_work(self.home, storage_provider=self.provider)

        with closing(connect_database(self.path)) as connection:
            # A terminal historical Turn must still conflict with an active Turn
            # claiming the same completed Job, despite active-only membership.
            connection.execute("UPDATE runs SET job_id=? WHERE id=?", (job.id, run.id))
            connection.execute("UPDATE jobs SET state='completed' WHERE id=?", (job.id,))
            connection.execute(
                "UPDATE conversation_agent_turns SET job_id=?, state='cancelled', "
                "terminal_at='2099-01-01T00:00:00.000Z' WHERE turn_id=?",
                (job.id, second.turn_id),
            )
            connection.commit()
        with self.assertRaises(BackgroundWorkUnavailable):
            read_background_work(self.home, storage_provider=self.provider)

    def test_deleted_agent_owner_does_not_claim_execution_or_known_outcome(self):
        turn, job, _ = self._linked_turn(state="outcome_unknown")
        with closing(connect_database(self.path)) as connection:
            connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id=?", (turn.turn_id,)
            )
            connection.commit()
        (item,) = read_background_work(self.home, storage_provider=self.provider).items
        self.assertEqual(
            (item.job_id, item.owner_state, item.job_state),
            (job.id, "owner_unavailable", "running"),
        )
        self.assertIsNone(item.session_id)

    def test_relevance_finalization_and_unknown_keep_real_coverage(self):
        descriptor = metadata(1)
        job = self._job(job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE, payload=descriptor.payload)
        with closing(connect_database(self.path)) as connection:
            transactions = SQLiteUnitOfWork(connection)
            with transactions.transaction() as scope:
                SQLiteRelevanceHostProjectionCoordinationStore(
                    connection, transactions=transactions
                ).create(
                    scope=scope,
                    authorization=RelevanceHostProjectionJobAuthorization.from_metadata(
                        job_id=job.id, metadata=descriptor
                    ),
                    target_corpus_revision=0,
                    now=NOW,
                )
        (item,) = read_background_work(self.home, storage_provider=self.provider).items
        self.assertEqual((item.kind, item.owner_state), ("relevance_index", "finalizing"))
        self.assertEqual(
            asdict(item.progress), {"unit": "source_revisions", "completed": 0, "total": 0}
        )
        with closing(connect_database(self.path)) as connection:
            SQLiteRuntimeStore(connection).update_job_state(job_id=job.id, state=JobState.RUNNING)
            store = SQLiteRelevanceHostProjectionCoordinationStore(connection)
            record = store.get(job.id)
            store.acquire(
                job_id=job.id,
                authorization_digest=record.authorization_digest,
                expected_lifecycle_state=RelevanceHostProjectionLifecycleState.ACTIVE,
                expected_acquisition_generation=0,
                now=NOW,
            )
            opened = store.begin_operation(
                job_id=job.id,
                authorization_digest=record.authorization_digest,
                expected_acquisition_generation=1,
                expected_checkpoint_revision=0,
                expected_target_revision=0,
                operation_id=str(uuid.uuid4()),
                operation_kind=RelevanceHostProjectionOperationKind.FINALIZE,
                from_revision=0,
                through_revision=0,
                batch_digest=None,
                now=NOW,
            )
            store.freeze_after_unknown_provider_effect(
                job_id=job.id,
                authorization_digest=record.authorization_digest,
                expected_lifecycle_state=RelevanceHostProjectionLifecycleState.ACTIVE,
                expected_acquisition_generation=1,
                expected_checkpoint_revision=0,
                expected_target_revision=0,
                expected_inflight_operation=opened.inflight_operation,
                terminal_provider_outcome_digest="sha256:" + "6" * 64,
                now=NOW,
            )
        (item,) = read_background_work(self.home, storage_provider=self.provider).items
        self.assertEqual(item.owner_state, "outcome_unknown")

    def test_memory_owner_cancellation_is_indeterminate_without_plugin_calls(self):
        parts = _parts()
        job = self._job(job_type=MEMORY_REVECTORIZE_JOB_TYPE, payload=parts.metadata.payload)
        authorization = MemoryRevectorizeJobAuthorization.from_parts(
            job_id=job.id,
            job_metadata=parts.metadata,
            binding=parts.binding,
            authority_scope=parts.scope,
        )
        with closing(connect_database(self.path)) as connection:
            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            store.create(authorization=authorization, now=NOW)
            store.transition(
                job_id=job.id,
                authorization_digest=authorization.digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                expected_acquisition_generation=0,
                state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                now=NOW,
            )
        with patch(
            "branespace.app.services.memory.revectorizations.operator.queries.resolve_activated_connection_type",
            side_effect=AssertionError("No plugin resolution"),
        ):
            (item,) = read_background_work(self.home, storage_provider=self.provider).items
        self.assertEqual(
            (item.kind, item.owner_state), ("memory_revectorization", "cancel_requested")
        )
        self.assertIsNone(item.progress)

    def test_missing_known_owner_and_bad_input_are_not_empty_success(self):
        for limit in (0, 101, True, "2"):
            with self.subTest(limit=limit), self.assertRaises(BackgroundWorkInvalidRequest):
                read_background_work(self.home, storage_provider=self.provider, limit=limit)
        for cursor in ("", "!", "a" * 4097, 3):
            with (
                self.subTest(cursor=repr(cursor)[:20]),
                self.assertRaises(BackgroundWorkInvalidRequest),
            ):
                read_background_work(self.home, storage_provider=self.provider, cursor=cursor)
        self._job(job_type=RELEVANCE_HOST_PROJECTION_JOB_TYPE, payload=metadata(1).payload)
        with self.assertRaises(BackgroundWorkUnavailable):
            read_background_work(self.home, storage_provider=self.provider)
