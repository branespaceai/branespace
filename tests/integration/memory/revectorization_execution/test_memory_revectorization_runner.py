from __future__ import annotations

import asyncio
import unittest
from contextlib import ExitStack, closing, contextmanager
from threading import Event, Thread
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory.revectorizations.execution.reacquisition as reacquisition
import branespace.app.services.memory.revectorizations.provider.checkpoints as checkpoints
from branespace.app.services.memory.provider_databases.commands import (
    MemoryProviderDatabaseOperation,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
    MemoryProviderDatabaseSessionSnapshot,
)
from branespace.app.services.memory.revectorizations.execution.acquisition import (
    _MemoryRevectorizationJobAcquisitionLane,
)
from branespace.app.services.memory.revectorizations.execution.runner import (
    _MemoryRevectorizationRunnerResultState,
    _run_memory_revectorization_job_once,
)
from branespace.app.services.memory.revectorizations.provider.context import (
    _MemoryRevectorizationProviderContextController,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.memory.revectorizations import (
    SQLiteMemoryRevectorizeJobAuthorizationStore,
)
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState,
)
from tests.support.memory.revectorization.start import (
    _confirm_active,
    _install_handler,
    _job_state,
    _promote_source_to_target,
    _queue_active_generation,
    _stage_ready_rebuild,
    _temporary_fixture,
)

_TRANSITION_TIME = "2026-07-18T14:00:00Z"


class MemoryRevectorizationRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = self.enterContext(_temporary_fixture())
        self.job_id = _queue_active_generation(self, self.fixture)

    def test_cancel_abandonment_proof_wins_over_handler_exception(self) -> None:
        self._request_cancel()

        def handler(_request: object, context: Any) -> object:
            context.complete_abandonment(lambda _database: _confirm_active(context, target=False))
            raise RuntimeError("expected provider post-proof failure")

        _install_handler(self.fixture, handler)
        with self._patched_current_target():
            result = self._run(
                _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION
            )

        self.assertIs(
            result.state,
            _MemoryRevectorizationRunnerResultState.TERMINAL_COMMITTED,
        )
        self.assertIs(result.terminal_job_state, JobState.CANCELLED)
        self.assertEqual(_job_state(self.fixture, self.job_id), JobState.CANCELLED.value)

    def test_proof_wins_over_invalid_response_and_database_close_error(self) -> None:
        _stage_ready_rebuild(self.fixture, self.job_id)
        self._reserve_cutover()

        def handler(_request: object, context: Any) -> object:
            context.promote(lambda database: _promote_source_to_target(database, context))
            return {"schema_version": 99, "outcome": "not-authority"}

        _install_handler(self.fixture, handler)
        original = MemoryProviderDatabaseOperation.freeze_and_revoke

        def close_then_fail(operation: Any):
            original(operation)
            raise RuntimeError("ordinary close reporting failure")

        with (
            self._patched_current_target(),
            patch.object(
                MemoryProviderDatabaseOperation,
                "freeze_and_revoke",
                new=close_then_fail,
            ),
        ):
            result = self._run(
                _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION
            )

        self.assertIs(
            result.state,
            _MemoryRevectorizationRunnerResultState.TERMINAL_COMMITTED,
        )
        self.assertIs(result.terminal_job_state, JobState.COMPLETED)

    def _install_activated_response(self) -> None:
        _install_handler(
            self.fixture,
            lambda _request, _context: {
                "schema_version": 1,
                "outcome": "activated",
            },
        )

    def _assert_active_batch_unavailable(self) -> None:
        with self._patched_current_target():
            result = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        self.assertIs(
            result.state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )

    def test_private_database_unknown_maps_outcome_unknown_without_terminalization(self) -> None:
        self._install_activated_response()
        original = MemoryProviderDatabaseOperation.freeze_and_revoke
        unknown = MemoryProviderDatabaseOperationSnapshot(
            sessions=(
                MemoryProviderDatabaseSessionSnapshot(
                    ordinal=1,
                    mode=MemoryProviderDatabaseSessionMode.MAINTENANCE,
                    outcome=MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                ),
            ),
            revoked=True,
            outcome_unknown=True,
        )

        def close_with_unknown(operation: Any):
            original(operation)
            return unknown

        with (
            self._patched_current_target(),
            patch.object(
                MemoryProviderDatabaseOperation,
                "freeze_and_revoke",
                new=close_with_unknown,
            ),
        ):
            result = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        self.assertIs(
            result.state,
            _MemoryRevectorizationRunnerResultState.OUTCOME_UNKNOWN,
        )
        self.assertEqual(_job_state(self.fixture, self.job_id), JobState.RUNNING.value)

    def test_base_exception_revokes_every_facade_and_is_rethrown(self) -> None:
        def interrupted_handler(_request: object, _context: object) -> object:
            raise KeyboardInterrupt("fixture interrupt")

        _install_handler(self.fixture, interrupted_handler)
        interrupts: list[str] = []
        original_context_interrupt = _MemoryRevectorizationProviderContextController.interrupt
        original_database_interrupt = MemoryProviderDatabaseOperation.interrupt_and_revoke

        def context_interrupt(controller: Any):
            interrupts.append("context")
            return original_context_interrupt(controller)

        def database_interrupt(operation: Any):
            interrupts.append("database")
            return original_database_interrupt(operation)

        with (
            self._patched_current_target(),
            patch.object(
                _MemoryRevectorizationProviderContextController,
                "interrupt",
                new=context_interrupt,
            ),
            patch.object(
                MemoryProviderDatabaseOperation,
                "interrupt_and_revoke",
                new=database_interrupt,
            ),
            self.assertRaisesRegex(KeyboardInterrupt, "^fixture interrupt$"),
        ):
            self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        self.assertIn("context", interrupts)
        self.assertIn("database", interrupts)
        self._install_activated_response()
        self._assert_active_batch_unavailable()

    def test_live_attempt_detects_monotonic_cancel_race_without_sleeping(self) -> None:
        def handler(_request: object, _context: object) -> object:
            self._request_cancel()
            raise RuntimeError("lost active lane")

        _install_handler(self.fixture, handler)
        with self._patched_current_target():
            result = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        self.assertIs(
            result.state,
            _MemoryRevectorizationRunnerResultState.REACQUIRE_REQUIRED,
        )
        self.assertIs(
            result.next_lane,
            _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION,
        )

    def test_stale_active_acquisition_reads_cancel_successor_exactly(self) -> None:
        self._request_cancel()
        result = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        self.assertIs(
            result.state,
            _MemoryRevectorizationRunnerResultState.REACQUIRE_REQUIRED,
        )
        self.assertIs(
            result.next_lane,
            _MemoryRevectorizationJobAcquisitionLane.CANCEL_REQUESTED_RECONCILIATION,
        )

    def test_stale_active_acquisition_reads_cutover_successor_exactly(self) -> None:
        self._reserve_cutover()
        result = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        self.assertIs(
            result.state,
            _MemoryRevectorizationRunnerResultState.REACQUIRE_REQUIRED,
        )
        self.assertIs(
            result.next_lane,
            _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION,
        )

    def _assert_stop_blocked(self, started: Event, release: Event) -> None:
        stop_returned = Event()
        runner_returned = Event()
        result_holder: list[Any] = []

        def run_job() -> None:
            result_holder.append(self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH))
            runner_returned.set()

        def stop_runtime() -> None:
            asyncio.run(self.fixture.mounted_runtime.stop())
            stop_returned.set()

        with self._patched_current_target():
            runner_thread = Thread(target=run_job)
            stop_thread = Thread(target=stop_runtime)
            runner_thread.start()
            try:
                self.assertTrue(started.wait(timeout=5))
                stop_thread.start()
                self.assertFalse(stop_returned.wait(timeout=0.05))
            finally:
                release.set()
                runner_thread.join(timeout=5)
                if stop_thread.ident is not None:
                    stop_thread.join(timeout=5)

        self.assertTrue(runner_returned.is_set())
        self.assertTrue(stop_returned.is_set())
        self.assertEqual(len(result_holder), 1)
        self.assertIs(
            result_holder[0].state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )

    def test_escaped_coroutine_task_and_custom_awaitable_are_poisoned(self) -> None:
        class CustomAwaitable:
            def __init__(self) -> None:
                self.closed = False

            def __await__(self):
                if False:
                    yield None
                return None

            def close(self) -> None:
                self.closed = True

        class AsyncCloseAwaitable:
            def __init__(self) -> None:
                self.closed = False

            def __await__(self):
                if False:
                    yield None
                return None

            def close(self) -> object:
                async def finish() -> None:
                    await asyncio.sleep(0)
                    self.closed = True

                return finish()

        class FailingCancelAwaitable:
            def __init__(self, *, asynchronous: bool) -> None:
                self.asynchronous = asynchronous
                self.closed = False

            def __await__(self):
                if False:
                    yield None
                return None

            def cancel(self) -> object:
                if not self.asynchronous:
                    raise RuntimeError("cancel failed")

                async def fail() -> None:
                    await asyncio.sleep(0)
                    raise RuntimeError("asynchronous cancel failed")

                return fail()

            def close(self) -> None:
                self.closed = True

        values: list[tuple[str, object]] = []

        async def coroutine_result() -> None:
            await asyncio.sleep(0)

        def coroutine_handler(_request: object, _context: object) -> object:
            value = coroutine_result()
            values.append(("coroutine", value))
            return value

        _install_handler(self.fixture, coroutine_handler)
        self._assert_active_batch_unavailable()
        coroutine = values[-1][1]
        self.assertIsNone(coroutine.cr_frame)  # type: ignore[union-attr]

        async def task_result() -> None:
            await asyncio.sleep(60)

        with closing(asyncio.new_event_loop()) as loop:

            def task_handler(_request: object, _context: object) -> object:
                value = loop.create_task(task_result())
                values.append(("task", value))
                return value

            _install_handler(self.fixture, task_handler)
            self._assert_active_batch_unavailable()
            task = values[-1][1]
            self.assertTrue(task.done())  # type: ignore[union-attr]
            self.assertTrue(task.cancelled())  # type: ignore[union-attr]

        closed_loop = asyncio.new_event_loop()
        closed_loop_task = closed_loop.create_task(task_result())
        closed_loop.close()
        _install_handler(self.fixture, lambda _request, _context: closed_loop_task)
        self._assert_active_batch_unavailable()
        self.assertIsNone(closed_loop_task.get_coro().cr_frame)  # type: ignore[union-attr]

        failed_loop = asyncio.new_event_loop()
        failed_future = failed_loop.create_future()
        failed_future.set_exception(RuntimeError("PRIVATE_FUTURE_FAILURE"))
        failed_loop.close()
        _install_handler(self.fixture, lambda _request, _context: failed_future)
        self._assert_active_batch_unavailable()
        self.assertFalse(failed_future._log_traceback)  # type: ignore[attr-defined]

        custom = CustomAwaitable()
        _install_handler(self.fixture, lambda _request, _context: custom)
        self._assert_active_batch_unavailable()
        self.assertTrue(custom.closed)

        async_close = AsyncCloseAwaitable()
        _install_handler(self.fixture, lambda _request, _context: async_close)
        self._assert_active_batch_unavailable()
        self.assertTrue(async_close.closed)

        for asynchronous in (False, True):
            failing_cancel = FailingCancelAwaitable(asynchronous=asynchronous)
            _install_handler(self.fixture, lambda _request, _context, value=failing_cancel: value)
            self._assert_active_batch_unavailable()
            self.assertTrue(failing_cancel.closed)

    def _run(
        self,
        lane: _MemoryRevectorizationJobAcquisitionLane,
    ):
        return _run_memory_revectorization_job_once(
            app_home=self.fixture.app_home,
            plugin_source_roots=(self.fixture.source_root,),
            mounted_runtime=self.fixture.mounted_runtime,
            job_id=self.job_id,
            lane=lane,
        )

    @contextmanager
    def _patched_current_target(
        self,
        *,
        inspected_provider_ids: list[str] | None = None,
        resolved_provider_ids: list[str] | None = None,
    ):
        inspected = [] if inspected_provider_ids is None else inspected_provider_ids
        resolved = [] if resolved_provider_ids is None else resolved_provider_ids

        def inspect_target(**kwargs: Any):
            inspected.append(kwargs["provider_id"])
            return self.fixture.eligibility

        def resolve_target(**kwargs: Any):
            resolved.append(kwargs["provider_id"])
            return self.fixture.target_binding

        with ExitStack() as stack:
            for module in (reacquisition, checkpoints):
                stack.enter_context(
                    patch.object(
                        module,
                        "_inspect_memory_revectorization_target_eligibility",
                        side_effect=inspect_target,
                    )
                )
                stack.enter_context(
                    patch.object(
                        module,
                        "resolve_model_embedding_operation_binding",
                        side_effect=resolve_target,
                    )
                )
            yield

    def _request_cancel(self) -> None:
        with closing(connect_existing_database(database_path(self.fixture.app_home))) as connection:
            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            record = store.get(self.job_id)
            assert record is not None
            if record.state is MemoryRevectorizeJobAuthorizationState.ACTIVE:
                store.transition(
                    job_id=self.job_id,
                    authorization_digest=record.authorization_digest,
                    expected_state=MemoryRevectorizeJobAuthorizationState.ACTIVE,
                    expected_acquisition_generation=record.acquisition_generation,
                    state=MemoryRevectorizeJobAuthorizationState.CANCEL_REQUESTED,
                    now=_TRANSITION_TIME,
                )

    def _reserve_cutover(self) -> None:
        with closing(connect_existing_database(database_path(self.fixture.app_home))) as connection:
            store = SQLiteMemoryRevectorizeJobAuthorizationStore(connection)
            record = store.get(self.job_id)
            assert record is not None
            if record.state is MemoryRevectorizeJobAuthorizationState.ACTIVE:
                store.reserve_cutover(
                    job_id=self.job_id,
                    authorization_digest=record.authorization_digest,
                    expected_acquisition_generation=record.acquisition_generation,
                    now=_TRANSITION_TIME,
                )


if __name__ == "__main__":
    unittest.main()
