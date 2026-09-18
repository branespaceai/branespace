from __future__ import annotations

import unittest
from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

import branespace.app.runtime.agent_worker.session as worker_module
from branespace.app.runtime.agent_worker.semantic_protocol import (
    _AgentRunSequentialWorkerOperationResult,
)
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerCallbackFailedError,
    AgentRunSequentialWorkerUnavailableError,
    launch_agent_run_sequential_worker,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.integration.extensions.runtime_agents.test_sequential_agent_worker_protocol import (
    DeferredComputerResult,
    RecordingHostCallbacks,
    RevokedComputerHostCallbacks,
    _computer_callback_result,
    _semantic_input,
)
from tests.support.agents.sequential.worker import stage_sequential_worker_recipe


class SequentialAgentWorkerComputerProtocolTests(unittest.TestCase):
    def test_computer_callback_dispatches_and_delivers_one_exact_result(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    result = context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'hello'], 'cwd': '/tmp'})\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': result['response']['outcome']}]}\n"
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

            self.assertEqual(result.text_outputs, ("completed",))
            self.assertEqual(
                [(name, ordinal) for name, ordinal, _ in host.operations],
                [("computer_execution", 1)],
            )
            self.assertEqual(
                host.operations[0][2],
                {
                    "request": {
                        "schema_version": 1,
                        "executable": "/bin/printf",
                        "arguments": ["%s", "hello"],
                        "cwd": "/tmp",
                    }
                },
            )
            self.assertEqual(host.computer_materializations, 1)
            self.assertEqual(host.delivery_windows, [("computer_execution", 1)])
            self.assertTrue(session.is_closed)
            self.assertIsNotNone(session.clean_termination_evidence)
            termination = session.termination_evidence
            self.assertIsNotNone(termination)
            assert termination is not None
            self.assertTrue(termination.normal_exit)

        for reason in ("protocol_invalid", "authority_denied"):
            with self.subTest(known_failure_reason=reason), TemporaryDirectory() as temporary:
                app_home, recipe = stage_sequential_worker_recipe(
                    Path(temporary), {"sequential.py": source}
                )
                host = KnownComputerFailureHostCallbacks(reason=reason)
                session = launch_agent_run_sequential_worker(
                    app_home=app_home,
                    recipe=recipe,
                )
                sent_results: list[dict[str, Any]] = []
                original_send = worker_module._send_operation_result

                def record_failure(
                    *args: Any,
                    _sent_results: list[dict[str, Any]] = sent_results,
                    _original_send: Any = original_send,
                    **kwargs: Any,
                ) -> None:
                    compatible = to_json_compatible(args[3].result)
                    assert type(compatible) is dict
                    _sent_results.append(compatible)
                    _original_send(*args, **kwargs)

                with (
                    patch.object(worker_module, "_send_operation_result", record_failure),
                    self.assertRaises(AgentRunSequentialWorkerCallbackFailedError),
                ):
                    session.execute(
                        semantic_input=_semantic_input(),
                        host_callbacks=host,
                    )

                self.assertEqual(
                    sent_results,
                    [
                        {
                            "schema_id": "agent.run.sequential.callback_error.v1",
                            "schema_version": 1,
                            "role": "computer_execution",
                            "reason": reason,
                        }
                    ],
                )
                self.assertEqual(host.computer_materializations, 0)
                self.assertTrue(session.is_closed)

    def test_malformed_computer_materialization_sends_only_sanitized_failure(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'hello'], 'cwd': '/tmp'})\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'must be ignored'}]}\n"
        )
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            host = RecordingHostCallbacks()
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)
            sent_results: list[dict[str, Any]] = []
            original_send = worker_module._send_operation_result

            def fail_materialization(custody: Any) -> Any:
                custody._owner.computer_materializations += 1
                raise RuntimeError("private materialization failure")

            def record_send(*args: Any, **kwargs: Any) -> None:
                compatible = to_json_compatible(args[3].result)
                assert type(compatible) is dict
                sent_results.append(compatible)
                original_send(*args, **kwargs)

            with (
                patch.object(
                    DeferredComputerResult,
                    "materialize_for_callback_delivery",
                    new=fail_materialization,
                ),
                patch.object(worker_module, "_send_operation_result", record_send),
                self.assertRaises(AgentRunSequentialWorkerUnavailableError) as raised,
            ):
                session.execute(
                    semantic_input=_semantic_input(),
                    host_callbacks=host,
                )

            self.assertEqual(host.computer_materializations, 1)
            self.assertEqual(sent_results, [])
            self.assertEqual(str(raised.exception), "")
            self.assertNotIn("private", repr(sent_results))
            self.assertTrue(session.is_closed)

        for malformed_field in (
            "allowance_ordinal",
            "allowance_remaining",
            "delegation_state",
            "response",
        ):
            with self.subTest(malformed_field=malformed_field), TemporaryDirectory() as temporary:
                app_home, recipe = stage_sequential_worker_recipe(
                    Path(temporary), {"sequential.py": source}
                )
                malformed = _computer_callback_result()
                malformed[malformed_field] = {
                    "allowance_ordinal": 2,
                    "allowance_remaining": 1,
                    "delegation_state": "active",
                    "response": {"schema_version": 1},
                }[malformed_field]
                host = RecordingHostCallbacks(computer_result=malformed)
                session = launch_agent_run_sequential_worker(
                    app_home=app_home,
                    recipe=recipe,
                )
                sent_results = []
                original_send = worker_module._send_operation_result

                def record_invalid(
                    *args: Any,
                    _sent_results: list[dict[str, Any]] = sent_results,
                    _original_send: Any = original_send,
                    **kwargs: Any,
                ) -> None:
                    compatible = to_json_compatible(args[3].result)
                    assert type(compatible) is dict
                    _sent_results.append(compatible)
                    _original_send(*args, **kwargs)

                with (
                    patch.object(worker_module, "_send_operation_result", record_invalid),
                    self.assertRaises(AgentRunSequentialWorkerCallbackFailedError),
                ):
                    session.execute(
                        semantic_input=_semantic_input(),
                        host_callbacks=host,
                    )

                self.assertEqual(
                    sent_results,
                    [
                        {
                            "schema_id": "agent.run.sequential.callback_error.v1",
                            "schema_version": 1,
                            "role": "computer_execution",
                            "reason": "response_invalid",
                        }
                    ],
                )
                self.assertEqual(host.computer_materializations, 1)
                self.assertTrue(session.is_closed)

        repeated_source = (
            "def handle(request, context):\n"
            "    payload = {'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'hello'], 'cwd': '/tmp'}\n"
            "    context.execute_bound_computer(request=payload)\n"
            "    context.execute_bound_computer(request=payload)\n"
            "    return {'schema_version': 1, 'output': []}\n"
        )
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": repeated_source}
            )
            host = ReusedComputerCustodyHostCallbacks()
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)
            sent_ordinals: list[int] = []
            original_send = worker_module._send_operation_result

            def record_first_only(*args: Any, **kwargs: Any) -> None:
                sent_ordinals.append(args[3].operation_ordinal)
                original_send(*args, **kwargs)

            with (
                patch.object(worker_module, "_send_operation_result", record_first_only),
                self.assertRaises(AgentRunSequentialWorkerUnavailableError),
            ):
                session.execute(
                    semantic_input=_semantic_input(),
                    host_callbacks=host,
                )

            self.assertEqual(sent_ordinals, [1])
            self.assertEqual(host.computer_materializations, 1)
            self.assertTrue(session.is_closed)

    def test_revoked_computer_delivery_materializes_nothing_and_sends_no_frame(
        self,
    ) -> None:
        source = (
            "def handle(request, context):\n"
            "    context.execute_bound_computer(request={"
            "'schema_version': 1, 'executable': '/bin/printf', "
            "'arguments': ['%s', 'hello'], 'cwd': '/tmp'})\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': 'must be ignored'}]}\n"
        )
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            host = RevokedComputerHostCallbacks()
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)
            sent_operations: list[str] = []
            original_send = worker_module._send_operation_result

            def record_send(*args: Any, **kwargs: Any) -> None:
                sent_operations.append(args[3].operation)
                original_send(*args, **kwargs)

            with (
                patch.object(worker_module, "_send_operation_result", record_send),
                self.assertRaises(AgentRunSequentialWorkerUnavailableError),
            ):
                session.execute(
                    semantic_input=_semantic_input(),
                    host_callbacks=host,
                )

            self.assertEqual(host.computer_materializations, 0)
            self.assertEqual(sent_operations, [])
            self.assertEqual(host.delivery_windows, [("computer_execution", 1)])
            self.assertTrue(session.is_closed)

        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            host = PreconstructedComputerSuccessHostCallbacks()
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)
            sent_operations: list[str] = []
            original_send = worker_module._send_operation_result

            def record_bypass_send(*args: Any, **kwargs: Any) -> None:
                sent_operations.append(args[3].operation)
                original_send(*args, **kwargs)

            with (
                patch.object(worker_module, "_send_operation_result", record_bypass_send),
                self.assertRaises(AgentRunSequentialWorkerUnavailableError),
            ):
                session.execute(
                    semantic_input=_semantic_input(),
                    host_callbacks=host,
                )

            self.assertEqual(sent_operations, [])
            self.assertEqual(host.delivery_windows, [])
            self.assertEqual(host.computer_materializations, 0)
            self.assertTrue(session.is_closed)


class KnownComputerFailureHostCallbacks(RecordingHostCallbacks):
    def __init__(self, *, reason: str) -> None:
        super().__init__()
        self._reason = reason

    def execute_bound_computer(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        self._record("computer_execution", operation_ordinal, payload)
        return {
            "schema_id": "agent.run.sequential.callback_error.v1",
            "schema_version": 1,
            "role": "computer_execution",
            "reason": self._reason,
        }


class _OneUseComputerCustody:
    def __init__(self, owner: RecordingHostCallbacks) -> None:
        self._owner = owner
        self._used = False

    def materialize_for_callback_delivery(self) -> Any:
        if self._used:
            raise RuntimeError("computer result custody was already materialized")
        self._used = True
        self._owner.computer_materializations += 1
        return self._owner.computer_result


class ReusedComputerCustodyHostCallbacks(RecordingHostCallbacks):
    def __init__(self) -> None:
        super().__init__()
        self._custody = _OneUseComputerCustody(self)

    def execute_bound_computer(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> _OneUseComputerCustody:
        self._record("computer_execution", operation_ordinal, payload)
        return self._custody


class PreconstructedComputerSuccessHostCallbacks(RecordingHostCallbacks):
    def execute_bound_computer(
        self,
        *,
        operation_ordinal: int,
        payload: Mapping[str, Any],
    ) -> _AgentRunSequentialWorkerOperationResult:
        self._record("computer_execution", operation_ordinal, payload)
        return _AgentRunSequentialWorkerOperationResult(
            operation="computer_execution",
            operation_ordinal=operation_ordinal,
            state="succeeded",
            result=self.computer_result,
        )


if __name__ == "__main__":
    unittest.main()
