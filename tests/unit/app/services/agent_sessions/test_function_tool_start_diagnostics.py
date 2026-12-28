"""Content-free diagnostics never replace canonical Run failure handling."""

import unittest
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.preparation.session import (
    diagnostics as subject,
)


class FunctionToolStartDiagnosticsTests(unittest.TestCase):
    def test_logging_failure_cannot_interrupt_terminalization(self):
        with patch.object(subject._LOGGER, "warning", side_effect=OSError("logging unavailable")):
            subject.report_run_failure(turn_id="local-turn-id", stage="initial")


if __name__ == "__main__":
    unittest.main()
