"""Worker failure locations survive clean IPC closure without copying error content."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.agent_worker import diagnostics
from branespace.app.runtime.agent_worker.diagnostic_capture import AgentFailureCapture
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerCallbackFailedError,
    AgentRunSequentialWorkerHandlerFailedError,
    AgentRunSequentialWorkerUnavailableError,
    launch_agent_run_sequential_worker,
)
from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy
from tests.integration.extensions.runtime_agents.worker_protocol_fixtures import (
    RecordingHostCallbacks,
    _semantic_input,
)
from tests.support.agents.sequential.worker import stage_sequential_worker_recipe


class WorkerFailureDiagnosticsTests(unittest.TestCase):
    def test_windows_host_sites_keep_only_relative_module_coordinates(self):
        prefix = "C:\\private-host\\branespace\\"
        namespace = {}
        exec(
            compile(
                "def fail():\n    raise RuntimeError('PRIVATE_PROMPT_CANARY')\n",
                prefix + "app\\runtime\\agent_worker\\session.py",
                "exec",
            ),
            namespace,
        )
        try:
            namespace["fail"]()
        except RuntimeError as error:
            with patch.object(diagnostics, "_CORE_PREFIX", prefix):
                sites, database_errors = diagnostics.capture_host_failure(error)
        self.assertEqual(sites, "app.runtime.agent_worker.session:2")
        self.assertEqual(database_errors, "unavailable")

    def test_host_callback_exception_keeps_closed_diagnostics_before_failure_translation(self):
        class FailingHost(RecordingHostCallbacks):
            def seal_base_blocks(self, **kwargs):
                raise TransactionAdmissionBusy("PRIVATE_DATABASE_CONTENT_CANARY")

        source = """def handle(request, context):
    context.seal_base_blocks(tuple(request["goal"]))
"""
        with TemporaryDirectory() as temporary:
            home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            session = launch_agent_run_sequential_worker(app_home=home, recipe=recipe)
            self.addCleanup(session.terminate)
            with (
                self.assertLogs(diagnostics._LOGGER, level="WARNING") as logs,
                self.assertRaises(AgentRunSequentialWorkerCallbackFailedError),
            ):
                session.execute(semantic_input=_semantic_input(), host_callbacks=FailingHost())
            self.assertIsNotNone(session.termination_evidence)
        text = "\n".join(logs.output)
        self.assertIn("stage=execution", text)
        self.assertIn("run=" + _semantic_input().run_id, text)
        self.assertIn("worker_operation=seal_base", text)
        self.assertIn("database_errors=storage_admission_busy", text)
        self.assertNotIn("CANARY", text)
        self.assertNotIn(temporary, text)

    def test_host_transport_fault_diagnostics_cannot_skip_worker_termination(self):
        from branespace.app.runtime.agent_worker import session as worker_session

        source = """def handle(request, context):
    context.seal_base_blocks(tuple(request["goal"]))
"""
        for logger_failure in (None, KeyboardInterrupt("PRIVATE_LOG_CANARY")):
            with (
                self.subTest(logger_failure=type(logger_failure).__name__),
                TemporaryDirectory() as temporary,
            ):
                home, recipe = stage_sequential_worker_recipe(
                    Path(temporary), {"sequential.py": source}
                )
                session = launch_agent_run_sequential_worker(app_home=home, recipe=recipe)
                self.addCleanup(session.terminate)
                with (
                    patch.object(
                        worker_session,
                        "_receive_worker_message",
                        side_effect=OSError("PRIVATE_SOCKET_CANARY"),
                    ),
                    patch.object(
                        diagnostics._LOGGER, "warning", side_effect=logger_failure
                    ) as logger,
                    self.assertRaises(AgentRunSequentialWorkerUnavailableError),
                ):
                    session.execute(
                        semantic_input=_semantic_input(), host_callbacks=RecordingHostCallbacks()
                    )
                self.assertIsNotNone(session.termination_evidence)
                self.assertTrue(session.is_closed)
                self.assertNotIn("CANARY", str(logger.call_args))

    def test_real_worker_failure_stays_failed_and_logs_only_closed_metadata(self):
        source = """def handle(request, context):
    try:
        raise ValueError("PRIVATE_PROMPT_SECRET_CANARY")
    except ValueError:
        raise RuntimeError("PRIVATE_TOOL_RESULT_CANARY") from None
"""
        with TemporaryDirectory() as temporary:
            home, recipe = stage_sequential_worker_recipe(
                Path(temporary), {"sequential.py": source}
            )
            session = launch_agent_run_sequential_worker(app_home=home, recipe=recipe)
            self.addCleanup(session.terminate)
            with (
                self.assertLogs(diagnostics._LOGGER, level="WARNING") as logs,
                self.assertRaises(AgentRunSequentialWorkerHandlerFailedError),
            ):
                capture = AgentFailureCapture(Path(temporary) / "worker-failure.jsonl")
                try:
                    session.execute(semantic_input=_semantic_input(), host_callbacks=object())
                finally:
                    capture.close()
            self.assertIsNotNone(session.clean_termination_evidence)
            retained = json.loads((Path(temporary) / "worker-failure.jsonl").read_text())
            self.assertEqual(retained["event"], "worker")
            self.assertEqual(retained["reason"], "worker_failed")
            self.assertEqual(retained["run_id"], _semantic_input().run_id)
            self.assertEqual(retained["exception_families"], "RuntimeError,ValueError")
            self.assertNotIn("CANARY", json.dumps(retained))
        text = "\n".join(logs.output)
        self.assertIn("reason=worker_failed", text)
        self.assertIn("exception_families=RuntimeError,ValueError", text)
        self.assertRegex(text, r"plugin\[\d+\]:5")
        self.assertRegex(text, r"plugin\[\d+\]:3")
        self.assertNotIn("CANARY", text)
        self.assertNotIn(temporary, text)

    def test_capture_never_formats_exceptions_and_ignores_unknown_source_paths(self):
        class PrivateError(ValueError):
            def __str__(self):
                raise AssertionError("Exception contents were inspected.")

        try:
            raise PrivateError("PRIVATE_ERROR_CANARY")
        except PrivateError as error:
            error.__cause__ = error
            captured = diagnostics.capture_worker_failure(
                error, artifact_paths=(), code_artifact_paths=()
            )
        self.assertEqual(captured, {"exceptions": ["ValueError"], "sites": []})

    def report(self, value):
        diagnostics.report_worker_failure(
            identity=SimpleNamespace(runtime_artifact_paths=("entry.py",)),
            affinity=SimpleNamespace(run_id="bound-run"),
            reason="worker_failed",
            diagnostics=value,
        )

    def test_untrusted_diagnostic_text_and_unbounded_coordinates_are_not_logged(self):
        for value in (
            {"exceptions": ["PRIVATE_CANARY"], "sites": []},
            {"exceptions": ["ValueError"], "sites": [["PRIVATE_CANARY", 0, 1]]},
            {"exceptions": ["ValueError"], "sites": [["plugin", 1, 1]]},
            {"exceptions": ["ValueError"], "sites": [["core", -1, 1]]},
            {"exceptions": ["ValueError"], "sites": [["plugin", True, 1]]},
            {"exceptions": ["ValueError"], "sites": [["plugin", 0, 1_000_001]]},
            {"exceptions": ["ValueError"] * 9, "sites": []},
            {"exceptions": ["ValueError"], "sites": [["plugin", 0, 1]] * 17},
            {"exceptions": ["ValueError"], "sites": [], "message": "PRIVATE_CANARY"},
        ):
            with self.subTest(value=value), self.assertNoLogs(diagnostics._LOGGER):
                self.report(value)

    def test_logger_failure_cannot_replace_original_failure(self):
        with patch.object(diagnostics._LOGGER, "warning", side_effect=RuntimeError("canary")):
            self.report({"exceptions": ["ValueError"], "sites": [["plugin", 0, 3]]})


if __name__ == "__main__":
    unittest.main()
