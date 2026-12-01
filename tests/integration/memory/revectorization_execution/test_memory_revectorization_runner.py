from __future__ import annotations

import asyncio
import struct
import tempfile
import unittest
from collections.abc import Iterator, Mapping
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from threading import Event, Thread
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory.revectorizations.execution.reacquisition as reacquisition
import branespace.app.services.memory.revectorizations.execution.runner as runner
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
    _MemoryRevectorizationKnownPrivateOutcome,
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
from branespace.kernel.ports.memory.corpus import MemoryCorpusGeneration, MemoryCorpusOwner
from tests.support.memory.revectorization.start import (
    GENERATION_PIN,
    MEMORY_PLUGIN_ID,
    MEMORY_SCOPE_ID,
    SOURCE_PROVIDER_ID,
    _authorization_row,
    _build_fixture,
    _cli_start,
    _insert_active_generation,
    _install_handler,
    _job_state,
    _patched_target,
    _runtime_child_counts,
)

_TRANSITION_TIME = "2026-07-18T14:00:00Z"


class MemoryRevectorizationRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.fixture = _build_fixture(Path(temporary_directory.name))
        self.addCleanup(lambda: asyncio.run(self.fixture.mounted_runtime.stop()))
        _insert_active_generation(self.fixture)
        with _patched_target(self.fixture):
            started = _cli_start(self.fixture)
        self.assertEqual(started.result_state, "queued")
        assert started.job_id is not None
        self.job_id = started.job_id

    def test_build_proof_reacquires_target_confirmation_and_completes(self) -> None:
        self._stage_ready_rebuild()
        calls: list[str] = []

        def handler(request: object, context: Any) -> object:
            calls.append(context.phase)
            self.assertEqual(request.payload, {"schema_version": 1})
            if context.phase == "build":
                context.promote(lambda database: self._promote_source_to_target(database, context))
                return {"schema_version": 1, "outcome": "activated"}
            if context.phase == "promotion_reconciliation":

                def confirm(database):
                    generation = database.snapshot().generation
                    self._confirm_active(context, target=True, pin=generation.generation_pin)
                    database.confirm_promoted()

                context.confirm_promoted(confirm)
                return {"schema_version": 1, "outcome": "already_active"}
            raise AssertionError("unexpected runner phase")

        _install_handler(self.fixture, handler)
        order: list[str] = []
        original_context_freeze = _MemoryRevectorizationProviderContextController.freeze
        original_database_freeze = MemoryProviderDatabaseOperation.freeze_and_revoke
        original_proof = (
            _MemoryRevectorizationProviderContextController.require_exact_private_outcome_proof
        )

        def observed_context_freeze(controller: Any):
            order.append("context_closed")
            return original_context_freeze(controller)

        def observed_database_freeze(operation: Any):
            result = original_database_freeze(operation)
            order.append("database_closed")
            return result

        def observed_proof(controller: Any, **kwargs: Any):
            order.append("proof_checked")
            return original_proof(controller, **kwargs)

        inspected_provider_ids: list[str] = []
        resolved_provider_ids: list[str] = []
        with (
            self._patched_current_target(
                inspected_provider_ids=inspected_provider_ids,
                resolved_provider_ids=resolved_provider_ids,
            ),
            patch.object(
                _MemoryRevectorizationProviderContextController,
                "freeze",
                new=observed_context_freeze,
            ),
            patch.object(
                MemoryProviderDatabaseOperation,
                "freeze_and_revoke",
                new=observed_database_freeze,
            ),
            patch.object(
                _MemoryRevectorizationProviderContextController,
                "require_exact_private_outcome_proof",
                new=observed_proof,
            ),
            patch.object(
                runner,
                "_reconcile_memory_revectorization_terminal",
                wraps=runner._reconcile_memory_revectorization_terminal,
            ) as terminal,
        ):
            first = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
            self.assertIs(
                first.state,
                _MemoryRevectorizationRunnerResultState.REACQUIRE_REQUIRED,
            )
            self.assertIs(
                first.next_lane,
                _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION,
            )
            terminal.assert_not_called()
            second = self._run(first.next_lane)

        self.assertIs(
            second.state,
            _MemoryRevectorizationRunnerResultState.TERMINAL_COMMITTED,
        )
        self.assertIs(second.terminal_job_state, JobState.COMPLETED)
        self.assertEqual(calls, ["build", "promotion_reconciliation"])
        self.assertEqual(
            order,
            [
                "context_closed",
                "database_closed",
                "proof_checked",
                "context_closed",
                "database_closed",
                "proof_checked",
            ],
        )
        self.assertNotIn(SOURCE_PROVIDER_ID, inspected_provider_ids)
        self.assertNotIn(SOURCE_PROVIDER_ID, resolved_provider_ids)
        self.assertEqual(_job_state(self.fixture, self.job_id), JobState.COMPLETED.value)
        self.assertEqual(_authorization_row(self.fixture, self.job_id)[0], "invalidated")
        self.assertEqual(_runtime_child_counts(self.fixture), (0, 0))

    def test_cutover_reserved_source_proof_completes_without_another_lane(self) -> None:
        self._stage_ready_rebuild()
        self._reserve_cutover()

        def handler(_request: object, context: Any) -> object:
            self.assertEqual(context.phase, "cutover_reconciliation")
            context.promote(lambda database: self._promote_source_to_target(database, context))
            return {"schema_version": 1, "outcome": "activated"}

        _install_handler(self.fixture, handler)
        with self._patched_current_target():
            result = self._run(
                _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION
            )

        self.assertIs(
            result.state,
            _MemoryRevectorizationRunnerResultState.TERMINAL_COMMITTED,
        )
        self.assertIs(result.terminal_job_state, JobState.COMPLETED)

    def test_cancel_abandonment_proof_wins_over_handler_exception(self) -> None:
        self._request_cancel()

        def handler(_request: object, context: Any) -> object:
            context.complete_abandonment(
                lambda _database: self._confirm_active(context, target=False)
            )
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
        self._stage_ready_rebuild()
        self._reserve_cutover()

        def handler(_request: object, context: Any) -> object:
            context.promote(lambda database: self._promote_source_to_target(database, context))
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

    def test_valid_response_without_private_proof_leaves_job_live(self) -> None:
        _install_handler(
            self.fixture,
            lambda _request, _context: {
                "schema_version": 1,
                "outcome": "activated",
            },
        )
        with self._patched_current_target():
            result = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        self.assertIs(
            result.state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )
        self.assertEqual(_job_state(self.fixture, self.job_id), JobState.RUNNING.value)
        self.assertEqual(_authorization_row(self.fixture, self.job_id)[0], "active")

    def test_wrong_phase_private_outcome_never_terminalizes(self) -> None:
        _install_handler(
            self.fixture,
            lambda _request, _context: {
                "schema_version": 1,
                "outcome": "activated",
            },
        )
        with (
            self._patched_current_target(),
            patch.object(
                runner,
                "_exact_private_outcome",
                return_value=(_MemoryRevectorizationKnownPrivateOutcome.ABANDONMENT_COMMITTED),
            ),
            patch.object(
                runner,
                "_reconcile_memory_revectorization_terminal",
            ) as terminal,
        ):
            result = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        self.assertIs(
            result.state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )
        terminal.assert_not_called()
        self.assertEqual(_job_state(self.fixture, self.job_id), JobState.RUNNING.value)

    def test_ordinary_provider_failure_leaves_job_and_authorization_live(self) -> None:
        def handler(_request: object, _context: object) -> object:
            raise RuntimeError("ordinary provider failure")

        _install_handler(self.fixture, handler)
        with self._patched_current_target():
            result = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        self.assertIs(
            result.state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )
        self.assertEqual(_job_state(self.fixture, self.job_id), JobState.RUNNING.value)
        self.assertEqual(_authorization_row(self.fixture, self.job_id)[0], "active")

    def test_private_database_unknown_maps_outcome_unknown_without_terminalization(self) -> None:
        _install_handler(
            self.fixture,
            lambda _request, _context: {
                "schema_version": 1,
                "outcome": "activated",
            },
        )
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

    def test_handler_substitution_after_reacquisition_is_denied(self) -> None:
        original_calls: list[str] = []
        substitute_calls: list[str] = []

        def original_handler(_request: object, _context: object) -> object:
            original_calls.append("called")
            return {"schema_version": 1, "outcome": "activated"}

        def substitute_handler(_request: object, _context: object) -> object:
            substitute_calls.append("called")
            return {"schema_version": 1, "outcome": "activated"}

        _install_handler(self.fixture, original_handler)
        original_reacquire = runner._reacquire_memory_revectorization_provider_attempt

        def reacquire_then_substitute(**kwargs: Any):
            attempt = original_reacquire(**kwargs)
            _install_handler(self.fixture, substitute_handler)
            return attempt

        with (
            self._patched_current_target(),
            patch.object(
                runner,
                "_reacquire_memory_revectorization_provider_attempt",
                side_effect=reacquire_then_substitute,
            ),
        ):
            result = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        self.assertIs(
            result.state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )
        self.assertEqual(original_calls, [])
        self.assertEqual(substitute_calls, [])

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
        _install_handler(
            self.fixture,
            lambda _request, _context: {
                "schema_version": 1,
                "outcome": "activated",
            },
        )
        with self._patched_current_target():
            retry = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        self.assertIs(
            retry.state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )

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

    def test_escaped_generator_is_closed_and_cannot_authorize_terminal_state(self) -> None:
        closed = Event()
        order: list[str] = []

        def handler(_request: object, _context: object) -> object:
            def escaped():
                try:
                    yield "escaped"
                finally:
                    order.append("generator_closed")
                    closed.set()

            result = escaped()
            next(result)
            return result

        _install_handler(self.fixture, handler)
        original_database_freeze = MemoryProviderDatabaseOperation.freeze_and_revoke

        def observed_database_freeze(operation: Any):
            order.append("database_closed")
            return original_database_freeze(operation)

        with (
            self._patched_current_target(),
            patch.object(
                MemoryProviderDatabaseOperation,
                "freeze_and_revoke",
                new=observed_database_freeze,
            ),
        ):
            result = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        self.assertTrue(closed.is_set())
        self.assertEqual(order, ["generator_closed", "database_closed"])
        self.assertIs(
            result.state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )

    def test_escaped_generator_finalizer_cannot_create_a_private_terminal_proof(self) -> None:
        self._reserve_cutover()
        denied = Event()

        def handler(_request: object, context: Any) -> object:
            def escaped():
                try:
                    yield "escaped"
                finally:
                    try:
                        context.promote(
                            lambda database: self._promote_source_to_target(
                                database,
                                context,
                            )
                        )
                    except Exception:
                        denied.set()
                        raise

            result = escaped()
            next(result)
            return result

        _install_handler(self.fixture, handler)
        with (
            self._patched_current_target(),
            patch.object(
                runner,
                "_reconcile_memory_revectorization_terminal",
            ) as terminal,
        ):
            result = self._run(
                _MemoryRevectorizationJobAcquisitionLane.CUTOVER_RESERVED_RECONCILIATION
            )

        self.assertTrue(denied.is_set())
        self.assertIs(
            result.state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )
        terminal.assert_not_called()
        self.assertEqual(_job_state(self.fixture, self.job_id), JobState.RUNNING.value)
        self.assertEqual(_authorization_row(self.fixture, self.job_id)[0], "cutover_reserved")

    def test_escaped_generator_cleanup_blocks_runtime_stop(self) -> None:
        cleanup_started = Event()
        release_cleanup = Event()
        stop_returned = Event()
        runner_returned = Event()
        result_holder: list[Any] = []

        def handler(_request: object, _context: object) -> object:
            def escaped():
                try:
                    yield "escaped"
                finally:
                    cleanup_started.set()
                    release_cleanup.wait(timeout=5)

            result = escaped()
            next(result)
            return result

        def run_job() -> None:
            result_holder.append(self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH))
            runner_returned.set()

        def stop_runtime() -> None:
            asyncio.run(self.fixture.mounted_runtime.stop())
            stop_returned.set()

        _install_handler(self.fixture, handler)
        with self._patched_current_target():
            runner_thread = Thread(target=run_job)
            runner_thread.start()
            self.assertTrue(cleanup_started.wait(timeout=5))
            stop_thread = Thread(target=stop_runtime)
            stop_thread.start()
            self.assertFalse(stop_returned.wait(timeout=0.05))
            release_cleanup.set()
            runner_thread.join(timeout=5)
            stop_thread.join(timeout=5)

        self.assertTrue(runner_returned.is_set())
        self.assertTrue(stop_returned.is_set())
        self.assertEqual(len(result_holder), 1)
        self.assertIs(
            result_holder[0].state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )

    def test_provider_response_materialization_blocks_runtime_stop(self) -> None:
        validation_started = Event()
        release_validation = Event()
        stop_returned = Event()
        result_holder: list[Any] = []

        class BlockingResponse(Mapping[str, object]):
            _payload = {"schema_version": 1, "outcome": "activated"}

            def __getitem__(self, key: str) -> object:
                return self._payload[key]

            def __iter__(self) -> Iterator[str]:
                validation_started.set()
                release_validation.wait(timeout=5)
                return iter(self._payload)

            def __len__(self) -> int:
                return len(self._payload)

        def run_job() -> None:
            result_holder.append(self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH))

        def stop_runtime() -> None:
            asyncio.run(self.fixture.mounted_runtime.stop())
            stop_returned.set()

        _install_handler(self.fixture, lambda _request, _context: BlockingResponse())
        with self._patched_current_target():
            runner_thread = Thread(target=run_job)
            runner_thread.start()
            self.assertTrue(validation_started.wait(timeout=5))
            stop_thread = Thread(target=stop_runtime)
            stop_thread.start()
            self.assertFalse(stop_returned.wait(timeout=0.05))
            release_validation.set()
            runner_thread.join(timeout=5)
            stop_thread.join(timeout=5)

        self.assertTrue(stop_returned.is_set())
        self.assertEqual(len(result_holder), 1)
        self.assertIs(
            result_holder[0].state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )

    def test_escaped_async_generator_awaits_its_complete_finalizer_inside_fence(self) -> None:
        cleanup: list[str] = []

        async def escaped():
            try:
                yield "escaped"
            finally:
                cleanup.append("started")
                await asyncio.sleep(0)
                cleanup.append("finished")

        def handler(_request: object, _context: object) -> object:
            result = escaped()
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(anext(result))
            finally:
                loop.close()
            return result

        _install_handler(self.fixture, handler)
        with self._patched_current_target():
            result = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

        self.assertEqual(cleanup, ["started", "finished"])
        self.assertIs(
            result.state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )

    def test_foreign_loop_async_generator_is_poisoned_when_cleanup_cannot_finish(
        self,
    ) -> None:
        cleanup: list[str] = []
        escaped_values: list[object] = []
        foreign_loop = asyncio.new_event_loop()
        foreign_future = foreign_loop.create_future()

        async def escaped():
            try:
                yield "escaped"
            finally:
                cleanup.append("started")
                await foreign_future
                cleanup.append("escaped")

        def handler(_request: object, _context: object) -> object:
            result = escaped()
            escaped_values.append(result)
            foreign_loop.run_until_complete(anext(result))
            return result

        _install_handler(self.fixture, handler)
        try:
            with self._patched_current_target():
                result = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)

            escaped_result = escaped_values[0]
            self.assertIsNone(escaped_result.ag_frame)  # type: ignore[union-attr]
            foreign_future.set_result(None)
            foreign_loop.run_until_complete(asyncio.sleep(0))
        finally:
            foreign_loop.close()

        self.assertEqual(cleanup, ["started"])
        self.assertIs(
            result.state,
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
        with self._patched_current_target():
            coroutine_run = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        coroutine = values[-1][1]
        self.assertIsNone(coroutine.cr_frame)  # type: ignore[union-attr]
        self.assertIs(
            coroutine_run.state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )

        loop = asyncio.new_event_loop()

        async def task_result() -> None:
            await asyncio.sleep(60)

        def task_handler(_request: object, _context: object) -> object:
            value = loop.create_task(task_result())
            values.append(("task", value))
            return value

        _install_handler(self.fixture, task_handler)
        with self._patched_current_target():
            task_run = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        task = values[-1][1]
        self.assertTrue(task.done())  # type: ignore[union-attr]
        self.assertTrue(task.cancelled())  # type: ignore[union-attr]
        loop.close()
        self.assertIs(
            task_run.state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )

        closed_loop = asyncio.new_event_loop()
        closed_loop_task = closed_loop.create_task(task_result())
        closed_loop.close()
        _install_handler(self.fixture, lambda _request, _context: closed_loop_task)
        with self._patched_current_target():
            closed_loop_run = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        self.assertIsNone(closed_loop_task.get_coro().cr_frame)  # type: ignore[union-attr]
        self.assertIs(
            closed_loop_run.state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )

        failed_loop = asyncio.new_event_loop()
        failed_future = failed_loop.create_future()
        failed_future.set_exception(RuntimeError("PRIVATE_FUTURE_FAILURE"))
        failed_loop.close()
        _install_handler(self.fixture, lambda _request, _context: failed_future)
        with self._patched_current_target():
            failed_future_run = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        self.assertFalse(failed_future._log_traceback)  # type: ignore[attr-defined]
        self.assertIs(
            failed_future_run.state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )

        custom = CustomAwaitable()
        _install_handler(self.fixture, lambda _request, _context: custom)
        with self._patched_current_target():
            custom_run = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        self.assertTrue(custom.closed)
        self.assertIs(
            custom_run.state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )

        async_close = AsyncCloseAwaitable()
        _install_handler(self.fixture, lambda _request, _context: async_close)
        with self._patched_current_target():
            async_close_run = self._run(_MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH)
        self.assertTrue(async_close.closed)
        self.assertIs(
            async_close_run.state,
            _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
        )

        for asynchronous in (False, True):
            failing_cancel = FailingCancelAwaitable(asynchronous=asynchronous)
            _install_handler(self.fixture, lambda _request, _context, value=failing_cancel: value)
            with self._patched_current_target():
                failing_cancel_run = self._run(
                    _MemoryRevectorizationJobAcquisitionLane.ACTIVE_BATCH
                )
            self.assertTrue(failing_cancel.closed)
            self.assertIs(
                failing_cancel_run.state,
                _MemoryRevectorizationRunnerResultState.LIVE_UNAVAILABLE,
            )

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

    def _confirm_active(self, context: Any, *, target: bool, pin: str = GENERATION_PIN) -> None:
        vector_space = context.target_vector_space if target else context.source_vector_space
        context.active_generation.confirm_current(
            generation_pin=pin,
            embedding_provider_id=vector_space.provider_id,
            embedding_model_id=vector_space.model_id,
            vector_space_schema_id=vector_space.schema_id,
            vector_space_digest=vector_space.digest,
        )

    def _promote_source_to_target(self, database: Any, context: Any) -> None:
        generation = database.snapshot().generation
        self._confirm_active(context, target=False, pin=generation.generation_pin)
        database.promote()

    def _stage_ready_rebuild(self) -> None:
        owner = MemoryCorpusOwner(MEMORY_PLUGIN_ID, MEMORY_SCOPE_ID)
        target = MemoryCorpusGeneration(
            "target-" + self.job_id,
            self.fixture.target_binding.vector_space,
            self.fixture.settings_revision,
        )
        with self.fixture.storage_provider.session() as session, session.transaction() as scope:
            corpus = session.memory_corpus
            source = corpus.snapshot(owner=owner).generation
            self.assertIsNotNone(source)
            state = corpus.begin_rebuild(
                owner=owner,
                job_id=self.job_id,
                source_generation_pin=source.generation_pin,
                target=target,
                scope=scope,
            )
            page = corpus.read_rebuild_page(owner=owner, expected=state, scope=scope)
            self.assertEqual(len(page), 1)
            dimensions = target.vector_space.payload["dimensions"]
            vector = struct.pack("<" + "f" * dimensions, 0.0, 1.0, *([0.0] * (dimensions - 2)))
            state = corpus.commit_rebuild_page(
                owner=owner, expected=state, page=page, vectors=(vector,), scope=scope
            )
            ready = corpus.ready_rebuild(owner=owner, expected=state, scope=scope)
            self.assertEqual(ready.state, "ready")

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
