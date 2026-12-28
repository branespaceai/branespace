from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.memory.execution.callback_contracts import (
    SequentialMemoryRecallUnavailable,
)
from tests.support.agents.sequential.runtime import sequential_runtime_fixture


class SequentialAgentMemoryCurrentnessTests(unittest.TestCase):
    def test_recall_binds_execution_storage_once_before_intent_without_opening_it(self):
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                memory_mode="bound",
                handler_source=(
                    "def handle(request, context):\n"
                    "    return {'schema_version': 1, 'output': []}\n"
                ),
            ) as arranged,
        ):
            owner = arranged.memory_owners.recall_owner
            metadata = arranged.mounted_runtime.loading_result._publication_metadata
            with (
                closing(RunStorage(metadata.storage_provider, metadata.history)) as storage,
                closing(RunStorage(metadata.storage_provider, metadata.history)) as foreign,
                patch.object(
                    type(metadata.storage_provider),
                    "phase_session",
                    side_effect=AssertionError("local binding opened storage"),
                ),
            ):
                owner._bind_run_storage(storage)
                owner._bind_run_storage(storage)
                with self.assertRaises(SequentialMemoryRecallUnavailable):
                    owner._bind_run_storage(foreign)
                self.assertIs(owner._storage, storage)
                owner.retire_unused_for_host_freeze()
                with self.assertRaises(SequentialMemoryRecallUnavailable):
                    owner._bind_run_storage(storage)


if __name__ == "__main__":
    unittest.main()
