"""Actual plugin rebuilding through HTTP admission, selected custody and Job recovery."""

import asyncio
import json
import os
import shutil
import threading
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.models.embedding.bound_invocations as bound_embedding
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.memory.provider_databases.rebuild_binding import (
    SelectedMemoryRebuildController,
)
from branespace.app.services.memory.revectorizations.execution.driver import (
    _MemoryRevectorizationDriver,
)
from branespace.app.services.memory.revectorizations.execution.wake_worker import (
    MemoryRevectorizationWakeWorker,
)
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
)
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from branespace.kernel.ports.memory.rebuild import MemoryRebuildRecord
from tests.integration.memory.provider_database.test_selected_corpus import MemoryCorpusContract
from tests.integration.memory.revectorization_execution.test_selected_workflow import (
    SelectedMemoryWorkflow,
    UnavailableWake,
)
from tests.integration.memory.revectorization_lifecycle import (
    test_http_memory_revectorizations as http,
)
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    OracleVectorFixture,
    select_initialized_native_provider,
)
from tests.integration.substrate.persistence import test_runtime_storage as storage
from tests.support.memory.revectorization import start as source
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED


class SelectedActualRebuildTests(unittest.TestCase):
    facts = MemoryCorpusContract.facts
    publish = MemoryCorpusContract.publish
    endpoint = SelectedMemoryWorkflow.endpoint
    queue_http = SelectedMemoryWorkflow.queue_http
    work = SelectedMemoryWorkflow.work
    assert_terminal = SelectedMemoryWorkflow.assert_terminal
    _client = SelectedMemoryWorkflow._client
    reopen = storage.SQLiteRuntimeStorageTests.reopen
    setup_storage = storage.SQLiteRuntimeStorageTests.setUp

    def setUp(self):
        configured = os.environ.get("BRANESPACE_MEMORY_PLUGIN_SOURCE")
        if not configured:
            self.skipTest("Memory plugin source not configured")
        plugin = Path(configured) / "memory_runtime"
        self.setup_storage()
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        original_write, original_source = (
            source._write_memory_provider,
            source._memory_runtime_source,
        )

        def runtime_source(**kwargs):
            text = original_source(**kwargs)
            start, end = text.index("def handle_revectorize("), text.index("def register(context):")
            return (
                text[:start]
                + (
                    "from selected_memory.revectorization import revectorize as handle_revectorize\n"
                    "from selected_memory.selected_corpus import resolve_active_generation\n\n"
                )
                + text[end:]
            )

        def write_provider(source_root, **kwargs):
            original_write(source_root, **kwargs)
            target = source_root / "memory_revectorization_start"
            package = target / "selected_memory"
            package.mkdir()
            manifest_path = target / "plugin.json"
            manifest = json.loads(manifest_path.read_text())
            for name in (
                "__init__.py",
                "revectorization.py",
                "selected_corpus.py",
                "strategy.py",
                "retention.py",
            ):
                shutil.copy2(plugin / name, package / name)
                manifest["runtime_artifacts"].append("selected_memory/" + name)
            # This selected-store handler has no private migration obligation.
            # Exercise HTTP admission/recovery with the same empty declaration
            # as the real first-party manifest, without deleting a sidecar.
            manifest["migrations"] = []
            manifest_path.write_text(json.dumps(manifest))

        with (
            patch.object(source, "_memory_runtime_source", side_effect=runtime_source),
            patch.object(source, "_write_memory_provider", side_effect=write_provider),
        ):
            self.fixture = source._build_fixture(
                self.home / "memory-provider",
                app_home=self.home,
                storage_provider=self.provider,
            )
        self.addCleanup(lambda: asyncio.run(self.fixture.mounted_runtime.stop()))
        self.owner = MemoryCorpusOwner(source.MEMORY_PLUGIN_ID, source.MEMORY_SCOPE_ID)
        facts = self.facts(owner=self.owner, count=8)
        payload = dict(facts[2].vector_space.payload, model_id="source-model-for-rebuild")
        self.generation = replace(
            facts[2], vector_space=ModelEmbeddingVectorSpace.from_payload(payload)
        )
        self.publish((facts[0], facts[1], self.generation, facts[3]))
        second = self.facts(owner=self.owner, generation=self.generation, count=2)
        second_items = tuple(
            replace(item, proposition=f"Synthetic memory {8 + index}")
            for index, item in enumerate(second[3])
        )
        self.publish(
            (second[0], second[1], second[2], second_items),
            expected_pin=self.generation.generation_pin,
        )
        self.expected_first_batch = tuple(
            sorted((item.memory_id, item.revision) for item in facts[3])
        )
        self.expected_second_batch = tuple(
            sorted((item.memory_id, item.revision) for item in second_items)
        )
        self.record_by_proposition = {
            item.proposition: (item.memory_id, item.revision) for item in (*facts[3], *second_items)
        }
        self.private_database = (
            self.home / "data" / "plugins" / source.MEMORY_PLUGIN_ID / "plugin.sqlite3"
        )
        self.assertFalse(self.private_database.exists())
        self.wake = UnavailableWake()

    @contextmanager
    def target(self):
        # The synthetic embedding provider has no production connection-type
        # package. Keep its fixture class consistent at dispatch as at admission.
        original = bound_embedding.resolve_model_embedding_operation_binding
        scoped_original = bound_embedding._resolve_profile_scoped_model_embedding_operation_binding

        def fixture_binding(value):
            return replace(
                value,
                provider_class="local_runtime",
                data_egress_class="local_process",
                connection_type_id=source.CONNECTION_TYPE_ID,
            )

        def binding(**kwargs):
            return fixture_binding(original(**kwargs))

        def scoped_binding(**kwargs):
            value, seal = scoped_original(**kwargs)
            return fixture_binding(value), seal

        with (
            SelectedMemoryWorkflow.target(self),
            patch.object(
                bound_embedding, "resolve_model_embedding_operation_binding", side_effect=binding
            ),
            patch.object(
                bound_embedding,
                "_resolve_profile_scoped_model_embedding_operation_binding",
                side_effect=scoped_binding,
            ),
        ):
            yield

    def remount(self):
        asyncio.run(self.fixture.mounted_runtime.stop())
        mounted = load_and_mount_plugin_runtime(
            storage_provider=self.reopen(),
            home=self.home,
            plugin_source_roots=(self.fixture.source_root,),
        )
        self.fixture = replace(
            self.fixture, runtime=mounted.loading_result, mounted_runtime=mounted
        )
        return _MemoryRevectorizationDriver(
            app_home=self.home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=mounted,
        )

    def corpus_state(self, job_id):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.memory_corpus.read_rebuild(
                owner=self.owner, job_id=job_id
            ), session.memory_corpus.snapshot(owner=self.owner)

    def test_actual_plugin_rebuild_promotes_and_reconciles_without_private_database(self):
        job_id = self.queue_http()
        driver = self.remount()
        with self.target():
            recovered = driver.recover_startup()
        self.assertEqual(recovered.terminal_count, 1, recovered)
        self.assert_terminal(job_id, "completed")
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "promoted")
        self.assertEqual(snapshot.generation, state.target)
        self.assertNotEqual(snapshot.generation.vector_space, self.generation.vector_space)
        self.assertFalse(self.private_database.exists())
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            items = session.memory_corpus.query_items(plugin_id=self.owner.plugin_id)
            self.assertEqual(len(items), 10)
        self.assertEqual(driver.recover_startup().candidate_count, 0)

    def test_cancelled_http_job_reconciles_without_embedding_or_shadow_generation(self):
        job_id = self.queue_http()
        with self._client(self.endpoint()) as client:
            gate = client.app.state.http_update_admission
            hold = gate.pause_for_update()
            refused = client.post(http.PATH, headers=http.AUTHORIZATION, json={})
            self.assertEqual(refused.status_code, 503)
            self.assertEqual(refused.json()["code"], "runtime_update_pending")
            arguments = dict(headers=http.AUTHORIZATION | {"Idempotency-Key": "cancel"})
            response = client.post(http.PATH + "/" + job_id + "/cancel", **arguments)
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()["result_state"], "cancel_requested")
            replay = client.post(http.PATH + "/" + job_id + "/cancel", **arguments)
            self.assertEqual(replay.json()["result_state"], "duplicate_completed")
            self.assertTrue(gate.seal_for_update(hold))
            gate.resume_after_update(hold)
        self.assertEqual(response.status_code, 202)
        driver = self.remount()
        with self.target():
            recovered = driver.recover_startup()
        self.assertEqual(recovered.terminal_count, 1, recovered)
        self.assert_terminal(job_id, "cancelled")
        state, snapshot = self.corpus_state(job_id)
        self.assertIsNone(state)
        self.assertEqual(snapshot.generation, self.generation)
        self.assertFalse(self.fixture.model_handler_log.exists())
        self.assertFalse(self.private_database.exists())

    def test_update_waits_for_real_rebuild_and_durable_terminal_before_sealing(self):
        job_id = self.queue_http()
        self.remount()
        entered, release = threading.Event(), threading.Event()
        original = SelectedMemoryRebuildController.with_transaction

        def pause_after_batch(controller, work):
            result = original(controller, work)
            if (
                not entered.is_set()
                and type(result) is MemoryRebuildRecord
                and result.state == "building"
                and result.checkpoint_sequence > 0
            ):
                entered.set()
                if not release.wait(15):
                    raise AssertionError("disposable rebuild was not released")
            return result

        async def exercise():
            mounted = self.fixture.mounted_runtime
            await mounted.start()
            worker = MemoryRevectorizationWakeWorker(
                app_home=self.home,
                plugin_source_roots=(self.fixture.source_root,),
                mounted_runtime=mounted,
            )
            try:
                await worker.start()
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                self.assertIsNone(await worker.try_pause_for_update())
                state, snapshot = await asyncio.to_thread(self.corpus_state, job_id)
                self.assertEqual(state.state, "building")
                self.assertEqual(snapshot.generation, self.generation)
                release.set()
                await asyncio.wait_for(worker._queue.join(), 15)
                hold = await worker.try_pause_for_update()
                self.assertIsNotNone(hold)
                self.assertTrue(worker.seal_for_update(hold))
                worker.resume_after_update(hold)
                later = await worker.try_pause_for_update()
                self.assertTrue(worker.seal_for_update(later))
            finally:
                release.set()
                await worker.stop()
                await mounted.stop()

        with (
            self.target(),
            patch.object(SelectedMemoryRebuildController, "with_transaction", pause_after_batch),
        ):
            asyncio.run(exercise())
        self.assert_terminal(job_id, "completed")
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "promoted")
        self.assertEqual(snapshot.generation, state.target)
        self.assertEqual(self.model_calls(), 2)
        self.assertFalse(self.private_database.exists())

    def model_calls(self):
        if not self.fixture.model_handler_log.exists():
            return 0
        return len(self.fixture.model_handler_log.read_text().splitlines())

    def _install_counting_embedding_provider(self, batches, *, on_call=None):
        from collections.abc import Mapping

        from branespace.app.services.extensions.runtime import ProviderHandlerReference

        runtime = self.fixture.mounted_runtime.loading_result
        handlers = []
        for reference in runtime.provider_handlers:
            if reference.provider_id == source.EMBEDDING_PROVIDER_ID:
                original = reference.handler

                def counting(request_envelope, ctx, _orig=original):
                    submitted = tuple(
                        self.record_by_proposition[
                            item["text"] if isinstance(item, Mapping) else item
                        ]
                        for item in request_envelope.payload.get(
                            "text_inputs", request_envelope.payload.get("input", ())
                        )
                    )
                    batches.append(submitted)
                    if on_call is not None:
                        on_call(submitted)
                    return _orig(request_envelope, ctx)

                handlers.append(
                    ProviderHandlerReference(
                        provider_id=reference.provider_id,
                        provider_plugin_id=reference.provider_plugin_id,
                        capability_name=reference.capability_name,
                        handler=counting,
                        accepts_context=reference.accepts_context,
                    )
                )
            else:
                handlers.append(reference)
        self.fixture.mounted_runtime._loading_result = replace(
            runtime, provider_handlers=tuple(handlers)
        )

    def _run_fresh_worker(self, *, batches, job_id=None, extra_wakes=0, on_embed=None):
        self.remount()
        self._install_counting_embedding_provider(batches, on_call=on_embed)

        async def exercise():
            mounted = self.fixture.mounted_runtime
            await mounted.start()
            worker = MemoryRevectorizationWakeWorker(
                app_home=self.home,
                plugin_source_roots=(self.fixture.source_root,),
                mounted_runtime=mounted,
            )
            try:
                await worker.start()
                for _ in range(extra_wakes):
                    if job_id is not None:
                        worker.submit_wake(job_id=job_id)
                await asyncio.wait_for(worker._queue.join(), 15)
            finally:
                await worker.stop()
                await mounted.stop()

        asyncio.run(exercise())

    def test_interrupt_before_commit_page_never_reembeds_first_batch(self):
        from branespace.app.services.operational_failures.commands import read_active_failure
        from branespace.kernel.domain.substrate.branes import RelationTargetType

        job_id = self.queue_http()
        batches = []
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
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "building")
        self.assertEqual(state.checkpoint_sequence, 0)
        self.assertEqual(snapshot.generation, self.generation)

        with self.target():
            self._run_fresh_worker(batches=batches, job_id=job_id, extra_wakes=1)

        self.assertEqual(batches, [self.expected_first_batch])
        self.assertEqual(self.model_calls(), 1)
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "building")
        self.assertEqual(state.checkpoint_sequence, 0)
        self.assertEqual(snapshot.generation, self.generation)

        failure = read_active_failure(
            f"memory_revectorization:{job_id}", storage_provider=self.reopen()
        )
        self.assertIsNotNone(failure)
        self.assertEqual(failure.outcome, "outcome_unknown")
        self.assertEqual(failure.observation.diagnostic_code, "outcome_unconfirmed")
        self.assertEqual(failure.observation.operation, "memory.revectorize.v1")
        self.assertEqual(failure.observation.plugin_id, source.MEMORY_PLUGIN_ID)
        self.assertIn(
            RelationTargetType.JOB,
            tuple(item.target_type for item in failure.evidence),
        )
        self.assertIn(job_id, tuple(item.target_id for item in failure.evidence))

        with self._client(self.endpoint()) as client:
            response = client.post(
                http.PATH + "/" + job_id + "/cancel",
                headers=http.AUTHORIZATION | {"Idempotency-Key": "cancel-unresolved"},
            )
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()["result_state"], "cancel_requested")

        with self.target():
            self._run_fresh_worker(batches=batches)

        self.assert_terminal(job_id, "cancelled")
        self.assertEqual(batches, [self.expected_first_batch])
        self.assertEqual(self.model_calls(), 1)
        self.assertIsNone(
            read_active_failure(f"memory_revectorization:{job_id}", storage_provider=self.reopen())
        )
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "abandoned")
        self.assertEqual(snapshot.generation, self.generation)
        self.publish(
            self.facts(owner=self.owner, generation=self.generation, count=1),
            expected_pin=self.generation.generation_pin,
        )

    def test_dispatch_intent_cleanup_failure_before_provider_recovers(self):
        from branespace.app.services.memory.revectorizations.execution import dispatch_fence
        from branespace.kernel.ports.substrate.transactions import TransactionCommittedCleanupError

        job_id = self.queue_http()
        batches = []
        original_record = dispatch_fence.record_embedding_dispatch_started
        injected = False

        def commit_then_cleanup_error(**kwargs):
            nonlocal injected
            result = original_record(**kwargs)
            if result is None and not injected:
                injected = True
                raise TransactionCommittedCleanupError("simulated post-commit cleanup error")
            return result

        with (
            self.target(),
            patch.object(
                dispatch_fence,
                "record_embedding_dispatch_started",
                side_effect=commit_then_cleanup_error,
            ),
        ):
            self._run_fresh_worker(batches=batches)

        self.assertTrue(injected)
        self.assertEqual(batches, [])
        self.assertEqual(self.model_calls(), 0)

        with self.target():
            self._run_fresh_worker(batches=batches, job_id=job_id, extra_wakes=1)

        self.assert_terminal(job_id, "completed")
        self.assertEqual(batches, [self.expected_first_batch, self.expected_second_batch])
        self.assertEqual(self.model_calls(), 2)
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "promoted")
        self.assertEqual(snapshot.generation, state.target)

    def test_lone_dispatch_intent_after_crash_fails_closed(self):
        from uuid import uuid4

        from branespace.app.services.memory.revectorizations.execution.dispatch_fence import (
            MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_EVENT_SOURCE,
            MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_STARTED_EVENT_TYPE,
        )
        from branespace.app.services.memory.revectorizations.execution.driver import (
            _MemoryRevectorizationJobDriveState,
        )
        from branespace.app.services.operational_failures.commands import read_active_failure

        job_id = self.queue_http()
        with self.reopen().session() as session, session.transaction() as scope:
            record = session.memory_authorizations.get(job_id)
            assert record is not None
            session.events.append_in_current_transaction(
                scope=scope,
                event_type=MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_STARTED_EVENT_TYPE,
                actor_id=None,
                source=MEMORY_REVECTORIZATION_EMBEDDING_DISPATCH_EVENT_SOURCE,
                payload={
                    "schema_version": 1,
                    "job_id": job_id,
                    "parent_operation_id": job_id,
                    "job_authorization_digest": record.authorization_digest,
                    "acquisition_generation": max(record.acquisition_generation, 1),
                    "attempt_id": str(uuid4()),
                },
            )

        batches = []
        with self.target():
            self._run_fresh_worker(batches=batches)

        self.assertEqual(batches, [])
        self.assertEqual(self.model_calls(), 0)
        driver = self.remount()
        self._install_counting_embedding_provider(batches)
        with self.target():
            drive = driver.wake_job(job_id=job_id)
        self.assertIs(drive.state, _MemoryRevectorizationJobDriveState.OUTCOME_UNKNOWN)
        self.assertEqual(drive.runner_attempt_count, 0)
        self.assertEqual(batches, [])
        failure = read_active_failure(
            f"memory_revectorization:{job_id}", storage_provider=self.reopen()
        )
        self.assertIsNotNone(failure)
        self.assertEqual(failure.outcome, "outcome_unknown")

    def test_overlapping_wakes_never_double_dispatch_embedding_batch(self):
        self._check_overlapping_wakes(self.queue_http())

    def _check_overlapping_wakes(self, job_id, *, on_overlap=None):
        batches = []
        entered, release = threading.Event(), threading.Event()
        concurrent_result = []

        def pause_first_embed(submitted):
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
            concurrent_result.append(competitor.wake_job(job_id=job_id))
            if on_overlap is not None:
                on_overlap()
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

        with self.target():
            asyncio.run(exercise())

        self.assertEqual(len(concurrent_result), 1)
        self.assert_terminal(job_id, "completed")
        self.assertEqual(batches, [self.expected_first_batch, self.expected_second_batch])
        self.assertEqual(self.model_calls(), 2)
        return concurrent_result[0]

    def test_dispatch_fence_reads_only_bounded_tail(self):
        self._assert_dispatch_tail(self.queue_http(), expected_rows=4)

    def _assert_dispatch_tail(self, job_id, *, expected_rows, acquisition=None):
        from uuid import uuid4

        from branespace.app.services.memory.revectorizations.execution import dispatch_fence

        with self.reopen().session() as session, session.transaction() as scope:
            if acquisition is None:
                record = session.memory_authorizations.get(job_id)
                assert record is not None
                lookup = {}
            else:
                record = acquisition.authorization_record
                lookup = {"acquisition_generation": 1}
            for _ in range(50):
                base = {
                    "schema_version": 1,
                    "job_id": job_id,
                    "parent_operation_id": job_id,
                    "job_authorization_digest": record.authorization_digest,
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
                    authorization_digest=record.authorization_digest,
                    **lookup,
                )
            )
        self.assertEqual(rows_read, expected_rows)

    def test_restart_after_committed_batch_uses_checkpoint_without_reembedding_it(self):
        job_id = self.queue_http()
        driver = self.remount()

        class SyntheticProcessExit(BaseException):
            pass

        original = SelectedMemoryRebuildController.with_transaction
        interrupted = False

        def lose_result(controller, work):
            nonlocal interrupted
            result = original(controller, work)
            if (
                not interrupted
                and type(result) is MemoryRebuildRecord
                and result.state == "building"
                and result.checkpoint_sequence > 0
            ):
                interrupted = True
                raise SyntheticProcessExit("synthetic process stop after committed batch")
            return result

        with (
            self.target(),
            patch.object(SelectedMemoryRebuildController, "with_transaction", lose_result),
            self.assertRaises(SyntheticProcessExit),
        ):
            driver.recover_startup()
        self.assertTrue(interrupted)
        self.assertEqual(self.model_calls(), 1)
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "building")
        self.assertGreater(state.checkpoint_sequence, 0)
        self.assertEqual(snapshot.generation, self.generation)
        driver = self.remount()
        with self.target():
            resumed = driver.recover_startup()
        self.assertEqual(resumed.terminal_count, 1, resumed)
        self.assert_terminal(job_id, "completed")
        self.assertEqual(self.model_calls(), 2)
        self.assertFalse(self.private_database.exists())

    def test_cancel_after_committed_batch_keeps_source_and_releases_write_fence(self):
        job_id = self.queue_http()
        driver = self.remount()
        original = SelectedMemoryRebuildController.with_transaction
        cancelled = False

        def cancel_after_batch(controller, work):
            nonlocal cancelled
            result = original(controller, work)
            if (
                not cancelled
                and type(result) is MemoryRebuildRecord
                and result.state == "building"
                and result.checkpoint_sequence > 0
            ):
                cancelled = True
                with self._client(self.endpoint()) as client:
                    response = client.post(
                        http.PATH + "/" + job_id + "/cancel",
                        headers=http.AUTHORIZATION | {"Idempotency-Key": "cancel-after-batch"},
                    )
                    self.assertEqual(response.status_code, 202, response.text)
            return result

        with (
            self.target(),
            patch.object(SelectedMemoryRebuildController, "with_transaction", cancel_after_batch),
        ):
            recovered = driver.recover_startup()
        self.assertTrue(cancelled)
        self.assertEqual(recovered.terminal_count, 1, recovered)
        self.assert_terminal(job_id, "cancelled")
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "abandoned")
        self.assertEqual(snapshot.generation, self.generation)
        self.assertEqual(self.model_calls(), 1)
        self.publish(
            self.facts(owner=self.owner, generation=self.generation, count=1),
            expected_pin=self.generation.generation_pin,
        )
        self.assertFalse(self.private_database.exists())

    def test_provider_cannot_promote_before_host_reserves_cutover(self):
        job_id = self.queue_http()
        driver = self.remount()

        def premature(_request, context):
            def work(database):
                generation = database.snapshot().generation
                space = generation.vector_space
                context.active_generation.confirm_current(
                    generation_pin=generation.generation_pin,
                    embedding_provider_id=space.payload["provider_id"],
                    embedding_model_id=space.model_id,
                    vector_space_schema_id=space.payload["schema_id"],
                    vector_space_digest=space.digest,
                )
                return database.promote()

            return context.provider_database.with_transaction(work)

        source._install_handler(self.fixture, premature)
        with self.target():
            recovered = driver.recover_startup()
        self.assertEqual(recovered.terminal_count, 0)
        state, snapshot = self.corpus_state(job_id)
        self.assertIsNone(state)
        self.assertEqual(snapshot.generation, self.generation)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIs(
                session.memory_authorizations.get(job_id).state,
                MemoryRevectorizeJobAuthorizationState.ACTIVE,
            )
        self.assertEqual(self.model_calls(), 0)

    def test_lost_batch_acknowledgement_reconciles_without_reembedding(self):
        job_id = self.queue_http()
        driver = self.remount()
        original = SelectedMemoryRebuildController.with_transaction
        interrupted = False

        def lose_acknowledgement(controller, work):
            nonlocal interrupted
            result = original(controller, work)
            if (
                not interrupted
                and type(result) is MemoryRebuildRecord
                and result.state == "building"
                and result.checkpoint_sequence > 0
            ):
                interrupted = True
                raise RuntimeError("synthetic lost committed-batch acknowledgement")
            return result

        with (
            self.target(),
            patch.object(SelectedMemoryRebuildController, "with_transaction", lose_acknowledgement),
        ):
            recovered = driver.recover_startup()
            self.assertTrue(interrupted)
            self.assertEqual(recovered.outcome_unknown_count, 1)
            self.assertEqual(recovered.terminal_count, 0)
            self.assertEqual(self.model_calls(), 1)
            resumed = driver.recover_startup()
        self.assertEqual(resumed.terminal_count, 1)
        self.assert_terminal(job_id, "completed")
        self.assertEqual(self.model_calls(), 2)
        state, snapshot = self.corpus_state(job_id)
        self.assertEqual(state.state, "promoted")
        self.assertEqual(snapshot.generation, state.target)

    def _probe_checkpoint_readback(self, work):
        from branespace.app.services.memory.revectorizations.execution import runner
        from branespace.app.services.memory.revectorizations.provider import checkpoints

        class ProbeComplete(BaseException):
            pass

        self.queue_http()
        driver = self.remount()
        original = checkpoints._checkpoint_memory_revectorization_provider_attempt
        invoked = []

        def exercise(**kwargs):
            invoked.append(True)
            work(original, kwargs)
            raise ProbeComplete()

        with (
            self.target(),
            patch.object(runner, "_checkpoint_memory_revectorization_provider_attempt", exercise),
            self.assertRaises(ProbeComplete),
        ):
            driver.recover_startup()
        self.assertEqual(invoked, [True])
        self.assertEqual(self.model_calls(), 0)

    def test_checkpoint_rejects_raw_acknowledged_and_rolled_back_mutations(self):
        from importlib import import_module

        from branespace.app.services.memory.revectorizations.provider import checkpoints
        from branespace.data_layer.common.transactions.phase import DeferredStorageSession

        def work(original, kwargs):
            expected = original(**kwargs)
            readback = DeferredStorageSession.admitted_readback_transaction
            for kind in ("raw", "acknowledged", "savepoint_rollback"):
                with self.subTest(kind=kind):
                    touched = []

                    @contextmanager
                    def injected(owner, *, kind=kind, touched=touched):
                        with readback(owner) as value:
                            yield value
                            session, scope, _ = value
                            adapter = type(session).__module__.split(".")[2]

                            def execute(statement):
                                if adapter in {"sqlite", "postgresql"}:
                                    session._connection.execute(statement).close()
                                else:
                                    import_module(
                                        f"branespace.data_layer.{adapter}.database.statements"
                                    ).execute(session._connection, statement)

                            if kind == "savepoint_rollback":
                                execute(
                                    "SAVE TRANSACTION checkpoint_test"
                                    if adapter == "sqlserver"
                                    else "SAVEPOINT checkpoint_test"
                                )
                            session.events.append(
                                event_type="fixture.memory.checkpoint.mutation",
                                source="fixture.test",
                                actor_id=None,
                                payload={"schema_version": 1},
                            )
                            touched.append(True)
                            if kind == "acknowledged":
                                session.transactions.accept_phase_owned_writes(scope)
                            if kind == "savepoint_rollback":
                                execute(
                                    "ROLLBACK TRANSACTION checkpoint_test"
                                    if adapter == "sqlserver"
                                    else "ROLLBACK TO checkpoint_test"
                                )
                                if adapter not in {"oracle", "sqlserver"}:
                                    execute("RELEASE SAVEPOINT checkpoint_test")

                    with (
                        patch.object(
                            DeferredStorageSession, "admitted_readback_transaction", injected
                        ),
                        self.assertRaises(checkpoints._MemoryRevectorizationCheckpointUnavailable),
                    ):
                        original(**kwargs)
                    self.assertEqual(touched, [True])
                    with self.reopen().session(readonly=True) as session, session.read_snapshot():
                        self.assertEqual(
                            session.events.list_events_by_type(
                                event_types=("fixture.memory.checkpoint.mutation",),
                            ),
                            (),
                        )
                    self.assertEqual(original(**kwargs), expected)

        self._probe_checkpoint_readback(work)

    def test_checkpoint_withholds_false_cleanup_and_preserves_body_interrupt(self):
        from types import SimpleNamespace

        from branespace.app.services.memory.revectorizations.provider import checkpoints
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        def work(original, kwargs):
            expected = original(**kwargs)
            provider = self.reopen()
            factory = type(provider).phase_session
            closed = []

            @contextmanager
            def unconfirmed(candidate, *args, **options):
                with factory(candidate, *args, **options) as owner:
                    yield owner
                    session = owner._session
                receipt = getattr(session, "_fact_cleanup_receipt", None)
                self.assertTrue(receipt is None or receipt.confirmed is True)
                session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)
                closed.append(True)

            with (
                patch.object(type(provider), "phase_session", unconfirmed),
                self.assertRaises(TransactionOutcomeUnknownError),
            ):
                original(**kwargs)
            self.assertEqual(closed, [True])
            self.assertEqual(original(**kwargs), expected)
            primary = KeyboardInterrupt("checkpoint fixture interrupt")
            with (
                patch.object(checkpoints, "_checkpoint_from_current_record", side_effect=primary),
                self.assertRaises(KeyboardInterrupt) as raised,
            ):
                original(**kwargs)
            self.assertIs(raised.exception, primary)

        self._probe_checkpoint_readback(work)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "PostgreSQL fixture not configured"
)
class PostgreSQLActualRebuildTests(SelectedActualRebuildTests):
    setup_storage = storage.PostgreSQLRuntimeStorageTests.setUp
    reopen = storage.PostgreSQLRuntimeStorageTests.reopen


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleActualRebuildTests(OracleVectorFixture, SelectedActualRebuildTests):
    setUp = SelectedActualRebuildTests.setUp

    def setup_storage(self):
        OracleVectorFixture.setUp(self)
        self.provider = select_initialized_native_provider(
            self, self.provider, engine="oracle", identity=self.initialization_identity
        )

    def reopen(self):
        return self.provider


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLActualRebuildTests(MySQLVectorFixture, SelectedActualRebuildTests):
    setUp = SelectedActualRebuildTests.setUp
    setup_storage = MySQLVectorFixture.setUp

    def reopen(self):
        return self.provider
