from __future__ import annotations

import pickle
import sys
import threading
import time
import unittest
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

import branespace.app.runtime.agent_worker.session as worker_module
from branespace.app.runtime.agent_worker.semantic_protocol import (
    _OPERATION_REQUEST_KIND,
    AgentRunSequentialWorkerSemanticInput,
    _AgentRunSequentialWorkerOperationRequest,
    _AgentRunSequentialWorkerOperationResult,
)
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerAgentResultInvalidError,
    AgentRunSequentialWorkerCallbackFailedError,
    AgentRunSequentialWorkerHandlerFailedError,
    AgentRunSequentialWorkerLaunchFailedError,
    AgentRunSequentialWorkerProtocolInvalidError,
    AgentRunSequentialWorkerUnavailableError,
    launch_agent_run_sequential_worker,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.support.agents.sequential.worker import stage_sequential_worker_recipe
from tests.support.computer.resources.descriptors import _descriptor

RUN_ID = "00000000-0000-4000-8000-000000000021"
SESSION_ID = "00000000-0000-4000-8000-000000000022"
BINDING_DIGEST = "sha256:" + "3" * 64


class SequentialAgentWorkerProtocolTests(unittest.TestCase):
    def test_zero_callback_handler_returns_one_validated_final_then_closes_and_reaps(
        self,
    ) -> None:
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary),
                {
                    "sequential.py": (
                        "def handle(request, context):\n"
                        "    return {'schema_version': 1, 'output': "
                        "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
                    )
                },
            )
            before = set(sys.modules)
            host = RecordingHostCallbacks()
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)

            result = session.execute(
                semantic_input=_semantic_input(),
                host_callbacks=host,
            )

            self.assertEqual(result.text_outputs, ("goal",))
            self.assertEqual(host.operations, [])
            self.assertNotIn("sequential", set(sys.modules) - before)
            self.assertFalse(session.is_ready)
            self.assertIsNone(session.clean_termination_evidence)
            self.assertIsNone(session.termination_evidence)
            session.close()
            session.close()
            self.assertTrue(session.is_closed)
            self.assertEqual(object.__getattribute__(session, "_process").returncode, 0)
            evidence = session.clean_termination_evidence
            self.assertIsNotNone(evidence)
            assert evidence is not None
            self.assertEqual(evidence.exact_pid, session.exact_pid)
            self.assertEqual(evidence.worker_generation_id, session.worker_generation_id)
            self.assertEqual(evidence.run_id, RUN_ID)
            self.assertEqual(evidence.session_id, SESSION_ID)
            self.assertEqual(evidence.exit_code, 0)
            termination = session.termination_evidence
            self.assertIsNotNone(termination)
            assert termination is not None
            self.assertEqual(termination.exact_pid, session.exact_pid)
            self.assertEqual(termination.run_id, RUN_ID)
            self.assertEqual(termination.session_id, SESSION_ID)
            self.assertEqual(termination.exit_status, 0)
            self.assertTrue(termination.normal_exit)
            self.assertFalse(termination.forced_termination)
            self.assertIs(
                worker_module._require_agent_run_sequential_worker_termination_evidence(
                    session,
                    termination,
                ),
                termination,
            )
            self.assertIs(
                worker_module._require_agent_run_sequential_worker_clean_termination_evidence(
                    session,
                    evidence,
                ),
                evidence,
            )
            with self.assertRaises(TypeError):
                pickle.dumps(termination)

    def test_repeated_sealing_and_model_callbacks_are_exactly_ordered(self) -> None:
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
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            host = RecordingHostCallbacks()
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)

            result = session.execute(
                semantic_input=_semantic_input(),
                host_callbacks=host,
            )
            session.close()

            self.assertEqual(result.text_outputs, ("model result 2",))
            self.assertEqual(
                [(name, ordinal) for name, ordinal, _ in host.operations],
                [
                    ("seal_base", 1),
                    ("model_inference", 2),
                    ("seal_transient", 3),
                    ("model_inference", 4),
                ],
            )
            self.assertEqual(
                host.operations[-1][2]["layout"],
                [
                    {"kind": "base", "handle_ordinal": 0},
                    {"kind": "transient", "handle_ordinal": 0},
                ],
            )
            self.assertEqual(host.operations[-1][2]["generation"], {"max_output_tokens": 8})
            self.assertEqual(
                host.delivery_windows,
                [
                    ("seal_base", 1),
                    ("model_inference", 2),
                    ("seal_transient", 3),
                    ("model_inference", 4),
                ],
            )

    def test_transient_activity_callback_absence_or_failure_cannot_change_execution(
        self,
    ) -> None:
        source = (
            "def handle(request, context):\n"
            "    if context.activity_available:\n"
            "        context.emit_activity('status', {'message': 'Working.'})\n"
            "    context.seal_base_blocks(tuple(request['goal']))\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'done'}]}\n"
        )
        cases = (
            ("available", RecordingHostCallbacks(), ["emit_activity", "seal_base"]),
            ("unavailable", UnavailableActivityHostCallbacks(), ["seal_base"]),
            ("failing", FailingActivityHostCallbacks(), ["emit_activity", "seal_base"]),
        )
        for label, host, expected_operations in cases:
            with self.subTest(case=label), TemporaryDirectory() as temporary:
                app_home, recipe = stage_sequential_worker_recipe(
                    Path(temporary), {"sequential.py": source}
                )
                session = launch_agent_run_sequential_worker(
                    app_home=app_home,
                    recipe=recipe,
                )

                result = session.execute(
                    semantic_input=_semantic_input(),
                    host_callbacks=host,
                )
                session.close()

                self.assertEqual(result.text_outputs, ("done",))
                self.assertEqual(
                    [name for name, _ordinal, _payload in host.operations],
                    expected_operations,
                )
                self.assertEqual(
                    host.delivery_windows,
                    [("emit_activity", 1), ("seal_base", 2)],
                )

    def test_bound_recall_creates_fresh_memory_handles_for_the_model_layout(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    recalled = context.recall_bound_memory()\n"
            "    memory = tuple(item['handle'] for item in recalled['items'])\n"
            "    result = context.invoke_bound_model_inference("
            "layout=memory + base, generation={})\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': block['type'], 'text': block['text']} "
            "for block in result['output']]}\n"
        )
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            host = RecordingHostCallbacks(
                memory_items=("first memory", "second memory"),
            )
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)

            result = session.execute(
                semantic_input=_semantic_input(memory_mode="bound"),
                host_callbacks=host,
            )
            session.close()

            self.assertEqual(result.text_outputs, ("model result 1",))
            self.assertEqual(
                [(name, ordinal) for name, ordinal, _ in host.operations],
                [("seal_base", 1), ("memory_recall", 2), ("model_inference", 3)],
            )
            self.assertEqual(
                host.operations[-1][2]["layout"],
                [
                    {"kind": "memory", "handle_ordinal": 0},
                    {"kind": "memory", "handle_ordinal": 1},
                    {"kind": "base", "handle_ordinal": 0},
                ],
            )
            self.assertEqual(
                host.delivery_windows,
                [
                    ("seal_base", 1),
                    ("memory_recall", 2),
                    ("model_inference", 3),
                ],
            )

    def test_handler_exception_and_invalid_result_are_sanitized_and_reaped(self) -> None:
        sources = (
            (
                "raised",
                "def handle(request, context):\n    raise RuntimeError('private')\n",
                AgentRunSequentialWorkerHandlerFailedError,
                "worker_failed",
            ),
            (
                "invalid",
                "def handle(request, context):\n    return {'private': 'value'}\n",
                AgentRunSequentialWorkerAgentResultInvalidError,
                "agent_result_invalid",
            ),
        )
        for label, source, error_type, classification in sources:
            with self.subTest(case=label), TemporaryDirectory() as temporary:
                app_home, recipe = stage_sequential_worker_recipe(
                    Path(temporary), {"sequential.py": source}
                )
                session = launch_agent_run_sequential_worker(
                    app_home=app_home,
                    recipe=recipe,
                )

                with self.assertRaises(error_type) as raised:
                    session.execute(
                        semantic_input=_semantic_input(),
                        host_callbacks=RecordingHostCallbacks(),
                    )

                self.assertEqual(str(raised.exception), "")
                self.assertEqual(raised.exception.classification, classification)
                self.assertTrue(session.is_closed)
                self.assertEqual(object.__getattribute__(session, "_process").returncode, 0)
                self.assertIsNotNone(session.clean_termination_evidence)
                termination = session.termination_evidence
                self.assertIsNotNone(termination)
                assert termination is not None
                self.assertTrue(termination.normal_exit)

    def test_worker_protocol_failure_has_a_fixed_sanitized_terminal_variant(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.seal_base_blocks(tuple(request['goal']))\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'must not return'}]}\n"
        )
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)
            original_send = worker_module._send_operation_result

            def drifted_send(*args: Any, **kwargs: Any) -> None:
                result = args[3]
                drifted = _AgentRunSequentialWorkerOperationResult(
                    operation=result.operation,
                    operation_ordinal=result.operation_ordinal + 1,
                    state=result.state,
                    result=result.result,
                )
                original_send(*args[:3], drifted, **kwargs)

            with (
                patch.object(worker_module, "_send_operation_result", drifted_send),
                self.assertRaises(AgentRunSequentialWorkerProtocolInvalidError) as raised,
            ):
                session.execute(
                    semantic_input=_semantic_input(),
                    host_callbacks=RecordingHostCallbacks(),
                )

            self.assertEqual(str(raised.exception), "")
            self.assertEqual(raised.exception.classification, "worker_protocol_invalid")
            self.assertTrue(session.is_closed)
            self.assertIsNotNone(session.clean_termination_evidence)
            termination = session.termination_evidence
            self.assertIsNotNone(termination)
            assert termination is not None
            self.assertTrue(termination.normal_exit)

    def test_launch_failure_classifies_only_proven_pre_spawn_or_reaped_cleanup(
        self,
    ) -> None:
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary),
                {
                    "sequential.py": (
                        "def handle(request, context):\n"
                        "    return {'schema_version': 1, 'output': []}\n"
                    )
                },
            )

            with (
                patch.object(worker_module, "_seal_launch", side_effect=ValueError),
                self.assertRaises(AgentRunSequentialWorkerLaunchFailedError) as pre_spawn,
            ):
                launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)

            self.assertEqual(str(pre_spawn.exception), "")
            self.assertEqual(pre_spawn.exception.classification, "worker_launch_failed")
            evidence = pre_spawn.exception.cleanup_evidence
            self.assertFalse(evidence.process_started)
            self.assertEqual(evidence.provider_id, recipe.provider_id)
            self.assertEqual(
                evidence.runtime_artifact_revision,
                recipe.runtime_artifact_revision,
            )
            self.assertEqual(evidence.handler_name, recipe.handler_name)
            self.assertIs(
                worker_module._require_agent_run_sequential_worker_launch_cleanup_evidence(
                    recipe,
                    evidence,
                ),
                evidence,
            )
            self.assertIsNone(evidence.exact_pid)
            self.assertFalse(evidence.cleanup_reaped)
            with self.assertRaises(TypeError):
                pickle.dumps(evidence)

            with (
                patch.object(worker_module, "_receive_handshake", side_effect=ValueError),
                self.assertRaises(AgentRunSequentialWorkerLaunchFailedError) as post_spawn,
            ):
                launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)

            evidence = post_spawn.exception.cleanup_evidence
            self.assertTrue(evidence.process_started)
            self.assertIsNotNone(evidence.exact_pid)
            self.assertTrue(evidence.cleanup_reaped)
            self.assertIsNotNone(evidence.exit_status)

    def test_ambiguous_launch_cleanup_remains_outcome_unknown(self) -> None:
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary),
                {
                    "sequential.py": (
                        "def handle(request, context):\n"
                        "    return {'schema_version': 1, 'output': []}\n"
                    )
                },
            )
            bounded_finish = worker_module._bounded_finish_process

            def reap_without_proof(process: Any) -> Any:
                bounded_finish(process)
                return worker_module._AgentRunSequentialWorkerProcessTermination(
                    reaped=False,
                    exit_status=None,
                    normal_exit=False,
                    forced_termination=True,
                )

            with (
                patch.object(worker_module, "_receive_handshake", side_effect=ValueError),
                patch.object(
                    worker_module,
                    "_bounded_finish_process",
                    reap_without_proof,
                ),
                self.assertRaises(AgentRunSequentialWorkerUnavailableError) as raised,
            ):
                launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)

            self.assertNotIsInstance(
                raised.exception,
                AgentRunSequentialWorkerLaunchFailedError,
            )

    def test_unproven_reap_never_populates_runtime_termination_evidence(self) -> None:
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary),
                {
                    "sequential.py": (
                        "def handle(request, context):\n"
                        "    return {'schema_version': 1, 'output': []}\n"
                    )
                },
            )
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)
            bounded_finish = worker_module._bounded_finish_process

            def reap_without_proof(process: Any) -> Any:
                bounded_finish(process)
                return worker_module._AgentRunSequentialWorkerProcessTermination(
                    reaped=False,
                    exit_status=None,
                    normal_exit=False,
                    forced_termination=True,
                )

            with (
                patch.object(
                    worker_module,
                    "_bounded_finish_process",
                    reap_without_proof,
                ),
                self.assertRaises(AgentRunSequentialWorkerUnavailableError),
            ):
                session.terminate()

            self.assertTrue(session.is_closed)
            self.assertIsNone(session.clean_termination_evidence)
            self.assertIsNone(session.termination_evidence)

    def test_callback_failure_poisoning_ignores_a_caught_handler_result(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    try:\n"
            "        context.invoke_bound_model_inference(layout=base, generation={})\n"
            "    except RuntimeError as error:\n"
            "        if str(error) != 'agent callback failed.':\n"
            "            raise\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'must be ignored'}]}\n"
        )
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            host = FailingModelHostCallbacks()
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)

            with self.assertRaises(AgentRunSequentialWorkerCallbackFailedError):
                session.execute(
                    semantic_input=_semantic_input(),
                    host_callbacks=host,
                )

            self.assertEqual(
                [(name, ordinal) for name, ordinal, _ in host.operations],
                [("seal_base", 1), ("model_inference", 2)],
            )
            self.assertTrue(session.is_closed)
            self.assertEqual(object.__getattribute__(session, "_process").returncode, 0)
            self.assertIsNotNone(session.clean_termination_evidence)
            termination = session.termination_evidence
            self.assertIsNotNone(termination)
            assert termination is not None
            self.assertTrue(termination.normal_exit)

    def test_wrong_operation_ordinal_aborts_and_reaps_without_host_effect(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.seal_base_blocks(tuple(request['goal']))\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'ignored'}]}\n"
        )
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            host = RecordingHostCallbacks()
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)
            receive = worker_module._receive_worker_message

            def drifted_receive(*args: Any, **kwargs: Any) -> tuple[str, Any]:
                kind, message = receive(*args, **kwargs)
                if kind == _OPERATION_REQUEST_KIND:
                    message = _AgentRunSequentialWorkerOperationRequest(
                        operation=message.operation,
                        operation_ordinal=message.operation_ordinal + 1,
                        payload=message.payload,
                    )
                return kind, message

            with (
                patch.object(worker_module, "_receive_worker_message", drifted_receive),
                self.assertRaises(AgentRunSequentialWorkerUnavailableError),
            ):
                session.execute(
                    semantic_input=_semantic_input(),
                    host_callbacks=host,
                )

            self.assertEqual(host.operations, [])
            self.assertTrue(session.is_closed)
            self.assertIsNotNone(session.termination_evidence)

    def test_termination_interrupts_a_live_handler_and_reaps_the_exact_child(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.seal_base_blocks(tuple(request['goal']))\n"
            "    while True:\n"
            "        pass\n"
        )
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            callback_seen = threading.Event()
            host = RecordingHostCallbacks(callback_seen=callback_seen)
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)
            errors: list[BaseException] = []

            def execute() -> None:
                try:
                    session.execute(
                        semantic_input=_semantic_input(),
                        host_callbacks=host,
                    )
                except BaseException as exc:
                    errors.append(exc)

            thread = threading.Thread(target=execute, daemon=True)
            thread.start()
            self.assertTrue(callback_seen.wait(2.0))

            session.terminate()
            thread.join(5.0)

            self.assertFalse(thread.is_alive())
            self.assertEqual(len(errors), 1)
            self.assertIsInstance(errors[0], AgentRunSequentialWorkerUnavailableError)
            self.assertTrue(session.is_closed)
            self.assertIsNotNone(object.__getattribute__(session, "_process").returncode)
            self.assertIsNone(session.clean_termination_evidence)
            termination = session.termination_evidence
            self.assertIsNotNone(termination)
            assert termination is not None
            self.assertFalse(termination.normal_exit)
            self.assertIs(type(termination.forced_termination), bool)

    def test_cancellation_wins_before_delivery_and_suppresses_callback_frame(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    context.invoke_bound_model_inference(layout=base, generation={})\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'must not return'}]}\n"
        )
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            host = LinearizedModelHostCallbacks(block_model_return=True)
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)
            errors: list[BaseException] = []
            sent_operations: list[str] = []
            original_send = worker_module._send_operation_result

            def record_send(*args: Any, **kwargs: Any) -> None:
                result = args[3]
                sent_operations.append(result.operation)
                original_send(*args, **kwargs)

            def execute() -> None:
                try:
                    session.execute(
                        semantic_input=_semantic_input(),
                        host_callbacks=host,
                    )
                except BaseException as exc:
                    errors.append(exc)

            with patch.object(worker_module, "_send_operation_result", record_send):
                thread = threading.Thread(target=execute, daemon=True)
                thread.start()
                self.assertTrue(host.model_effect_known.wait(2.0))
                host.cancel()
                host.allow_model_return.set()
                thread.join(5.0)

            self.assertFalse(thread.is_alive())
            self.assertEqual(len(errors), 1)
            self.assertIsInstance(errors[0], AgentRunSequentialWorkerUnavailableError)
            self.assertEqual(sent_operations, ["seal_base"])
            self.assertEqual(
                host.delivery_windows,
                [("seal_base", 1), ("model_inference", 2)],
            )
            self.assertTrue(session.is_closed)
            self.assertIsNone(session.clean_termination_evidence)
            self.assertIsNotNone(session.termination_evidence)

    def test_delivery_wins_and_holds_linearizer_through_callback_frame_enqueue(
        self,
    ) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    result = context.invoke_bound_model_inference(layout=base, generation={})\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': block['type'], 'text': block['text']} "
            "for block in result['output']]}\n"
        )
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            host = LinearizedModelHostCallbacks()
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)
            send_entered = threading.Event()
            allow_send = threading.Event()
            results: list[Any] = []
            errors: list[BaseException] = []
            original_send = worker_module._send_operation_result

            def blocked_send(*args: Any, **kwargs: Any) -> None:
                result = args[3]
                if result.operation == "model_inference":
                    send_entered.set()
                    if not allow_send.wait(5.0):
                        raise RuntimeError("fixture callback send was not released.")
                original_send(*args, **kwargs)

            def execute() -> None:
                try:
                    results.append(
                        session.execute(
                            semantic_input=_semantic_input(),
                            host_callbacks=host,
                        )
                    )
                except BaseException as exc:
                    errors.append(exc)

            with patch.object(worker_module, "_send_operation_result", blocked_send):
                execute_thread = threading.Thread(target=execute, daemon=True)
                execute_thread.start()
                self.assertTrue(send_entered.wait(2.0))
                cancel_thread = threading.Thread(target=host.cancel, daemon=True)
                cancel_thread.start()
                self.assertTrue(host.cancel_attempted.wait(2.0))
                self.assertFalse(host.cancel_complete.wait(0.05))
                allow_send.set()
                execute_thread.join(5.0)
                cancel_thread.join(5.0)

            self.assertFalse(execute_thread.is_alive())
            self.assertFalse(cancel_thread.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0].text_outputs, ("model result 1",))
            self.assertTrue(host.cancel_complete.is_set())
            self.assertEqual(
                host.delivery_windows,
                [("seal_base", 1), ("model_inference", 2)],
            )
            session.close()
            termination = session.termination_evidence
            self.assertIsNotNone(termination)
            assert termination is not None
            self.assertTrue(termination.normal_exit)

    def test_bounded_callback_send_timeout_releases_window_and_reaps_worker(
        self,
    ) -> None:
        source = (
            "def handle(request, context):\n"
            "    base = context.seal_base_blocks(tuple(request['goal']))\n"
            "    context.invoke_bound_model_inference(layout=base, generation={})\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'must not return'}]}\n"
        )
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            host = LinearizedModelHostCallbacks()
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)
            original_send = worker_module._send_operation_result
            remaining_deadlines: list[int] = []

            def timed_out_send(*args: Any, **kwargs: Any) -> None:
                deadline = kwargs["deadline_monotonic_ns"]
                remaining_deadlines.append(deadline - time.monotonic_ns())
                result = args[3]
                if result.operation == "model_inference":
                    raise TimeoutError
                original_send(*args, **kwargs)

            with (
                patch.object(worker_module, "_send_operation_result", timed_out_send),
                self.assertRaises(AgentRunSequentialWorkerUnavailableError),
            ):
                session.execute(
                    semantic_input=_semantic_input(),
                    host_callbacks=host,
                )

            self.assertTrue(remaining_deadlines)
            self.assertTrue(
                all(0 < remaining <= 2_000_000_000 for remaining in remaining_deadlines)
            )
            host.cancel()
            self.assertTrue(host.cancel_complete.is_set())
            self.assertTrue(session.is_closed)
            self.assertIsNone(session.clean_termination_evidence)
            termination = session.termination_evidence
            self.assertIsNotNone(termination)
            assert termination is not None
            self.assertFalse(termination.normal_exit)


class RecordingHostCallbacks:
    def __init__(
        self,
        *,
        memory_items: tuple[str, ...] = (),
        callback_seen: threading.Event | None = None,
        computer_result: Any = None,
    ) -> None:
        self.operations: list[tuple[str, int, dict[str, Any]]] = []
        self.memory_items = memory_items
        self.callback_seen = callback_seen
        self.model_count = 0
        self.delivery_windows: list[tuple[str, int]] = []
        self.computer_result = (
            _computer_callback_result() if computer_result is None else computer_result
        )
        self.computer_materializations = 0

    def seal_base_blocks(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._record("seal_base", operation_ordinal, payload)
        if self.callback_seen is not None:
            self.callback_seen.set()
        return {}

    def emit_activity(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._record("emit_activity", operation_ordinal, payload)
        return {}

    def seal_transient_blocks(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._record("seal_transient", operation_ordinal, payload)
        return {}

    def recall_bound_memory(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._record("memory_recall", operation_ordinal, payload)
        return {
            "schema_id": "agent.run.sequential.memory_recall_size_shadow.v1",
            "schema_version": 1,
            "state": "contributed" if self.memory_items else "empty",
            "items": [
                {
                    "item_ordinal": ordinal,
                    "text": text,
                    "handle_ordinal": ordinal,
                }
                for ordinal, text in enumerate(self.memory_items)
            ],
        }

    def invoke_bound_model_inference(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._record("model_inference", operation_ordinal, payload)
        self.model_count += 1
        return {
            "schema_id": "agent.run.sequential.model_callback_result.v1",
            "schema_version": 1,
            "output": [{"type": "text", "text": f"model result {self.model_count}"}],
            "stop_reason": None,
        }

    def execute_bound_computer(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> DeferredComputerResult:
        self._record("computer_execution", operation_ordinal, payload)
        return DeferredComputerResult(self)

    @contextmanager
    def callback_delivery_window(
        self,
        *,
        operation: str,
        operation_ordinal: int,
    ) -> Iterator[bool]:
        self.delivery_windows.append((operation, operation_ordinal))
        yield True

    def _record(
        self,
        name: str,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> None:
        compatible = to_json_compatible(payload)
        assert type(compatible) is dict
        self.operations.append((name, operation_ordinal, compatible))


class FailingModelHostCallbacks(RecordingHostCallbacks):
    def invoke_bound_model_inference(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._record("model_inference", operation_ordinal, payload)
        return {
            "schema_id": "agent.run.sequential.callback_error.v1",
            "schema_version": 1,
            "role": "model_inference",
            "reason": "provider_failed",
        }


class UnavailableActivityHostCallbacks(RecordingHostCallbacks):
    emit_activity = None


class FailingActivityHostCallbacks(RecordingHostCallbacks):
    def emit_activity(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._record("emit_activity", operation_ordinal, payload)
        raise RuntimeError("presentation sink unavailable")


class DeferredComputerResult:
    def __init__(self, owner: RecordingHostCallbacks) -> None:
        self._owner = owner

    def materialize_for_callback_delivery(self) -> Any:
        self._owner.computer_materializations += 1
        return self._owner.computer_result


class RevokedComputerHostCallbacks(RecordingHostCallbacks):
    @contextmanager
    def callback_delivery_window(
        self,
        *,
        operation: str,
        operation_ordinal: int,
    ) -> Iterator[bool]:
        self.delivery_windows.append((operation, operation_ordinal))
        yield operation != "computer_execution"


class LinearizedModelHostCallbacks(RecordingHostCallbacks):
    def __init__(self, *, block_model_return: bool = False) -> None:
        super().__init__()
        self._delivery_lock = threading.Lock()
        self._block_model_return = block_model_return
        self._cancelled = False
        self.model_effect_known = threading.Event()
        self.allow_model_return = threading.Event()
        self.cancel_attempted = threading.Event()
        self.cancel_complete = threading.Event()

    def invoke_bound_model_inference(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        result = super().invoke_bound_model_inference(
            operation_ordinal=operation_ordinal,
            payload=payload,
        )
        self.model_effect_known.set()
        if self._block_model_return and not self.allow_model_return.wait(5.0):
            raise RuntimeError("fixture model callback was not released.")
        return result

    @contextmanager
    def callback_delivery_window(
        self,
        *,
        operation: str,
        operation_ordinal: int,
    ) -> Iterator[bool]:
        with self._delivery_lock:
            self.delivery_windows.append((operation, operation_ordinal))
            yield not self._cancelled

    def cancel(self) -> None:
        self.cancel_attempted.set()
        with self._delivery_lock:
            self._cancelled = True
        self.cancel_complete.set()


def _computer_callback_result() -> dict[str, Any]:
    return {
        "schema_id": "agent.run.sequential.computer_callback_result.v1",
        "schema_version": 1,
        "allowance_ordinal": 1,
        "allowance_remaining": 0,
        "delegation_state": "exhausted",
        "response": {
            "schema_version": 1,
            "outcome": "completed",
            "termination": {"kind": "exit_code", "code": 0},
            "stdout": {
                "data_base64": "aGVsbG8=",
                "byte_count": 5,
                "complete": True,
            },
            "stderr": {
                "data_base64": "",
                "byte_count": 0,
                "complete": True,
            },
        },
    }


def _semantic_input(*, memory_mode: str = "disabled") -> AgentRunSequentialWorkerSemanticInput:
    return AgentRunSequentialWorkerSemanticInput(
        request={
            "schema_version": 1,
            "goal": [{"type": "text", "text": "goal"}],
        },
        provider_context={
            "schema_id": "agent.run.sequential.provider_context.v1",
            "schema_version": 1,
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "binding_digest": BINDING_DIGEST,
            "memory_mode": memory_mode,
            "plugin_settings": {
                "schema_id": "agent.run.sequential.worker_settings.v1",
                "schema_version": 1,
                "plugin_id": "ai.example.sequential_worker",
                "plugin_version": "1.0.0",
                "manifest_digest": "sha256:" + "a" * 64,
                "revision": None,
                "settings": {},
            },
            "computer_plan": {
                "schema_id": "agent.run.sequential.computer_plan.v1",
                "schema_version": 1,
                "role_alias": "computer",
                "safe_resource_descriptor": _descriptor().payload,
                "approved_cwd": "/tmp",
                "approved_predicates": [
                    {
                        "schema_id": "computer.execute.predicate.run_delegated.v1",
                        "schema_version": 1,
                        "predicate_ordinal": 1,
                        "approval_requirement": "run_delegated",
                        "predicate_kind": "exact_executable",
                        "executable": "/bin/printf",
                    }
                ],
                "allowance_total": 1,
                "delegation_expires_at": "2026-08-01T12:10:00Z",
                "principal_class": "current_user",
                "computer_output_flow_id": (
                    "computer.output_to_agent_bound_model_and_local_operator.v1"
                ),
                "mediated_callbacks_only": True,
                "agent_worker_containment": "none",
            },
        },
        run_id=RUN_ID,
        session_id=SESSION_ID,
    )


if __name__ == "__main__":
    unittest.main()
