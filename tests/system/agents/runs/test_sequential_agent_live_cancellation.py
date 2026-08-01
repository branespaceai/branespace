from __future__ import annotations

import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.agent_runs.sequential.model_callback_facts as model_facts
from branespace.app.services.agent_runs.sequential.cancellation import (
    SequentialCancellationResult,
)
from branespace.app.services.agent_runs.sequential.coordinator import (
    SequentialAgentRunCoordinator,
)
from branespace.app.services.agent_runs.sequential.host_session import (
    SequentialAgentWorkerHostSession,
)
from branespace.app.services.agent_runs.sequential.live_cancellation import (
    _create_sequential_agent_live_cancellation_control_slot,
)
from branespace.data_layer.sqlite.agent_run_delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.agents.sequential_run_delegations import (
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
)
from branespace.kernel.domain.agents.sequential_session_metadata import (
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from tests.support.agents.sequential_runtime import sequential_runtime_fixture


class SequentialAgentLiveCancellationSystemTests(unittest.TestCase):
    def test_cancellation_before_first_callback_revokes_and_closes_exact_run(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.seal_base_blocks(tuple(request['goal']))\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'must-not-return'}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            slot = _create_sequential_agent_live_cancellation_control_slot()
            callback_entered = threading.Event()
            release_callback = threading.Event()
            cancellation_results: list[SequentialCancellationResult] = []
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
                    control = slot.wait_for_control(timeout_seconds=2)
                    if not callback_entered.wait(timeout=10):
                        raise AssertionError("first callback barrier was not reached")
                    cancellation_results.append(control.cancel(reason_code="operator_cancelled"))
                except BaseException as exc:
                    cancellation_failures.append(exc)
                finally:
                    release_callback.set()

            canceller = threading.Thread(target=cancel)
            canceller.start()
            with patch.object(
                SequentialAgentWorkerHostSession,
                "seal_base_blocks",
                blocked_seal,
            ):
                result = SequentialAgentRunCoordinator(_live_control_slot=slot).execute(
                    arranged.custody
                )
            canceller.join(timeout=10)

            self.assertFalse(canceller.is_alive())
            self.assertEqual(cancellation_failures, [])
            self.assertEqual(len(cancellation_results), 1)
            self.assertEqual(cancellation_results[0].state, "revoked")
            self.assertEqual(
                (result.state, result.reason_code), ("cancelled", "operator_cancelled")
            )
            self._assert_cancelled_aggregate(
                arranged.app_home,
                job_id=result.job_id,
                run_id=result.run_id,
                expected_move_states=(),
            )

    def test_cancellation_during_model_effect_finishes_effect_then_cancels(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    result = context.invoke_bound_model_inference(layout=base, generation={})\n"
            "    return {'schema_version': 1, 'output': list(result['output'])}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            slot = _create_sequential_agent_live_cancellation_control_slot()
            effect_entered = threading.Event()
            release_effect = threading.Event()
            cancellation_results: list[SequentialCancellationResult] = []
            cancellation_failures: list[BaseException] = []
            exact_invoke = model_facts._invoke_typed_model_inference_provider

            def blocked_invoke(*args, **kwargs):
                effect_entered.set()
                release_effect.wait(timeout=10)
                return exact_invoke(*args, **kwargs)

            def cancel() -> None:
                try:
                    control = slot.wait_for_control(timeout_seconds=2)
                    if not effect_entered.wait(timeout=10):
                        raise AssertionError("model effect barrier was not reached")
                    cancellation_results.append(control.cancel(reason_code="operator_cancelled"))
                except BaseException as exc:
                    cancellation_failures.append(exc)
                finally:
                    release_effect.set()

            canceller = threading.Thread(target=cancel)
            canceller.start()
            with patch.object(
                model_facts,
                "_invoke_typed_model_inference_provider",
                blocked_invoke,
            ):
                result = SequentialAgentRunCoordinator(_live_control_slot=slot).execute(
                    arranged.custody
                )
            canceller.join(timeout=10)

            self.assertFalse(canceller.is_alive())
            self.assertEqual(cancellation_failures, [])
            self.assertEqual(len(cancellation_results), 1)
            self.assertEqual(cancellation_results[0].state, "revoked")
            self.assertEqual(
                (result.state, result.reason_code), ("cancelled", "operator_cancelled")
            )
            self.assertEqual(
                arranged.model_call_log.read_text(encoding="utf-8").splitlines(),
                ["model.infer called"],
            )
            self._assert_cancelled_aggregate(
                arranged.app_home,
                job_id=result.job_id,
                run_id=result.run_id,
                expected_move_states=(MoveState.COMPLETED,),
            )

    def _assert_cancelled_aggregate(
        self,
        app_home: Path,
        *,
        job_id: str,
        run_id: str,
        expected_move_states: tuple[MoveState, ...],
    ) -> None:
        with closing(connect_existing_database(database_path(app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            job = runtime.get_job(job_id)
            run = runtime.get_run(run_id)
            moves = runtime.list_moves_for_run(run_id)
        self.assertIsNotNone(job)
        self.assertIsNotNone(run)
        assert job is not None and run is not None
        metadata = validate_sequential_agent_run_job_metadata(job.payload)
        with closing(connect_existing_database(database_path(app_home))) as connection:
            delegation = SQLiteSequentialRunDelegationStore(connection).get(
                metadata["delegation_id"]
            )
        self.assertIs(job.state, JobState.CANCELLED)
        self.assertIs(run.state, RunState.CANCELLED)
        self.assertEqual(tuple(move.state for move in moves), expected_move_states)
        self.assertIsNotNone(delegation)
        assert delegation is not None
        self.assertIs(delegation.state, SequentialRunDelegationState.CLOSED)
        self.assertIs(
            delegation.terminal_reason,
            SequentialRunDelegationTerminalReason.RUN_CANCELLED,
        )


if __name__ == "__main__":
    unittest.main()
