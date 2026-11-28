"""Focused invariant tests for H-14 Memory rebuild recovery and status truthfulness."""

from __future__ import annotations

import struct
import unittest
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid4, uuid5

from branespace.app.server.features.operational_status.composition import AppOperationalEndpoint
from branespace.app.services.memory.provider_databases.rebuild_binding import (
    SelectedMemoryRebuildController,
)
from branespace.app.services.memory.revectorizations.execution import dispatch_fence
from branespace.app.services.memory.revectorizations.execution.acquisition import (
    _acquire_memory_revectorization_job,
    _MemoryRevectorizationJobAcquisitionLane,
    _MemoryRevectorizationJobAcquisitionResultState,
)
from branespace.app.services.memory.revectorizations.execution.driver import (
    _MemoryRevectorizationJobDriveState,
)
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.ports.memory.corpus import MemoryCorpusGeneration
from branespace.kernel.ports.memory.rebuild import MemoryRebuildRecord
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.memory.revectorization_execution import (
    test_selected_actual_rebuild as _rebuild,
)
from tests.integration.memory.revectorization_lifecycle import (
    test_http_memory_revectorizations as http,
)
from tests.support.memory.revectorization import start as source

_LEGACY_ACQUIRED_AT = "2026-11-28T00:00:00Z"


class SelectedRebuildInvariantsTests(unittest.TestCase):
    """Real Memory plugin invariants for upgrade safety, status accuracy, and page settlement."""

    facts = _rebuild.SelectedActualRebuildTests.facts
    publish = _rebuild.SelectedActualRebuildTests.publish
    endpoint = _rebuild.SelectedActualRebuildTests.endpoint
    queue_http = _rebuild.SelectedActualRebuildTests.queue_http
    work = _rebuild.SelectedActualRebuildTests.work
    assert_terminal = _rebuild.SelectedActualRebuildTests.assert_terminal
    _client = _rebuild.SelectedActualRebuildTests._client
    reopen = _rebuild.SelectedActualRebuildTests.reopen
    setup_storage = _rebuild.SelectedActualRebuildTests.setup_storage
    setUp = _rebuild.SelectedActualRebuildTests.setUp
    target = _rebuild.SelectedActualRebuildTests.target
    remount = _rebuild.SelectedActualRebuildTests.remount
    corpus_state = _rebuild.SelectedActualRebuildTests.corpus_state
    model_calls = _rebuild.SelectedActualRebuildTests.model_calls
    _install_counting_embedding_provider = (
        _rebuild.SelectedActualRebuildTests._install_counting_embedding_provider
    )
    _run_fresh_worker = _rebuild.SelectedActualRebuildTests._run_fresh_worker

    def _operational_status(self) -> dict[str, object]:
        endpoint = AppOperationalEndpoint(
            app_home=self.home,
            mounted_runtime=self.fixture.mounted_runtime,
            plugin_source_roots=(self.fixture.source_root,),
            storage_provider=self.reopen(),
        )
        return endpoint.status()

    def _queue_http_with_key(self, idempotency_key: str) -> str:
        body = {
            "memory_provider_id": source.MEMORY_PROVIDER_ID,
            "memory_scope_id": source.MEMORY_SCOPE_ID,
            "expected_settings_revision": self.fixture.settings_revision,
        }
        with self._client(self.endpoint()) as client, self.target():
            preview = client.post(http.PATH + "/preview", headers=http.AUTHORIZATION, json=body)
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(preview.json()["result_state"], "ready", preview.text)
            body["approved_rebuild_digest"] = preview.json()["approval_digest"]
            response = client.post(
                http.PATH,
                headers=http.AUTHORIZATION | {"Idempotency-Key": idempotency_key},
                json=body,
            )
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()["result_state"], "queued", response.text)
            return response.json()["job_id"]

    def _cancel_http(self, job_id: str, idempotency_key: str) -> None:
        with self._client(self.endpoint()) as client:
            response = client.post(
                f"{http.PATH}/{job_id}/cancel",
                headers=http.AUTHORIZATION | {"Idempotency-Key": idempotency_key},
            )
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()["result_state"], "cancel_requested")

    def _simulate_legacy_acquired_job(self, job_id: str, *, commit_first_batch: bool) -> None:
        """Create the exact durable state left by unfenced legacy Core (936c9535e)."""
        target_pin = str(uuid5(NAMESPACE_URL, f"local-vector-memory:revectorize:{job_id}"))
        target_space = ModelEmbeddingVectorSpace.from_payload(
            self.fixture.target_binding.vector_space.payload
        )
        target_generation = MemoryCorpusGeneration(
            target_pin,
            target_space,
            self.fixture.settings_revision,
        )
        with self.reopen().session() as session, session.transaction() as scope:
            runtime_service = RuntimeService(
                runtime=session.runtime,
                events=session.events,
                transactions=session,
            )
            runtime_service.transition_job_in_current_transaction(
                scope=scope,
                job_id=job_id,
                state=JobState.RUNNING,
                actor_id=None,
            )
            record = session.memory_authorizations.get(job_id)
            assert record is not None
            session.memory_authorizations.acquire(
                job_id=job_id,
                authorization_digest=record.authorization_digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                now=_LEGACY_ACQUIRED_AT,
            )
            state = session.memory_corpus.begin_rebuild(
                owner=self.owner,
                scope=scope,
                job_id=job_id,
                source_generation_pin=self.generation.generation_pin,
                target=target_generation,
            )
            if commit_first_batch:
                page = session.memory_corpus.read_rebuild_page(
                    owner=self.owner,
                    scope=scope,
                    expected=state,
                    limit=8,
                )
                self.assertEqual(len(page), 8)
                unit = struct.pack(
                    f"<{target_space.dimensions}f", 1.0, *([0.0] * (target_space.dimensions - 1))
                )
                session.memory_corpus.commit_rebuild_page(
                    owner=self.owner,
                    scope=scope,
                    expected=state,
                    page=page,
                    vectors=tuple(unit for _ in page),
                )

    def _assert_legacy_uncertainty_and_http_recovery(
        self,
        *,
        job_id: str,
        expected_checkpoint: int,
    ) -> None:
        batches: list[tuple[tuple[str, int], ...]] = []
        with self.target():
            self._run_fresh_worker(batches=batches, job_id=job_id, extra_wakes=1)

        self.assertEqual(batches, [])
        self.assertEqual(self.model_calls(), 0)

        # Direct wake and fresh startup recovery must also refuse automatic replay.
        driver = self.remount()
        self._install_counting_embedding_provider(batches)
        with self.target():
            second = driver.wake_job(job_id=job_id)
            restarted = driver.recover_startup()
        self.assertIs(second.state, _MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN)
        self.assertEqual(second.runner_attempt_count, 0)
        self.assertEqual(restarted.candidate_count, 1)
        self.assertEqual(restarted.outcome_unknown_count, 1)
        self.assertEqual(restarted.terminal_count, 0)
        self.assertEqual(batches, [])
        self.assertEqual(self.model_calls(), 0)

        # Direct ACTIVE_BATCH acquisition must fail closed without advancing generation.
        direct = _acquire_memory_revectorization_job(
            storage_provider=self.reopen(),
            app_home=self.home,
            job_id=job_id,
            lane=_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH,
            clock=lambda: datetime(2026, 11, 28, 12, 0, tzinfo=UTC),
        )
        self.assertIs(direct.state, _MemoryRevectorizationJobAcquisitionResultState.OUTCOME_UNKNOWN)

        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            job = session.runtime.get_job(job_id)
            auth = session.memory_authorizations.get(job_id)
        assert job is not None and auth is not None
        self.assertIs(job.state, JobState.RUNNING)
        self.assertIs(auth.state, MemoryRevectorizeJobAuthorizationState.ACTIVE)
        self.assertEqual(auth.acquisition_generation, 1)
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "building")
        self.assertEqual(state.checkpoint_sequence, expected_checkpoint)
        self.assertEqual(snapshot.generation, self.generation)

        from branespace.app.services.operational_failures.commands import read_active_failure

        active = read_active_failure(
            f"memory_revectorization:{job_id}", storage_provider=self.reopen()
        )
        self.assertIsNotNone(active)
        assert active is not None
        self.assertEqual(active.outcome, "outcome_unknown")
        self.assertEqual(active.observation.diagnostic_code, "outcome_unconfirmed")
        status = self._operational_status()
        self.assertEqual(status["mode"], "alternate")
        self.assertEqual(status["unresolved_count"], 1)
        failure = status["failures"][0]
        self.assertEqual(failure["id"], active.failure_id)
        self.assertEqual(failure["operation"], "memory.revectorize.v1")
        self.assertEqual(failure["status"], "outcome_unknown")
        self.assertEqual(failure["plugin_id"], source.MEMORY_PLUGIN_ID)

        # User cancels the uncertain legacy job through the normal HTTP workflow.
        self._cancel_http(job_id, f"cancel-legacy-{expected_checkpoint}")
        with self.target():
            self._run_fresh_worker(batches=batches)
        self.assert_terminal(job_id, "cancelled")
        self.assertEqual(batches, [])
        self.assertEqual(self.model_calls(), 0)
        cleared = self._operational_status()
        self.assertEqual(cleared["mode"], "normal")
        self.assertEqual(cleared["unresolved_count"], 0)

        # User starts a fresh job through the normal HTTP workflow and it completes cleanly.
        self.remount()
        fresh_job_id = self._queue_http_with_key(f"fresh-after-legacy-{expected_checkpoint}")
        with self.target():
            self._run_fresh_worker(batches=batches)
        self.assert_terminal(fresh_job_id, "completed")
        self.assertEqual(batches, [self.expected_first_batch, self.expected_second_batch])
        self.assertEqual(self.model_calls(), 2)
        fresh_state, fresh_snapshot = self.corpus_state(fresh_job_id)
        self.assertEqual(fresh_state.state, "promoted")
        self.assertEqual(fresh_snapshot.generation, fresh_state.target)

    def test_legacy_acquired_job_at_checkpoint_zero_blocks_replay_and_recovers_via_http_cancel(
        self,
    ) -> None:
        job_id = self.queue_http()
        self._simulate_legacy_acquired_job(job_id, commit_first_batch=False)
        self._assert_legacy_uncertainty_and_http_recovery(job_id=job_id, expected_checkpoint=0)

    def test_legacy_acquired_job_at_checkpoint_one_blocks_replay_and_recovers_via_http_cancel(
        self,
    ) -> None:
        job_id = self.queue_http()
        self._simulate_legacy_acquired_job(job_id, commit_first_batch=True)
        self._assert_legacy_uncertainty_and_http_recovery(job_id=job_id, expected_checkpoint=1)

    def test_legacy_never_acquired_job_still_runs_and_completes(self) -> None:
        job_id = self.queue_http()
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            auth = session.memory_authorizations.get(job_id)
            assert auth is not None
            self.assertEqual(auth.acquisition_generation, 0)
            self.assertIsNone(auth.last_acquired_at)
            self.assertFalse(
                dispatch_fence.has_unresolved_embedding_dispatch(
                    session,
                    job_id=job_id,
                    authorization_digest=auth.authorization_digest,
                )
            )

        batches: list[tuple[tuple[str, int], ...]] = []
        with self.target():
            self._run_fresh_worker(batches=batches)

        self.assert_terminal(job_id, "completed")
        self.assertEqual(batches, [self.expected_first_batch, self.expected_second_batch])
        self.assertEqual(self.model_calls(), 2)
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "promoted")
        self.assertEqual(snapshot.generation, state.target)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)

    def test_fenced_job_after_committed_checkpoint_resumes_only_second_batch(self) -> None:
        class SyntheticCrash(BaseException):
            pass

        job_id = self.queue_http()
        batches: list[tuple[tuple[str, int], ...]] = []
        original_tx = SelectedMemoryRebuildController.with_transaction
        crashed = False

        def crash_after_first_commit(controller, work):
            nonlocal crashed
            result = original_tx(controller, work)
            if (
                not crashed
                and type(result) is MemoryRebuildRecord
                and result.state == "building"
                and result.checkpoint_sequence == 1
            ):
                crashed = True
                raise SyntheticCrash("crash immediately after committed checkpoint 1")
            return result

        driver = self.remount()
        self._install_counting_embedding_provider(batches)
        with (
            self.target(),
            patch.object(
                SelectedMemoryRebuildController, "with_transaction", crash_after_first_commit
            ),
            self.assertRaises(SyntheticCrash),
        ):
            driver.recover_startup()

        self.assertTrue(crashed)
        self.assertEqual(batches, [self.expected_first_batch])
        self.assertEqual(self.model_calls(), 1)

        with self.target():
            self._run_fresh_worker(batches=batches)

        self.assert_terminal(job_id, "completed")
        self.assertEqual(batches, [self.expected_first_batch, self.expected_second_batch])
        self.assertEqual(self.model_calls(), 2)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)

    def test_fenced_acquired_dispatch_tail_read_stays_bounded(self) -> None:
        job_id = self.queue_http()
        acquired = _acquire_memory_revectorization_job(
            storage_provider=self.reopen(),
            app_home=self.home,
            job_id=job_id,
            lane=_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH,
            clock=lambda: datetime(2026, 11, 28, 12, 0, tzinfo=UTC),
        )
        self.assertIs(acquired.state, _MemoryRevectorizationJobAcquisitionResultState.ACQUIRED)
        assert acquired.acquisition is not None
        auth_digest = acquired.acquisition.authorization_record.authorization_digest

        with self.reopen().session() as session, session.transaction() as scope:
            for _ in range(50):
                base = {
                    "schema_version": 1,
                    "job_id": job_id,
                    "parent_operation_id": job_id,
                    "job_authorization_digest": auth_digest,
                    "acquisition_generation": 1,
                    "attempt_id": str(uuid4()),
                }
                session.events.append_in_current_transaction(
                    scope=scope,
                    event_type=dispatch_fence.MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_STARTED_EVENT_TYPE,
                    actor_id=None,
                    source=dispatch_fence.MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_EVENT_SOURCE,
                    payload=base,
                )
                session.events.append_in_current_transaction(
                    scope=scope,
                    event_type=dispatch_fence.MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_SETTLED_EVENT_TYPE,
                    actor_id=None,
                    source=dispatch_fence.MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_EVENT_SOURCE,
                    payload=base | {"outcome": "succeeded"},
                )

        rows_read = 0
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            original = session.events.read_latest_correlated_events

            def counting(**kwargs):
                nonlocal rows_read
                rows = original(**kwargs)
                rows_read += len(rows)
                return rows

            session.events.read_latest_correlated_events = counting
            self.assertFalse(
                dispatch_fence.has_unresolved_embedding_dispatch(
                    session,
                    job_id=job_id,
                    authorization_digest=auth_digest,
                    acquisition_generation=1,
                )
            )
        self.assertEqual(rows_read, 5)


if __name__ == "__main__":
    unittest.main()
