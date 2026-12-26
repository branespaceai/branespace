"""A cancelled native response retains its known effect and is never replayed."""

import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.callbacks.native import (
    callback as native_tool_callback,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as worker
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as coordinator,
)
from tests.integration.agents.function_tool_preparation.coordinators.test_native import (
    computer_gates,
    native_worker,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as profile


class FunctionToolNativeCancellationTests(unittest.TestCase):
    def assert_cancelled_run(self, home, turn):
        inspected = coordinator._inspect(home, turn)
        self.assertEqual(inspected["classification"], "cancelled")
        self.assertEqual(inspected["record"]["move_count"], 3)
        self.assertEqual(inspected["record"]["moves"]["items"][-1]["state"], "completed")

    def test_live_cancellation_signals_active_computer_and_retains_its_terminal_move(self):
        source = worker.WORKER_SOURCE.replace(
            "        transcript = result.transcript",
            """        transcript = result.transcript
        context.execute_bound_computer(request={
            "schema_version": 1, "executable": "/bin/printf", "arguments": ["fixture"],
            "cwd": context.computer_plan["approved_cwd"]})""",
        )
        write = profile._write_computer_plugin

        def cancellable_provider(root, **kwargs):
            write(root, **(kwargs | {"cancel_response_on_signal": True}))
            path = root / "sequential_computer" / "runtime.py"
            content = path.read_text(encoding="utf-8")
            original = "    while not context.cancellation_requested():"
            self.assertEqual(content.count(original), 1)
            # The synthetic provider self-limits so a failed signal cannot
            # leave a test process running indefinitely.
            path.write_text(
                content.replace(
                    original,
                    "    deadline = time.monotonic() + 20\n"
                    "    while not context.cancellation_requested() and time.monotonic() < deadline:",
                ),
                encoding="utf-8",
            )

        fixture = coordinator.own_case(self, coordinator.FunctionToolCoordinatorTests())
        with (
            patch.object(worker, "WORKER_SOURCE", source),
            patch.object(profile, "_write_computer_plugin", cancellable_provider),
        ):
            fixture.setUp()
        selected, turn = fixture.f.prepared.profile, fixture.initialized.custody._turn
        service = coordinator.cli_service(self, selected.home)
        service._require_source_contract()
        gates = computer_gates(self)
        ready, controls = Event(), []

        def publish(control):
            controls.append(control)
            ready.set()

        def cancel():
            self.assertTrue(ready.wait(30))
            deadline = time.monotonic() + 30
            while not fixture.f.owner.harness.computer_calls.exists():
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.02)
            coordinator.cancel_cli_turn(service, turn, selected.home)
            return controls[0].cancel(reason_code="operator_cancelled")

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(cancel)
            terminal, calls = fixture.execute(
                runner=lambda custody: execute_function_tool_cli_turn(
                    custody, computer_process_gates=gates, live_control_ready=publish
                )
            )
            cancellation = future.result(timeout=30)
        self.assertEqual(cancellation.state, "revoked", cancellation.reason_code)
        self.assertEqual(terminal.state.value, "cancelled")
        self.assertIsNone(terminal.output_message_id)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(fixture.f.owner.harness.requests()), 1)
        self.assertEqual(
            fixture.f.owner.harness.computer_calls.read_text(), "computer.execute called\n"
        )
        self.assert_cancelled_run(selected.home, turn)

    def test_cancel_after_native_effect_keeps_completed_move_and_withholds_output(self):
        source = worker.WORKER_SOURCE.replace(
            "        transcript = result.transcript",
            "        transcript = result.transcript\n"
            '        context.search_bound_web(query="synthetic native query")',
        )
        fixture = coordinator.own_case(self, coordinator.FunctionToolCoordinatorTests())
        with native_worker(source):
            fixture.setUp()
        selected = fixture.f.prepared.profile
        turn = fixture.initialized.custody._turn
        service = coordinator.cli_service(self, selected.home)
        service._require_source_contract()
        invoke = native_tool_callback.bound_invocations.invoke_bound_web_search
        effects = []

        def cancel_after_effect(**kwargs):
            result = invoke(**kwargs)
            effects.append(result.invocation_state)
            coordinator.cancel_cli_turn(service, turn, selected.home)
            return result

        with patch.object(
            native_tool_callback.bound_invocations, "invoke_bound_web_search", cancel_after_effect
        ):
            terminal, calls = fixture.execute(runner=execute_function_tool_cli_turn)
        self.assertEqual(effects, ["succeeded"])
        self.assertEqual(terminal.state.value, "cancelled")
        self.assertIsNone(terminal.output_message_id)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(fixture.f.owner.harness.requests()), 1)
        self.assert_cancelled_run(selected.home, turn)


if __name__ == "__main__":
    unittest.main()
