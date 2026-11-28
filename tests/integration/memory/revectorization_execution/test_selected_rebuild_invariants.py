"""Focused invariant tests for H-14 Memory rebuild recovery and status truthfulness."""

from __future__ import annotations

import os
import shutil
import struct
import tempfile
import threading
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid4, uuid5

from branespace.app.server.features.operational_status.composition import AppOperationalEndpoint
from branespace.app.services.memory.provider_databases.rebuild_binding import (
    SelectedMemoryRebuildController,
)
from branespace.app.services.memory.revectorizations.execution import (
    dispatch_fence,
    terminal_reconciliation,
)
from branespace.app.services.memory.revectorizations.execution import (
    driver as revectorization_driver,
)
from branespace.app.services.memory.revectorizations.execution.acquisition import (
    _acquire_memory_revectorization_job,
    _MemoryRevectorizationJobAcquisitionLane,
    _MemoryRevectorizationJobAcquisitionResultState,
)
from branespace.app.services.memory.revectorizations.execution.driver import (
    _MemoryRevectorizationDriver,
    _MemoryRevectorizationJobDriveState,
)
from branespace.app.services.memory.revectorizations.execution.wake_worker import (
    MemoryRevectorizationWakeWorker,
)
from branespace.app.services.operational_failures.commands import read_active_failure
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

    def test_healthy_overlapping_wake_emits_no_warning_and_single_provider_call_per_batch(
        self,
    ) -> None:
        import asyncio

        job_id = self.queue_http()
        batches: list[tuple[tuple[str, int], ...]] = []
        entered, release = threading.Event(), threading.Event()
        overlap_results: list[object] = []
        status_during_call: list[dict[str, object]] = []
        publish_calls: list[dict[str, object]] = []
        original_publish = revectorization_driver._publish_unresolved_observation

        def record_publish(**kwargs):
            publish_calls.append(kwargs)
            return original_publish(**kwargs)

        def pause_first_embed(_submitted):
            if not entered.is_set():
                entered.set()
                release.wait(10)

        self.remount()
        self._install_counting_embedding_provider(batches, on_call=pause_first_embed)

        def compete():
            entered.wait(10)
            competitor = _MemoryRevectorizationDriver(
                app_home=self.home,
                plugin_source_roots=(self.fixture.source_root,),
                mounted_runtime=self.fixture.mounted_runtime,
            )
            overlap_results.append(competitor.wake_job(job_id=job_id))
            status_during_call.append(self._operational_status())
            release.set()

        async def exercise():
            mounted = self.fixture.mounted_runtime
            await mounted.start()
            worker = MemoryRevectorizationWakeWorker(
                app_home=self.home,
                plugin_source_roots=(self.fixture.source_root,),
                mounted_runtime=mounted,
            )
            thread = threading.Thread(target=compete)
            try:
                await worker.start()
                thread.start()
                await asyncio.to_thread(entered.wait, 10)
                worker.submit_wake(job_id=job_id)
                await asyncio.wait_for(worker._queue.join(), 15)
            finally:
                release.set()
                thread.join(timeout=10)
                await worker.stop()
                await mounted.stop()

        with (
            self.target(),
            patch.object(
                revectorization_driver,
                "_publish_unresolved_observation",
                side_effect=record_publish,
            ),
        ):
            asyncio.run(exercise())

        self.assertEqual(len(overlap_results), 1)
        self.assertIs(
            overlap_results[0].state, _MemoryRevectorizationJobDriveState.LIVE_UNAVAILABLE
        )
        self.assertEqual(overlap_results[0].runner_attempt_count, 0)
        self.assertEqual(publish_calls, [])
        self.assertEqual(status_during_call[0]["mode"], "normal")
        self.assertEqual(status_during_call[0]["unresolved_count"], 0)
        self.assertEqual(status_during_call[0]["failures"], [])
        self.assert_terminal(job_id, "completed")
        self.assertEqual(batches, [self.expected_first_batch, self.expected_second_batch])
        self.assertEqual(self.model_calls(), 2)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)

    def test_delayed_observation_after_terminal_completion_never_reopens_issue(self) -> None:
        job_id = self.queue_http()
        batches: list[tuple[tuple[str, int], ...]] = []
        captured_observations: list[object] = []

        def capture_in_flight(_submitted):
            if captured_observations:
                return
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                record = session.memory_authorizations.get(job_id)
                assert record is not None
                unresolved, event = dispatch_fence.find_unresolved_embedding_dispatch(
                    session,
                    job_id=job_id,
                    authorization_digest=record.authorization_digest,
                    acquisition_generation=record.acquisition_generation,
                )
                self.assertTrue(unresolved)
                captured_observations.append(
                    revectorization_driver._unresolved_failure_observation(
                        record=record,
                        unresolved_event=event,
                    )
                )

        with self.target():
            self._run_fresh_worker(batches=batches, on_embed=capture_in_flight)

        self.assert_terminal(job_id, "completed")
        self.assertEqual(len(captured_observations), 1)
        self.assertEqual(batches, [self.expected_first_batch, self.expected_second_batch])
        self.assertEqual(self.model_calls(), 2)
        self.assertIsNone(
            read_active_failure(f"memory_revectorization:{job_id}", storage_provider=self.reopen())
        )

        # Deliver the delayed warning after terminal completion.
        revectorization_driver._publish_unresolved_observation(
            app_home=self.home,
            storage_provider=self.reopen(),
            observation=captured_observations[0],
        )

        self.assertIsNone(
            read_active_failure(f"memory_revectorization:{job_id}", storage_provider=self.reopen())
        )
        status = self._operational_status()
        self.assertEqual(status["mode"], "normal")
        self.assertEqual(status["unresolved_count"], 0)
        self.assertEqual(status["failures"], [])

    def test_missed_terminal_resolution_resolves_across_restart_and_status_startup(self) -> None:
        job_id = self.queue_http()
        batches: list[tuple[tuple[str, int], ...]] = []
        original_dispatch = SelectedMemoryRebuildController._dispatch
        interrupted = False

        def interrupt_before_commit(controller, session, scope, action, **kwargs):
            nonlocal interrupted
            if action == "commit_page" and not interrupted:
                interrupted = True
                raise RuntimeError("synthetic interrupt before commit_page")
            return original_dispatch(controller, session, scope, action, **kwargs)

        with (
            self.target(),
            patch.object(SelectedMemoryRebuildController, "_dispatch", interrupt_before_commit),
        ):
            self._run_fresh_worker(batches=batches)

        self.assertTrue(interrupted)
        self.assertEqual(batches, [self.expected_first_batch])
        self.assertIsNotNone(
            read_active_failure(f"memory_revectorization:{job_id}", storage_provider=self.reopen())
        )

        # Cancel and reconcile terminal state, but drop post-commit failure resolution.
        self._cancel_http(job_id, "cancel-missed-resolution")
        with (
            self.target(),
            patch.object(
                terminal_reconciliation,
                "_resolve_revectorization_operational_failure",
                return_value=None,
            ),
        ):
            self._run_fresh_worker(batches=batches)

        self.assert_terminal(job_id, "cancelled")
        self.assertEqual(self.model_calls(), 1)
        # Failure is stale right after the missed terminal resolution.
        self.assertIsNotNone(
            read_active_failure(f"memory_revectorization:{job_id}", storage_provider=self.reopen())
        )

        # Startup Operational Status reconciliation resolves it from durable terminal evidence.
        status = self._operational_status()
        self.assertEqual(status["mode"], "normal")
        self.assertEqual(status["unresolved_count"], 0)
        self.assertIsNone(
            read_active_failure(f"memory_revectorization:{job_id}", storage_provider=self.reopen())
        )

    def test_missed_terminal_resolution_also_resolves_on_driver_startup_recovery(self) -> None:
        job_id = self.queue_http()
        batches: list[tuple[tuple[str, int], ...]] = []
        original_dispatch = SelectedMemoryRebuildController._dispatch
        interrupted = False

        def interrupt_before_commit(controller, session, scope, action, **kwargs):
            nonlocal interrupted
            if action == "commit_page" and not interrupted:
                interrupted = True
                raise RuntimeError("synthetic interrupt before commit_page")
            return original_dispatch(controller, session, scope, action, **kwargs)

        with (
            self.target(),
            patch.object(SelectedMemoryRebuildController, "_dispatch", interrupt_before_commit),
        ):
            self._run_fresh_worker(batches=batches)

        self._cancel_http(job_id, "cancel-missed-resolution-driver")
        with (
            self.target(),
            patch.object(
                terminal_reconciliation,
                "_resolve_revectorization_operational_failure",
                return_value=None,
            ),
        ):
            self._run_fresh_worker(batches=batches)

        self.assert_terminal(job_id, "cancelled")
        self.assertIsNotNone(
            read_active_failure(f"memory_revectorization:{job_id}", storage_provider=self.reopen())
        )

        driver = self.remount()
        with self.target():
            scan = driver.recover_startup()
        self.assertEqual(scan.candidate_count, 0)
        self.assertIsNone(
            read_active_failure(f"memory_revectorization:{job_id}", storage_provider=self.reopen())
        )
        status = self._operational_status()
        self.assertEqual(status["mode"], "normal")
        self.assertEqual(status["unresolved_count"], 0)

    def test_genuinely_interrupted_dispatch_stays_visible_across_restarts_until_cancelled(
        self,
    ) -> None:
        job_id = self.queue_http()
        batches: list[tuple[tuple[str, int], ...]] = []
        original_dispatch = SelectedMemoryRebuildController._dispatch
        interrupted = False

        def interrupt_before_commit(controller, session, scope, action, **kwargs):
            nonlocal interrupted
            if action == "commit_page" and not interrupted:
                interrupted = True
                raise RuntimeError("synthetic interrupt before commit_page")
            return original_dispatch(controller, session, scope, action, **kwargs)

        with (
            self.target(),
            patch.object(SelectedMemoryRebuildController, "_dispatch", interrupt_before_commit),
        ):
            self._run_fresh_worker(batches=batches)

        # Fresh restart recovery + Operational Status startup reconciliation must NOT clear it.
        restarted = self.remount()
        self._install_counting_embedding_provider(batches)
        with self.target():
            scan = restarted.recover_startup()
            wake = restarted.wake_job(job_id=job_id)
        self.assertEqual(scan.outcome_unknown_count, 1)
        self.assertIs(wake.state, _MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN)
        self.assertEqual(batches, [self.expected_first_batch])
        self.assertEqual(self.model_calls(), 1)

        status = self._operational_status()
        self.assertEqual(status["mode"], "alternate")
        self.assertEqual(status["unresolved_count"], 1)
        self.assertEqual(status["failures"][0]["status"], "outcome_unknown")
        self.assertEqual(status["failures"][0]["operation"], "memory.revectorize.v1")

        # User cancellation cleanly resolves the genuinely interrupted dispatch.
        self._cancel_http(job_id, "cancel-genuine-interrupt")
        with self.target():
            self._run_fresh_worker(batches=batches)
        self.assert_terminal(job_id, "cancelled")
        self.assertEqual(self.model_calls(), 1)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)

    def _dispatch_event_counts(self) -> tuple[int, int]:
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            started = session.events.list_events_by_type(
                event_types=(
                    dispatch_fence.MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_STARTED_EVENT_TYPE,
                ),
            )
            settled = session.events.list_events_by_type(
                event_types=(
                    dispatch_fence.MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_SETTLED_EVENT_TYPE,
                ),
            )
            return len(started), len(settled)

    def _assert_operational_history_content_free(self) -> None:
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            events = session.events.list_events_by_type(
                event_types=(
                    dispatch_fence.MEMORY_REVECTORIZATION_DISPATCH_FENCE_ARMED_EVENT_TYPE,
                    dispatch_fence.MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_STARTED_EVENT_TYPE,
                    dispatch_fence.MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_SETTLED_EVENT_TYPE,
                ),
            )
        propositions = tuple(self.record_by_proposition)
        memory_ids = tuple(memory_id for memory_id, _rev in self.record_by_proposition.values())
        for event in events:
            serialized = repr(dict(event.payload))
            for forbidden in (*propositions, *memory_ids):
                self.assertNotIn(forbidden, serialized)

    def test_commit_page_atomic_rollback_keeps_dispatch_unsettled_and_never_replays(self) -> None:
        job_id = self.queue_http()
        batches: list[tuple[tuple[str, int], ...]] = []
        original_settle = (
            dispatch_fence._MemoryRevectorizationEmbeddingDispatchFence.settle_in_commit_transaction
        )

        def fail_inside_commit_tx(fence, session, scope):
            original_settle(fence, session, scope)
            raise RuntimeError("injected rollback inside commit_page transaction")

        with (
            self.target(),
            patch.object(
                dispatch_fence._MemoryRevectorizationEmbeddingDispatchFence,
                "settle_in_commit_transaction",
                fail_inside_commit_tx,
            ),
        ):
            self._run_fresh_worker(batches=batches, job_id=job_id)

        with self.target():
            self._run_fresh_worker(batches=batches, job_id=job_id)

        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.checkpoint_sequence, 0)
        self.assertEqual(snapshot.generation, self.generation)
        self.assertEqual(self._dispatch_event_counts(), (1, 0))
        self.assertEqual(batches, [self.expected_first_batch])
        self.assertEqual(self.model_calls(), 1)
        status = self._operational_status()
        self.assertEqual(status["mode"], "alternate")
        self.assertEqual(status["unresolved_count"], 1)
        self.assertEqual(status["failures"][0]["status"], "outcome_unknown")
        self._assert_operational_history_content_free()

    def test_valid_full_page_commit_and_restart_embeds_exact_remaining_two(self) -> None:
        class SyntheticCrash(BaseException):
            pass

        job_id = self.queue_http()
        batches: list[tuple[tuple[str, int], ...]] = []
        first = self.remount()
        self._install_counting_embedding_provider(batches)
        original_tx = SelectedMemoryRebuildController.with_transaction

        def interrupt_after_full_commit(controller, work):
            result = original_tx(controller, work)
            if isinstance(result, MemoryRebuildRecord) and result.checkpoint_sequence == 1:
                raise SyntheticCrash("crash immediately after full 8-record page commit")
            return result

        with (
            self.target(),
            patch.object(
                SelectedMemoryRebuildController,
                "with_transaction",
                interrupt_after_full_commit,
            ),
            self.assertRaises(SyntheticCrash),
        ):
            first.recover_startup()

        state, _ = self.corpus_state(job_id)
        self.assertEqual(state.checkpoint_sequence, 1)
        self.assertEqual(self._dispatch_event_counts(), (1, 1))
        self.assertEqual(batches, [self.expected_first_batch])

        with self.target():
            self._run_fresh_worker(batches=batches, job_id=job_id)

        self.assert_terminal(job_id, "completed")
        self.assertEqual(batches, [self.expected_first_batch, self.expected_second_batch])
        self.assertEqual([len(batch) for batch in batches], [8, 2])
        self.assertEqual(set(batches[0]).intersection(batches[1]), set())
        self.assertEqual(self.model_calls(), 2)
        self.assertEqual(self._dispatch_event_counts(), (2, 2))
        self.assertEqual(self._operational_status()["unresolved_count"], 0)
        self._assert_operational_history_content_free()

    def test_dispatch_settlement_rejects_reordered_or_mismatched_revision_page(self) -> None:
        from unittest.mock import MagicMock

        from branespace.kernel.ports.memory.rebuild import MemoryRebuildCandidate

        fence = dispatch_fence._MemoryRevectorizationEmbeddingDispatchFence(
            storage_provider=MagicMock(),
            attempt=MagicMock(),
        )
        c1 = MemoryRebuildCandidate(1, "mem-1", 1, "first proposition")
        c2 = MemoryRebuildCandidate(2, "mem-2", 2, "second proposition")
        attempt_id = str(uuid4())
        fence.observe_read_page((c1, c2))
        fence.bind_dispatch(attempt_id, (c1.proposition, c2.proposition))
        fence.hold_for_commit(attempt_id)

        with patch.object(
            dispatch_fence, "record_embedding_dispatch_settled_in_transaction"
        ) as settle:
            for mismatched in (
                ((c1.memory_id, c1.revision),),
                ((c2.memory_id, c2.revision), (c1.memory_id, c1.revision)),
                ((c1.memory_id, c1.revision), (c2.memory_id, c2.revision + 1)),
            ):
                fence.stage_commit_page(mismatched)
                fence.settle_in_commit_transaction(MagicMock(), MagicMock())
                self.assertFalse(fence.confirm_committed())
                self.assertTrue(fence.has_pending)
            settle.assert_not_called()

            fence.stage_commit_page(((c1.memory_id, c1.revision), (c2.memory_id, c2.revision)))
            fence.settle_in_commit_transaction(MagicMock(), MagicMock())
            self.assertTrue(fence.confirm_committed())
            self.assertFalse(fence.has_pending)
            settle.assert_called_once()

    def test_clean_reconciliation_takes_no_write_session_when_no_active_failure(self) -> None:
        from branespace.app.services.operational_failures.memory_revectorization import (
            reconcile_existing_memory_revectorization_failures,
            resolve_memory_revectorization_failure_if_terminal,
        )

        job_id = self.queue_http()
        provider = self.reopen()
        session_modes: list[bool] = []
        original_session = type(provider).session

        def tracking_session(self_provider, *args, readonly: bool = False, **kwargs):
            if self_provider is provider:
                session_modes.append(readonly)
            return original_session(self_provider, *args, readonly=readonly, **kwargs)

        with patch.object(type(provider), "session", tracking_session):
            reconcile_existing_memory_revectorization_failures(storage_provider=provider)
            resolve_memory_revectorization_failure_if_terminal(
                app_home=self.home, storage_provider=provider, job_id=job_id
            )
        self.assertEqual(session_modes, [True, True])


class SelectedNarrowCommitRebuildTests(unittest.TestCase):
    """Compatible Memory plugin variant that embeds 8 records and commits only 4."""

    facts = _rebuild.SelectedActualRebuildTests.facts
    publish = _rebuild.SelectedActualRebuildTests.publish
    endpoint = _rebuild.SelectedActualRebuildTests.endpoint
    queue_http = _rebuild.SelectedActualRebuildTests.queue_http
    work = _rebuild.SelectedActualRebuildTests.work
    assert_terminal = _rebuild.SelectedActualRebuildTests.assert_terminal
    _client = _rebuild.SelectedActualRebuildTests._client
    reopen = _rebuild.SelectedActualRebuildTests.reopen
    setup_storage = _rebuild.SelectedActualRebuildTests.setup_storage
    target = _rebuild.SelectedActualRebuildTests.target
    remount = _rebuild.SelectedActualRebuildTests.remount
    corpus_state = _rebuild.SelectedActualRebuildTests.corpus_state
    model_calls = _rebuild.SelectedActualRebuildTests.model_calls
    _install_counting_embedding_provider = (
        _rebuild.SelectedActualRebuildTests._install_counting_embedding_provider
    )
    _run_fresh_worker = _rebuild.SelectedActualRebuildTests._run_fresh_worker
    _operational_status = SelectedRebuildInvariantsTests._operational_status
    _cancel_http = SelectedRebuildInvariantsTests._cancel_http
    _dispatch_event_counts = SelectedRebuildInvariantsTests._dispatch_event_counts
    _assert_operational_history_content_free = (
        SelectedRebuildInvariantsTests._assert_operational_history_content_free
    )

    def setUp(self) -> None:
        configured = os.environ.get("BRANESPACE_MEMORY_PLUGIN_SOURCE")
        if not configured:
            self.skipTest("Memory plugin source not configured")
        staged = tempfile.TemporaryDirectory()
        self.addCleanup(staged.cleanup)
        staged_root = Path(staged.name) / "memory_plugin"
        shutil.copytree(Path(configured) / "memory_runtime", staged_root / "memory_runtime")
        target = staged_root / "memory_runtime" / "revectorization.py"
        original = target.read_text()
        anchor = "            _require_active_checkpoint(context, inputs)\n"
        needle = anchor + "            state = _check_state(\n"
        self.assertIn(needle, original)
        narrow = (
            anchor
            + "            if state.checkpoint_sequence == 0 and len(page) == 8:\n"
            + "                page = transaction(\n"
            + "                    lambda database, expected=state: database.read_page(\n"
            + "                        expected=expected, limit=4\n"
            + "                    )\n"
            + "                )\n"
            + "                vectors = vectors[:len(page)]\n"
            + "            state = _check_state(\n"
        )
        target.write_text(original.replace(needle, narrow, 1))
        with patch.dict(os.environ, BRANESPACE_MEMORY_PLUGIN_SOURCE=str(staged_root)):
            _rebuild.SelectedActualRebuildTests.setUp(self)

    def test_partial_page_commit_never_settles_or_repeats_after_restart(self) -> None:
        class SyntheticCrash(BaseException):
            pass

        job_id = self.queue_http()
        batches: list[tuple[tuple[str, int], ...]] = []
        first = self.remount()
        self._install_counting_embedding_provider(batches)
        original_tx = SelectedMemoryRebuildController.with_transaction

        def interrupt_after_narrow_commit(controller, work):
            result = original_tx(controller, work)
            if isinstance(result, MemoryRebuildRecord) and result.checkpoint_sequence > 0:
                raise SyntheticCrash("crash immediately after narrow 4-of-8 page commit")
            return result

        with (
            self.target(),
            patch.object(
                SelectedMemoryRebuildController,
                "with_transaction",
                interrupt_after_narrow_commit,
            ),
            self.assertRaises(SyntheticCrash),
        ):
            first.recover_startup()

        state, snapshot = self.corpus_state(job_id)
        # Plugin kept private checkpoint ownership (checkpoint 1), but dispatch is NOT settled.
        self.assertEqual(state.checkpoint_sequence, 1)
        self.assertEqual(snapshot.generation, self.generation)
        self.assertEqual(self._dispatch_event_counts(), (1, 0))
        self.assertEqual(len(batches), 1)
        self.assertEqual(batches[0], self.expected_first_batch)

        # Restart must refuse to re-embed the 4 uncommitted records from the 8-record dispatch.
        with self.target():
            self._run_fresh_worker(batches=batches, job_id=job_id, extra_wakes=1)

        self.assertEqual(len(batches), 1)
        self.assertEqual(batches, [self.expected_first_batch])
        self.assertEqual(self.model_calls(), 1)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            job = session.runtime.get_job(job_id)
            auth = session.memory_authorizations.get(job_id)
        assert job is not None and auth is not None
        self.assertIs(job.state, JobState.RUNNING)
        self.assertIs(auth.state, MemoryRevectorizeJobAuthorizationState.ACTIVE)
        status = self._operational_status()
        self.assertEqual(status["mode"], "alternate")
        self.assertEqual(status["unresolved_count"], 1)
        self.assertEqual(status["failures"][0]["status"], "outcome_unknown")
        self._assert_operational_history_content_free()

        # User can recover by cancelling through HTTP.
        self._cancel_http(job_id, "cancel-narrow-commit")
        with self.target():
            self._run_fresh_worker(batches=batches)
        self.assert_terminal(job_id, "cancelled")
        self.assertEqual(self.model_calls(), 1)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)

    def test_partial_page_commit_blocks_same_run_repeat_without_crash(self) -> None:
        job_id = self.queue_http()
        batches: list[tuple[tuple[str, int], ...]] = []
        with self.target():
            self._run_fresh_worker(batches=batches, job_id=job_id)

        self.assertEqual(batches, [self.expected_first_batch])
        self.assertEqual(self.model_calls(), 1)
        self.assertEqual(self._dispatch_event_counts(), (1, 0))
        status = self._operational_status()
        self.assertEqual(status["mode"], "alternate")
        self.assertEqual(status["unresolved_count"], 1)
        self.assertEqual(status["failures"][0]["status"], "outcome_unknown")
        self._assert_operational_history_content_free()


if __name__ == "__main__":
    unittest.main()
