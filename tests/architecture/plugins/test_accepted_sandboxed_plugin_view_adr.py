from __future__ import annotations

import unittest
from inspect import Parameter, signature
from pathlib import Path

from branespace.app.services.extensions.views import tool_results
from branespace.app.services.feedback import commands
from tests.support.architecture.import_references import imported_module_names


class ToolResultStorageBoundaryTests(unittest.TestCase):
    def test_result_and_feedback_services_consume_interfaces(self) -> None:
        for module, operation in (
            (tool_results, tool_results.ToolViewResultService),
            (commands, commands.LocalFeedbackCommands),
        ):
            self.assertIs(
                signature(operation).parameters["storage_provider"].default, Parameter.empty
            )
            for imported in imported_module_names(Path(module.__file__)):
                self.assertFalse(imported.startswith("branespace.data_layer"), imported)
                self.assertFalse(imported.startswith("branespace.app.runtime.storage"), imported)
                self.assertFalse(
                    imported.startswith("branespace.bootstrap.adapters.object_store"), imported
                )


if __name__ == "__main__":
    unittest.main()
