from __future__ import annotations

import copy
import pickle
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential.memory_currentness import (
    SequentialADR121MemoryPairCurrentness,
)
from branespace.data_layer.sqlite.plugins import active_generation_fences
from tests.support.agents.sequential_runtime import sequential_runtime_fixture


class SequentialAgentMemoryCurrentnessTests(unittest.TestCase):
    def test_fixture_releases_initial_generation_fence_before_execution(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(active_generation_fences, "_BUSY_TIMEOUT_MS", 100),
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                memory_mode="bound",
            ) as arranged,
        ):
            fence = active_generation_fences.acquire_memory_active_generation_exclusive_scope_fence(
                app_home=arranged.app_home,
                provider_plugin_id=arranged.binding.payload["memory_plugin_id"],
                memory_scope_id=arranged.binding.payload["memory_scope_id"],
            )
            fence.release()

    def test_exact_sequential_pair_survives_unused_recall_retirement(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                memory_mode="bound",
            ) as arranged,
        ):
            owners = arranged.memory_owners
            self.assertIsNotNone(owners)
            assert owners is not None
            proof = owners.currentness

            self.assertIs(type(proof), SequentialADR121MemoryPairCurrentness)
            self.assertNotIn(str(arranged.app_home), repr(proof))
            with self.assertRaisesRegex(TypeError, "noncopyable"):
                copy.copy(proof)
            with self.assertRaisesRegex(TypeError, "nonserializable"):
                pickle.dumps(proof)
            self.assertTrue(all(not path.exists() for path in arranged.memory_call_logs))
            self.assertIsNone(owners.recall_revalidate())

            owners.recall_owner.retire_unused_for_host_freeze()

            self.assertIsNone(owners.recall_revalidate())
            self.assertTrue(all(not path.exists() for path in arranged.memory_call_logs))

            owners.observe_owner.revoke()

            self.assertEqual(owners.recall_revalidate(), "unavailable")
            self.assertTrue(all(not path.exists() for path in arranged.memory_call_logs))


if __name__ == "__main__":
    unittest.main()
