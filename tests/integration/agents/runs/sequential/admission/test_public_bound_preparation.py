from __future__ import annotations

import threading
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.agents.runs.sequential.execution.foreground.execution as foreground
from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
    create_sequential_agent_run_live_cancellation,
    invoke_prepared_memory_bound_local_cli_sequential_run,
    invoke_prepared_memory_disabled_local_cli_sequential_run,
)
from branespace.app.services.agents.runs.sequential.execution.host.session import (
    SequentialAgentWorkerHostSession,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
    SequentialRunInitialChallengeState,
)
from branespace.app.services.computer_executions.custody import live_challenge_owners
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.data_layer.common.memory_corpus import coordination as active_generation_fences
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.support.agents.sequential.public_preparation import (
    _InterruptingBoundTerminal,
    _LiveCustodyHookFailure,
    prepare_bound_fixture,
    prepare_disabled_fixture,
    public_runtime_fixture,
)
from tests.support.agents.sequential.runtime import (
    SequentialRuntimeFixture,
)
from tests.support.memory.operations.operation_plans import (
    PROVIDER_ONE_PLUGIN_ID,
    _provider_id,
)

_PRIVATE_GOAL = "public-bound-preparation-private-goal-fdb3b2aa"
_MEMORY_SCOPE_ID = "fixture.memory.scope.sequential.v1"
_MEMORY_OBSERVE_PROVIDER_ID = _provider_id(1, "observe")


class SequentialAgentPublicBoundPreparationTests(unittest.TestCase):
    def test_cancellation_waits_through_slow_launch_until_control_publication(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.seal_base_blocks(tuple(request['goal']))\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'must-not-return'}]}\n"
        )
        with public_runtime_fixture(handler_source=source, goal_text=_PRIVATE_GOAL) as fixture:
            prepared = _prepare_disabled(fixture).prepared
            self.assertIsNotNone(prepared)
            assert prepared is not None
            gates = ComputerExecutionProcessGates()
            cancellation = create_sequential_agent_run_live_cancellation()
            launch_entered = threading.Event()
            cancellation_started = threading.Event()
            cancellation_finished = threading.Event()
            cancellation_results = []
            cancellation_failures: list[BaseException] = []
            exact_launch = foreground._launch_and_prepare_sequential_agent_run_execution
            exact_seal = SequentialAgentWorkerHostSession.seal_base_blocks

            def delayed_launch(**kwargs):
                launch_entered.set()
                if not cancellation_started.wait(timeout=10):
                    raise AssertionError("cancellation did not start during launch")
                if cancellation_finished.wait(timeout=2.1):
                    raise AssertionError("cancellation returned before control publication")
                return exact_launch(**kwargs)

            def blocked_seal(host, *, operation_ordinal, payload):
                if not cancellation_finished.wait(timeout=10):
                    raise AssertionError("cancellation did not settle after publication")
                return exact_seal(
                    host,
                    operation_ordinal=operation_ordinal,
                    payload=payload,
                )

            def cancel() -> None:
                try:
                    if not launch_entered.wait(timeout=10):
                        raise AssertionError("foreground launch barrier was not reached")
                    cancellation_started.set()
                    cancellation_results.append(cancellation.cancel())
                except BaseException as error:
                    cancellation_failures.append(error)
                finally:
                    cancellation_finished.set()

            canceller = threading.Thread(target=cancel)
            canceller.start()
            try:
                with (
                    closing(
                        connect_existing_database(database_path(fixture.app_home))
                    ) as connection,
                    patch(
                        "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.LocalSequentialRunInitialChallengePresenter.present",
                        return_value=True,
                    ),
                    patch.object(
                        foreground,
                        "_launch_and_prepare_sequential_agent_run_execution",
                        delayed_launch,
                    ),
                    patch.object(
                        SequentialAgentWorkerHostSession,
                        "seal_base_blocks",
                        blocked_seal,
                    ),
                ):
                    result = invoke_prepared_memory_disabled_local_cli_sequential_run(
                        prepared=prepared,
                        computer_process_gates=gates,
                        event_reader=SQLiteEventStore(connection),
                        live_cancellation=cancellation,
                    )
                canceller.join(timeout=10)
                self.assertFalse(canceller.is_alive())
                self.assertEqual(cancellation_failures, [])
                self.assertEqual(len(cancellation_results), 1)
                self.assertEqual(cancellation_results[0].state, "revoked")
                self.assertEqual(
                    (result.state, result.reason_code),
                    ("cancelled", "operator_cancelled"),
                )
            finally:
                cancellation_finished.set()
                canceller.join(timeout=10)
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_cancellation_waiter_settles_when_presentation_denies(self) -> None:
        with public_runtime_fixture(goal_text=_PRIVATE_GOAL) as fixture:
            prepared = _prepare_disabled(fixture).prepared
            self.assertIsNotNone(prepared)
            assert prepared is not None
            gates = ComputerExecutionProcessGates()
            cancellation = create_sequential_agent_run_live_cancellation()
            presentation_entered = threading.Event()
            cancellation_started = threading.Event()
            cancellation_results = []

            def deny_after_cancel(_presenter, _prepare_result):
                presentation_entered.set()
                if not cancellation_started.wait(timeout=10):
                    raise AssertionError("cancellation did not start during presentation")
                return False

            def cancel() -> None:
                if not presentation_entered.wait(timeout=10):
                    return
                cancellation_started.set()
                cancellation_results.append(cancellation.cancel())

            canceller = threading.Thread(target=cancel)
            canceller.start()
            try:
                with (
                    closing(
                        connect_existing_database(database_path(fixture.app_home))
                    ) as connection,
                    patch(
                        "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.LocalSequentialRunInitialChallengePresenter.present",
                        deny_after_cancel,
                    ),
                ):
                    result = invoke_prepared_memory_disabled_local_cli_sequential_run(
                        prepared=prepared,
                        computer_process_gates=gates,
                        event_reader=SQLiteEventStore(connection),
                        live_cancellation=cancellation,
                    )
                canceller.join(timeout=10)
                self.assertFalse(canceller.is_alive())
                self.assertEqual(result.state, SequentialRunInitialChallengeState.DENIED)
                self.assertEqual(len(cancellation_results), 1)
                self.assertEqual(cancellation_results[0].state, "unavailable")
            finally:
                cancellation_started.set()
                canceller.join(timeout=10)
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_interrupt_armed_before_consume_cancels_after_control_publication(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.seal_base_blocks(tuple(request['goal']))\n"
            "    return {'schema_version': 1, 'output': []}\n"
        )
        with public_runtime_fixture(handler_source=source, goal_text=_PRIVATE_GOAL) as fixture:
            lifecycle_before = _lifecycle_counts(fixture.app_home)
            prepared = _prepare_disabled(fixture).prepared
            self.assertIsNotNone(prepared)
            assert prepared is not None
            gates = ComputerExecutionProcessGates()
            cancellation = create_sequential_agent_run_live_cancellation()
            interrupt_event = cancellation.interrupt_event_for_owner()
            cancellation_results = []
            cancellation_failures: list[BaseException] = []
            control_threads: list[threading.Thread] = []
            hook_lifecycle_counts: list[tuple[int, int]] = []
            exact_seal = SequentialAgentWorkerHostSession.seal_base_blocks

            def request_cancellation() -> None:
                try:
                    interrupt_event.wait()
                    cancellation_results.append(cancellation.cancel())
                except BaseException as error:
                    cancellation_failures.append(error)

            def arm_before_consume() -> None:
                hook_lifecycle_counts.append(_lifecycle_counts(fixture.app_home))
                thread = threading.Thread(target=request_cancellation)
                control_threads.append(thread)
                thread.start()
                interrupt_event.set()

            def wait_for_cancellation(host, *, operation_ordinal, payload):
                if not control_threads or control_threads[0] is threading.current_thread():
                    raise AssertionError("interrupt control thread was not armed")
                control_threads[0].join(timeout=10)
                if control_threads[0].is_alive():
                    raise AssertionError("cancellation did not settle after publication")
                return exact_seal(
                    host,
                    operation_ordinal=operation_ordinal,
                    payload=payload,
                )

            try:
                with (
                    closing(
                        connect_existing_database(database_path(fixture.app_home))
                    ) as connection,
                    patch(
                        "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.LocalSequentialRunInitialChallengePresenter.present",
                        return_value=True,
                    ),
                    patch.object(
                        SequentialAgentWorkerHostSession,
                        "seal_base_blocks",
                        new=wait_for_cancellation,
                    ),
                ):
                    result = invoke_prepared_memory_disabled_local_cli_sequential_run(
                        prepared=prepared,
                        computer_process_gates=gates,
                        event_reader=SQLiteEventStore(connection),
                        live_cancellation=cancellation,
                        on_live_custody=arm_before_consume,
                    )
                self.assertEqual(hook_lifecycle_counts, [lifecycle_before])
                self.assertEqual(cancellation_failures, [])
                self.assertEqual(len(cancellation_results), 1)
                self.assertEqual(cancellation_results[0].state, "revoked")
                self.assertEqual(
                    (result.state, result.reason_code), ("cancelled", "operator_cancelled")
                )
            finally:
                interrupt_event.set()
                for thread in control_threads:
                    thread.join(timeout=10)
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_preconsume_hook_and_consume_failure_leave_no_lifecycle(self) -> None:
        for failure_kind in ("hook", "consume"):
            with (
                self.subTest(failure_kind=failure_kind),
                public_runtime_fixture(goal_text=_PRIVATE_GOAL) as fixture,
            ):
                lifecycle_before = _lifecycle_counts(fixture.app_home)
                prepared = _prepare_disabled(fixture).prepared
                self.assertIsNotNone(prepared)
                assert prepared is not None
                gates = ComputerExecutionProcessGates()
                cancellation = create_sequential_agent_run_live_cancellation()
                interrupt_event = cancellation.interrupt_event_for_owner()
                hook_error = _LiveCustodyHookFailure("preconsume-hook-failure")
                cancellation_results = []
                control_threads: list[threading.Thread] = []

                def request_cancellation(
                    event=interrupt_event,
                    results=cancellation_results,
                    live_cancellation=cancellation,
                ) -> None:
                    event.wait()
                    results.append(live_cancellation.cancel())

                def fail_or_interrupt(
                    kind=failure_kind,
                    error=hook_error,
                    event=interrupt_event,
                    threads=control_threads,
                ) -> None:
                    if kind == "hook":
                        raise error
                    thread = threading.Thread(target=request_cancellation)
                    threads.append(thread)
                    thread.start()
                    event.set()

                initializer_patch = (
                    patch(
                        "branespace.app.services.agents.runs.sequential.preparation.initial.challenge._consume_approved_challenge_and_initialize_sequential_agent_session",
                        side_effect=RuntimeError("consume-window-failure"),
                    )
                    if failure_kind == "consume"
                    else nullcontext()
                )
                try:
                    with (
                        closing(
                            connect_existing_database(database_path(fixture.app_home))
                        ) as connection,
                        patch(
                            "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.LocalSequentialRunInitialChallengePresenter.present",
                            return_value=True,
                        ),
                        initializer_patch,
                    ):
                        if failure_kind == "hook":
                            with self.assertRaises(_LiveCustodyHookFailure) as raised:
                                invoke_prepared_memory_disabled_local_cli_sequential_run(
                                    prepared=prepared,
                                    computer_process_gates=gates,
                                    event_reader=SQLiteEventStore(connection),
                                    live_cancellation=cancellation,
                                    on_live_custody=fail_or_interrupt,
                                )
                            self.assertIs(raised.exception, hook_error)
                        else:
                            result = invoke_prepared_memory_disabled_local_cli_sequential_run(
                                prepared=prepared,
                                computer_process_gates=gates,
                                event_reader=SQLiteEventStore(connection),
                                live_cancellation=cancellation,
                                on_live_custody=fail_or_interrupt,
                            )
                            self.assertIs(
                                result.state,
                                SequentialRunInitialChallengeState.UNAVAILABLE,
                            )
                    for thread in control_threads:
                        thread.join(timeout=10)
                        self.assertFalse(thread.is_alive())
                    self.assertEqual(
                        _lifecycle_counts(fixture.app_home),
                        lifecycle_before,
                    )
                    if failure_kind == "consume":
                        self.assertEqual(len(cancellation_results), 1)
                        self.assertEqual(cancellation_results[0].state, "unavailable")
                finally:
                    interrupt_event.set()
                    for thread in control_threads:
                        thread.join(timeout=10)
                    gates.finish_shutdown(timeout_seconds=0.0)

    def test_keyboard_interrupt_abandons_tty_challenge_and_live_owners(self) -> None:
        with public_runtime_fixture(goal_text=_PRIVATE_GOAL, memory_mode="bound") as fixture:
            catalog = fixture.mounted_runtime.computer_resources
            lifecycle_before = _lifecycle_counts(fixture.app_home)
            preparations_before = len(catalog._preparations)  # noqa: SLF001
            registry_before = set(live_challenge_owners._REGISTRY)  # noqa: SLF001
            prepared = _prepare_bound(fixture).prepared
            self.assertIsNotNone(prepared)
            assert prepared is not None
            terminal = _InterruptingBoundTerminal()
            gates = ComputerExecutionProcessGates()
            cancellation = create_sequential_agent_run_live_cancellation()
            hook_calls: list[str] = []

            try:
                with (
                    closing(
                        connect_existing_database(database_path(fixture.app_home))
                    ) as connection,
                    patch(
                        "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.open_local_computer_execution_controlling_terminal",
                        return_value=terminal,
                    ),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    invoke_prepared_memory_bound_local_cli_sequential_run(
                        prepared=prepared,
                        computer_process_gates=gates,
                        event_reader=SQLiteEventStore(connection),
                        live_cancellation=cancellation,
                        on_live_custody=lambda: hook_calls.append("live"),
                    )
            finally:
                gates.finish_shutdown(timeout_seconds=0.0)

            self.assertTrue(terminal.restored)
            self.assertEqual(hook_calls, [])
            self.assertEqual(_lifecycle_counts(fixture.app_home), lifecycle_before)
            self.assertEqual(
                len(catalog._preparations),  # noqa: SLF001
                preparations_before,
            )
            self.assertEqual(
                set(live_challenge_owners._REGISTRY),  # noqa: SLF001
                registry_before,
            )
            _assert_memory_fence_released(self, fixture)

    def test_failure_after_memory_preflight_revokes_memory_and_computer_owners(self) -> None:
        with public_runtime_fixture(memory_mode="bound") as fixture:
            catalog = fixture.mounted_runtime.computer_resources
            live_before = len(catalog._preparations)  # noqa: SLF001

            result = _prepare_bound(fixture, computer_allowance=0)

            self.assertIs(
                result.state,
                SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            )
            self.assertIsNone(result.prepared)
            self.assertEqual(len(catalog._preparations), live_before)  # noqa: SLF001
            self.assertTrue(all(not path.exists() for path in fixture.memory_call_logs))
            _assert_memory_fence_released(self, fixture)


def _prepare_disabled(
    fixture: SequentialRuntimeFixture,
    *,
    vault: object | None = None,
):
    return prepare_disabled_fixture(
        fixture,
        goal_text=_PRIVATE_GOAL,
        vault=vault,
    )


def _prepare_bound(
    fixture: SequentialRuntimeFixture,
    *,
    memory_observe_provider_id: object = _MEMORY_OBSERVE_PROVIDER_ID,
    computer_allowance: int = 2,
    vault: object | None = None,
):
    return prepare_bound_fixture(
        fixture,
        goal_text=_PRIVATE_GOAL,
        memory_observe_provider_id=memory_observe_provider_id,
        computer_allowance=computer_allowance,
        vault=vault,
    )


def _assert_memory_fence_released(
    test: unittest.TestCase,
    fixture: SequentialRuntimeFixture,
) -> None:
    with patch.object(active_generation_fences, "_LOCK_TIMEOUT_MS", 100):
        fence = active_generation_fences.acquire_memory_active_generation_exclusive_scope_fence(
            app_home=fixture.app_home,
            provider_plugin_id=PROVIDER_ONE_PLUGIN_ID,
            memory_scope_id=_MEMORY_SCOPE_ID,
        )
    test.assertIsNotNone(fence)
    fence.release()


def _lifecycle_counts(app_home: Path) -> tuple[int, int]:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        jobs = connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        runs = connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    return jobs, runs


if __name__ == "__main__":
    unittest.main()
