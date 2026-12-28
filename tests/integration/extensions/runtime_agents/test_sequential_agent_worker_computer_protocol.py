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
    AgentRunSequentialWorkerUnavailableError,
    launch_agent_run_sequential_worker,
)
from tests.integration.extensions.runtime_agents.worker_protocol_fixtures import (
    RecordingHostCallbacks,
    RevokedComputerHostCallbacks,
    _semantic_input,
)
from tests.support.agents.sequential.worker import stage_sequential_worker_recipe


class SequentialAgentWorkerComputerProtocolTests(unittest.TestCase):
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
