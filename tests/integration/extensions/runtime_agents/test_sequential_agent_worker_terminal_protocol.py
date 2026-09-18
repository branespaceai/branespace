from __future__ import annotations

import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

import branespace.app.runtime.agent_worker.session as worker_module
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerUnavailableError,
    launch_agent_run_sequential_worker,
)
from tests.integration.extensions.runtime_agents.test_sequential_agent_worker_protocol import (
    RUN_ID,
    SESSION_ID,
    RecordingHostCallbacks,
    _semantic_input,
)
from tests.support.agents.sequential.worker import stage_sequential_worker_recipe


class SequentialAgentWorkerTerminalProtocolTests(unittest.TestCase):
    def test_final_result_then_process_hang_is_reaped_without_clean_success(self) -> None:
        source = """import threading

_NEVER_RELEASE = threading.Event()


def _hold_process_open():
    _NEVER_RELEASE.wait()


def handle(request, context):
    del request, context
    threading.Thread(target=_hold_process_open, daemon=False).start()
    return {
        "schema_version": 1,
        "output": [{"type": "text", "text": "transient final"}],
    }
"""
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)

            result = session.execute(
                semantic_input=_semantic_input(),
                host_callbacks=object(),
            )

            self.assertEqual(result.text_outputs, ("transient final",))
            self.assertIsNone(session.clean_termination_evidence)
            with (
                patch.object(worker_module, "_GRACEFUL_CLOSE_SECONDS", 0.1),
                patch.object(worker_module, "_TERMINATION_GRACE_SECONDS", 1.0),
                self.assertRaises(AgentRunSequentialWorkerUnavailableError),
            ):
                session.close()

            self._assert_reaped_without_clean_success(session)
            termination = session.termination_evidence
            assert termination is not None
            self.assertFalse(termination.normal_exit)
            self.assertTrue(termination.forced_termination)

    def test_final_result_then_wrong_exit_is_reaped_without_clean_success(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            exit_trigger = root / "exit-after-final.trigger"
            source = f"""import os
import threading
import time

_EXIT_TRIGGER = {str(exit_trigger)!r}


def _exit_after_final():
    while not os.path.exists(_EXIT_TRIGGER):
        time.sleep(0.01)
    os._exit(73)


def handle(request, context):
    del request, context
    threading.Thread(target=_exit_after_final, daemon=True).start()
    return {{
        "schema_version": 1,
        "output": [{{"type": "text", "text": "transient final"}}],
    }}
"""
            app_home, recipe = stage_sequential_worker_recipe(root, {"sequential.py": source})
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)

            result = session.execute(
                semantic_input=_semantic_input(),
                host_callbacks=object(),
            )
            exit_trigger.write_text("exit", encoding="utf-8")
            process = object.__getattribute__(session, "_process")
            deadline = time.monotonic() + 2.0
            while process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)

            self.assertEqual(result.text_outputs, ("transient final",))
            self.assertEqual(process.poll(), 73)
            with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
                session.close()

            self._assert_reaped_without_clean_success(session)
            termination = session.termination_evidence
            assert termination is not None
            self.assertEqual(termination.exit_status, 73)
            self.assertFalse(termination.normal_exit)
            self.assertFalse(termination.forced_termination)

    def test_duplicate_final_frame_is_trailing_protocol_and_never_clean_success(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            duplicate_trigger = root / "duplicate-final.trigger"
            duplicate_sent = root / "duplicate-final.sent"
            source = f"""import os
import threading
import time

_DUPLICATE_TRIGGER = {str(duplicate_trigger)!r}
_DUPLICATE_SENT = {str(duplicate_sent)!r}


def _send_duplicate_final(context):
    while not os.path.exists(_DUPLICATE_TRIGGER):
        time.sleep(0.01)
    exchange = object.__getattribute__(context, "_exchange")
    closure = dict(zip(
        object.__getattribute__(exchange, "__code__").co_freevars,
        (cell.cell_contents for cell in object.__getattribute__(exchange, "__closure__")),
    ))
    implementation = object.__getattribute__(exchange, "__globals__")
    result = implementation["AgentRunProviderResult"].from_payload({{
        "schema_version": 1,
        "output": [{{"type": "text", "text": "duplicate final"}}],
    }})
    implementation["_send_final_result"](
        closure["control"],
        closure["identity"],
        closure["affinity"],
        result,
        deadline_monotonic_ns=None,
    )
    with open(_DUPLICATE_SENT, "w", encoding="utf-8") as stream:
        stream.write("sent")


def handle(request, context):
    del request
    threading.Thread(
        target=_send_duplicate_final,
        args=(context,),
        daemon=True,
    ).start()
    return {{
        "schema_version": 1,
        "output": [{{"type": "text", "text": "first final"}}],
    }}
"""
            app_home, recipe = stage_sequential_worker_recipe(root, {"sequential.py": source})
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)

            result = session.execute(
                semantic_input=_semantic_input(),
                host_callbacks=object(),
            )
            duplicate_trigger.write_text("send", encoding="utf-8")
            deadline = time.monotonic() + 2.0
            while not duplicate_sent.exists() and time.monotonic() < deadline:
                time.sleep(0.01)

            self.assertEqual(result.text_outputs, ("first final",))
            self.assertTrue(duplicate_sent.exists())
            self.assertIsNone(session.clean_termination_evidence)
            with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
                session.close()

            self._assert_reaped_without_clean_success(session)

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            operation_trigger = root / "trailing-operation.trigger"
            operation_sent = root / "trailing-operation.sent"
            source = f"""import os
import threading
import time

_OPERATION_TRIGGER = {str(operation_trigger)!r}
_OPERATION_SENT = {str(operation_sent)!r}


def _send_trailing_operation(context):
    while not os.path.exists(_OPERATION_TRIGGER):
        time.sleep(0.01)
    exchange = object.__getattribute__(context, "_exchange")
    closure = dict(zip(
        object.__getattribute__(exchange, "__code__").co_freevars,
        (cell.cell_contents for cell in object.__getattribute__(exchange, "__closure__")),
    ))
    implementation = object.__getattribute__(exchange, "__globals__")
    request = implementation["_AgentRunSequentialWorkerOperationRequest"](
        operation="computer_execution",
        operation_ordinal=1,
        payload={{
            "request": {{
                "schema_version": 1,
                "executable": "/bin/printf",
                "arguments": ["%s", "trailing"],
                "cwd": "/tmp",
            }},
        }},
    )
    implementation["_send_operation_request"](
        closure["control"],
        closure["identity"],
        closure["affinity"],
        request,
        deadline_monotonic_ns=None,
    )
    with open(_OPERATION_SENT, "w", encoding="utf-8") as stream:
        stream.write("sent")


def handle(request, context):
    del request
    threading.Thread(
        target=_send_trailing_operation,
        args=(context,),
        daemon=True,
    ).start()
    return {{
        "schema_version": 1,
        "output": [{{"type": "text", "text": "final before trailing operation"}}],
    }}
"""
            app_home, recipe = stage_sequential_worker_recipe(
                root,
                {"sequential.py": source},
            )
            host = RecordingHostCallbacks()
            session = launch_agent_run_sequential_worker(app_home=app_home, recipe=recipe)

            result = session.execute(
                semantic_input=_semantic_input(),
                host_callbacks=host,
            )
            operation_trigger.write_text("send", encoding="utf-8")
            deadline = time.monotonic() + 2.0
            while not operation_sent.exists() and time.monotonic() < deadline:
                time.sleep(0.01)

            self.assertEqual(result.text_outputs, ("final before trailing operation",))
            self.assertTrue(operation_sent.exists())
            self.assertEqual(host.operations, [])
            self.assertEqual(host.computer_materializations, 0)
            self.assertEqual(host.delivery_windows, [])
            self.assertIsNone(session.clean_termination_evidence)
            with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
                session.close()

            self._assert_reaped_without_clean_success(session)

    def _assert_reaped_without_clean_success(self, session: Any) -> None:
        self.assertTrue(session.is_closed)
        process = object.__getattribute__(session, "_process")
        self.assertIsNotNone(process.returncode)
        self.assertIsNone(session.clean_termination_evidence)
        termination = session.termination_evidence
        self.assertIsNotNone(termination)
        assert termination is not None
        self.assertEqual(termination.exact_pid, session.exact_pid)
        self.assertEqual(termination.run_id, RUN_ID)
        self.assertEqual(termination.session_id, SESSION_ID)
        self.assertIs(
            worker_module._require_agent_run_sequential_worker_termination_evidence(
                session,
                termination,
            ),
            termination,
        )


if __name__ == "__main__":
    unittest.main()
