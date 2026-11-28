"""Focused regression tests for H-14 wake liveness, exact batch binding, and recovery."""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

from branespace.app.services.memory.provider_databases.generation_fences import (
    _acquire_memory_active_generation_scope_writer_fence,
)
from branespace.app.services.memory.revectorizations.execution import dispatch_fence
from branespace.app.services.memory.revectorizations.execution.wake_worker import (
    MemoryRevectorizationWakeWorker,
)
from branespace.kernel.ports.memory.rebuild import MemoryRebuildCandidate
from tests.integration.memory.revectorization_execution import (
    test_selected_actual_rebuild as _rebuild,
)
from tests.integration.memory.revectorization_execution import (
    test_selected_rebuild_invariants as _invariants,
)
from tests.integration.memory.revectorization_lifecycle import (
    test_http_memory_revectorizations as http,
)
from tests.support.memory.revectorization import start as source


class MemoryRebuildRecoveryControlsTests(unittest.TestCase):
    """Real Memory plugin controls for wake liveness, batch binding, and lock errors."""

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
    _operational_status = _invariants.SelectedRebuildInvariantsTests._operational_status
    _cancel_http = _invariants.SelectedRebuildInvariantsTests._cancel_http
    _dispatch_event_counts = _invariants.SelectedRebuildInvariantsTests._dispatch_event_counts

    def test_fresh_job_completes_automatically_after_brief_ordinary_writer_scope_lock(
        self,
    ) -> None:
        job_id = self.queue_http()
        batches: list[tuple[tuple[str, int], ...]] = []
        self.remount()
        self._install_counting_embedding_provider(batches)

        async def exercise() -> None:
            mounted = self.fixture.mounted_runtime
            await mounted.start()
            worker = MemoryRevectorizationWakeWorker(
                app_home=self.home,
                plugin_source_roots=(self.fixture.source_root,),
                mounted_runtime=mounted,
            )
            fence = _acquire_memory_active_generation_scope_writer_fence(
                app_home=self.home.resolve(),
                provider_plugin_id=source.MEMORY_PLUGIN_ID,
                memory_scope_id=source.MEMORY_SCOPE_ID,
            )
            try:
                await worker.start()
                await asyncio.sleep(0.3)
                # Wake must stay in flight waiting on the writer lock, never drop the job.
                self.assertGreater(worker._queue._unfinished_tasks, 0)
                fence.release()
                await asyncio.wait_for(worker._queue.join(), 15)
            finally:
                fence.release()
                await worker.stop()
                await mounted.stop()

        with self.target():
            asyncio.run(exercise())

        self.assert_terminal(job_id, "completed")
        self.assertEqual(batches, [self.expected_first_batch, self.expected_second_batch])
        self.assertEqual([len(batch) for batch in batches], [8, 2])
        self.assertEqual(self.model_calls(), 2)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)

    def test_unbindable_embedding_batch_fails_before_provider_call(self) -> None:
        from collections.abc import Mapping

        from branespace.app.services.extensions.runtime import ProviderHandlerReference

        def confirm(database, context):
            generation = database.snapshot().generation
            assert generation is not None
            space = generation.vector_space
            context.active_generation.confirm_current(
                generation_pin=generation.generation_pin,
                embedding_provider_id=space.payload["provider_id"],
                embedding_model_id=space.model_id,
                vector_space_schema_id=space.payload["schema_id"],
                vector_space_digest=space.digest,
            )
            return database

        for variant in ("non_prefix_slice", "fabricated_text", "missing_read_page"):
            with self.subTest(variant=variant):
                case = _rebuild.SelectedActualRebuildTests("runTest")
                case.setUp()
                try:
                    job_id = case.queue_http()
                    provider_calls: list[tuple[str, ...]] = []

                    def bad_memory_handler(_request, context, _variant=variant, _job_id=job_id):
                        state = context.provider_database.with_transaction(
                            lambda db: confirm(db, context).begin(
                                target_generation_pin="target-pin-" + _job_id
                            )
                        )
                        if _variant == "missing_read_page":
                            context.embed_documents(text_inputs=("never read",))
                            return {"schema_version": 1, "outcome": "activated"}
                        page = context.provider_database.with_transaction(
                            lambda db: confirm(db, context).read_page(expected=state, limit=8)
                        )
                        if _variant == "non_prefix_slice":
                            chosen = tuple(item.proposition for item in page[1:5])
                        else:
                            chosen = ("fabricated text not from corpus",)
                        context.embed_documents(text_inputs=chosen)
                        return {"schema_version": 1, "outcome": "activated"}

                    driver = case.remount()
                    runtime = case.fixture.mounted_runtime.loading_result
                    handlers = []
                    for ref in runtime.provider_handlers:
                        if ref.provider_id == source.MEMORY_PROVIDER_ID:
                            handlers.append(replace(ref, handler=bad_memory_handler))
                        elif ref.provider_id == source.EMBEDDING_PROVIDER_ID:
                            orig = ref.handler

                            def counting(req, ctx, _orig=orig, _calls=provider_calls):
                                raw = req.payload.get("text_inputs", req.payload.get("input", ()))
                                _calls.append(
                                    tuple(x["text"] if isinstance(x, Mapping) else x for x in raw)
                                )
                                return _orig(req, ctx)

                            handlers.append(
                                ProviderHandlerReference(
                                    provider_id=ref.provider_id,
                                    provider_plugin_id=ref.provider_plugin_id,
                                    capability_name=ref.capability_name,
                                    handler=counting,
                                    accepts_context=ref.accepts_context,
                                )
                            )
                        else:
                            handlers.append(ref)
                    case.fixture.mounted_runtime._loading_result = replace(
                        runtime, provider_handlers=tuple(handlers)
                    )
                    with case.target():
                        drive = driver.wake_job(job_id=job_id)
                    self.assertEqual(drive.state.value, "live_unavailable")
                    self.assertEqual(provider_calls, [])
                    self.assertEqual(case.model_calls(), 0)
                    with case.reopen().session(readonly=True) as session, session.read_snapshot():
                        started = session.events.list_events_by_type(
                            event_types=(
                                dispatch_fence.MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_STARTED_EVENT_TYPE,
                            ),
                            job_id=job_id,
                        )
                        settled = session.events.list_events_by_type(
                            event_types=(
                                dispatch_fence.MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_SETTLED_EVENT_TYPE,
                            ),
                            job_id=job_id,
                        )
                    self.assertEqual((len(started), len(settled)), (0, 0))
                finally:
                    case.doCleanups()

    def test_identical_text_binding_preserves_exact_order_revision_and_cursor(self) -> None:
        fence = dispatch_fence._MemoryRevectorizationEmbeddingDispatchFence(
            storage_provider=MagicMock(),
            attempt=MagicMock(),
        )
        c1 = MemoryRebuildCandidate(1, "mem-a", 1, "duplicate proposition")
        c2 = MemoryRebuildCandidate(2, "mem-b", 1, "duplicate proposition")
        c3 = MemoryRebuildCandidate(3, "mem-c", 1, "duplicate proposition")
        attempt_id = str(uuid4())
        fence.observe_read_page((c1, c2, c3), expected_cursor=(0, ""))
        self.assertTrue(
            fence.bind_dispatch(attempt_id, ("duplicate proposition", "duplicate proposition"))
        )
        fence.hold_for_commit(attempt_id)

        with patch.object(
            dispatch_fence, "record_embedding_dispatch_settled_in_transaction"
        ) as settle:
            for items, cursor in (
                (((c2.memory_id, c2.revision), (c1.memory_id, c1.revision)), (0, "")),
                (((c1.memory_id, c1.revision), (c2.memory_id, c2.revision + 1)), (0, "")),
                (((c1.memory_id, c1.revision), (c3.memory_id, c3.revision)), (0, "")),
                (((c1.memory_id, c1.revision), (c2.memory_id, c2.revision)), (1, "mem-a")),
            ):
                fence.stage_commit_page(items, expected_cursor=cursor)
                fence.settle_in_commit_transaction(MagicMock(), MagicMock())
                self.assertFalse(fence.confirm_committed())
            settle.assert_not_called()

            fence.stage_commit_page(
                ((c1.memory_id, c1.revision), (c2.memory_id, c2.revision)),
                expected_cursor=(0, ""),
            )
            fence.settle_in_commit_transaction(MagicMock(), MagicMock())
            self.assertTrue(fence.confirm_committed())
            settle.assert_called_once()


class SelectedPrefixBatchRebuildTests(unittest.TestCase):
    """Compatible Memory plugin variant that reads 8, embeds first 4, and commits exact 4."""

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
    _operational_status = _invariants.SelectedRebuildInvariantsTests._operational_status
    _dispatch_event_counts = _invariants.SelectedRebuildInvariantsTests._dispatch_event_counts

    def setUp(self) -> None:
        configured = os.environ.get("BRANESPACE_MEMORY_PLUGIN_SOURCE")
        if not configured:
            self.skipTest("Memory plugin source not configured")
        staged = tempfile.TemporaryDirectory()
        self.addCleanup(staged.cleanup)
        staged_root = Path(staged.name) / "memory_plugin"
        shutil.copytree(Path(configured) / "memory_runtime", staged_root / "memory_runtime")
        provider = staged_root / "memory_runtime" / "revectorization.py"
        body = provider.read_text()
        start = "            response = context.embed_documents("
        self.assertEqual(body.count(start), 1)
        body = body.replace(start, "            page = page[:4]\n" + start, 1)
        anchor = "            _require_active_checkpoint(context, inputs)\n            state = _check_state("
        self.assertEqual(body.count(anchor), 1)
        body = body.replace(
            anchor,
            "            latest = transaction(lambda database: database.read_page(expected=state, limit=len(page)))\n"
            "            assert latest == page\n" + anchor,
            1,
        )
        provider.write_text(body)
        with patch.dict(os.environ, BRANESPACE_MEMORY_PLUGIN_SOURCE=str(staged_root)):
            _rebuild.SelectedActualRebuildTests.setUp(self)

    def test_reading_eight_embedding_and_committing_first_four_completes_as_4_4_2(self) -> None:
        job_id = self.queue_http()
        batches: list[tuple[tuple[str, int], ...]] = []
        with self.target():
            self._run_fresh_worker(batches=batches, job_id=job_id)

        self.assert_terminal(job_id, "completed")
        self.assertEqual([len(batch) for batch in batches], [4, 4, 2])
        self.assertEqual(self.model_calls(), 3)
        self.assertEqual(self._dispatch_event_counts(), (3, 3))
        seen = [item for batch in batches for item in batch]
        self.assertEqual(len(seen), 10)
        self.assertEqual(len(set(seen)), 10)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "promoted")
        self.assertEqual(snapshot.generation, state.target)

    def test_identical_propositions_across_records_complete_without_confusion(
        self,
    ) -> None:
        # Append 6 distinct records carrying identical proposition text across batch boundaries.
        fresh = self.facts(owner=self.owner, generation=self.generation, count=6)
        identical_items = tuple(
            replace(item, proposition="Identical proposition text across records")
            for item in fresh[3]
        )
        self.publish(
            (fresh[0], fresh[1], fresh[2], identical_items),
            expected_pin=self.generation.generation_pin,
        )
        job_id = self.queue_http()
        recorded_sizes: list[int] = []
        driver = self.remount()
        runtime = self.fixture.mounted_runtime.loading_result
        from collections.abc import Mapping

        from branespace.app.services.extensions.runtime import ProviderHandlerReference

        handlers = []
        for ref in runtime.provider_handlers:
            if ref.provider_id == source.EMBEDDING_PROVIDER_ID:
                orig = ref.handler

                def counting(req, ctx, _orig=orig):
                    raw = req.payload.get("text_inputs", req.payload.get("input", ()))
                    vals = [x["text"] if isinstance(x, Mapping) else x for x in raw]
                    recorded_sizes.append(len(vals))
                    return _orig(req, ctx)

                handlers.append(
                    ProviderHandlerReference(
                        provider_id=ref.provider_id,
                        provider_plugin_id=ref.provider_plugin_id,
                        capability_name=ref.capability_name,
                        handler=counting,
                        accepts_context=ref.accepts_context,
                    )
                )
            else:
                handlers.append(ref)
        self.fixture.mounted_runtime._loading_result = replace(
            runtime, provider_handlers=tuple(handlers)
        )
        with self.target():
            recovered = driver.recover_startup()

        self.assertEqual(recovered.terminal_count, 1)
        self.assert_terminal(job_id, "completed")
        self.assertEqual(recorded_sizes, [4, 4, 4, 4])
        self.assertEqual(self.model_calls(), 4)
        self.assertEqual(self._dispatch_event_counts(), (4, 4))
        self.assertEqual(self._operational_status()["unresolved_count"], 0)


class OwnershipCheckErrorDeferralTests(unittest.TestCase):
    """Transient scope-lock inspection errors defer diagnosis instead of warning falsely."""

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
    _operational_status = _invariants.SelectedRebuildInvariantsTests._operational_status
    _cancel_http = _invariants.SelectedRebuildInvariantsTests._cancel_http

    def test_observer_lock_error_during_healthy_embedding_defers_without_warning(self) -> None:
        from branespace.app.services.memory.revectorizations.execution import driver as rev_driver
        from branespace.data_layer.common.memory_corpus.coordination import (
            MemoryActiveGenerationFenceUnavailable,
        )

        job_id = self.queue_http()
        worker = self.remount()
        batches: list[tuple[tuple[str, int], ...]] = []
        observed: list[tuple[str, int, str, int]] = []

        def during_healthy_call(_submitted):
            if observed:
                return
            observer = rev_driver._MemoryRevectorizationDriver(
                app_home=self.home,
                plugin_source_roots=(self.fixture.source_root,),
                mounted_runtime=self.fixture.mounted_runtime,
            )
            with patch.object(
                rev_driver,
                "_try_acquire_memory_revectorization_shared_scope_fence",
                side_effect=MemoryActiveGenerationFenceUnavailable(),
            ):
                wake = observer.wake_job(job_id=job_id)
            status = self._operational_status()
            observed.append(
                (
                    wake.state.value,
                    wake.runner_attempt_count,
                    status["mode"],
                    status["unresolved_count"],
                )
            )

        self._install_counting_embedding_provider(batches, on_call=during_healthy_call)
        with self.target():
            result = worker.wake_job(job_id=job_id)

        self.assertEqual(observed, [("live_unavailable", 0, "normal", 0)])
        self.assertEqual(result.state.value, "terminal")
        self.assert_terminal(job_id, "completed")
        self.assertEqual([len(batch) for batch in batches], [8, 2])
        self.assertEqual(self.model_calls(), 2)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)

    def test_genuinely_interrupted_dispatch_stays_visible_after_transient_lock_error(
        self,
    ) -> None:
        from branespace.app.services.memory.provider_databases.rebuild_binding import (
            SelectedMemoryRebuildController,
        )
        from branespace.app.services.memory.revectorizations.execution import driver as rev_driver
        from branespace.data_layer.common.memory_corpus.coordination import (
            MemoryActiveGenerationFenceUnavailable,
        )

        job_id = self.queue_http()
        batches: list[tuple[tuple[str, int], ...]] = []
        original_dispatch = SelectedMemoryRebuildController._dispatch
        interrupted = False

        def fail_before_commit(controller, session, scope, action, **kwargs):
            nonlocal interrupted
            if action == "commit_page" and not interrupted:
                interrupted = True
                raise RuntimeError("synthetic interruption before commit_page")
            return original_dispatch(controller, session, scope, action, **kwargs)

        with (
            self.target(),
            patch.object(SelectedMemoryRebuildController, "_dispatch", fail_before_commit),
        ):
            self._run_fresh_worker(batches=batches, job_id=job_id)

        self.assertTrue(interrupted)
        self.assertEqual([len(batch) for batch in batches], [8])
        self.assertEqual(self.model_calls(), 1)

        # Transient lock-inspection failure must defer without repeating the embedding call.
        restarted = self.remount()
        self._install_counting_embedding_provider(batches)
        with (
            self.target(),
            patch.object(
                rev_driver,
                "_try_acquire_memory_revectorization_shared_scope_fence",
                side_effect=MemoryActiveGenerationFenceUnavailable(),
            ),
        ):
            deferred = restarted.wake_job(job_id=job_id)
        self.assertEqual(deferred.state.value, "live_unavailable")
        self.assertEqual(deferred.runner_attempt_count, 0)
        self.assertEqual(self.model_calls(), 1)

        # Once lock inspection works, the genuinely interrupted dispatch is diagnosed & recoverable.
        with self.target():
            diagnosed = restarted.wake_job(job_id=job_id)
        self.assertEqual(diagnosed.state.value, "outcome_unknown")
        self.assertEqual(self.model_calls(), 1)
        status = self._operational_status()
        self.assertEqual(status["mode"], "alternate")
        self.assertEqual(status["unresolved_count"], 1)
        self.assertEqual(status["failures"][0]["status"], "outcome_unknown")

        self._cancel_http(job_id, "cancel-after-transient-lock-error")
        with self.target():
            self._run_fresh_worker(batches=batches, job_id=job_id)
        self.assert_terminal(job_id, "cancelled")
        self.assertEqual(self.model_calls(), 1)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)


class UserRecoveryPathTests(unittest.TestCase):
    """End-to-end Core recovery projection from Operational Status through fresh rebuild."""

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
    tearDown = _rebuild.SelectedActualRebuildTests.tearDown
    target = _rebuild.SelectedActualRebuildTests.target
    remount = _rebuild.SelectedActualRebuildTests.remount
    corpus_state = _rebuild.SelectedActualRebuildTests.corpus_state
    model_calls = _rebuild.SelectedActualRebuildTests.model_calls
    _install_counting_embedding_provider = (
        _rebuild.SelectedActualRebuildTests._install_counting_embedding_provider
    )
    _run_fresh_worker = _rebuild.SelectedActualRebuildTests._run_fresh_worker
    _operational_status = _invariants.SelectedRebuildInvariantsTests._operational_status
    _queue_http_with_key = _invariants.SelectedRebuildInvariantsTests._queue_http_with_key
    _cancel_http = _invariants.SelectedRebuildInvariantsTests._cancel_http

    def test_interrupted_rebuild_projects_target_pause_reason_cancel_and_fresh_rebuild(
        self,
    ) -> None:
        from branespace.app.services.memory.provider_databases.rebuild_binding import (
            SelectedMemoryRebuildController,
        )

        job_id = self.queue_http()
        batches: list[tuple[tuple[str, int], ...]] = []
        original_dispatch = SelectedMemoryRebuildController._dispatch
        interrupted = False

        def fail_before_commit(controller, session, scope, action, **kwargs):
            nonlocal interrupted
            if action == "commit_page" and not interrupted:
                interrupted = True
                raise RuntimeError("synthetic interruption before commit_page")
            return original_dispatch(controller, session, scope, action, **kwargs)

        with (
            self.target(),
            patch.object(SelectedMemoryRebuildController, "_dispatch", fail_before_commit),
        ):
            self._run_fresh_worker(batches=batches, job_id=job_id)

        self.assertTrue(interrupted)
        self.assertEqual([len(batch) for batch in batches], [8])
        self.assertEqual(self.model_calls(), 1)

        # Wake after interruption pauses the job and surfaces the actionable warning.
        with self.target():
            paused_drive = self.remount().wake_job(job_id=job_id)
        self.assertEqual(paused_drive.state.value, "outcome_unknown")
        self.assertEqual(self.model_calls(), 1)

        op_status = self._operational_status()
        self.assertEqual(op_status["mode"], "alternate")
        self.assertEqual(op_status["unresolved_count"], 1)
        [failure] = op_status["failures"]
        self.assertEqual(failure["status"], "outcome_unknown")
        self.assertEqual(failure["title"], "Memory collection rebuild paused")
        self.assertEqual(failure["scope_label"], f"Memory collection · {source.MEMORY_SCOPE_ID}")
        self.assertIn("paused to avoid repeating model work", failure["detail"])
        self.assertEqual(
            failure["navigation_target"],
            {
                "kind": "memory_collection",
                "provider_id": source.MEMORY_PROVIDER_ID,
                "scope_id": source.MEMORY_SCOPE_ID,
                "job_id": job_id,
            },
        )
        self.assertEqual(failure["actions"][0]["id"], "open_memory_collection")
        self.assertEqual(failure["actions"][0]["label"], "Open Memory collection")
        self.assertEqual(failure["actions"][0]["kind"], "settings")
        self.assertTrue(failure["actions"][0]["available"])

        # Preview points to the paused job, and status explicitly reports why it is paused.
        preview_body = {
            "memory_provider_id": source.MEMORY_PROVIDER_ID,
            "memory_scope_id": source.MEMORY_SCOPE_ID,
            "expected_settings_revision": self.fixture.settings_revision,
        }
        with self._client(self.endpoint()) as client, self.target():
            paused_preview = client.post(
                http.PATH + "/preview",
                headers=http.AUTHORIZATION,
                json=preview_body,
            )
            self.assertEqual(paused_preview.status_code, 200, paused_preview.text)
            self.assertEqual(paused_preview.json()["latest_job_id"], job_id)
            paused_status = client.get(f"{http.PATH}/{job_id}", headers=http.AUTHORIZATION)
            self.assertEqual(paused_status.status_code, 200, paused_status.text)
            self.assertEqual(paused_status.json()["job_state"], "running")
            self.assertEqual(paused_status.json()["authorization_state"], "active")
            self.assertEqual(paused_status.json()["paused_reason"], "outcome_unconfirmed")

        # User cancels the paused rebuild; cancellation clears the warning without repeating work.
        self._cancel_http(job_id, "user-recovery-cancel-1")
        with self._client(self.endpoint()) as client:
            cancelling = client.get(f"{http.PATH}/{job_id}", headers=http.AUTHORIZATION)
            self.assertEqual(cancelling.status_code, 200, cancelling.text)
            self.assertEqual(cancelling.json()["authorization_state"], "cancel_requested")
            self.assertIsNone(cancelling.json()["paused_reason"])

        with self.target():
            self._run_fresh_worker(batches=batches, job_id=job_id)
        self.assert_terminal(job_id, "cancelled")
        self.assertEqual(self.model_calls(), 1)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)
        self.assertEqual(self._operational_status()["mode"], "normal")

        # Fresh preview is ready; user starts a fresh rebuild and it completes cleanly as [8, 2].
        self.remount()
        fresh_job_id = self._queue_http_with_key("user-recovery-fresh-start-1")
        self.assertNotEqual(fresh_job_id, job_id)
        with self.target():
            self._run_fresh_worker(batches=batches, job_id=fresh_job_id)
        self.assert_terminal(fresh_job_id, "completed")
        self.assertEqual([len(batch) for batch in batches], [8, 8, 2])
        self.assertEqual(self.model_calls(), 3)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)
        with self._client(self.endpoint()) as client, self.target():
            done_status = client.get(f"{http.PATH}/{fresh_job_id}", headers=http.AUTHORIZATION)
            self.assertEqual(done_status.status_code, 200, done_status.text)
            self.assertEqual(done_status.json()["job_state"], "completed")
            self.assertIsNone(done_status.json()["paused_reason"])


class _CatalogBackedNativeProvisioner:
    """Catalog-backed MemoryNativeVectorLayoutProvisioner double with canonical journal events.

    Mirrors PostgreSQL/Oracle _step semantics: durable intent precedes DDL,
    reconcile_rebuild_step verifies catalog presence without emitting DDL or bumping
    acquisition_generation, and absence/mismatch after recorded intent stays unresolved.
    """

    def __init__(
        self,
        *,
        storage_provider_factory,
        create_index_succeeds: bool = True,
        lose_index_ack: bool = True,
        create_table_succeeds: bool = True,
        create_grant_succeeds: bool = True,
        lose_ack_steps: set[str] | None = None,
        wrong_definition_steps: set[str] | None = None,
        catalog_read_error_steps: set[str] | None = None,
        readiness_error_steps: set[str] | None = None,
        precondition_error_on_layout: str | None = None,
        on_ddl=None,
        on_reconcile=None,
    ) -> None:
        self._storage_provider_factory = storage_provider_factory
        self.present: dict[str, bool] = {
            "table": False,
            "grant": False,
            "index": False,
        }
        self.succeeds: dict[str, bool] = {
            "table": create_table_succeeds,
            "grant": create_grant_succeeds,
            "index": create_index_succeeds,
        }
        self.lose_ack_steps: set[str] = (
            set(lose_ack_steps)
            if lose_ack_steps is not None
            else ({"index"} if lose_index_ack else set())
        )
        self.wrong_definition_steps: set[str] = set(wrong_definition_steps or ())
        self.catalog_read_error_steps: set[str] = set(catalog_read_error_steps or ())
        self.readiness_error_steps: set[str] = set(readiness_error_steps or ())
        self.precondition_error_on_layout = precondition_error_on_layout
        self.on_ddl = on_ddl
        self.on_reconcile = on_reconcile

        self.layout_calls = 0
        self.index_calls = 0
        self.reconcile_calls = 0
        self.inspect_calls = 0
        self.ddl_counts: dict[str, int] = {"table": 0, "grant": 0, "index": 0}
        self.journal: dict[tuple[str, str], dict[str, str | None]] = {}
        self.acquisitions: list[int] = []
        self.reconcile_acquisitions: list[int] = []
        self.layout_acquisitions: list[int] = []

    @property
    def ddl_builds(self) -> int:
        return self.ddl_counts["index"]

    @property
    def index_present(self) -> bool:
        return self.present["index"]

    @index_present.setter
    def index_present(self, value: bool) -> None:
        self.present["index"] = value

    def _append_event(self, request, *, step: str, phase: str) -> str:
        event_type = (
            "kernel.storage.native_vector_layout.entered.v1"
            if phase == "entered"
            else "kernel.storage.native_vector_layout.settled.v1"
        )
        with self._storage_provider_factory().session() as session, session.transaction() as scope:
            event = session.events.append_in_current_transaction(
                scope=scope,
                event_type=event_type,
                actor_id="local.node.operator",
                source="kernel.storage.native_vector_layout",
                payload={
                    "schema_version": 1,
                    "job_id": request.job_id,
                    "authorization_digest": request.authorization_digest,
                    "step": step,
                    "target_generation_pin": request.target_generation_pin,
                },
            )
            return event.id

    def _run_step(self, request, *, step: str) -> str:
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorOutcomeUnknown,
            MemoryNativeVectorReadinessUnavailable,
        )

        key = (request.job_id, step)
        entry = self.journal.get(key)
        if entry is None:
            intent_id = self._append_event(request, step=step, phase="entered")
            entry = {"intent_event_id": intent_id, "completion_event_id": None}
            self.journal[key] = entry
            self.ddl_counts[step] += 1
            if self.on_ddl is not None:
                self.on_ddl(step, request)
            if self.succeeds[step]:
                self.present[step] = True
            if step in self.lose_ack_steps or not self.succeeds[step]:
                raise MemoryNativeVectorOutcomeUnknown(
                    f"synthetic lost {step} acknowledgement", reason="unconfirmed"
                )
        if entry["completion_event_id"] is not None:
            if step == "index" and step in self.readiness_error_steps:
                raise MemoryNativeVectorReadinessUnavailable("synthetic readiness failure")
            return entry["completion_event_id"]
        if step in self.catalog_read_error_steps:
            raise MemoryNativeVectorOutcomeUnknown(
                "synthetic catalog read error", reason="catalog_read_error"
            )
        if step in self.wrong_definition_steps:
            raise MemoryNativeVectorOutcomeUnknown(
                "synthetic mismatched definition", reason="mismatched"
            )
        if not self.present[step]:
            raise MemoryNativeVectorOutcomeUnknown(
                f"{step} absent after recorded intent", reason="unconfirmed"
            )
        if step == "index" and step in self.readiness_error_steps:
            raise MemoryNativeVectorReadinessUnavailable("synthetic readiness failure")
        completion_id = self._append_event(request, step=step, phase="settled")
        entry["completion_event_id"] = completion_id
        return completion_id

    def prepare_initial_layout(self, request):
        raise AssertionError("unexpected prepare_initial_layout call")

    def prepare_rebuild_layout(self, request):
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorLayoutReceipt,
            MemoryNativeVectorPreconditionUnavailable,
        )

        self.layout_calls += 1
        self.layout_acquisitions.append(request.acquisition_generation)
        if self.precondition_error_on_layout is not None:
            raise MemoryNativeVectorPreconditionUnavailable(self.precondition_error_on_layout)
        self._run_step(request, step="table")
        completion = self._run_step(request, step="grant")
        return MemoryNativeVectorLayoutReceipt(request.job_id, "sha256:" + "1" * 64, completion)

    def build_rebuild_index(self, request):
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorIndexReceipt,
        )

        self.index_calls += 1
        self.acquisitions.append(request.acquisition_generation)
        completion = self._run_step(request, step="index")
        return MemoryNativeVectorIndexReceipt(request.job_id, "sha256:" + "2" * 64, completion)

    def inspect_rebuild_journal(self, request):
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MEMORY_NATIVE_VECTOR_STEPS,
            MemoryNativeVectorJournalStep,
        )

        self.inspect_calls += 1
        steps = []
        for step in MEMORY_NATIVE_VECTOR_STEPS:
            entry = self.journal.get((request.job_id, step))
            if entry is not None:
                steps.append(
                    MemoryNativeVectorJournalStep(
                        job_id=request.job_id,
                        step=step,
                        request_digest="sha256:" + "1" * 64,
                        intent_event_id=entry["intent_event_id"],
                        completion_event_id=entry["completion_event_id"],
                    )
                )
        return tuple(steps)

    def reconcile_rebuild_step(self, request, *, step):
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorOutcomeUnknown,
            MemoryNativeVectorPreconditionUnavailable,
            MemoryNativeVectorReadinessUnavailable,
            MemoryNativeVectorStepReceipt,
        )

        self.reconcile_calls += 1
        self.reconcile_acquisitions.append(request.acquisition_generation)
        if self.on_reconcile is not None:
            self.on_reconcile(step, request)
        entry = self.journal.get((request.job_id, step))
        if entry is None:
            raise MemoryNativeVectorPreconditionUnavailable("intent missing")
        if step in self.catalog_read_error_steps:
            raise MemoryNativeVectorOutcomeUnknown(
                "synthetic catalog read error", reason="catalog_read_error"
            )
        if step in self.wrong_definition_steps:
            raise MemoryNativeVectorOutcomeUnknown(
                "synthetic mismatched definition", reason="mismatched"
            )
        if not self.present[step]:
            raise MemoryNativeVectorOutcomeUnknown(
                f"{step} absent after recorded intent", reason="unconfirmed"
            )
        if step == "index" and step in self.readiness_error_steps:
            raise MemoryNativeVectorReadinessUnavailable("synthetic readiness failure")
        completion = entry["completion_event_id"]
        if completion is None:
            completion = self._append_event(request, step=step, phase="settled")
            entry["completion_event_id"] = completion
        return MemoryNativeVectorStepReceipt(
            job_id=request.job_id,
            step=step,
            request_digest="sha256:" + "1" * 64,
            intent_event_id=entry["intent_event_id"],
            completion_event_id=completion,
        )


class NativeIndexLostAckReconciliationTests(unittest.TestCase):
    """Catalog reconciliation, Check again, multi-step recovery, and pre-DDL classification."""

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
    tearDown = _rebuild.SelectedActualRebuildTests.tearDown
    target = _rebuild.SelectedActualRebuildTests.target
    remount = _rebuild.SelectedActualRebuildTests.remount
    corpus_state = _rebuild.SelectedActualRebuildTests.corpus_state
    model_calls = _rebuild.SelectedActualRebuildTests.model_calls
    _install_counting_embedding_provider = (
        _rebuild.SelectedActualRebuildTests._install_counting_embedding_provider
    )
    _operational_status = _invariants.SelectedRebuildInvariantsTests._operational_status
    _queue_http_with_key = _invariants.SelectedRebuildInvariantsTests._queue_http_with_key
    _cancel_http = _invariants.SelectedRebuildInvariantsTests._cancel_http

    def _operational_endpoint(
        self,
        *,
        native: _CatalogBackedNativeProvisioner | None = None,
        wake_worker=None,
    ):
        from branespace.app.server.features.operational_status.composition import (
            AppOperationalEndpoint,
        )

        if not self.fixture.mounted_runtime._operation_scope_registry._accepting:
            self.remount()
        return AppOperationalEndpoint(
            app_home=self.home,
            mounted_runtime=self.fixture.mounted_runtime,
            plugin_source_roots=(self.fixture.source_root,),
            memory_native_vector_layouts=native,
            memory_wake_worker=wake_worker,
            storage_provider=self.reopen(),
        )

    def _http_client(
        self,
        *,
        native: _CatalogBackedNativeProvisioner | None = None,
        wake_worker=None,
    ):
        from fastapi.testclient import TestClient

        from branespace.kernel.domain.substrate.status import (
            KernelStatus,
            StatusCheck,
            StatusState,
        )
        from branespace.surfaces.http.application.asgi import create_asgi_app
        from branespace.surfaces.http.application.services import HttpServices
        from tests.support.http.fakes import StaticStatusService

        op_endpoint = self._operational_endpoint(native=native, wake_worker=wake_worker)
        status = KernelStatus(
            checks=(StatusCheck(name="kernel", state=StatusState.PASS, detail="ok"),),
        )
        class _OperationalVerifier(http._Verifier):
            def idempotency_key_collides_with_authority(self, *, idempotency_key: str) -> bool:
                return False

        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                local_http_command_authority_verifier=_OperationalVerifier(),
                memory_revectorization_endpoint=self.endpoint(),
                operational_endpoint=op_endpoint,
            )
        )
        return TestClient(app), op_endpoint

    def _acquisition_generation(self, job_id: str) -> int:
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            record = session.memory_authorizations.get(job_id)
            assert record is not None
            return record.acquisition_generation

    def _run_wake_worker(self, *, native: _CatalogBackedNativeProvisioner) -> int:
        from branespace.app.services.memory.revectorizations.execution.wake_worker import (
            MemoryRevectorizationWakeWorker,
        )

        async def _drive() -> int:
            if not self.fixture.mounted_runtime._operation_scope_registry._accepting:
                self.remount()
            started_here = not self.fixture.mounted_runtime.started
            if started_here:
                await self.fixture.mounted_runtime.start()
            worker = MemoryRevectorizationWakeWorker(
                app_home=self.home,
                plugin_source_roots=(self.fixture.source_root,),
                mounted_runtime=self.fixture.mounted_runtime,
                native_vector_layouts=native,
            )
            await worker.start()
            try:
                await asyncio.wait_for(worker._queue.join(), timeout=15)
                return worker._queue.qsize()
            finally:
                await worker.stop()
                if started_here:
                    await self.fixture.mounted_runtime.stop()

        return asyncio.run(_drive())

    def test_lost_create_index_ack_reconciles_from_catalog_and_completes_on_single_wake(
        self,
    ) -> None:
        job_id = self.queue_http()
        self.remount()
        batches: list[tuple[tuple[str, int], ...]] = []
        self._install_counting_embedding_provider(batches)
        native = _CatalogBackedNativeProvisioner(
            storage_provider_factory=self.reopen,
            create_index_succeeds=True,
            lose_index_ack=True,
        )

        with self.target():
            remaining = self._run_wake_worker(native=native)

        self.assertEqual(remaining, 0)
        self.assert_terminal(job_id, "completed")
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "promoted")
        self.assertEqual(snapshot.generation, state.target)
        self.assertEqual([len(batch) for batch in batches], [8, 2])
        self.assertEqual(len({item for batch in batches for item in batch}), 10)
        self.assertEqual(self.model_calls(), 2)
        self.assertEqual(native.ddl_counts, {"table": 1, "grant": 1, "index": 1})
        self.assertEqual(native.reconcile_calls, 1)
        self.assertEqual(native.reconcile_acquisitions, [1])
        self.assertEqual(native.acquisitions, [1, 2])
        op_status = self._operational_status()
        self.assertEqual(op_status["mode"], "normal")
        self.assertEqual(op_status["unresolved_count"], 0)

    def test_absent_create_index_surfaces_warning_and_check_again_reconciles_without_ddl(
        self,
    ) -> None:
        from branespace.app.services.memory.revectorizations.execution.wake_worker import (
            MemoryRevectorizationWakeWorker,
        )

        job_id = self.queue_http()
        self.remount()
        batches: list[tuple[tuple[str, int], ...]] = []
        self._install_counting_embedding_provider(batches)
        native = _CatalogBackedNativeProvisioner(
            storage_provider_factory=self.reopen,
            create_index_succeeds=False,
            lose_index_ack=True,
        )

        with self.target():
            remaining = self._run_wake_worker(native=native)

        self.assertEqual(remaining, 0)
        self.assertEqual(self._acquisition_generation(job_id), 1)
        self.assertEqual(native.ddl_counts, {"table": 1, "grant": 1, "index": 1})
        self.assertEqual(self.model_calls(), 2)
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "ready")
        self.assertEqual(snapshot.generation, self.generation)

        # Both Operational Status and Memory collections project the same durable warning.
        client, _op = self._http_client(native=native)
        with client:
            op_resp = client.get("/api/v1/operational-status", headers=http.AUTHORIZATION)
            self.assertEqual(op_resp.status_code, 200, op_resp.text)
            op_status = op_resp.json()
            self.assertEqual(op_status["mode"], "alternate")
            self.assertEqual(op_status["unresolved_count"], 1)
            [failure] = op_status["failures"]
            self.assertEqual(failure["status"], "outcome_unknown")
            self.assertEqual(failure["title"], "Memory collection index unconfirmed")
            self.assertEqual(
                failure["detail"],
                "The new index hasn’t been confirmed. Your current index is still in use.",
            )
            action_ids = [action["id"] for action in failure["actions"]]
            self.assertIn("check_memory_native_step", action_ids)
            self.assertIn("open_memory_collection", action_ids)
            check_action = next(
                action for action in failure["actions"] if action["id"] == "check_memory_native_step"
            )
            self.assertEqual(check_action["label"], "Check again")
            self.assertEqual(check_action["kind"], "command")
            self.assertTrue(check_action["available"])

            mem_resp = client.get(f"{http.PATH}/{job_id}", headers=http.AUTHORIZATION)
            self.assertEqual(mem_resp.status_code, 200, mem_resp.text)
            mem_status = mem_resp.json()
            self.assertEqual(mem_status["job_state"], "running")
            self.assertEqual(mem_status["authorization_state"], "active")
            self.assertEqual(mem_status["paused_reason"], "memory_index_unconfirmed")
            self.assertEqual(mem_status["verification_state"], "waiting")
            self.assertEqual(mem_status["operational_failure_id"], failure["id"])
            self.assertEqual(mem_status["operational_failure_revision"], failure["revision"])
            self.assertEqual(
                mem_status["operational_recovery_action_id"], "check_memory_native_step"
            )
            self.assertIsNone(mem_status["operational_pending_recovery"])
            self.assertIsNone(mem_status["operational_last_check_status"])

            # 1) Check again while absent -> inconclusive, 0 DDL, 0 embeddings, same acquisition.
            absent_resp = client.post(
                f"/api/v1/operational-failures/{failure['id']}/actions",
                headers=http.AUTHORIZATION,
                json={
                    "action_id": "check_memory_native_step",
                    "expected_revision": failure["revision"],
                    "request_id": str(uuid4()),
                },
            )
            self.assertEqual(absent_resp.status_code, 200, absent_resp.text)
            self.assertFalse(absent_resp.json()["resolved"])
            rev_after_absent = absent_resp.json()["failure"]["revision"]
            self.assertEqual(self._acquisition_generation(job_id), 1)
            mem_after_absent = client.get(f"{http.PATH}/{job_id}", headers=http.AUTHORIZATION).json()
            self.assertEqual(mem_after_absent["operational_last_check_status"], "inconclusive")
            self.assertEqual(mem_after_absent["verification_state"], "waiting")

            # 2) Check again with wrong definition -> inconclusive, 0 DDL, same acquisition.
            native.wrong_definition_steps.add("index")
            mismatch_resp = client.post(
                f"/api/v1/operational-failures/{failure['id']}/actions",
                headers=http.AUTHORIZATION,
                json={
                    "action_id": "check_memory_native_step",
                    "expected_revision": rev_after_absent,
                    "request_id": str(uuid4()),
                },
            )
            native.wrong_definition_steps.discard("index")
            self.assertEqual(mismatch_resp.status_code, 200, mismatch_resp.text)
            self.assertFalse(mismatch_resp.json()["resolved"])
            rev_after_mismatch = mismatch_resp.json()["failure"]["revision"]

            # 3) Temporary catalog-read error -> failed (never wedges Check again or Cancel).
            native.catalog_read_error_steps.add("index")
            read_err_resp = client.post(
                f"/api/v1/operational-failures/{failure['id']}/actions",
                headers=http.AUTHORIZATION,
                json={
                    "action_id": "check_memory_native_step",
                    "expected_revision": rev_after_mismatch,
                    "request_id": str(uuid4()),
                },
            )
            native.catalog_read_error_steps.discard("index")
            self.assertEqual(read_err_resp.status_code, 200, read_err_resp.text)
            self.assertFalse(read_err_resp.json()["resolved"])
            rev_after_err = read_err_resp.json()["failure"]["revision"]
            mem_after_err = client.get(f"{http.PATH}/{job_id}", headers=http.AUTHORIZATION).json()
            self.assertEqual(mem_after_err["operational_last_check_status"], "failed")
            self.assertEqual(mem_after_err["verification_state"], "waiting")
            self.assertEqual(native.ddl_counts, {"table": 1, "grant": 1, "index": 1})
            self.assertEqual(self._acquisition_generation(job_id), 1)

        # 4) Idle worker already ran while absent; index finishes in catalog -> Check again settles
        #    with 0 DDL, resolves warning, wakes idle worker via submit_wake_threadsafe, and promotes.
        async def verify_and_promote() -> None:
            if not self.fixture.mounted_runtime._operation_scope_registry._accepting:
                self.remount()
                self._install_counting_embedding_provider(batches)
            started_here = not self.fixture.mounted_runtime.started
            if started_here:
                await self.fixture.mounted_runtime.start()
            worker = MemoryRevectorizationWakeWorker(
                app_home=self.home,
                plugin_source_roots=(self.fixture.source_root,),
                mounted_runtime=self.fixture.mounted_runtime,
                native_vector_layouts=native,
            )
            await worker.start()
            try:
                # Let startup Option A check settle with index still absent (worker becomes idle).
                await asyncio.wait_for(worker._queue.join(), timeout=15)
                self.assertEqual(self._acquisition_generation(job_id), 1)
                native.index_present = True
                client_live, _ = self._http_client(native=native, wake_worker=worker)
                with client_live:
                    ok_resp = await asyncio.to_thread(
                        client_live.post,
                        f"/api/v1/operational-failures/{failure['id']}/actions",
                        headers=http.AUTHORIZATION,
                        json={
                            "action_id": "check_memory_native_step",
                            "expected_revision": rev_after_err,
                            "request_id": str(uuid4()),
                        },
                    )
                    self.assertEqual(ok_resp.status_code, 200, ok_resp.text)
                    self.assertTrue(ok_resp.json()["resolved"])
                await asyncio.wait_for(worker._queue.join(), timeout=15)
            finally:
                await worker.stop()
                if started_here:
                    await self.fixture.mounted_runtime.stop()

        with self.target():
            asyncio.run(verify_and_promote())

        self.assert_terminal(job_id, "completed")
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "promoted")
        self.assertEqual(snapshot.generation, state.target)
        self.assertEqual(native.ddl_counts, {"table": 1, "grant": 1, "index": 1})
        self.assertEqual(self.model_calls(), 2)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)
        self.assertEqual(self._operational_status()["mode"], "normal")

    def test_check_again_double_click_cancel_race_and_interrupted_pending_recovery(self) -> None:
        import threading

        from branespace.app.services.operational_failures.commands import service_for_session
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )
        from branespace.surfaces.http.features.operational.contracts import (
            OperationalRequestConflict,
        )

        job_id = self.queue_http()
        self.remount()
        batches: list[tuple[tuple[str, int], ...]] = []
        self._install_counting_embedding_provider(batches)
        native = _CatalogBackedNativeProvisioner(
            storage_provider_factory=self.reopen,
            create_index_succeeds=False,
            lose_index_ack=True,
        )
        with self.target():
            self._run_wake_worker(native=native)

        # Double-click / concurrent clicks: single-flight claim, zero duplicate reconcile.
        entered = threading.Event()
        release = threading.Event()

        def block_once(_step, _request):
            entered.set()
            release.wait(timeout=5)

        native.on_reconcile = block_once
        op_endpoint = self._operational_endpoint(native=native)
        [failure] = op_endpoint.status()["failures"]
        calls_before = native.reconcile_calls
        outcomes: list[object] = []

        def run_first():
            outcomes.append(
                op_endpoint.recover(
                    failure_id=failure["id"],
                    action_id="check_memory_native_step",
                    expected_revision=failure["revision"],
                    request_id=str(uuid4()),
                )
            )

        t1 = threading.Thread(target=run_first)
        t1.start()
        self.assertTrue(entered.wait(timeout=5))
        with self.assertRaises(OperationalRequestConflict):
            op_endpoint.recover(
                failure_id=failure["id"],
                action_id="check_memory_native_step",
                expected_revision=failure["revision"],
                request_id=str(uuid4()),
            )
        release.set()
        t1.join(timeout=5)
        native.on_reconcile = None
        self.assertEqual(len(outcomes), 1)
        self.assertEqual(native.reconcile_calls, calls_before + 1)

        # Interrupted pending check: busy scope lock defers; free custody settles via Check recovery outcome.
        [failure] = op_endpoint.status()["failures"]
        pending_req_id = str(uuid4())
        with self.reopen().session() as session:
            service, transactions, _store = service_for_session(session)
            with transactions.transaction() as scope:
                service.request_recovery(
                    failure_id=failure["id"],
                    expected_revision=failure["revision"],
                    action_id="check_memory_native_step",
                    request_id=pending_req_id,
                    operation_id=job_id,
                    scope=scope,
                )
        busy_fence = _acquire_memory_active_generation_scope_writer_fence(
            app_home=self.home.resolve(),
            provider_plugin_id=source.MEMORY_PLUGIN_ID,
            memory_scope_id=source.MEMORY_SCOPE_ID,
        )
        try:
            still_pending = op_endpoint.recover(
                failure_id=failure["id"],
                action_id="check_memory_native_step",
                expected_revision=failure["revision"],
                request_id=pending_req_id,
            )
            self.assertEqual(still_pending["failure"]["status"], "recovering")
            self.assertIsNotNone(still_pending["failure"]["pending_recovery"])
        finally:
            busy_fence.release()

        settled_dead = op_endpoint.recover(
            failure_id=failure["id"],
            action_id="check_memory_native_step",
            expected_revision=failure["revision"],
            request_id=pending_req_id,
        )
        self.assertFalse(settled_dead["resolved"])
        self.assertEqual(settled_dead["failure"]["status"], "outcome_unknown")
        self.assertIsNone(settled_dead["failure"]["pending_recovery"])

        # Delayed Check again racing with cancellation must never promote or leave a stale warning.
        race_entered = threading.Event()
        race_release = threading.Event()
        native.index_present = True

        def pause_during_check(_step, _request):
            race_entered.set()
            race_release.wait(timeout=5)

        native.on_reconcile = pause_during_check
        [failure] = op_endpoint.status()["failures"]
        race_result: list[object] = []

        def run_check():
            race_result.append(
                op_endpoint.recover(
                    failure_id=failure["id"],
                    action_id="check_memory_native_step",
                    expected_revision=failure["revision"],
                    request_id=str(uuid4()),
                )
            )

        t_race = threading.Thread(target=run_check)
        t_race.start()
        self.assertTrue(race_entered.wait(timeout=5))
        self._cancel_http(job_id, "cancel-racing-with-check-again")
        race_release.set()
        t_race.join(timeout=5)
        native.on_reconcile = None
        self.assertEqual(len(race_result), 1)
        self.assertFalse(race_result[0]["resolved"])

        with self.target():
            self._run_wake_worker(native=native)
        self.assert_terminal(job_id, "cancelled")
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "abandoned")
        self.assertEqual(snapshot.generation, self.generation)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)

        # Cancellation also cleanly resolves a warning whose last Check again ended outcome_unknown.
        self.remount()
        job2 = self._queue_http_with_key("native-outcome-unknown-then-cancel")
        self._install_counting_embedding_provider(batches)
        native2 = _CatalogBackedNativeProvisioner(
            storage_provider_factory=self.reopen,
            create_index_succeeds=False,
            lose_index_ack=True,
        )
        with self.target():
            self._run_wake_worker(native=native2)

        def throw_commit_unknown(_step, _request):
            raise TransactionCommitOutcomeUnknownError("synthetic commit outcome unknown")

        native2.on_reconcile = throw_commit_unknown
        op2 = self._operational_endpoint(native=native2)
        [f2] = op2.status()["failures"]
        res2 = op2.recover(
            failure_id=f2["id"],
            action_id="check_memory_native_step",
            expected_revision=f2["revision"],
            request_id=str(uuid4()),
        )
        native2.on_reconcile = None
        self.assertFalse(res2["resolved"])
        self.assertIsNotNone(res2["failure"]["pending_recovery"])

        self._cancel_http(job2, "cancel-after-check-outcome-unknown")
        with self.target():
            self._run_wake_worker(native=native2)
        self.assert_terminal(job2, "cancelled")
        self.assertEqual(self._operational_status()["unresolved_count"], 0)
        self.assertEqual(self._operational_status()["mode"], "normal")

    def test_restart_on_both_sides_of_receipt_commit_and_option_a_startup(self) -> None:
        from branespace.app.services.memory.revectorizations.execution.driver import (
            _MemoryRevectorizationDriver,
        )

        # Case A: restart while index is still absent -> Option A keeps gen unchanged, warning stays.
        job_id = self.queue_http()
        self.remount()
        batches: list[tuple[tuple[str, int], ...]] = []
        self._install_counting_embedding_provider(batches)
        native = _CatalogBackedNativeProvisioner(
            storage_provider_factory=self.reopen,
            create_index_succeeds=False,
            lose_index_ack=True,
        )
        with self.target():
            self._run_wake_worker(native=native)
        self.assertEqual(self._acquisition_generation(job_id), 1)
        self.assertEqual(self._operational_status()["unresolved_count"], 1)

        self.remount()
        self._install_counting_embedding_provider(batches)
        restarted = _MemoryRevectorizationDriver(
            app_home=self.home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            native_vector_layouts=native,
        )
        with self.target():
            recovery = restarted.recover_startup()
        self.assertEqual(recovery.outcome_unknown_count, 1)
        self.assertEqual(self._acquisition_generation(job_id), 1)
        self.assertEqual(native.ddl_counts, {"table": 1, "grant": 1, "index": 1})
        self.assertEqual(self.model_calls(), 2)
        self.assertEqual(self._operational_status()["unresolved_count"], 1)

        # Case B: index finishes while Core is down -> Option A startup settles & promotes with 0 DDL.
        native.index_present = True
        self.remount()
        self._install_counting_embedding_provider(batches)
        with self.target():
            self._run_wake_worker(native=native)
        self.assert_terminal(job_id, "completed")
        self.assertEqual(native.ddl_counts, {"table": 1, "grant": 1, "index": 1})
        self.assertEqual(self.model_calls(), 2)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)

        # Case C: crash AFTER receipt commit (Check again resolved with wake_worker=None) BEFORE wake.
        self.remount()
        # Trigger another rebuild by switching back via fresh home-level test fixture:
        case = _rebuild.SelectedActualRebuildTests("runTest")
        case.setUp()
        try:
            job_c = case.queue_http()
            case.remount()
            batches_c: list[tuple[tuple[str, int], ...]] = []
            case._install_counting_embedding_provider(batches_c)
            native_c = _CatalogBackedNativeProvisioner(
                storage_provider_factory=case.reopen,
                create_index_succeeds=False,
                lose_index_ack=True,
            )

            async def _drive_case():
                await case.fixture.mounted_runtime.start()
                worker = MemoryRevectorizationWakeWorker(
                    app_home=case.home,
                    plugin_source_roots=(case.fixture.source_root,),
                    mounted_runtime=case.fixture.mounted_runtime,
                    native_vector_layouts=native_c,
                )
                await worker.start()
                try:
                    await asyncio.wait_for(worker._queue.join(), timeout=15)
                finally:
                    await worker.stop()
                    await case.fixture.mounted_runtime.stop()

            with case.target():
                asyncio.run(_drive_case())

            native_c.index_present = True
            from branespace.app.server.features.operational_status.composition import (
                AppOperationalEndpoint,
            )

            case.remount()
            op_c = AppOperationalEndpoint(
                app_home=case.home,
                mounted_runtime=case.fixture.mounted_runtime,
                plugin_source_roots=(case.fixture.source_root,),
                memory_native_vector_layouts=native_c,
                memory_wake_worker=None,  # Simulate crash before worker is woken.
                storage_provider=case.reopen(),
            )
            [fc] = op_c.status()["failures"]
            checked = op_c.recover(
                failure_id=fc["id"],
                action_id="check_memory_native_step",
                expected_revision=fc["revision"],
                request_id=str(uuid4()),
            )
            self.assertTrue(checked["resolved"])
            self.assertEqual(op_c.status()["unresolved_count"], 0)
            state_c, snapshot_c = case.corpus_state(job_c)
            self.assertEqual(state_c.state, "ready")
            self.assertEqual(snapshot_c.generation, case.generation)

            # Restart wakes the job and promotes with 0 extra DDL and 0 extra embeddings.
            case.remount()
            case._install_counting_embedding_provider(batches_c)
            with case.target():
                asyncio.run(_drive_case())
            case.assert_terminal(job_c, "completed")
            state_c, snapshot_c = case.corpus_state(job_c)
            self.assertEqual(state_c.state, "promoted")
            self.assertEqual(snapshot_c.generation, state_c.target)
            self.assertEqual(native_c.ddl_counts, {"table": 1, "grant": 1, "index": 1})
            self.assertEqual(case.model_calls(), 2)
        finally:
            case.doCleanups()

    def test_multiple_lost_ddl_replies_table_grant_index_and_step_specific_copy(self) -> None:
        # 1) All three distinct lost DDL replies (table, grant, index) complete on ONE wake.
        job_id = self.queue_http()
        self.remount()
        batches: list[tuple[tuple[str, int], ...]] = []
        self._install_counting_embedding_provider(batches)
        native = _CatalogBackedNativeProvisioner(
            storage_provider_factory=self.reopen,
            create_table_succeeds=True,
            create_grant_succeeds=True,
            create_index_succeeds=True,
            lose_ack_steps={"table", "grant", "index"},
        )
        with self.target():
            remaining = self._run_wake_worker(native=native)

        self.assertEqual(remaining, 0)
        self.assert_terminal(job_id, "completed")
        self.assertEqual(native.ddl_counts, {"table": 1, "grant": 1, "index": 1})
        self.assertEqual(native.reconcile_calls, 3)
        self.assertEqual([len(batch) for batch in batches], [8, 2])
        self.assertEqual(self.model_calls(), 2)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)

        # 2) Absent table and absent grant each surface step-specific copy and resume after Check again.
        for step, expected_code, expected_phrase in (
            (
                "table",
                "memory_layout_table_unconfirmed",
                "The new layout table hasn’t been confirmed.",
            ),
            (
                "grant",
                "memory_layout_grant_unconfirmed",
                "Access permissions for the new layout haven’t been confirmed.",
            ),
        ):
            with self.subTest(step=step):
                case = _rebuild.SelectedActualRebuildTests("runTest")
                case.setUp()
                try:
                    j_id = case.queue_http()
                    case.remount()
                    case_batches: list[tuple[tuple[str, int], ...]] = []
                    case._install_counting_embedding_provider(case_batches)
                    case_native = _CatalogBackedNativeProvisioner(
                        storage_provider_factory=case.reopen,
                        create_table_succeeds=(step != "table"),
                        create_grant_succeeds=(step != "grant"),
                        create_index_succeeds=True,
                        lose_ack_steps={step},
                    )

                    async def _drive_step(_case=case, _native=case_native):
                        await _case.fixture.mounted_runtime.start()
                        worker = MemoryRevectorizationWakeWorker(
                            app_home=_case.home,
                            plugin_source_roots=(_case.fixture.source_root,),
                            mounted_runtime=_case.fixture.mounted_runtime,
                            native_vector_layouts=_native,
                        )
                        await worker.start()
                        try:
                            await asyncio.wait_for(worker._queue.join(), timeout=15)
                        finally:
                            await worker.stop()
                            await _case.fixture.mounted_runtime.stop()

                    with case.target():
                        asyncio.run(_drive_step())

                    from branespace.app.server.features.operational_status.composition import (
                        AppOperationalEndpoint,
                    )

                    case.remount()
                    case._install_counting_embedding_provider(case_batches)
                    op = AppOperationalEndpoint(
                        app_home=case.home,
                        mounted_runtime=case.fixture.mounted_runtime,
                        plugin_source_roots=(case.fixture.source_root,),
                        memory_native_vector_layouts=case_native,
                        storage_provider=case.reopen(),
                    )
                    [f] = op.status()["failures"]
                    self.assertIn(expected_phrase, f["detail"])
                    with case._client(case.endpoint()) as client:
                        st = client.get(f"{http.PATH}/{j_id}", headers=http.AUTHORIZATION).json()
                        self.assertEqual(st["paused_reason"], expected_code)
                        self.assertEqual(st["verification_state"], "waiting")
                    self.assertEqual(case.model_calls(), 0)

                    # Once object exists, Check again confirms it and the worker resumes remaining work.
                    case_native.present[step] = True
                    checked = op.recover(
                        failure_id=f["id"],
                        action_id="check_memory_native_step",
                        expected_revision=f["revision"],
                        request_id=str(uuid4()),
                    )
                    self.assertTrue(checked["resolved"])
                    with case.target():
                        asyncio.run(_drive_step())
                    case.assert_terminal(j_id, "completed")
                    self.assertEqual(case_native.ddl_counts, {"table": 1, "grant": 1, "index": 1})
                    self.assertEqual([len(batch) for batch in case_batches], [8, 2])
                    self.assertEqual(case.model_calls(), 2)
                finally:
                    case.doCleanups()

    def test_definite_pre_ddl_refusal_stops_in_single_acquisition_without_embeddings(self) -> None:
        from branespace.app.services.memory.revectorizations.execution.driver import (
            _MemoryRevectorizationDriver,
        )

        job_id = self.queue_http()
        self.remount()
        batches: list[tuple[tuple[str, int], ...]] = []
        self._install_counting_embedding_provider(batches)
        native = _CatalogBackedNativeProvisioner(
            storage_provider_factory=self.reopen,
            precondition_error_on_layout="Oracle IVF pre-DDL configuration refusal",
        )
        driver = _MemoryRevectorizationDriver(
            app_home=self.home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            native_vector_layouts=native,
        )
        with self.target():
            drive = driver.wake_job(job_id=job_id)

        self.assertEqual(drive.state.value, "live_unavailable")
        self.assertEqual(drive.runner_attempt_count, 1)
        self.assertEqual(native.layout_calls, 1)
        self.assertEqual(native.layout_acquisitions, [1])
        self.assertEqual(self._acquisition_generation(job_id), 1)
        self.assertEqual(native.ddl_counts, {"table": 0, "grant": 0, "index": 0})
        self.assertEqual(self.model_calls(), 0)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)

    def test_healthy_slow_create_index_produces_zero_warnings_under_concurrent_observer(
        self,
    ) -> None:
        import threading

        from branespace.app.services.memory.revectorizations.execution.driver import (
            _MemoryRevectorizationDriver,
        )

        job_id = self.queue_http()
        self.remount()
        batches: list[tuple[tuple[str, int], ...]] = []
        self._install_counting_embedding_provider(batches)
        in_index = threading.Event()
        release_index = threading.Event()
        observed: list[tuple[str, int, str, int, object, object]] = []

        def slow_index(step, _request):
            if step != "index":
                return
            in_index.set()
            release_index.wait(timeout=5)

        native = _CatalogBackedNativeProvisioner(
            storage_provider_factory=self.reopen,
            create_index_succeeds=True,
            lose_index_ack=False,
            on_ddl=slow_index,
        )

        def observer_thread():
            if not in_index.wait(timeout=10):
                return
            try:
                observer = _MemoryRevectorizationDriver(
                    app_home=self.home,
                    plugin_source_roots=(self.fixture.source_root,),
                    mounted_runtime=self.fixture.mounted_runtime,
                    native_vector_layouts=native,
                )
                wake = observer.wake_job(job_id=job_id)
                op_status = self._operational_status()
                with self._client(self.endpoint()) as client:
                    mem = client.get(f"{http.PATH}/{job_id}", headers=http.AUTHORIZATION).json()
                observed.append(
                    (
                        wake.state.value,
                        wake.runner_attempt_count,
                        op_status["mode"],
                        op_status["unresolved_count"],
                        mem["paused_reason"],
                        mem["verification_state"],
                    )
                )
            finally:
                release_index.set()

        t_obs = threading.Thread(target=observer_thread)
        t_obs.start()
        try:
            with self.target():
                self._run_wake_worker(native=native)
        finally:
            release_index.set()
            t_obs.join(timeout=10)

        self.assertEqual(observed, [("live_unavailable", 0, "normal", 0, None, None)])
        self.assert_terminal(job_id, "completed")
        self.assertEqual(native.ddl_counts, {"table": 1, "grant": 1, "index": 1})
        self.assertEqual(self.model_calls(), 2)
        self.assertEqual(self._operational_status()["unresolved_count"], 0)

    def test_uncertain_embedding_remains_blocked_even_with_native_provisioner_or_reconcile_flag(
        self,
    ) -> None:
        from branespace.app.services.memory.provider_databases.rebuild_binding import (
            SelectedMemoryRebuildController,
        )
        from branespace.app.services.memory.revectorizations.execution.driver import (
            _MemoryRevectorizationDriver,
        )
        from branespace.app.services.memory.revectorizations.execution.runner import (
            _MemoryRevectorizationRunnerResultState,
            _result,
        )

        job_id = self.queue_http()
        self.remount()
        batches: list[tuple[tuple[str, int], ...]] = []
        self._install_counting_embedding_provider(batches)
        native = _CatalogBackedNativeProvisioner(
            storage_provider_factory=self.reopen,
            create_index_succeeds=True,
            lose_index_ack=True,
        )
        original_dispatch = SelectedMemoryRebuildController._dispatch
        interrupted = False

        def interrupt_before_commit(controller, session, scope, action, **kwargs):
            nonlocal interrupted
            if action == "commit_page" and not interrupted:
                interrupted = True
                raise RuntimeError("synthetic interruption before commit_page")
            return original_dispatch(controller, session, scope, action, **kwargs)

        with (
            self.target(),
            patch.object(SelectedMemoryRebuildController, "_dispatch", interrupt_before_commit),
        ):
            self._run_wake_worker(native=native)

        self.assertTrue(interrupted)
        self.assertEqual([len(batch) for batch in batches], [8])
        self.assertEqual(self.model_calls(), 1)
        self.assertEqual(native.index_calls, 0)
        self.assertEqual(native.ddl_builds, 0)
        op_status = self._operational_status()
        self.assertEqual(op_status["mode"], "alternate")
        self.assertEqual(op_status["unresolved_count"], 1)

        # Even if a runner returned reconcile_native_preparation=True, durable Core
        # dispatch-fence evidence blocks any reacquisition on an unsettled embedding.
        runner_calls: list[object] = []

        def fake_runner(**kwargs):
            runner_calls.append(kwargs["lane"])
            return _result(
                _MemoryRevectorizationRunnerResultState.OUTCOME_UNKNOWN,
                reconcile_native_preparation=True,
            )

        self.remount()
        driver = _MemoryRevectorizationDriver(
            app_home=self.home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            native_vector_layouts=native,
            _runner=fake_runner,
        )
        blocked = driver.wake_job(job_id=job_id)
        self.assertEqual(blocked.state.value, "outcome_unknown")
        self.assertEqual(blocked.runner_attempt_count, 0)
        self.assertEqual(runner_calls, [])
        self.assertEqual(self.model_calls(), 1)

        # Also prove the post-runner reread refuses reconcile_native_preparation=True
        # when attempt 1 leaves an unsettled embedding dispatch in Core.
        with self.reopen().session() as session, session.transaction():
            from branespace.kernel.domain.extensions.runtime import JobState
            from branespace.kernel.domain.memory.revectorization_jobs import (
                MemoryRevectorizeJobAuthorizationState,
            )

            auth = session.memory_authorizations.get(job_id)
            assert auth is not None
            session.memory_authorizations.transition(
                job_id=job_id,
                authorization_digest=auth.authorization_digest,
                expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                expected_acquisition_generation=auth.acquisition_generation,
                state=MemoryRevectorizeJobAuthorizationState.INVALIDATED,
                now="2026-11-28T12:00:00Z",
            )
            session.runtime.update_job_state(job_id=job_id, state=JobState.CANCELLED)
        self.remount()
        second_job = self._queue_http_with_key("native-reconcile-flag-blocked-by-dispatch")
        post_calls: list[object] = []

        def runner_leaves_unsettled_dispatch(**kwargs):
            post_calls.append(kwargs["lane"])
            with self.reopen().session() as session, session.transaction() as scope:
                auth = session.memory_authorizations.get(second_job)
                assert auth is not None
                acquired = session.memory_authorizations.acquire(
                    job_id=second_job,
                    authorization_digest=auth.authorization_digest,
                    expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                    now="2026-11-28T12:00:01Z",
                )
                session.runtime.update_job_state(job_id=second_job, state=JobState.RUNNING)
                dispatch_fence.record_dispatch_fence_armed_in_transaction(
                    session=session,
                    scope=scope,
                    job_id=second_job,
                    authorization_digest=acquired.authorization_digest,
                    acquisition_generation=acquired.acquisition_generation,
                )
                session.events.append_in_current_transaction(
                    scope=scope,
                    event_type=dispatch_fence.MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_STARTED_EVENT_TYPE,
                    actor_id=None,
                    source=dispatch_fence.MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_EVENT_SOURCE,
                    payload={
                        "schema_version": 1,
                        "job_id": second_job,
                        "parent_operation_id": second_job,
                        "job_authorization_digest": acquired.authorization_digest,
                        "acquisition_generation": acquired.acquisition_generation,
                        "attempt_id": str(uuid4()),
                    },
                )
            return _result(
                _MemoryRevectorizationRunnerResultState.OUTCOME_UNKNOWN,
                reconcile_native_preparation=True,
            )

        post_driver = _MemoryRevectorizationDriver(
            app_home=self.home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            native_vector_layouts=native,
            _runner=runner_leaves_unsettled_dispatch,
        )
        post_result = post_driver.wake_job(job_id=second_job)
        self.assertEqual(post_result.state.value, "outcome_unknown")
        self.assertEqual(post_result.runner_attempt_count, 1)
        self.assertEqual(len(post_calls), 1)


if __name__ == "__main__":
    unittest.main()
