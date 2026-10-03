"""Worker failure locations survive clean IPC closure without copying error content."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.agent_worker import diagnostics
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerHandlerFailedError,
    launch_agent_run_sequential_worker,
)
from tests.integration.extensions.runtime_agents.worker_protocol_fixtures import _semantic_input
from tests.support.agents.sequential.worker import stage_sequential_worker_recipe


class WorkerFailureDiagnosticsTests(unittest.TestCase):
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
                session.execute(semantic_input=_semantic_input(), host_callbacks=object())
            self.assertIsNotNone(session.clean_termination_evidence)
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
