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


if __name__ == "__main__":
    unittest.main()
