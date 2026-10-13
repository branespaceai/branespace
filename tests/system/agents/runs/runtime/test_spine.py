from __future__ import annotations

import base64
import hashlib
import json
import tempfile
import unittest
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import patch

import branespace.app.runtime.agent_worker.session as worker_module
import tests.support.memory.operations.operation_plan_dependencies as dependency_fixtures
import tests.support.memory.operations.operation_plans as memory_provider_fixtures
from branespace.app.runtime.agent_worker.semantic_protocol import (
    _AgentRunSequentialWorkerOperationResult,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.coordinator import (
    SequentialAgentRunCoordinator,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspector,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback_contracts import (
    SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE,
)
from branespace.app.services.agents.sessions.contracts.dtos import (
    AgentSessionTurnSelectionView,
    AgentSessionTurnView,
)
from branespace.app.services.agents.sessions.projections.provider_failures import (
    read_agent_session_turn_provider_failure_code,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE,
    SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE,
    SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AgentRunSequentialContractValidationError,
    AgentRunSequentialWorkerSettings,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.support.agents.sequential.runtime import (
    AGENT_PLUGIN_ID,
    sequential_runtime_fixture,
)
from tests.support.agents.storage_inspection.runs import (
    SQLiteSequentialInspectionSnapshotReader,
)
from tests.support.substrate.home import sqlite_storage_provider

_PRIVATE_INPUT = "sequential-private-input-c626bb07"
_PRIVATE_FAILURE = "sequential-private-failure-0361fbc5"
_PRIVATE_REQUEST = "sequential-private-request-5c99ec01"
_PRIVATE_TRANSCRIPT = "sequential-private-transcript-40e6aa9a"
_PRIVATE_MODEL_INPUT = "sequential-private-model-input-d156a48d"
_PRIVATE_MODEL_OUTPUT = "sequential-private-model-output-52240977"
_PRIVATE_PROVIDER_RESULT = "sequential-private-provider-result-704b1bb2"
_PRIVATE_HANDLE_TEXT = "sequential-private-handle-text-c5108f70"
_PRIVATE_PLUGIN_SETTINGS = "sequential-private-plugin-settings-c4c5de02"
_PRIVATE_CHALLENGE_TOKEN = "sequential-private-challenge-token-24abc82c"
_PRIVATE_PROVIDER_EXCEPTION = "sequential-private-provider-exception-4ea5e349"
_PRIVATE_MEMORY_TEXT = "sequential-private-memory-text-638c4e63"
_PRIVATE_MEMORY_SCORE = "sequential-private-memory-score-d9d1b27e"
_PRIVATE_MEMORY_VECTOR = "sequential-private-memory-vector-7dd0f5c9"
_PRIVATE_MEMORY_ITEM_ID = "sequential-private-memory-item-id-b4dfb889"
_PRIVATE_RECIPE_HANDLER = "private_recipe_handler_0e0f8e36"
_OPAQUE_HANDLE_REPR = "<opaque agent content handle>"
_PRIVATE_CONTENT_SENTINELS = (
    _PRIVATE_REQUEST,
    _PRIVATE_TRANSCRIPT,
    _PRIVATE_MODEL_INPUT,
    _PRIVATE_MODEL_OUTPUT,
    _PRIVATE_PROVIDER_RESULT,
    _PRIVATE_HANDLE_TEXT,
    _PRIVATE_PLUGIN_SETTINGS,
    _PRIVATE_CHALLENGE_TOKEN,
    _PRIVATE_PROVIDER_EXCEPTION,
    _PRIVATE_MEMORY_TEXT,
    _PRIVATE_MEMORY_SCORE,
    _PRIVATE_MEMORY_VECTOR,
    _PRIVATE_MEMORY_ITEM_ID,
    _PRIVATE_RECIPE_HANDLER,
    _OPAQUE_HANDLE_REPR,
)


class SequentialAgentRuntimeSpineTests(unittest.TestCase):
    def test_zero_callback_real_worker_completes_without_persisting_transient_content(
        self,
    ) -> None:
        source = (
            "def handle(request, context):\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                goal_text=_PRIVATE_INPUT,
            ) as arranged,
        ):
            result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(result.state, "succeeded")
            self.assertEqual(result.response["move_count"], 0)
            self.assertEqual(
                result.response["output"],
                [{"type": "text", "text": _PRIVATE_INPUT}],
            )
            self.assertEqual(result.observation.coordination_state, "disabled")
            self.assertTrue(arranged.worker.is_closed)
            with self.assertRaisesRegex(RuntimeError, "already claimed"):
                SequentialAgentRunCoordinator().execute(arranged.custody)
            self._assert_runtime_terminal(
                arranged.app_home,
                job_id=result.job_id,
                run_id=result.run_id,
                job_state=JobState.COMPLETED,
                run_state=RunState.COMPLETED,
                move_states=(),
            )
            self._assert_app_home_absent(arranged.app_home, _PRIVATE_INPUT)

    def test_repeated_model_callbacks_are_jit_moves_in_exact_sequence(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    first = context.invoke_bound_model_inference("
            "layout=base, generation={})\n"
            "    transient = context.seal_transient_blocks(tuple(first['output']))\n"
            "    second = context.invoke_bound_model_inference("
            "layout=base + transient, generation={'max_output_tokens': 8})\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': block['type'], 'text': block['text']} "
            "for block in second['output']]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(result.state, "succeeded")
            self.assertEqual(result.response["move_count"], 2)
            self.assertEqual(
                result.response["output"],
                [{"type": "text", "text": "retain"}],
            )
            self.assertEqual(
                arranged.model_call_log.read_text(encoding="utf-8").splitlines(),
                ["model.infer called", "model.infer called"],
            )
            self._assert_runtime_terminal(
                arranged.app_home,
                job_id=result.job_id,
                run_id=result.run_id,
                job_state=JobState.COMPLETED,
                run_state=RunState.COMPLETED,
                move_states=(MoveState.COMPLETED, MoveState.COMPLETED),
            )
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                moves = SQLiteRuntimeStore(connection).list_moves_for_run(result.run_id)
            self.assertEqual([move.sequence for move in moves], [1, 2])
            self.assertEqual(
                [move.move_type for move in moves],
                [
                    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
                    SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
                ],
            )

    def test_contextual_provider_request_rejection_is_a_known_failed_lifecycle(
        self,
    ) -> None:
        artifact_bytes = b"int main(void) { return 0; }\n"
        artifact = {
            "type": "artifact",
            "artifact_id": "11111111-1111-4111-8111-111111111111",
            "artifact_version_id": "22222222-2222-4222-8222-222222222222",
            "content_object_id": hashlib.sha256(artifact_bytes).hexdigest(),
            "display_name": "hello_world.c",
            "media_type": "text/x-c",
            "size_bytes": len(artifact_bytes),
            "encoding": "base64",
            "data": base64.b64encode(artifact_bytes).decode("ascii"),
        }
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    context.invoke_bound_model_inference(layout=base, generation={})\n"
            "    raise RuntimeError('typed rejection must stop the worker')\n"
        )

        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                artifact_inputs=(artifact,),
                model_request_rejected=True,
            ) as arranged,
        ):
            result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(
                (result.state, result.reason_code),
                ("failed", "model_inference_failed"),
            )
            self.assertIsNone(result.response)
            self.assertEqual(
                arranged.model_call_log.read_text(encoding="utf-8").splitlines(),
                ["model.infer called"],
            )
            self._assert_runtime_terminal(
                arranged.app_home,
                job_id=result.job_id,
                run_id=result.run_id,
                job_state=JobState.FAILED,
                run_state=RunState.FAILED,
                move_states=(MoveState.FAILED,),
            )
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                facts = SQLiteEventStore(connection).list_events_by_type(
                    event_types=(
                        MODEL_INVOCATION_FAILED_EVENT_TYPE,
                        CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                    )
                )
            model_terminal = next(
                event for event in facts if event.event_type == MODEL_INVOCATION_FAILED_EVENT_TYPE
            )
            model_trace = next(
                event
                for event in facts
                if event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
                and event.payload["capability_name"] == "model.infer"
            )
            self.assertEqual(
                model_terminal.payload["request_schema_id"],
                "model.infer.request.contextual.v1",
            )
            self.assertEqual(
                model_terminal.payload["provider_error_reason"],
                "request_rejected",
            )
            self.assertEqual(
                model_trace.payload["provider_error_reason"],
                "request_rejected",
            )
            inspection = SequentialAgentRunInspector(
                SQLiteSequentialInspectionSnapshotReader(app_home=arranged.app_home)
            ).inspect(job_id=result.job_id)
            self.assertIsNotNone(
                inspection.record,
                (inspection.classification, inspection.reason_code),
            )
            assert inspection.record is not None
            with (
                sqlite_storage_provider(arranged.app_home).session(readonly=True) as storage,
                storage.read_snapshot(),
            ):
                self.assertEqual(
                    read_agent_session_turn_provider_failure_code(
                        storage_session=storage,
                        turn=AgentSessionTurnView(
                            turn_id="33333333-3333-4333-8333-333333333333",
                            session_id="44444444-4444-4444-8444-444444444444",
                            state="failed",
                            revision=3,
                            selection=AgentSessionTurnSelectionView(
                                preset_id="preset_" + ("a" * 32),
                                preset_revision="rev_" + ("b" * 32),
                                preset_display_name="Contextual fixture",
                                agent_provider_id=arranged.binding.payload["agent_provider_id"],
                                agent_provider_plugin_id=arranged.binding.payload[
                                    "agent_provider_plugin_id"
                                ],
                                model_provider_id=arranged.binding.payload["model_provider_id"],
                                model_provider_plugin_id=arranged.binding.payload[
                                    "model_provider_plugin_id"
                                ],
                                model_id=arranged.binding.payload["model_id"],
                            ),
                            submitted_message_id=("55555555-5555-4555-8555-555555555555"),
                            submitted_text_blocks=("goal",),
                            submitted_content_error=None,
                            attachments=(),
                            attachment_egress_confirmed=True,
                            output_message_id=None,
                            output_text_blocks=(),
                            output_content_error=None,
                            output_artifacts=(),
                            output_artifacts_error=None,
                            agent_run_invocation_id=inspection.record["invocation_id"],
                            job_id=result.job_id,
                            run_id=result.run_id,
                            move_id=None,
                            reason_code="model_inference_failed",
                            reason="The sequential Agent Run did not complete this turn.",
                            accepted_event_sequence=1,
                            latest_event_sequence=1,
                            created_at="2026-09-05T10:00:00.000Z",
                            updated_at="2026-09-05T10:00:00.000Z",
                            started_at="2026-09-05T10:00:00.000Z",
                            terminal_at="2026-09-05T10:00:00.000Z",
                        ),
                    ),
                    "request_rejected",
                )

    def test_private_content_is_absent_from_core_sqlite_inspection_and_logs(self) -> None:
        with self.assertRaises(AgentRunSequentialContractValidationError):
            AgentRunSequentialWorkerSettings(
                {
                    "schema_id": "agent.run.sequential.worker_settings.v1",
                    "schema_version": 1,
                    "plugin_id": AGENT_PLUGIN_ID,
                    "plugin_version": "0.1.0",
                    "manifest_digest": "sha256:" + ("a" * 64),
                    "revision": None,
                    "settings": {"private": _PRIVATE_PLUGIN_SETTINGS},
                }
            )

        expected_model_input = (
            _PRIVATE_REQUEST,
            _PRIVATE_TRANSCRIPT,
            _PRIVATE_MODEL_INPUT,
            _PRIVATE_HANDLE_TEXT,
        )
        exact_model_runtime_source = dependency_fixtures._model_runtime_source
        exact_memory_runtime_source = memory_provider_fixtures._runtime_source

        def sentinel_model_runtime_source(
            model_call_log: Path,
            *,
            behavior: str = "fixed",
            fixed_output_text: str | None = None,
            **runtime_options,
        ) -> str:
            source = exact_model_runtime_source(
                model_call_log,
                behavior=behavior,
                **runtime_options,
                fixed_output_text=(
                    _PRIVATE_MODEL_OUTPUT if fixed_output_text is None else fixed_output_text
                ),
            )
            handler_marker = "def handle_model_infer(request):\n"
            if source.count(handler_marker) != 1:
                raise AssertionError("model provider fixture handler changed")
            source = source.replace(
                handler_marker,
                handler_marker
                + "    if tuple(block['text'] for block in request.payload['input']) "
                + f"!= {expected_model_input!r}:\n"
                + "        raise AssertionError('model provider input mismatch')\n",
                1,
            )
            return source

        def sentinel_memory_runtime_source(
            *, provider_number: int, log_path: Path, recall_items: tuple[str, ...] = ()
        ) -> str:
            source = exact_memory_runtime_source(
                provider_number=provider_number,
                log_path=log_path,
                recall_items=recall_items,
            )
            if provider_number != 1:
                return source
            observe_marker = "async def handle_observe(request, context):\n"
            recall_marker = "async def handle_recall(request, context):\n"
            if source.count(observe_marker) != 1 or source.count(recall_marker) != 1:
                raise AssertionError("Memory provider fixture handlers changed")
            source = source.replace(
                observe_marker,
                observe_marker
                + "    if tuple(block['text'] for block in request.payload['input']) "
                + f"!= ({_PRIVATE_REQUEST!r},):\n"
                + "        raise AssertionError('Memory Observe input mismatch')\n",
                1,
            )
            source = source.replace(
                recall_marker,
                recall_marker
                + "    if tuple(block['text'] for block in request.payload['input']) "
                + f"!= ({_PRIVATE_REQUEST!r},):\n"
                + "        raise AssertionError('Memory Recall input mismatch')\n"
                + "    private_record = {\n"
                + f"        'item_id': {_PRIVATE_MEMORY_ITEM_ID!r},\n"
                + f"        'text': {_PRIVATE_MEMORY_TEXT!r},\n"
                + "        'score': {"
                + f"'marker': {_PRIVATE_MEMORY_SCORE!r}, 'value': 0.875"
                + "},\n"
                + "        'vector': {"
                + f"'marker': {_PRIVATE_MEMORY_VECTOR!r}, 'values': (0.125, -0.25)"
                + "},\n"
                + "    }\n"
                + "    if (private_record['item_id'], private_record['score']['value'], "
                + "private_record['vector']['values']) != "
                + f"({_PRIVATE_MEMORY_ITEM_ID!r}, 0.875, (0.125, -0.25)):\n"
                + "        raise AssertionError('private Memory record mismatch')\n",
                1,
            )
            response_marker = '"items": [{"text": str(row[0])} for row in rows],'
            if source.count(response_marker) != 1:
                raise AssertionError("Memory provider fixture response changed")
            return source.replace(
                response_marker,
                '"items": [{"text": private_record["text"]} for row in rows '
                'if str(row[0]) == private_record["text"]],',
                1,
            )

        success_source = f"""def {_PRIVATE_RECIPE_HANDLER}(request, context):
    base = context.seal_base_blocks(tuple(request["goal"]))
    transcript = context.seal_transient_blocks((
        {{"type": "text", "text": {_PRIVATE_TRANSCRIPT!r}}},
    ))
    model_input = context.seal_transient_blocks((
        {{"type": "text", "text": {_PRIVATE_MODEL_INPUT!r}}},
    ))
    handle_carried = context.seal_transient_blocks((
        {{"type": "text", "text": {_PRIVATE_HANDLE_TEXT!r}}},
    ))
    layout = base + transcript + model_input + handle_carried
    if any(repr(handle) != {_OPAQUE_HANDLE_REPR!r} for handle in layout):
        raise RuntimeError("opaque handle invariant failed")
    model_result = context.invoke_bound_model_inference(layout=layout, generation={{}})
    if tuple(block["text"] for block in model_result["output"]) != ({_PRIVATE_MODEL_OUTPUT!r},):
        raise RuntimeError("model output mismatch")
    return {{
        "schema_version": 1,
        "output": [{{"type": "text", "text": {_PRIVATE_PROVIDER_RESULT!r}}}],
    }}
"""
        failure_source = f"""def {_PRIVATE_RECIPE_HANDLER}(request, context):
    if request["goal"][0]["text"] != {_PRIVATE_REQUEST!r}:
        raise RuntimeError("request mismatch")
    raise RuntimeError({_PRIVATE_PROVIDER_EXCEPTION!r})
"""
        bound_memory_source = f"""def {_PRIVATE_RECIPE_HANDLER}(request, context):
    base = context.seal_base_blocks(tuple(request["goal"]))
    recalled = context.recall_bound_memory()
    if recalled["state"] != "contributed" or len(recalled["items"]) != 1:
        raise RuntimeError("Memory Recall result mismatch")
    item = recalled["items"][0]
    if (
        set(item) != {{"item_ordinal", "text", "handle"}}
        or item["item_ordinal"] != 0
        or item["text"] != {_PRIVATE_MEMORY_TEXT!r}
        or repr(item["handle"]) != {_OPAQUE_HANDLE_REPR!r}
    ):
        raise RuntimeError("Memory item disclosure mismatch")
    transcript = context.seal_transient_blocks((
        {{"type": "text", "text": {_PRIVATE_TRANSCRIPT!r}}},
    ))
    model_input = context.seal_transient_blocks((
        {{"type": "text", "text": {_PRIVATE_MODEL_INPUT!r}}},
    ))
    handle_carried = context.seal_transient_blocks((
        {{"type": "text", "text": {_PRIVATE_HANDLE_TEXT!r}}},
    ))
    layout = base + (item["handle"],) + transcript + model_input + handle_carried
    model_result = context.invoke_bound_model_inference(layout=layout, generation={{}})
    if tuple(block["text"] for block in model_result["output"]) != ({_PRIVATE_MODEL_OUTPUT!r},):
        raise RuntimeError("model output mismatch")
    return {{
        "schema_version": 1,
        "output": [{{"type": "text", "text": {_PRIVATE_PROVIDER_RESULT!r}}}],
    }}
"""

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with (
                patch.object(
                    dependency_fixtures,
                    "_model_runtime_source",
                    sentinel_model_runtime_source,
                ),
                sequential_runtime_fixture(
                    root / "success",
                    handler_source=success_source,
                    goal_text=_PRIVATE_REQUEST,
                    handler_name=_PRIVATE_RECIPE_HANDLER,
                    consumed_challenge_token=_PRIVATE_CHALLENGE_TOKEN,
                ) as arranged,
            ):
                worker_pid = arranged.worker.exact_pid
                self.assertEqual(arranged.worker_recipe.handler_name, _PRIVATE_RECIPE_HANDLER)
                self.assertEqual(
                    arranged.consumed_challenge_token,
                    _PRIVATE_CHALLENGE_TOKEN,
                )

                result = SequentialAgentRunCoordinator().execute(arranged.custody)

                self.assertEqual(result.state, "succeeded")
                self.assertEqual(result.response["move_count"], 1)
                self.assertEqual(
                    result.response["output"],
                    [{"type": "text", "text": _PRIVATE_PROVIDER_RESULT}],
                )
                self.assertEqual(
                    arranged.model_call_log.read_text(encoding="utf-8").splitlines(),
                    ["model.infer called"],
                )
                self._assert_core_private_surfaces_absent(
                    arranged.app_home,
                    job_id=result.job_id,
                    expected_classification="completed",
                    sentinels=_PRIVATE_CONTENT_SENTINELS,
                    exact_worker_pid=worker_pid,
                    required_event_types=(
                        SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
                        CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                    ),
                    required_relations=((AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE, 5),),
                )

            with sequential_runtime_fixture(
                root / "failure",
                handler_source=failure_source,
                goal_text=_PRIVATE_REQUEST,
                handler_name=_PRIVATE_RECIPE_HANDLER,
                consumed_challenge_token=_PRIVATE_CHALLENGE_TOKEN,
            ) as arranged:
                worker_pid = arranged.worker.exact_pid
                result = SequentialAgentRunCoordinator().execute(arranged.custody)

                self.assertEqual(
                    (result.state, result.reason_code),
                    ("failed", "worker_failed"),
                )
                self.assertIsNone(result.response)
                self._assert_core_private_surfaces_absent(
                    arranged.app_home,
                    job_id=result.job_id,
                    expected_classification="failed",
                    sentinels=_PRIVATE_CONTENT_SENTINELS,
                    exact_worker_pid=worker_pid,
                    required_event_types=(SEQUENTIAL_FAILURE_CLOSURE_EVENT_TYPE,),
                    required_relations=(),
                )

            expected_model_input = (
                _PRIVATE_REQUEST,
                _PRIVATE_MEMORY_TEXT,
                _PRIVATE_TRANSCRIPT,
                _PRIVATE_MODEL_INPUT,
                _PRIVATE_HANDLE_TEXT,
            )
            with (
                patch.object(
                    dependency_fixtures,
                    "_model_runtime_source",
                    sentinel_model_runtime_source,
                ),
                patch.object(
                    memory_provider_fixtures,
                    "_runtime_source",
                    sentinel_memory_runtime_source,
                ),
                sequential_runtime_fixture(
                    root / "bound-memory",
                    handler_source=bound_memory_source,
                    goal_text=_PRIVATE_REQUEST,
                    memory_mode="bound",
                    memory_recall_items=(_PRIVATE_MEMORY_TEXT,),
                    handler_name=_PRIVATE_RECIPE_HANDLER,
                    consumed_challenge_token=_PRIVATE_CHALLENGE_TOKEN,
                ) as arranged,
            ):
                worker_pid = arranged.worker.exact_pid
                result = SequentialAgentRunCoordinator().execute(arranged.custody)

                self.assertEqual(result.state, "succeeded")
                self.assertEqual(result.response["move_count"], 2)
                self.assertEqual(
                    result.response["output"],
                    [{"type": "text", "text": _PRIVATE_PROVIDER_RESULT}],
                )
                self.assertEqual(
                    (
                        result.observation.coordination_state,
                        result.observation.observation_lane_state,
                    ),
                    ("recorded", "succeeded"),
                )
                self.assertEqual(
                    arranged.model_call_log.read_text(encoding="utf-8").splitlines(),
                    ["model.infer called"],
                )
                self.assertEqual(
                    arranged.memory_call_logs[0].read_text(encoding="utf-8").splitlines(),
                    [
                        "recall provider call sentinel",
                        "observe provider call sentinel",
                    ],
                )
                self.assertFalse(arranged.memory_call_logs[1].exists())
                self._assert_core_private_surfaces_absent(
                    arranged.app_home,
                    job_id=result.job_id,
                    expected_classification="completed",
                    sentinels=_PRIVATE_CONTENT_SENTINELS,
                    exact_worker_pid=worker_pid,
                    required_event_types=(
                        MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                        MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                        SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
                        CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                    ),
                    required_relations=(
                        (SEQUENTIAL_MEMORY_RECALL_RELATION_TYPE, 3),
                        (AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE, 5),
                    ),
                )

            self._assert_log_files_absent(root, _PRIVATE_CONTENT_SENTINELS)

    def test_sanitized_worker_failures_terminalize_without_private_detail(self) -> None:
        cases = (
            (
                "handler",
                f"def handle(request, context):\n    raise RuntimeError({_PRIVATE_FAILURE!r})\n",
                "worker_failed",
            ),
            (
                "result",
                f"def handle(request, context):\n    return {{'private': {_PRIVATE_FAILURE!r}}}\n",
                "agent_result_invalid",
            ),
        )
        for label, source, reason_code in cases:
            with (
                self.subTest(case=label),
                tempfile.TemporaryDirectory() as temporary,
                sequential_runtime_fixture(
                    Path(temporary),
                    handler_source=source,
                ) as arranged,
            ):
                result = SequentialAgentRunCoordinator().execute(arranged.custody)

                self.assertEqual((result.state, result.reason_code), ("failed", reason_code))
                self.assertIsNone(result.response)
                self.assertTrue(arranged.worker.is_closed)
                self._assert_runtime_terminal(
                    arranged.app_home,
                    job_id=result.job_id,
                    run_id=result.run_id,
                    job_state=JobState.FAILED,
                    run_state=RunState.FAILED,
                    move_states=(),
                )
                self._assert_database_family_absent(
                    arranged.app_home,
                    _PRIVATE_FAILURE,
                )

    def test_computer_callback_completes_known_launch_failed_observation(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    observed = context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'must-not-dispatch'], 'cwd': '/tmp'})\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': observed['response']['outcome']}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(result.state, "succeeded")
            self.assertEqual(result.response["move_count"], 1)
            self.assertEqual(
                result.response["output"],
                [{"type": "text", "text": "launch_failed"}],
            )
            self._assert_runtime_terminal(
                arranged.app_home,
                job_id=result.job_id,
                run_id=result.run_id,
                job_state=JobState.COMPLETED,
                run_state=RunState.COMPLETED,
                move_states=(MoveState.COMPLETED,),
            )
            with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
                operation = connection.execute(
                    "SELECT state, provider_outcome FROM agent_run_sequential_computer_operations"
                ).fetchone()
                event_types = tuple(
                    row[0]
                    for row in connection.execute(
                        "SELECT event_type FROM events ORDER BY sequence"
                    ).fetchall()
                )
                relation_types = tuple(
                    row[0]
                    for row in connection.execute(
                        "SELECT relation_type FROM relations ORDER BY created_at, id"
                    ).fetchall()
                )
            self.assertEqual(tuple(operation), ("terminal_recorded", "launch_failed"))
            self.assertIn(SEQUENTIAL_RUN_COMPUTER_INTENT_RECORDED_EVENT_TYPE, event_types)
            self.assertIn(SEQUENTIAL_RUN_COMPUTER_TERMINAL_RECORDED_EVENT_TYPE, event_types)
            self.assertIn(SEQUENTIAL_RUN_COMPUTER_EXECUTION_RELATION_TYPE, relation_types)
            self._assert_database_family_absent(arranged.app_home, "must-not-dispatch")

    def test_full_composition_drift_precedes_the_worker_failure_code(self) -> None:
        source = f"def handle(request, context):\n    raise RuntimeError({_PRIVATE_FAILURE!r})\n"
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            disabled = disable_plugin(
                home=arranged.app_home,
                plugin_id=AGENT_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            self.assertEqual(disabled.state, "disabled")

            result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(
                (result.state, result.reason_code),
                ("failed", "binding_or_authority_changed"),
            )
            self._assert_runtime_terminal(
                arranged.app_home,
                job_id=result.job_id,
                run_id=result.run_id,
                job_state=JobState.FAILED,
                run_state=RunState.FAILED,
                move_states=(),
            )

    def test_worker_protocol_corruption_has_the_fixed_terminal_code(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.seal_base_blocks(tuple(request['goal']))\n"
            "    return {'schema_version': 1, 'output': []}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
            ) as arranged,
        ):
            exact_send = worker_module._send_operation_result

            def send_wrong_ordinal(*args: Any, **kwargs: Any) -> None:
                result = args[3]
                drifted = _AgentRunSequentialWorkerOperationResult(
                    operation=result.operation,
                    operation_ordinal=result.operation_ordinal + 1,
                    state=result.state,
                    result=result.result,
                )
                exact_send(*args[:3], drifted, **kwargs)

            with patch.object(
                worker_module,
                "_send_operation_result",
                send_wrong_ordinal,
            ):
                result = SequentialAgentRunCoordinator().execute(arranged.custody)

            self.assertEqual(
                (result.state, result.reason_code),
                ("failed", "worker_protocol_invalid"),
            )
            self._assert_runtime_terminal(
                arranged.app_home,
                job_id=result.job_id,
                run_id=result.run_id,
                job_state=JobState.FAILED,
                run_state=RunState.FAILED,
                move_states=(),
            )

    def _assert_runtime_terminal(
        self,
        app_home: Path,
        *,
        job_id: str,
        run_id: str,
        job_state: JobState,
        run_state: RunState,
        move_states: tuple[MoveState, ...],
    ) -> None:
        with closing(connect_existing_database(database_path(app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            job = runtime.get_job(job_id)
            run = runtime.get_run(run_id)
            moves = runtime.list_moves_for_run(run_id)
        self.assertIsNotNone(job)
        self.assertIsNotNone(run)
        self.assertIs(job.state, job_state)
        self.assertIs(run.state, run_state)
        self.assertEqual(tuple(move.state for move in moves), move_states)

    def _assert_core_private_surfaces_absent(
        self,
        app_home: Path,
        *,
        job_id: str,
        expected_classification: str,
        sentinels: tuple[str, ...],
        exact_worker_pid: int,
        required_event_types: tuple[str, ...],
        required_relations: tuple[tuple[str, int], ...],
    ) -> None:
        inspection = SequentialAgentRunInspector(
            SQLiteSequentialInspectionSnapshotReader(app_home=app_home)
        ).inspect(job_id=job_id)
        self.assertEqual(inspection.classification, expected_classification)
        inspection_payload = to_json_compatible(inspection.to_payload())
        inspection_json = json.dumps(
            inspection_payload,
            sort_keys=True,
            separators=(",", ":"),
        )

        path = database_path(app_home)
        with closing(connect_existing_database(path)) as connection:
            database_dump = "\n".join(connection.iterdump())
            event_types = tuple(
                row[0]
                for row in connection.execute(
                    "SELECT event_type FROM events ORDER BY sequence"
                ).fetchall()
            )
            relation_rows = tuple(
                connection.execute(
                    "SELECT id, relation_type FROM relations ORDER BY created_at, id"
                ).fetchall()
            )
            table_names = tuple(
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                ).fetchall()
            )
            all_rows: dict[str, tuple[tuple[Any, ...], ...]] = {}
            for table_name in table_names:
                if type(table_name) is not str or not table_name.replace("_", "").isalnum():
                    raise AssertionError("Core SQLite table name is unsafe")
                rows = connection.execute(f'SELECT * FROM "{table_name}"').fetchall()
                all_rows[table_name] = tuple(tuple(row) for row in rows)

            for event_type in required_event_types:
                self.assertIn(event_type, event_types)
            for required_relation_type, expected_participant_count in required_relations:
                relation_ids = tuple(
                    row[0] for row in relation_rows if row[1] == required_relation_type
                )
                self.assertEqual(len(relation_ids), 1)
                participant_count = connection.execute(
                    "SELECT COUNT(*) FROM relation_participants WHERE relation_id = ?",
                    (relation_ids[0],),
                ).fetchone()[0]
                self.assertEqual(participant_count, expected_participant_count)

        for sentinel in sentinels:
            self.assertNotIn(sentinel, database_dump, msg="private text entered Core SQLite")
            self.assertNotIn(
                sentinel,
                inspection_json,
                msg="private text entered sequential inspection",
            )
            needle = sentinel.encode()
            for candidate in path.parent.glob(path.name + "*"):
                self.assertNotIn(
                    needle,
                    candidate.read_bytes(),
                    msg=f"private text persisted in {candidate.name}",
                )
        self.assertFalse(
            _contains_exact_scalar(all_rows, exact_worker_pid),
            msg="worker PID entered Core SQLite rows",
        )
        self.assertFalse(
            _contains_exact_scalar(inspection_payload, exact_worker_pid),
            msg="worker PID entered sequential inspection",
        )

    def _assert_log_files_absent(self, root: Path, sentinels: tuple[str, ...]) -> None:
        logs = tuple(root.rglob("*.log"))
        self.assertTrue(logs)
        for log_path in logs:
            contents = log_path.read_bytes()
            for sentinel in sentinels:
                self.assertNotIn(
                    sentinel.encode(),
                    contents,
                    msg=f"private text entered {log_path.name}",
                )

    def _assert_app_home_absent(self, app_home: Path, text: str) -> None:
        needle = text.encode()
        for path in app_home.rglob("*"):
            if not path.is_file():
                continue
            try:
                contents = path.read_bytes()
            except OSError:
                continue
            self.assertNotIn(needle, contents, msg=f"private text persisted in {path.name}")

    def _assert_database_family_absent(self, app_home: Path, text: str) -> None:
        needle = text.encode()
        path = database_path(app_home)
        for candidate in path.parent.glob(path.name + "*"):
            self.assertNotIn(
                needle,
                candidate.read_bytes(),
                msg=f"private text persisted in {candidate.name}",
            )


def _contains_exact_scalar(value: Any, target: int) -> bool:
    if type(value) is int:
        return value == target
    if isinstance(value, Mapping):
        return any(
            _contains_exact_scalar(key, target) or _contains_exact_scalar(item, target)
            for key, item in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(_contains_exact_scalar(item, target) for item in value)
    return False
