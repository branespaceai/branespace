from __future__ import annotations

import pickle
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

import branespace.app.runtime.agent_worker.session as worker_module
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerLaunchFailedError,
    AgentRunSequentialWorkerUnavailableError,
    launch_agent_run_sequential_worker,
)
from tests.integration.extensions.runtime_agents.worker_protocol_fixtures import (
    LinearizedModelHostCallbacks,
    RecordingHostCallbacks,
    _semantic_input,
)
from tests.support.agents.sequential.worker import stage_sequential_worker_recipe

_EMPTY_OUTPUT_HANDLER = (
    "def handle(request, context):\n    return {'schema_version': 1, 'output': []}\n"
)


@contextmanager
def _worker_recipe(source: str):
    with TemporaryDirectory() as temporary:
        yield stage_sequential_worker_recipe(Path(temporary), {"sequential.py": source})


def _unproven_reap():
    bounded_finish = worker_module._bounded_finish_process

    def reap_without_proof(process: Any) -> Any:
        bounded_finish(process)
        return worker_module._AgentRunSequentialWorkerProcessTermination(
            reaped=False,
            exit_status=None,
            normal_exit=False,
            forced_termination=True,
        )

    return patch.object(worker_module, "_bounded_finish_process", reap_without_proof)


class SequentialAgentWorkerProtocolTests(unittest.TestCase):
    def test_launch_failure_classifies_only_proven_pre_spawn_or_reaped_cleanup(
        self,
    ) -> None:
        with _worker_recipe(_EMPTY_OUTPUT_HANDLER) as (app_home, recipe):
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
        with _worker_recipe(_EMPTY_OUTPUT_HANDLER) as (app_home, recipe):
            with (
                patch.object(worker_module, "_receive_handshake", side_effect=ValueError),
                _unproven_reap(),
                self.assertRaises(AgentRunSequentialWorkerUnavailableError) as raised,
            ):
                launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)

            self.assertNotIsInstance(
                raised.exception,
                AgentRunSequentialWorkerLaunchFailedError,
            )

    def test_termination_interrupts_a_live_handler_and_reaps_the_exact_child(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.seal_base_blocks(tuple(request['goal']))\n"
            "    while True:\n"
            "        pass\n"
        )
        with _worker_recipe(source) as (app_home, recipe):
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
        with _worker_recipe(source) as (app_home, recipe):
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
        with _worker_recipe(source) as (app_home, recipe):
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


if __name__ == "__main__":
    unittest.main()
