from __future__ import annotations

import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.agents.runs.sequential.memory.execution.callback_adr121 as memory_adr121
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.sequential.execution.coordinator.coordinator import (
    SequentialAgentRunCoordinator,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
    SequentialCancellationResult,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE,
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation import (
    _create_sequential_agent_live_cancellation_control_slot,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import read_events_by_type
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from tests.support.agents.sequential.runtime import sequential_runtime_fixture
from tests.support.memory.operations.operation_plans import PROVIDER_ONE_PLUGIN_ID

_PRIVATE_INPUT = "bound-memory-private-input-2af35f61"
_RECALLED_CONTEXT = "recalled-context-sentinel-e043b72a"


class SequentialAgentBoundMemoryRuntimeSpineTests(unittest.TestCase):
    def test_empty_recall_model_terminal_and_observe_use_real_coordinator(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    recalled = context.recall_bound_memory()\n"
            "    memory = tuple(item['handle'] for item in recalled['items'])\n"
            "    model = context.invoke_bound_model_inference("
            "layout=base + memory, generation={})\n"
            "    return {'schema_version': 1, 'output': ["
            "{'type': block['type'], 'text': block['text']} "
            "for block in model['output']]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                goal_text=_PRIVATE_INPUT,
                memory_mode="bound",
            ) as arranged,
        ):
            result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(result.state, "succeeded")
            self.assertEqual(
                result.reason_code,
                "provider handler returned a JSON object.",
            )
            self.assertEqual(result.response["move_count"], 2)
            self.assertEqual(
                result.response["output"],
                [{"type": "text", "text": "retain"}],
            )
            self.assertEqual(result.observation.coordination_state, "recorded")
            self.assertEqual(result.observation.observation_lane_state, "succeeded")
            self._assert_moves(
                arranged.app_home,
                result.run_id,
                (SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE, SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE),
            )
            self._assert_memory_facts(
                arranged.app_home,
                (MEMORY_RECALL_CAPABILITY_NAME, MEMORY_OBSERVE_CAPABILITY_NAME),
            )
            self.assertEqual(
                arranged.memory_call_logs[0].read_text(encoding="utf-8").splitlines(),
                [
                    "recall provider call sentinel",
                    "observe provider call sentinel",
                ],
            )
            self.assertFalse(arranged.memory_call_logs[1].exists())
            self._assert_database_family_absent(arranged.app_home, _PRIVATE_INPUT)

    def test_one_model_move_retires_unused_recall_then_observes(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    max_moves = 1\n"
            "    result = None\n"
            "    for _ in range(max_moves):\n"
            "        result = context.invoke_bound_model_inference("
            "layout=base, generation={})\n"
            "    return {'schema_version': 1, 'output': ["
            "{'type': block['type'], 'text': block['text']} "
            "for block in result['output']]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                goal_text=_PRIVATE_INPUT,
                memory_mode="bound",
            ) as arranged,
        ):
            result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(result.state, "succeeded")
            self.assertEqual(
                result.reason_code,
                "provider handler returned a JSON object.",
            )
            self.assertEqual(result.response["move_count"], 1)
            self.assertEqual(result.observation.coordination_state, "recorded")
            self.assertEqual(result.observation.observation_lane_state, "succeeded")
            self._assert_moves(
                arranged.app_home,
                result.run_id,
                (SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,),
            )
            self._assert_memory_facts(
                arranged.app_home,
                (MEMORY_OBSERVE_CAPABILITY_NAME,),
            )
            self.assertEqual(
                arranged.memory_call_logs[0].read_text(encoding="utf-8").splitlines(),
                ["observe provider call sentinel"],
            )
            self.assertFalse(arranged.memory_call_logs[1].exists())
            self._assert_database_family_absent(arranged.app_home, _PRIVATE_INPUT)

    def test_contributed_recall_flows_into_model_layout_then_observe(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    recalled = context.recall_bound_memory()\n"
            "    memory = tuple(item['handle'] for item in recalled['items'])\n"
            "    model = context.invoke_bound_model_inference("
            "layout=base + memory, generation={})\n"
            "    return {'schema_version': 1, 'output': ["
            "{'type': block['type'], 'text': block['text']} "
            "for block in model['output']]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                goal_text=_PRIVATE_INPUT,
                memory_mode="bound",
                memory_recall_items=(_RECALLED_CONTEXT,),
                model_echo_last_input=True,
            ) as arranged,
        ):
            result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(result.state, "succeeded")
            self.assertEqual(
                result.response["output"],
                [{"type": "text", "text": _RECALLED_CONTEXT}],
            )
            self.assertEqual(result.observation.coordination_state, "recorded")
            self.assertEqual(result.observation.observation_lane_state, "succeeded")
            self._assert_moves(
                arranged.app_home,
                result.run_id,
                (SEQUENTIAL_MEMORY_RECALL_MOVE_TYPE, SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE),
            )
            self._assert_memory_facts(
                arranged.app_home,
                (MEMORY_RECALL_CAPABILITY_NAME, MEMORY_OBSERVE_CAPABILITY_NAME),
            )
            self.assertEqual(
                arranged.memory_call_logs[0].read_text(encoding="utf-8").splitlines(),
                [
                    "recall provider call sentinel",
                    "observe provider call sentinel",
                ],
            )
            self.assertEqual(
                arranged.model_call_log.read_text(encoding="utf-8").splitlines(),
                ["model.infer called"],
            )
            provider_source = (
                arranged.source_root / "memory_plan_provider_1" / "runtime.py"
            ).read_text(encoding="utf-8")
            self.assertNotIn(_RECALLED_CONTEXT, provider_source)
            self.assertEqual(
                (arranged.source_root.parent / "memory-query-embedding-calls.log")
                .read_text(encoding="utf-8")
                .splitlines(),
                ["called"],
            )
            self._assert_selected_memory_items(
                arranged.app_home,
                (_RECALLED_CONTEXT,),
            )
            self._assert_database_family_absent(arranged.app_home, _PRIVATE_INPUT)

    def test_cancellation_during_recall_finishes_effect_then_observes_cancelled_run(
        self,
    ) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    recalled = context.recall_bound_memory()\n"
            "    memory = tuple(item['handle'] for item in recalled['items'])\n"
            "    model = context.invoke_bound_model_inference("
            "layout=base + memory, generation={})\n"
            "    return {'schema_version': 1, 'output': list(model['output'])}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                goal_text=_PRIVATE_INPUT,
                memory_mode="bound",
            ) as arranged,
        ):
            slot = _create_sequential_agent_live_cancellation_control_slot()
            effect_entered = threading.Event()
            release_effect = threading.Event()
            cancellation_results: list[SequentialCancellationResult] = []
            cancellation_failures: list[BaseException] = []
            exact_invoke = memory_adr121._invoke_memory_recall_profile_participant

            def blocked_invoke(*args, **kwargs):
                effect_entered.set()
                release_effect.wait(timeout=10)
                return exact_invoke(*args, **kwargs)

            def cancel() -> None:
                try:
                    control = slot.wait_for_control(timeout_seconds=2)
                    if not effect_entered.wait(timeout=10):
                        raise AssertionError("Memory Recall effect barrier was not reached")
                    cancellation_results.append(control.cancel(reason_code="operator_cancelled"))
                except BaseException as error:
                    cancellation_failures.append(error)
                finally:
                    release_effect.set()

            canceller = threading.Thread(target=cancel)
            canceller.start()
            with patch.object(
                memory_adr121,
                "_invoke_memory_recall_profile_participant",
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
                (result.state, result.reason_code),
                ("cancelled", "operator_cancelled"),
            )
            self.assertEqual(result.observation.coordination_state, "recorded")
            self.assertEqual(result.observation.observation_lane_state, "succeeded")
            self.assertFalse(arranged.model_call_log.exists())
            self.assertEqual(
                arranged.memory_call_logs[0].read_text(encoding="utf-8").splitlines(),
                [
                    "recall provider call sentinel",
                    "observe provider call sentinel",
                ],
            )
            self._assert_cancelled_aggregate(
                arranged.app_home,
                job_id=result.job_id,
                run_id=result.run_id,
                expected_move_states=(MoveState.COMPLETED,),
            )
            self._assert_database_family_absent(arranged.app_home, _PRIVATE_INPUT)

    def _assert_moves(
        self,
        app_home: Path,
        run_id: str,
        move_types: tuple[str, ...],
    ) -> None:
        with closing(connect_existing_database(database_path(app_home))) as connection:
            moves = SQLiteRuntimeStore(connection).list_moves_for_run(run_id)
        self.assertEqual(tuple(move.move_type for move in moves), move_types)
        self.assertEqual(
            tuple(move.state for move in moves),
            (MoveState.COMPLETED,) * len(move_types),
        )

    def _assert_memory_facts(
        self,
        app_home: Path,
        capabilities: tuple[str, ...],
    ) -> None:
        events = read_events_by_type(
            database_path(app_home),
            event_types=(
                MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
            ),
        )
        intents = tuple(
            event
            for event in events
            if event.event_type == MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE
        )
        outcomes = tuple(
            event
            for event in events
            if event.event_type == MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE
        )
        self.assertEqual(tuple(event.payload["capability_name"] for event in intents), capabilities)
        self.assertEqual(
            tuple(event.payload["capability_name"] for event in outcomes), capabilities
        )
        self.assertTrue(all(event.payload["payload_persisted"] is False for event in events))
        self.assertTrue(all(event.payload["response_data_persisted"] is False for event in events))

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

    def _assert_database_family_absent(self, app_home: Path, text: str) -> None:
        needle = text.encode()
        path = database_path(app_home)
        for candidate in path.parent.glob(path.name + "*"):
            self.assertNotIn(
                needle,
                candidate.read_bytes(),
                msg=f"private text persisted in {candidate.name}",
            )

    def _assert_selected_memory_items(
        self,
        app_home: Path,
        expected: tuple[str, ...],
    ) -> None:
        self.assertFalse((app_home / "data" / "plugins").exists())
        provider = select_core_storage(app_home).conversation_storage()
        with provider.session(readonly=True) as session, session.read_snapshot():
            actual = tuple(
                sorted(
                    item.proposition
                    for item in session.memory_corpus.query_items(plugin_id=PROVIDER_ONE_PLUGIN_ID)
                )
            )
        self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
