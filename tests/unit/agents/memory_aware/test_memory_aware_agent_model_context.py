from __future__ import annotations

import json
import threading
import unittest
from dataclasses import asdict
from typing import Any

from branespace.app.services.agents.runs.memory_aware.context import (
    AgentRunMemoryAwareContextUnavailable,
)
from tests.support.agents.memory_aware.context import (
    UNAVAILABLE_REASON,
    build_context,
    closed_host_model_attempt,
    contributed_recall_result,
    text_blocks,
)


class MemoryAwareAgentModelLayoutTests(unittest.TestCase):
    def test_foreign_and_stale_handles_are_rejected(self) -> None:
        origin, _origin_controller, _origin_model_calls, _origin_recall_calls = build_context(
            host_recall=lambda: contributed_recall_result("foreign memory")
        )
        origin.seal_base_blocks(text_blocks("origin"))
        foreign_handle = origin.recall_bound_memory().items[0].handle
        origin._freeze_and_revoke()

        destination, _controller, model_calls, _recall_calls = build_context()
        destination.seal_base_blocks(text_blocks("destination"))
        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            destination.invoke_bound_model_inference((foreign_handle,))

        self.assertEqual(model_calls, [])
        self.assertTrue(destination._freeze_and_revoke().poisoned)


class MemoryAwareAgentModelAttemptTests(unittest.TestCase):
    def test_failure_and_unknown_attempts_preserve_content_free_exact_provenance(
        self,
    ) -> None:
        cases = (
            ("failed", "provider_failed", 4),
            ("response_invalid", "response_invalid", 4),
            ("outcome_unknown", "unavailable", 2),
        )
        for attempt_state, provider_state, event_count in cases:
            with self.subTest(attempt_state=attempt_state):
                host_attempt = closed_host_model_attempt(
                    attempt_state=attempt_state,
                    provider_invocation_state=provider_state,
                    event_count=event_count,
                )
                context, _controller, _model_calls, _recall_calls = build_context(
                    host_model=lambda _payload, _evidence, result=host_attempt: result
                )
                base = context.seal_base_blocks(text_blocks("private base content"))

                provider_visible = context.invoke_bound_model_inference(base)
                snapshot = context._freeze_and_revoke()

                self.assertIs(provider_visible, host_attempt.provider_result)
                self.assertTrue(snapshot.model_callback_completed)
                self.assertIs(snapshot.model_attempt, host_attempt.attempt_evidence)
                assert snapshot.model_attempt is not None
                self.assertEqual(snapshot.model_attempt.attempt_state, attempt_state)
                self.assertEqual(snapshot.model_attempt.provider_invocation_state, provider_state)
                self.assertEqual(
                    snapshot.model_attempt.child_model_invocation_id,
                    "child-model-closed",
                )
                self.assertEqual(
                    snapshot.model_attempt.event_links,
                    tuple((f"event-{sequence}", sequence) for sequence in range(1, event_count + 1))
                    + ((None,) * (4 - event_count)),
                )
                snapshot_json = json.dumps(asdict(snapshot))
                for private_content in (
                    "private base content",
                    "private provider failure detail",
                    "private trace detail",
                ):
                    self.assertNotIn(private_content, snapshot_json)


class MemoryAwareAgentStateSafetyTests(unittest.TestCase):
    def test_cross_thread_base_attempt_poisons_without_reading_blocks(self) -> None:
        context, _controller, model_calls, recall_calls = build_context()
        errors: list[BaseException] = []

        def seal() -> None:
            try:
                context.seal_base_blocks(text_blocks("must not be read"))
            except BaseException as exc:
                errors.append(exc)

        thread = threading.Thread(target=seal)
        thread.start()
        thread.join()

        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            context.seal_base_blocks(text_blocks("owner retry"))
        snapshot = context._freeze_and_revoke()
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], AgentRunMemoryAwareContextUnavailable)
        self.assertEqual(snapshot.base_block_registration_attempt_count, 0)
        self.assertTrue(snapshot.poisoned)
        self.assertEqual(model_calls, [])
        self.assertEqual(recall_calls, [])

    def test_cross_thread_model_attempt_poisons_without_host_work(self) -> None:
        context, _controller, model_calls, _recall_calls = build_context()
        base = context.seal_base_blocks(text_blocks("base"))
        errors: list[BaseException] = []

        def invoke() -> None:
            try:
                context.invoke_bound_model_inference(base)
            except BaseException as exc:
                errors.append(exc)

        thread = threading.Thread(target=invoke)
        thread.start()
        thread.join()

        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            context.invoke_bound_model_inference(base)
        snapshot = context._freeze_and_revoke()
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], AgentRunMemoryAwareContextUnavailable)
        self.assertEqual(str(errors[0]), UNAVAILABLE_REASON)
        self.assertEqual(snapshot.model_callback_attempt_count, 0)
        self.assertTrue(snapshot.poisoned)
        self.assertEqual(model_calls, [])

    def test_freeze_is_idempotent_clears_callbacks_and_content_and_stales_references(self) -> None:
        context, controller, _model_calls, _recall_calls = build_context(
            host_recall=lambda: contributed_recall_result("private memory")
        )
        base = context.seal_base_blocks(text_blocks("private base"))
        memory = context.recall_bound_memory().items[0].handle

        before = context._freeze_and_revoke()
        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            context.invoke_bound_model_inference((base[0], memory))
        after = context._freeze_and_revoke()

        self.assertIs(before, after)
        self.assertFalse(after.poisoned)
        self.assertEqual(controller._base_blocks, {})
        self.assertEqual(controller._memory_items, {})
        self.assertEqual(controller._recall_slots, ())
        self.assertEqual(controller._host_recall_callback.__name__, "_revoked_recall_callback")
        self.assertEqual(controller._host_model_callback.__name__, "_revoked_model_callback")
        self.assertNotIn("private base", repr(after))
        self.assertNotIn("private memory", repr(after))
        self.assertNotIn("private base", json.dumps(asdict(after)))
        self.assertNotIn("private memory", json.dumps(asdict(after)))

    def test_model_host_baseexception_is_sticky_and_never_becomes_ordinary_failure(self) -> None:
        fatal = KeyboardInterrupt("private interrupt detail")

        def host_model(_payload: dict[str, Any], _evidence: object) -> object:
            raise fatal

        context, controller, _model_calls, _recall_calls = build_context(host_model=host_model)
        base = context.seal_base_blocks(text_blocks("base"))

        with self.assertRaises(KeyboardInterrupt) as raised:
            context.invoke_bound_model_inference(base)
        self.assertIs(raised.exception, fatal)
        snapshot = context._freeze_and_revoke()
        self.assertTrue(snapshot.fatal_stored)
        self.assertFalse(snapshot.model_callback_completed)
        with self.assertRaises(KeyboardInterrupt) as reraised:
            controller.raise_stored_fatal()
        self.assertIs(reraised.exception, fatal)


if __name__ == "__main__":
    unittest.main()
