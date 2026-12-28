from __future__ import annotations

import inspect
import json
import unittest
from dataclasses import asdict

from branespace.app.services.agents.runs.memory_aware.context import (
    AgentRunMemoryAwareProviderInvocationContext,
)
from tests.support.agents.memory_aware.context import (
    build_context,
    successful_model_result,
    text_blocks,
)


class MemoryAwareAgentContextSurfaceTests(unittest.TestCase):
    def test_recall_method_accepts_no_declared_semantic_argument(self) -> None:
        parameters = tuple(
            inspect.signature(
                AgentRunMemoryAwareProviderInvocationContext.recall_bound_memory
            ).parameters
        )
        self.assertEqual(parameters, ("self", "args", "kwargs"))


class MemoryAwareAgentBaseBlockTests(unittest.TestCase):
    def test_base_blocks_are_snapshotted_and_resolve_to_fresh_exact_text_payload(self) -> None:
        context, controller, model_calls, _recall_calls = build_context()
        mutable_block = {"type": "text", "text": "original base"}

        references = context.seal_base_blocks((mutable_block,))
        mutable_block["text"] = "mutated after sealing"
        result = context.invoke_bound_model_inference(references)
        snapshot = context._freeze_and_revoke()

        self.assertEqual(result, successful_model_result())
        self.assertEqual(len(model_calls), 1)
        payload, evidence = model_calls[0]
        self.assertIs(type(payload), dict)
        self.assertEqual(set(payload), {"schema_version", "input", "metadata"})
        self.assertIs(type(payload["input"]), list)
        self.assertEqual(payload["input"], [{"type": "text", "text": "original base"}])
        self.assertEqual(set(payload["input"][0]), {"type", "text"})
        self.assertEqual(payload["metadata"], {})
        self.assertNotIn("model", payload)
        self.assertNotIn("provider", payload)
        self.assertEqual(evidence.selected_base_block_count, 1)
        self.assertEqual(evidence.selected_memory_item_count, 0)
        self.assertTrue(snapshot.base_block_registration_completed)
        self.assertEqual(snapshot.base_block_count, 1)
        self.assertFalse(snapshot.poisoned)
        self.assertIsNotNone(snapshot.model_attempt)
        assert snapshot.model_attempt is not None
        self.assertEqual(snapshot.model_attempt.attempt_state, "succeeded")
        self.assertEqual(snapshot.model_attempt.provider_invocation_state, "succeeded")
        self.assertEqual(snapshot.model_attempt.child_model_invocation_id, "child-model-1")
        self.assertEqual(
            snapshot.model_attempt.event_links,
            (("event-1", 1), ("event-2", 2), ("event-3", 3), ("event-4", 4)),
        )
        self.assertNotIn("transient model content", json.dumps(asdict(snapshot)))
        controller.raise_stored_fatal()

    def test_keyword_blocks_are_valid_for_base_sealing(self) -> None:
        context, _controller, model_calls, _recall_calls = build_context()

        references = context.seal_base_blocks(blocks=text_blocks("keyword base"))
        context.invoke_bound_model_inference(references)

        self.assertEqual(
            model_calls[0][0]["input"],
            [{"type": "text", "text": "keyword base"}],
        )
        self.assertTrue(context._freeze_and_revoke().base_block_registration_completed)


if __name__ == "__main__":
    unittest.main()
