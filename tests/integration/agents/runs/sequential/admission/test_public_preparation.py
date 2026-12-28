from __future__ import annotations

import copy
import pickle
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.agents.runs.sequential.execution.coordinator.production_preparation as production
from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
    LocalCliSequentialRunInitialOutcome,
    LocalCliSequentialRunInitialReason,
    SequentialAgentRunLiveCancellationRequestResult,
    create_sequential_agent_run_live_cancellation,
    invoke_prepared_memory_disabled_local_cli_sequential_run,
)
from branespace.app.services.agents.runs.sequential.execution.host.session import (
    SequentialAgentWorkerHostSession,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
    SequentialCancellationResult,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
    SequentialRunInitialChallengeState,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.preparation import (
    present_and_initialize_memory_disabled_local_cli_sequential_run,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.results import (
    LocalCliSequentialRunPreparationReason,
    PreparedLocalCliSequentialRun,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
    ComputerExecutionProcessGateShutdownState,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from tests.support.agents.sequential.public_preparation import (
    prepare_disabled_fixture,
    public_runtime_fixture,
)
from tests.support.agents.sequential.runtime import (
    AGENT_PROVIDER_ID,
    SequentialRuntimeFixture,
)
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    RETENTION_MODEL_ID,
)

_PRIVATE_GOAL = "public-preparation-private-goal-860d1cf2"


class _DecisionTerminal:
    def __init__(self, *, approved: bool) -> None:
        self._approved = approved

    def __enter__(self) -> _DecisionTerminal:
        return self

    def __exit__(self, *_values: object) -> None:
        return None

    def present_and_confirm_prepared(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        if b"Memory: disabled" not in display_bytes or not expected_phrase.startswith(b"run "):
            raise AssertionError("Memory-disabled initial Run plan was not presented exactly")
        return self._approved


def _decision(*, approved: bool):
    return patch(
        "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.open_local_computer_execution_controlling_terminal",
        return_value=_DecisionTerminal(approved=approved),
    )


class SequentialAgentPublicPreparationTests(unittest.TestCase):
    def test_preparation_seals_explicit_disabled_profile_and_denial_consumes_owner(
        self,
    ) -> None:
        with public_runtime_fixture(goal_text=_PRIVATE_GOAL) as fixture:
            result = _prepare(fixture)

            self.assertIs(result.state, SequentialRunInitialChallengePreparationState.PREPARED)
            self.assertIs(result.reason, LocalCliSequentialRunPreparationReason.PREPARED)
            self.assertIs(type(result.prepared), PreparedLocalCliSequentialRun)
            assert result.prepared is not None
            plan = result.prepared.prepare_result.plan.payload
            request = result.prepared.prepare_result.challenge_packet.prepare_request.payload
            self.assertEqual(plan["agent_provider_id"], AGENT_PROVIDER_ID)
            self.assertEqual(plan["model_provider_id"], MODEL_INFER_PROVIDER_ID)
            self.assertEqual(plan["model_id"], RETENTION_MODEL_ID)
            self.assertEqual(plan["command_origin"], "local.cli")
            self.assertEqual(plan["memory_mode"], "disabled")
            self.assertIsNone(plan["memory_plugin_id"])
            self.assertIsNone(plan["memory_recall_provider_id"])
            self.assertIsNone(plan["memory_observe_provider_id"])
            self.assertIsNone(plan["memory_scope_id"])
            self.assertEqual(plan["computer_cwd"], "/tmp")
            self.assertEqual(plan["computer_allowance"], 2)
            self.assertEqual(plan["delegation_lifetime_seconds"], 60)
            self.assertEqual(plan["request"], request["request"])
            self.assertNotIn(_PRIVATE_GOAL, repr(result))
            self.assertNotIn(_PRIVATE_GOAL, repr(result.prepared))
            self.assertFalse(hasattr(result.prepared, "to_transport_payload"))
            with self.assertRaises(TypeError):
                copy.copy(result.prepared)
            with self.assertRaises(TypeError):
                pickle.dumps(result.prepared)
            with ThreadPoolExecutor(max_workers=1) as executor:
                wrong_thread = executor.submit(lambda: result.prepared.prepare_result)
                with self.assertRaises(RuntimeError):
                    wrong_thread.result()

            with _decision(approved=False):
                denied = present_and_initialize_memory_disabled_local_cli_sequential_run(
                    prepared=result.prepared
                )
            self.assertIs(denied.state, SequentialRunInitialChallengeState.DENIED)
            self.assertIsNone(denied.live_custody)
            with self.assertRaises(RuntimeError):
                present_and_initialize_memory_disabled_local_cli_sequential_run(
                    prepared=result.prepared
                )

    def test_unknown_agent_selection_returns_only_sanitized_unavailable(self) -> None:
        with public_runtime_fixture(goal_text=_PRIVATE_GOAL) as fixture:
            result = _prepare(fixture, agent_provider_id="agent.provider.missing")
            self.assertIs(
                result.state,
                SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            )
            self.assertIs(
                result.reason,
                LocalCliSequentialRunPreparationReason.UNAVAILABLE,
            )
            self.assertIsNone(result.prepared)
            self.assertNotIn("agent.provider.missing", repr(result))

    def test_public_foreground_facade_executes_once_and_leaves_gates_caller_owned(
        self,
    ) -> None:
        with public_runtime_fixture(goal_text=_PRIVATE_GOAL) as fixture:
            prepared = _prepare(fixture).prepared
            assert prepared is not None
            gates = ComputerExecutionProcessGates()
            cancellation = create_sequential_agent_run_live_cancellation()
            self.assertNotIn(_PRIVATE_GOAL, repr(cancellation))
            with self.assertRaises(TypeError):
                copy.copy(cancellation)
            with self.assertRaises(TypeError):
                copy.deepcopy(cancellation)
            with self.assertRaises(TypeError):
                pickle.dumps(cancellation)
            owner_cancel = cancellation.cancel()
            self.assertEqual(owner_cancel.state, "unavailable")
            before = _lifecycle_counts(fixture.app_home)
            try:
                with (
                    _decision(approved=True),
                    patch.object(gates, "begin_shutdown", wraps=gates.begin_shutdown) as begin,
                    patch.object(gates, "finish_shutdown", wraps=gates.finish_shutdown) as finish,
                ):
                    result = _invoke_disabled(
                        fixture,
                        prepared=prepared,
                        computer_process_gates=gates,
                        live_cancellation=cancellation,
                    )
                begin.assert_not_called()
                finish.assert_not_called()

                self.assertIs(type(result), SequentialAgentRunExecutionResult)
                assert isinstance(result, SequentialAgentRunExecutionResult)
                self.assertEqual(
                    (result.state, result.reason_code),
                    ("succeeded", "provider handler returned a JSON object."),
                )
                self.assertEqual(result.response["move_count"], 0)
                self.assertEqual(
                    result.response["output"],
                    [{"type": "text", "text": _PRIVATE_GOAL}],
                )
                self.assertNotIn(_PRIVATE_GOAL, repr(result))
                self.assertEqual(
                    _lifecycle_counts(fixture.app_home),
                    (before[0] + 1, before[1] + 1),
                )
                with closing(
                    connect_existing_database(database_path(fixture.app_home))
                ) as connection:
                    runtime = SQLiteRuntimeStore(connection)
                    job = runtime.get_job(result.job_id)
                    run = runtime.get_run(result.run_id)
                self.assertIs(job.state, JobState.COMPLETED)
                self.assertIs(run.state, RunState.COMPLETED)

                with ThreadPoolExecutor(max_workers=1) as executor:
                    late = executor.submit(cancellation.cancel).result()
                self.assertIs(type(late), SequentialAgentRunLiveCancellationRequestResult)
                self.assertEqual(late.state, "unavailable")
                self.assertFalse(hasattr(late, "revocation_custody"))

                with (
                    patch.object(
                        production,
                        "launch_agent_run_sequential_worker",
                    ) as duplicate_launch,
                    self.assertRaises(RuntimeError),
                ):
                    _invoke_disabled(
                        fixture,
                        prepared=prepared,
                        computer_process_gates=gates,
                    )
                duplicate_launch.assert_not_called()
            finally:
                shutdown = gates.finish_shutdown(timeout_seconds=0.0)
                self.assertIs(shutdown.state, ComputerExecutionProcessGateShutdownState.COMPLETE)

    def test_public_cancellation_reports_control_dispatch_exception_as_unknown(
        self,
    ) -> None:
        class _DispatchFailure:
            def cancel(self, *, reason_code: str) -> None:
                self.assert_reason(reason_code)
                raise RuntimeError(_PRIVATE_GOAL)

            @staticmethod
            def assert_reason(reason_code: str) -> None:
                if reason_code != "operator_cancelled":
                    raise AssertionError("unexpected cancellation reason")

        cancellation = create_sequential_agent_run_live_cancellation()
        with (
            patch(
                "branespace.app.services.agents.runs.sequential.execution.foreground.execution._SequentialAgentLiveCancellationControlSlot._wait_until_owner_settles",
                return_value=_DispatchFailure(),
            ),
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            result = executor.submit(cancellation.cancel).result()
        self.assertEqual(
            (result.state, result.reason_code, result.delegation_revision),
            (
                "outcome_unknown",
                SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
                None,
            ),
        )
        self.assertNotIn(_PRIVATE_GOAL, repr(result))

        class _UnknownWithRevision:
            @staticmethod
            def cancel(*, reason_code: str) -> SequentialCancellationResult:
                if reason_code != "operator_cancelled":
                    raise AssertionError("unexpected cancellation reason")
                return SequentialCancellationResult(
                    state="outcome_unknown",
                    reason_code=SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON,
                    delegation_revision=3,
                )

        cancellation = create_sequential_agent_run_live_cancellation()
        with (
            patch(
                "branespace.app.services.agents.runs.sequential.execution.foreground.execution._SequentialAgentLiveCancellationControlSlot._wait_until_owner_settles",
                return_value=_UnknownWithRevision(),
            ),
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            result = executor.submit(cancellation.cancel).result()
        self.assertEqual(
            (result.state, result.reason_code, result.delegation_revision),
            ("outcome_unknown", SEQUENTIAL_CANCELLATION_OUTCOME_UNKNOWN_REASON, None),
        )

    def test_public_foreground_denial_is_sanitized_and_creates_no_lifecycle(self) -> None:
        with public_runtime_fixture(goal_text=_PRIVATE_GOAL) as fixture:
            prepared = _prepare(fixture).prepared
            assert prepared is not None
            before = _lifecycle_counts(fixture.app_home)
            gates = ComputerExecutionProcessGates()
            cancellation = create_sequential_agent_run_live_cancellation()
            try:
                with ThreadPoolExecutor(max_workers=1) as executor:
                    wrong_thread = executor.submit(
                        _invoke_disabled,
                        fixture,
                        prepared=prepared,
                        computer_process_gates=gates,
                        live_cancellation=cancellation,
                    )
                    with self.assertRaises(RuntimeError):
                        wrong_thread.result()
                self.assertEqual(_lifecycle_counts(fixture.app_home), before)
                with (
                    _decision(approved=False),
                    patch.object(
                        production,
                        "launch_agent_run_sequential_worker",
                    ) as worker_launch,
                ):
                    result = _invoke_disabled(
                        fixture,
                        prepared=prepared,
                        computer_process_gates=gates,
                        live_cancellation=cancellation,
                    )
                self.assertIs(type(result), LocalCliSequentialRunInitialOutcome)
                assert isinstance(result, LocalCliSequentialRunInitialOutcome)
                self.assertIs(result.state, SequentialRunInitialChallengeState.DENIED)
                self.assertIs(result.reason, LocalCliSequentialRunInitialReason.APPROVAL_DENIED)
                self.assertEqual(_lifecycle_counts(fixture.app_home), before)
                self.assertNotIn(_PRIVATE_GOAL, repr(result))
                worker_launch.assert_not_called()
            finally:
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_public_foreground_cross_thread_cancellation_closes_exact_run(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.seal_base_blocks(tuple(request['goal']))\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'must-not-return'}]}\n"
        )
        with public_runtime_fixture(handler_source=source, goal_text=_PRIVATE_GOAL) as fixture:
            prepared = _prepare(fixture).prepared
            assert prepared is not None
            gates = ComputerExecutionProcessGates()
            cancellation = create_sequential_agent_run_live_cancellation()
            callback_entered = threading.Event()
            release_callback = threading.Event()
            cancellation_results: list[SequentialAgentRunLiveCancellationRequestResult] = []
            cancellation_failures: list[BaseException] = []
            exact_seal = SequentialAgentWorkerHostSession.seal_base_blocks

            def blocked_seal(
                host: SequentialAgentWorkerHostSession,
                *,
                operation_ordinal: int,
                payload,
            ):
                callback_entered.set()
                release_callback.wait(timeout=10)
                return exact_seal(
                    host,
                    operation_ordinal=operation_ordinal,
                    payload=payload,
                )

            def cancel() -> None:
                try:
                    if not callback_entered.wait(timeout=10):
                        raise AssertionError("foreground callback barrier was not reached")
                    cancellation_results.append(cancellation.cancel())
                except BaseException as exc:
                    cancellation_failures.append(exc)
                finally:
                    release_callback.set()

            canceller = threading.Thread(target=cancel)
            canceller.start()
            try:
                with (
                    _decision(approved=True),
                    patch.object(
                        SequentialAgentWorkerHostSession,
                        "seal_base_blocks",
                        blocked_seal,
                    ),
                ):
                    result = _invoke_disabled(
                        fixture,
                        prepared=prepared,
                        computer_process_gates=gates,
                        live_cancellation=cancellation,
                    )
                canceller.join(timeout=10)
                self.assertFalse(canceller.is_alive())
                self.assertEqual(cancellation_failures, [])
                self.assertEqual(len(cancellation_results), 1)
                requested = cancellation_results[0]
                self.assertEqual(
                    (requested.state, requested.reason_code),
                    ("revoked", "operator_cancelled"),
                )
                self.assertFalse(hasattr(requested, "revocation_custody"))
                self.assertIs(type(result), SequentialAgentRunExecutionResult)
                assert isinstance(result, SequentialAgentRunExecutionResult)
                self.assertEqual(
                    (result.state, result.reason_code),
                    ("cancelled", "operator_cancelled"),
                )
                self.assertIsNone(result.response)
            finally:
                release_callback.set()
                canceller.join(timeout=10)
                gates.finish_shutdown(timeout_seconds=0.0)


def _invoke_disabled(
    fixture: SequentialRuntimeFixture,
    *,
    prepared: PreparedLocalCliSequentialRun,
    computer_process_gates: ComputerExecutionProcessGates,
    live_cancellation: object | None = None,
):
    with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
        result = invoke_prepared_memory_disabled_local_cli_sequential_run(
            prepared=prepared,
            computer_process_gates=computer_process_gates,
            event_reader=SQLiteEventStore(connection),
            live_cancellation=live_cancellation,
        )
        # The foreground facade borrows this reader and must not close it.
        connection.execute("SELECT 1").fetchone()
        return result


def _prepare(
    fixture: SequentialRuntimeFixture,
    *,
    agent_provider_id: str = AGENT_PROVIDER_ID,
    computer_allowance: int = 2,
    vault: object | None = None,
):
    return prepare_disabled_fixture(
        fixture,
        goal_text=_PRIVATE_GOAL,
        agent_provider_id=agent_provider_id,
        computer_allowance=computer_allowance,
        vault=vault,
    )


def _lifecycle_counts(app_home: Path) -> tuple[int, int]:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        jobs = connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        runs = connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    return jobs, runs


if __name__ == "__main__":
    unittest.main()
