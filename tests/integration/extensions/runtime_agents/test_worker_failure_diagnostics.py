"""Worker failure locations survive clean IPC closure without copying error content."""

import unittest
from types import SimpleNamespace

from branespace.app.runtime.agent_worker import diagnostics


class WorkerFailureDiagnosticsTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
