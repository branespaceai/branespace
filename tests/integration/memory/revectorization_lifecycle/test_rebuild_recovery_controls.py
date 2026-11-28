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
    """Minimal catalog-backed MemoryNativeVectorLayoutProvisioner double.

    Mirrors PostgreSQL/Oracle _step semantics: durable intent precedes DDL,
    reacquisition inspects catalog presence without replaying DDL, and absence
    after recorded intent stays unresolved.
    """

    def __init__(self, *, create_index_succeeds: bool = True, lose_index_ack: bool = True) -> None:
        self.create_index_succeeds = create_index_succeeds
        self.lose_index_ack = lose_index_ack
        self.layout_calls = 0
        self.index_calls = 0
        self.ddl_builds = 0
        self.index_intent = False
        self.index_present = False
        self.acquisitions: list[int] = []

    def prepare_initial_layout(self, request):
        raise AssertionError("unexpected prepare_initial_layout call")

    def prepare_rebuild_layout(self, request):
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorLayoutReceipt,
        )

        self.layout_calls += 1
        return MemoryNativeVectorLayoutReceipt(
            request.job_id,
            "sha256:" + "1" * 64,
            "layout-complete-event",
        )

    def build_rebuild_index(self, request):
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorIndexReceipt,
        )

        self.index_calls += 1
        self.acquisitions.append(request.acquisition_generation)
        if not self.index_intent:
            self.index_intent = True
            self.ddl_builds += 1
            if self.create_index_succeeds:
                self.index_present = True
            if self.lose_index_ack or not self.create_index_succeeds:
                raise TimeoutError("synthetic lost CREATE INDEX acknowledgement")
        elif not self.index_present:
            raise TimeoutError("index absent after recorded CREATE INDEX intent")
        return MemoryNativeVectorIndexReceipt(
            request.job_id,
            "sha256:" + "2" * 64,
            "index-complete-event",
        )


class NativeIndexLostAckReconciliationTests(unittest.TestCase):
    """Catalog reconciliation for lost CREATE INDEX acks while blocking uncertain embeddings."""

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

    def _run_wake_worker(self, *, native: _CatalogBackedNativeProvisioner) -> int:
        from branespace.app.services.memory.revectorizations.execution.wake_worker import (
            MemoryRevectorizationWakeWorker,
        )

        async def _drive() -> int:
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
                await self.fixture.mounted_runtime.stop()

        return asyncio.run(_drive())

    def test_lost_create_index_ack_reconciles_from_catalog_and_completes_on_single_wake(
        self,
    ) -> None:
        job_id = self.queue_http()
        self.remount()
        batches: list[tuple[tuple[str, int], ...]] = []
        self._install_counting_embedding_provider(batches)
        native = _CatalogBackedNativeProvisioner(create_index_succeeds=True, lose_index_ack=True)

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
        self.assertEqual(native.ddl_builds, 1)
        self.assertEqual(native.index_calls, 2)
        self.assertEqual(native.acquisitions, [1, 2])
        op_status = self._operational_status()
        self.assertEqual(op_status["mode"], "normal")
        self.assertEqual(op_status["unresolved_count"], 0)

    def test_absent_create_index_never_replays_ddl_or_embeddings_and_keeps_source_active(
        self,
    ) -> None:
        from branespace.app.services.memory.revectorizations.execution.driver import (
            _MemoryRevectorizationDriver,
        )

        job_id = self.queue_http()
        self.remount()
        batches: list[tuple[tuple[str, int], ...]] = []
        self._install_counting_embedding_provider(batches)
        native = _CatalogBackedNativeProvisioner(create_index_succeeds=False, lose_index_ack=True)
        driver = _MemoryRevectorizationDriver(
            app_home=self.home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            native_vector_layouts=native,
        )

        with self.target():
            first = driver.wake_job(job_id=job_id)
            second = driver.wake_job(job_id=job_id)

        self.assertEqual(first.state.value, "outcome_unknown")
        self.assertEqual(second.state.value, "outcome_unknown")
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "ready")
        self.assertEqual(snapshot.generation, self.generation)
        self.assertEqual([len(batch) for batch in batches], [8, 2])
        self.assertEqual(self.model_calls(), 2)
        self.assertEqual(native.ddl_builds, 1)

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
        native = _CatalogBackedNativeProvisioner(create_index_succeeds=True, lose_index_ack=True)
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
