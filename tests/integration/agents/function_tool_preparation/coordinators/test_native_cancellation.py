"""A cancelled native response retains its known effect and is never replayed."""

import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.sequential.callbacks.native import (
    callback as native_tool_callback,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as worker
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as coordinator,
)
from tests.integration.agents.function_tool_preparation.coordinators.test_native import HANDLER
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as profile
from tests.support.substrate.home import sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT


class FunctionToolNativeCancellationTests(unittest.TestCase):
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

        fixture = coordinator.FunctionToolCoordinatorTests()
        self.addCleanup(fixture.doCleanups)
        with (
            patch.object(worker, "WORKER_SOURCE", source),
            patch.object(profile, "_write_computer_plugin", cancellable_provider),
        ):
            fixture.setUp(public_submission=True)
        selected, turn = fixture.f.prepared.profile, fixture.initialized.custody._turn
        service = AgentSessionService(
            app_home=selected.home, plugin_source_roots=(REPOSITORY_ROOT / "plugins",)
        )
        self.addCleanup(service.close)
        service._require_source_contract()
        gates = ComputerExecutionProcessGates()
        self.addCleanup(gates.finish_shutdown, timeout_seconds=1)
        self.addCleanup(gates.begin_shutdown)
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
            service.cancel_turn(
                session_id=turn.conversation_id,
                turn_id=turn.turn_id,
                command_origin="local.cli",
                authority_scope=f"app_home:{selected.home}",
                idempotency_key=str(uuid4()),
            )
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
        inspected = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(selected.home),
            home=selected.home,
            job_id=turn.job_id,
        )
        self.assertEqual(inspected["classification"], "cancelled")
        self.assertEqual(inspected["record"]["move_count"], 3)
        self.assertEqual(inspected["record"]["moves"]["items"][-1]["state"], "completed")

    def test_cancel_after_native_effect_keeps_completed_move_and_withholds_output(self):
        harness = profile.FunctionToolProfilePreparationTests.harness
        install = profile.FunctionToolProfilePreparationTests.install_native
        source = worker.WORKER_SOURCE.replace(
            "        transcript = result.transcript",
            "        transcript = result.transcript\n"
            '        context.search_bound_web(query="synthetic native query")',
        )
        fixture = coordinator.FunctionToolCoordinatorTests()
        self.addCleanup(fixture.doCleanups)
        with (
            patch.object(
                profile.FunctionToolProfilePreparationTests,
                "harness",
                lambda obj, **kw: harness(obj, **(kw | {"native": True})),
            ),
            patch.object(
                profile.FunctionToolProfilePreparationTests,
                "install_native",
                lambda obj, h: install(obj, h, handler_source=HANDLER),
            ),
            patch.object(worker, "WORKER_SOURCE", source),
        ):
            fixture.setUp(public_submission=True)
        selected = fixture.f.prepared.profile
        turn = fixture.initialized.custody._turn
        service = AgentSessionService(
            app_home=selected.home, plugin_source_roots=(REPOSITORY_ROOT / "plugins",)
        )
        self.addCleanup(service.close)
        service._require_source_contract()
        invoke = native_tool_callback.bound_invocations.invoke_bound_web_search
        effects = []

        def cancel_after_effect(**kwargs):
            result = invoke(**kwargs)
            effects.append(result.invocation_state)
            service.cancel_turn(
                session_id=turn.conversation_id,
                turn_id=turn.turn_id,
                command_origin="local.cli",
                authority_scope=f"app_home:{selected.home}",
                idempotency_key=str(uuid4()),
            )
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
        inspected = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(selected.home),
            home=selected.home,
            job_id=turn.job_id,
        )
        self.assertEqual(inspected["classification"], "cancelled")
        self.assertEqual(inspected["record"]["move_count"], 3)
        self.assertEqual(inspected["record"]["moves"]["items"][-1]["state"], "completed")


if __name__ == "__main__":
    unittest.main()
