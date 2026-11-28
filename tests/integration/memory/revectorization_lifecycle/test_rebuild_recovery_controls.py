"""Focused regression tests for H-14 wake liveness, exact batch binding, and recovery."""

from __future__ import annotations

import asyncio
import unittest

from branespace.app.services.memory.provider_databases.generation_fences import (
    _acquire_memory_active_generation_scope_writer_fence,
)
from branespace.app.services.memory.revectorizations.execution.wake_worker import (
    MemoryRevectorizationWakeWorker,
)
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


if __name__ == "__main__":
    unittest.main()
