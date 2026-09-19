from __future__ import annotations

import copy
import inspect
import json
import threading
import unittest
from dataclasses import asdict
from typing import Any

from branespace.app.services.agents.runs.core.context import AgentRunBoundModelAttemptResult
from branespace.app.services.agents.runs.memory_aware.context import (
    AgentRunFrozenBaseBlockReference,
    AgentRunMemoryAwareContextUnavailable,
    AgentRunMemoryAwareProviderInvocationContext,
    AgentRunMemoryItemHandle,
    _AgentRunMemoryAwareHostModelAttemptResult,
    _AgentRunMemoryAwareInvocationController,
)
from branespace.app.services.agents.runs.memory_aware.dtos import (
    _AgentRunMemoryRecallHostResult,
)
from tests.support.agents.memory_aware.context import (
    UNAVAILABLE_REASON,
    build_context,
    child_event,
    closed_host_model_attempt,
    contributed_recall_result,
    successful_host_model_attempt,
    successful_model_result,
    text_blocks,
)


class MemoryAwareAgentModelLayoutTests(unittest.TestCase):
    def test_agent_controls_only_live_reference_order_and_host_gets_separate_evidence(self) -> None:
        host_recall_result = contributed_recall_result("memory one", "memory two")
        context, _controller, model_calls, _recall_calls = build_context(
            host_recall=lambda: host_recall_result
        )
        base = context.seal_base_blocks(text_blocks("system frame", "closing frame"))
        memory = context.recall_bound_memory()

        context.invoke_bound_model_inference(
            (base[0], memory.items[1].handle, memory.items[0].handle, base[1]),
            generation={"max_output_tokens": 32},
        )

        payload, evidence = model_calls[0]
        self.assertEqual(
            payload,
            {
                "schema_version": 1,
                "input": [
                    {"type": "text", "text": "system frame"},
                    {"type": "text", "text": "memory two"},
                    {"type": "text", "text": "memory one"},
                    {"type": "text", "text": "closing frame"},
                ],
                "generation": {"max_output_tokens": 32},
                "metadata": {},
            },
        )
        self.assertTrue(evidence.recall_attempted)
        self.assertEqual(evidence.base_block_count, 2)
        self.assertEqual(evidence.recall_slot_count, 1)
        self.assertEqual(evidence.recalled_memory_item_count, 2)
        self.assertEqual(evidence.selected_reference_count, 4)
        self.assertEqual(evidence.selected_base_block_count, 2)
        self.assertEqual(evidence.selected_memory_item_count, 2)
        self.assertEqual(evidence.slots[0].selected_item_count, 2)
        self.assertNotIn("memory one", repr(evidence))
        self.assertNotIn("memory two", repr(evidence))
        self.assertNotIn("handle", repr(evidence).lower())
        snapshot_json = json.dumps(asdict(context._freeze_and_revoke()))
        for content in ("system frame", "closing frame", "memory one", "memory two"):
            self.assertNotIn(content, snapshot_json)

    def test_keyword_layout_and_generation_are_valid(self) -> None:
        context, _controller, model_calls, _recall_calls = build_context()
        base = context.seal_base_blocks(text_blocks("keyword layout"))

        result = context.invoke_bound_model_inference(
            layout=base,
            generation={"max_output_tokens": 17},
        )

        self.assertEqual(result, successful_model_result())
        self.assertEqual(
            model_calls[0][0],
            {
                "schema_version": 1,
                "input": [{"type": "text", "text": "keyword layout"}],
                "generation": {"max_output_tokens": 17},
                "metadata": {},
            },
        )
        self.assertTrue(context._freeze_and_revoke().model_callback_completed)

    def test_recall_is_optional_and_base_only_model_inference_is_valid(self) -> None:
        context, _controller, model_calls, recall_calls = build_context()
        base = context.seal_base_blocks(text_blocks("base only"))

        context.invoke_bound_model_inference(base)
        snapshot = context._freeze_and_revoke()

        self.assertEqual(recall_calls, [])
        self.assertEqual(model_calls[0][0]["input"], [{"type": "text", "text": "base only"}])
        self.assertEqual(snapshot.recall_callback_attempt_count, 0)
        self.assertTrue(snapshot.model_callback_completed)
        self.assertFalse(snapshot.poisoned)
        self.assertIsNotNone(snapshot.selection_evidence)
        assert snapshot.selection_evidence is not None
        self.assertFalse(snapshot.selection_evidence.recall_attempted)

    def test_distinct_equal_text_memory_handles_are_both_valid(self) -> None:
        context, _controller, model_calls, _recall_calls = build_context(
            host_recall=lambda: contributed_recall_result("same", "same")
        )
        context.seal_base_blocks(text_blocks("base"))
        recall = context.recall_bound_memory()

        context.invoke_bound_model_inference((recall.items[0].handle, recall.items[1].handle))

        self.assertIsNot(recall.items[0].handle, recall.items[1].handle)
        self.assertEqual(
            model_calls[0][0]["input"],
            [{"type": "text", "text": "same"}, {"type": "text", "text": "same"}],
        )

    def test_duplicate_exact_reference_is_rejected_and_poisons_model(self) -> None:
        context, _controller, model_calls, _recall_calls = build_context()
        reference = context.seal_base_blocks(text_blocks("base"))[0]

        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            context.invoke_bound_model_inference((reference, reference))
        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            context.invoke_bound_model_inference((reference,))

        snapshot = context._freeze_and_revoke()
        self.assertEqual(snapshot.model_callback_attempt_count, 1)
        self.assertFalse(snapshot.model_callback_completed)
        self.assertTrue(snapshot.poisoned)
        self.assertEqual(model_calls, [])

    def test_empty_raw_forged_and_copied_layout_entries_are_rejected(self) -> None:
        cases = (
            ("empty", lambda base, _memory: ()),
            ("raw", lambda _base, _memory: ("raw text",)),
            ("forged base", lambda _base, _memory: (AgentRunFrozenBaseBlockReference(),)),
            ("forged memory", lambda _base, _memory: (AgentRunMemoryItemHandle(),)),
            ("copied base", lambda base, _memory: (copy.copy(base),)),
            ("copied memory", lambda _base, memory: (copy.copy(memory),)),
        )
        for name, layout_factory in cases:
            with self.subTest(name=name):
                context, _controller, model_calls, _recall_calls = build_context(
                    host_recall=lambda: contributed_recall_result("memory")
                )
                base = context.seal_base_blocks(text_blocks("base"))[0]
                memory = context.recall_bound_memory().items[0].handle
                layout = layout_factory(base, memory)
                with self.assertRaisesRegex(
                    AgentRunMemoryAwareContextUnavailable,
                    "^Memory-aware agent run context unavailable\\.$",
                ):
                    context.invoke_bound_model_inference(layout)  # type: ignore[arg-type]
                self.assertEqual(model_calls, [])
                self.assertTrue(context._freeze_and_revoke().poisoned)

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

    def test_invalid_generation_is_closed_and_no_model_or_provider_override_exists(self) -> None:
        context, _controller, model_calls, _recall_calls = build_context()
        base = context.seal_base_blocks(text_blocks("base"))

        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            context.invoke_bound_model_inference(
                base,
                generation={"model": "forbidden", "max_output_tokens": 10},
            )

        self.assertEqual(model_calls, [])
        self.assertTrue(context._freeze_and_revoke().poisoned)
        for method in (
            AgentRunMemoryAwareProviderInvocationContext.invoke_bound_model_inference,
            _AgentRunMemoryAwareInvocationController.invoke_bound_model_inference,
        ):
            parameters = inspect.signature(method).parameters
            self.assertEqual(tuple(parameters), ("self", "args", "kwargs"))
            self.assertNotIn("model", parameters)
            self.assertNotIn("provider", parameters)
            self.assertNotIn("route", parameters)

    def test_malformed_or_routing_override_arguments_consume_and_poison_model_attempt(
        self,
    ) -> None:
        probes = (
            (
                "model override",
                lambda context, base: context.invoke_bound_model_inference(base, model="x"),
            ),
            (
                "provider override",
                lambda context, base: context.invoke_bound_model_inference(base, provider="x"),
            ),
            (
                "route override",
                lambda context, base: context.invoke_bound_model_inference(base, route="x"),
            ),
            (
                "extra positional",
                lambda context, base: context.invoke_bound_model_inference(base, None),
            ),
            (
                "duplicate layout",
                lambda context, base: context.invoke_bound_model_inference(base, layout=base),
            ),
            (
                "missing layout",
                lambda context, _base: context.invoke_bound_model_inference(
                    generation={"max_output_tokens": 1}
                ),
            ),
        )
        for name, probe in probes:
            with self.subTest(name=name):
                context, _controller, model_calls, _recall_calls = build_context()
                base = context.seal_base_blocks(text_blocks("base"))

                with self.assertRaisesRegex(
                    AgentRunMemoryAwareContextUnavailable,
                    "^Memory-aware agent run context unavailable\\.$",
                ):
                    probe(context, base)
                with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
                    context.invoke_bound_model_inference(base)

                snapshot = context._freeze_and_revoke()
                self.assertEqual(snapshot.model_callback_attempt_count, 1)
                self.assertFalse(snapshot.model_callback_completed)
                self.assertTrue(snapshot.poisoned)
                self.assertEqual(model_calls, [])


class MemoryAwareAgentModelAttemptTests(unittest.TestCase):
    def test_strict_child_state_prefix_and_child_identity_matrix_is_exact(self) -> None:
        accepted = (
            ("succeeded", "succeeded", True, 4),
            ("failed", "provider_failed", True, 4),
            ("response_invalid", "response_invalid", True, 4),
            ("request_invalid", "unavailable", False, 0),
            ("authority_denied", "unavailable", False, 0),
            ("authority_denied", "unavailable", True, 1),
            ("authority_denied", "unavailable", True, 2),
            ("unavailable", "unavailable", False, 0),
            ("unavailable", "unavailable", True, 0),
            ("unavailable", "unavailable", True, 1),
            ("unavailable", "unavailable", True, 2),
            ("provenance_invalid", "unavailable", True, 1),
            ("provenance_invalid", "unavailable", True, 2),
            ("provenance_invalid", "unavailable", True, 3),
            ("outcome_unknown", "unavailable", True, 0),
            ("outcome_unknown", "unavailable", True, 1),
            ("outcome_unknown", "unavailable", True, 2),
            ("outcome_unknown", "unavailable", True, 3),
        )
        for attempt_state, provider_state, has_child_id, event_count in accepted:
            with self.subTest(
                accepted=True,
                attempt_state=attempt_state,
                has_child_id=has_child_id,
                event_count=event_count,
            ):
                attempt = closed_host_model_attempt(
                    attempt_state=attempt_state,
                    provider_invocation_state=provider_state,
                    event_count=event_count,
                    child_model_invocation_id=("child-model-closed" if has_child_id else None),
                )
                self.assertEqual(attempt.attempt_evidence.attempt_state, attempt_state)
                self.assertEqual(
                    sum(link is not None for link in attempt.attempt_evidence.event_links),
                    event_count,
                )

        rejected = (
            ("succeeded", "succeeded", True, 3),
            ("failed", "provider_failed", True, 3),
            ("response_invalid", "response_invalid", True, 3),
            ("request_invalid", "unavailable", True, 0),
            ("authority_denied", "unavailable", True, 0),
            ("unavailable", "unavailable", True, 3),
            ("provenance_invalid", "unavailable", True, 0),
            ("outcome_unknown", "unavailable", False, 0),
        )
        for attempt_state, provider_state, has_child_id, event_count in rejected:
            with (
                self.subTest(
                    accepted=False,
                    attempt_state=attempt_state,
                    has_child_id=has_child_id,
                    event_count=event_count,
                ),
                self.assertRaisesRegex(
                    ValueError,
                    "Memory-aware bound model attempt unavailable",
                ),
            ):
                closed_host_model_attempt(
                    attempt_state=attempt_state,
                    provider_invocation_state=provider_state,
                    event_count=event_count,
                    child_model_invocation_id=("child-model-closed" if has_child_id else None),
                )

    def test_strict_child_event_link_ids_must_be_distinct(self) -> None:
        with self.assertRaisesRegex(
            ValueError,
            "Memory-aware bound model attempt unavailable",
        ):
            _AgentRunMemoryAwareHostModelAttemptResult.from_agent_run_attempt(
                AgentRunBoundModelAttemptResult(
                    attempt_state="succeeded",
                    provider_result=successful_model_result(),
                    child_model_invocation_id="child-model-duplicate-events",
                    intent_event=child_event(1),
                    started_event=child_event(2, event_id="event-1"),
                    terminal_event=child_event(3),
                    trace_event=child_event(4),
                )
            )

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

    def test_reentrant_model_poison_denies_result_but_retains_attempt_provenance(self) -> None:
        context: AgentRunMemoryAwareProviderInvocationContext
        base: tuple[AgentRunFrozenBaseBlockReference, ...]
        host_calls = 0

        def host_model(
            _payload: dict[str, Any],
            _evidence: object,
        ) -> _AgentRunMemoryAwareHostModelAttemptResult:
            nonlocal host_calls
            host_calls += 1
            with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
                context.invoke_bound_model_inference(base)
            return successful_host_model_attempt()

        context, _controller, _model_calls, _recall_calls = build_context(host_model=host_model)
        base = context.seal_base_blocks(text_blocks("base"))

        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            context.invoke_bound_model_inference(base)

        snapshot = context._freeze_and_revoke()
        self.assertEqual(host_calls, 1)
        self.assertEqual(snapshot.model_callback_attempt_count, 1)
        self.assertTrue(snapshot.model_callback_completed)
        self.assertIsNotNone(snapshot.model_attempt)
        assert snapshot.model_attempt is not None
        self.assertEqual(snapshot.model_attempt.attempt_state, "succeeded")
        self.assertEqual(snapshot.model_attempt.child_model_invocation_id, "child-model-1")
        self.assertNotIn("transient model content", json.dumps(asdict(snapshot)))
        self.assertTrue(snapshot.poisoned)

    def test_reentrant_recall_poison_denies_result_but_retains_fanout_provenance(self) -> None:
        context: AgentRunMemoryAwareProviderInvocationContext
        host_calls = 0
        private_memory = "late private memory result"

        def host_recall() -> _AgentRunMemoryRecallHostResult:
            nonlocal host_calls
            host_calls += 1
            with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
                context.recall_bound_memory()
            return contributed_recall_result(private_memory)

        context, controller, model_calls, _recall_calls = build_context(host_recall=host_recall)
        context.seal_base_blocks(text_blocks("base"))

        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            context.recall_bound_memory()

        snapshot = context._freeze_and_revoke()
        self.assertEqual(host_calls, 1)
        self.assertEqual(snapshot.recall_callback_attempt_count, 1)
        self.assertTrue(snapshot.recall_callback_completed)
        self.assertEqual(snapshot.recall_fanout_state, "succeeded")
        self.assertEqual(snapshot.recall_slot_count, 1)
        self.assertEqual(snapshot.recalled_memory_item_count, 1)
        self.assertNotIn(private_memory, json.dumps(asdict(snapshot)))
        self.assertTrue(snapshot.poisoned)
        self.assertEqual(controller._memory_items, {})
        self.assertEqual(model_calls, [])

    def test_ordinary_host_exception_is_masked_and_not_stored_as_fatal(self) -> None:
        def host_recall() -> _AgentRunMemoryRecallHostResult:
            raise RuntimeError("private host failure detail")

        context, controller, model_calls, _recall_calls = build_context(host_recall=host_recall)
        context.seal_base_blocks(text_blocks("base"))

        with self.assertRaisesRegex(
            AgentRunMemoryAwareContextUnavailable,
            "^Memory-aware agent run context unavailable\\.$",
        ) as raised:
            context.recall_bound_memory()

        self.assertNotIn("private host failure detail", str(raised.exception))
        snapshot = context._freeze_and_revoke()
        self.assertTrue(snapshot.poisoned)
        self.assertFalse(snapshot.fatal_stored)
        controller.raise_stored_fatal()
        self.assertEqual(model_calls, [])

    def test_second_model_attempt_poisons_completed_first_attempt(self) -> None:
        context, _controller, model_calls, _recall_calls = build_context()
        base = context.seal_base_blocks(text_blocks("base"))
        context.invoke_bound_model_inference(base)

        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            context.invoke_bound_model_inference(base)

        snapshot = context._freeze_and_revoke()
        self.assertEqual(len(model_calls), 1)
        self.assertEqual(snapshot.model_callback_attempt_count, 1)
        self.assertTrue(snapshot.model_callback_completed)
        self.assertTrue(snapshot.poisoned)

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

    def test_non_exception_baseexception_is_sticky_if_provider_catches_it(self) -> None:
        class FatalSignal(BaseException):
            pass

        fatal = FatalSignal("private fatal detail")

        def host_recall() -> _AgentRunMemoryRecallHostResult:
            raise fatal

        context, controller, _model_calls, _recall_calls = build_context(host_recall=host_recall)
        context.seal_base_blocks(text_blocks("base"))

        with self.assertRaises(FatalSignal) as raised:
            context.recall_bound_memory()
        self.assertIs(raised.exception, fatal)
        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            context.recall_bound_memory()
        snapshot = context._freeze_and_revoke()
        self.assertTrue(snapshot.poisoned)
        self.assertTrue(snapshot.fatal_stored)
        self.assertNotIn("private fatal detail", repr(snapshot))
        with self.assertRaises(FatalSignal) as reraised:
            controller.raise_stored_fatal()
        self.assertIs(reraised.exception, fatal)
        with self.assertRaises(FatalSignal) as context_reraised:
            context._raise_stored_fatal()
        self.assertIs(context_reraised.exception, fatal)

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
