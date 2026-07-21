from __future__ import annotations

import copy
import inspect
import json
import pickle
import threading
import unittest
from dataclasses import asdict
from typing import Any

from branespace.app.services.agent_runs.context import AgentRunBoundModelAttemptResult
from branespace.app.services.agent_runs.memory_aware_context import (
    AgentRunFrozenBaseBlockReference,
    AgentRunMemoryAwareContextUnavailable,
    AgentRunMemoryAwareOperationBindingContext,
    AgentRunMemoryAwareProviderInvocationContext,
    AgentRunMemoryItemHandle,
    AgentRunMemoryRecallItem,
    AgentRunMemoryRecallResult,
    AgentRunMemoryRecallSlot,
    _AgentRunMemoryAwareHostModelAttemptResult,
    _AgentRunMemoryAwareInvocationController,
    _AgentRunMemoryRecallHostItem,
    _AgentRunMemoryRecallHostResult,
    _AgentRunMemoryRecallHostSlot,
)
from branespace.app.services.model_inference.dtos import BoundModelInferenceInvocationResult
from branespace.kernel.domain.events import Event
from branespace.kernel.domain.memory_aware_agent_runs import (
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_RECALL_MAX_ITEM_COUNT,
    MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS,
)

BINDING_DIGEST = "sha256:" + ("7" * 64)
UNAVAILABLE_REASON = "Memory-aware agent run context unavailable."


def binding_context() -> AgentRunMemoryAwareOperationBindingContext:
    return AgentRunMemoryAwareOperationBindingContext(
        schema_version=1,
        execution_profile=AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
        binding_digest=BINDING_DIGEST,
    )


def text_blocks(*texts: str) -> tuple[dict[str, str], ...]:
    return tuple({"type": "text", "text": text} for text in texts)


def successful_model_result() -> BoundModelInferenceInvocationResult:
    return BoundModelInferenceInvocationResult(
        invocation_state="succeeded",
        invocation_reason="model response valid",
        response_envelope={"data": "transient model content"},
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
        trace_state="recorded",
        trace_reason="trace event recorded.",
        trace_event_id="event-4",
        trace_event_sequence=4,
    )


def child_event(sequence: int, *, event_id: str | None = None) -> Event:
    return Event(
        sequence=sequence,
        id=event_id or f"event-{sequence}",
        event_type=f"test.agent.child.event_{sequence}",
        actor_id="agent.plugin",
        source="kernel.agent.runtime",
        payload={},
        created_at="2026-07-19T00:00:00Z",
    )


def successful_host_model_attempt() -> _AgentRunMemoryAwareHostModelAttemptResult:
    return _AgentRunMemoryAwareHostModelAttemptResult.from_agent_run_attempt(
        AgentRunBoundModelAttemptResult(
            attempt_state="succeeded",
            provider_result=successful_model_result(),
            child_model_invocation_id="child-model-1",
            intent_event=child_event(1),
            started_event=child_event(2),
            terminal_event=child_event(3),
            trace_event=child_event(4),
        )
    )


def closed_host_model_attempt(
    *,
    attempt_state: str,
    provider_invocation_state: str,
    event_count: int,
    child_model_invocation_id: str | None = "child-model-closed",
) -> _AgentRunMemoryAwareHostModelAttemptResult:
    events = tuple(child_event(sequence) for sequence in range(1, event_count + 1))
    trace_event = events[3] if event_count == 4 else None
    provider_result = BoundModelInferenceInvocationResult(
        invocation_state=provider_invocation_state,
        invocation_reason=f"private {attempt_state} diagnostic",
        response_envelope=(
            {"data": "transient successful model content"}
            if provider_invocation_state == "succeeded"
            else None
        ),
        provider_error_type="PrivateProviderError",
        provider_error_reason="private provider failure detail",
        response_error=None,
        trace_state="recorded" if trace_event is not None else "failed",
        trace_reason="private trace detail",
        trace_event_id=trace_event.id if trace_event is not None else None,
        trace_event_sequence=trace_event.sequence if trace_event is not None else None,
    )
    return _AgentRunMemoryAwareHostModelAttemptResult.from_agent_run_attempt(
        AgentRunBoundModelAttemptResult(
            attempt_state=attempt_state,
            provider_result=provider_result,
            child_model_invocation_id=child_model_invocation_id,
            intent_event=events[0] if event_count >= 1 else None,
            started_event=events[1] if event_count >= 2 else None,
            terminal_event=events[2] if event_count >= 3 else None,
            trace_event=trace_event,
        )
    )


def empty_recall_result() -> _AgentRunMemoryRecallHostResult:
    return _AgentRunMemoryRecallHostResult(
        fanout_state="succeeded",
        slots=(),
        items=(),
    )


def contributed_recall_result(
    *texts: str,
    provider_id: str = "memory.provider.alpha",
    provider_plugin_id: str = "memory.plugin.alpha",
    participant_ordinal: int = 0,
    participant_required: bool = True,
) -> _AgentRunMemoryRecallHostResult:
    return _AgentRunMemoryRecallHostResult(
        fanout_state="succeeded",
        slots=(
            _AgentRunMemoryRecallHostSlot(
                provider_id=provider_id,
                provider_plugin_id=provider_plugin_id,
                participant_ordinal=participant_ordinal,
                participant_required=participant_required,
                slot_state="contributed",
                item_count=len(texts),
            ),
        ),
        items=tuple(
            _AgentRunMemoryRecallHostItem(
                provider_id=provider_id,
                provider_plugin_id=provider_plugin_id,
                participant_ordinal=participant_ordinal,
                item_ordinal=item_ordinal,
                text=text,
            )
            for item_ordinal, text in enumerate(texts)
        ),
    )


def build_context(
    *,
    host_recall: Any | None = None,
    host_model: Any | None = None,
) -> tuple[
    AgentRunMemoryAwareProviderInvocationContext,
    _AgentRunMemoryAwareInvocationController,
    list[tuple[dict[str, Any], object]],
    list[None],
]:
    model_calls: list[tuple[dict[str, Any], object]] = []
    recall_calls: list[None] = []

    if host_recall is None:

        def host_recall() -> _AgentRunMemoryRecallHostResult:
            recall_calls.append(None)
            return empty_recall_result()

    if host_model is None:

        def host_model(
            payload: dict[str, Any],
            evidence: object,
        ) -> _AgentRunMemoryAwareHostModelAttemptResult:
            model_calls.append((copy.deepcopy(payload), evidence))
            return successful_host_model_attempt()

    controller = _AgentRunMemoryAwareInvocationController(
        host_recall_callback=host_recall,
        host_model_callback=host_model,
    )
    context = AgentRunMemoryAwareProviderInvocationContext(
        operation_binding_context=binding_context(),
        controller=controller,
    )
    return context, controller, model_calls, recall_calls


class MemoryAwareAgentContextSurfaceTests(unittest.TestCase):
    def test_context_exposes_exact_restricted_provider_surface(self) -> None:
        context, _controller, _model_calls, _recall_calls = build_context()

        public_surface = {
            name
            for name in dir(AgentRunMemoryAwareProviderInvocationContext)
            if not name.startswith("_")
        }
        self.assertEqual(
            public_surface,
            {
                "operation_binding_context",
                "seal_base_blocks",
                "recall_bound_memory",
                "invoke_bound_model_inference",
            },
        )
        self.assertIs(context.operation_binding_context, context.operation_binding_context)
        self.assertEqual(context.operation_binding_context.binding_digest, BINDING_DIGEST)
        for forbidden in (
            "invoke_capability",
            "provider_id",
            "model_id",
            "require_secret",
            "require_connection",
            "database",
            "transaction",
            "append_event",
            "create_job",
            "create_run",
            "create_move",
        ):
            self.assertFalse(hasattr(context, forbidden), forbidden)

    def test_recall_method_accepts_no_declared_semantic_argument(self) -> None:
        parameters = tuple(
            inspect.signature(
                AgentRunMemoryAwareProviderInvocationContext.recall_bound_memory
            ).parameters
        )
        self.assertEqual(parameters, ("self", "args", "kwargs"))

    def test_operation_binding_context_is_closed_and_exact(self) -> None:
        with self.assertRaisesRegex(ValueError, "schema_version"):
            AgentRunMemoryAwareOperationBindingContext(
                schema_version=True,
                execution_profile=AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
                binding_digest=BINDING_DIGEST,
            )
        with self.assertRaisesRegex(ValueError, "execution_profile"):
            AgentRunMemoryAwareOperationBindingContext(
                schema_version=1,
                execution_profile="agent.run.single_move.model_only.v1",
                binding_digest=BINDING_DIGEST,
            )
        with self.assertRaisesRegex(ValueError, "sha256"):
            AgentRunMemoryAwareOperationBindingContext(
                schema_version=1,
                execution_profile=AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
                binding_digest="sha256:ABC",
            )

    def test_opaque_references_are_identity_only_repr_hidden_and_nonserializable(self) -> None:
        context, _controller, _model_calls, _recall_calls = build_context()
        base_reference = context.seal_base_blocks(text_blocks("base secret"))[0]
        recall = context.recall_bound_memory()
        self.assertEqual(recall.items, ())
        memory_handle = AgentRunMemoryItemHandle()

        for reference, secret in (
            (base_reference, "base secret"),
            (memory_handle, "memory secret"),
        ):
            self.assertNotIn(secret, repr(reference))
            self.assertNotIn("0x", repr(reference))
            with self.assertRaises(TypeError):
                json.dumps(reference)
            with self.assertRaisesRegex(TypeError, "not serializable"):
                pickle.dumps(reference)
            self.assertIsNot(copy.copy(reference), reference)
            self.assertIsNot(copy.deepcopy(reference), reference)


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

    def test_base_seal_parser_consumes_and_poisons_malformed_or_override_attempts(
        self,
    ) -> None:
        probes = (
            ("missing blocks", lambda context, blocks: context.seal_base_blocks()),
            (
                "extra positional",
                lambda context, blocks: context.seal_base_blocks(blocks, blocks),
            ),
            (
                "duplicate blocks",
                lambda context, blocks: context.seal_base_blocks(blocks, blocks=blocks),
            ),
            (
                "model override",
                lambda context, blocks: context.seal_base_blocks(blocks, model="x"),
            ),
            (
                "provider override",
                lambda context, blocks: context.seal_base_blocks(blocks, provider="x"),
            ),
            (
                "route override",
                lambda context, blocks: context.seal_base_blocks(blocks, route="x"),
            ),
        )
        for name, probe in probes:
            with self.subTest(name=name):
                context, _controller, model_calls, recall_calls = build_context()
                blocks = text_blocks("must not be parsed twice")

                with self.assertRaisesRegex(
                    AgentRunMemoryAwareContextUnavailable,
                    "^Memory-aware agent run context unavailable\\.$",
                ):
                    probe(context, blocks)
                with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
                    context.seal_base_blocks(blocks)

                snapshot = context._freeze_and_revoke()
                self.assertEqual(snapshot.base_block_registration_attempt_count, 1)
                self.assertFalse(snapshot.base_block_registration_completed)
                self.assertTrue(snapshot.poisoned)
                self.assertEqual(model_calls, [])
                self.assertEqual(recall_calls, [])

        for method in (
            AgentRunMemoryAwareProviderInvocationContext.seal_base_blocks,
            _AgentRunMemoryAwareInvocationController.seal_base_blocks,
        ):
            self.assertEqual(
                tuple(inspect.signature(method).parameters),
                ("self", "args", "kwargs"),
            )

    def test_base_sealing_requires_one_nonempty_tuple_of_exact_text_blocks(self) -> None:
        malformed_values: tuple[object, ...] = (
            [],
            (),
            ({"type": "image", "text": "x"},),
            ({"type": "text", "text": ""},),
            ({"type": "text", "text": "x", "provider_id": "forbidden"},),
        )
        for malformed in malformed_values:
            with self.subTest(malformed=malformed):
                context, _controller, model_calls, recall_calls = build_context()
                with self.assertRaisesRegex(
                    AgentRunMemoryAwareContextUnavailable,
                    "^Memory-aware agent run context unavailable\\.$",
                ):
                    context.seal_base_blocks(malformed)  # type: ignore[arg-type]
                with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
                    context.seal_base_blocks(text_blocks("cannot recover"))
                snapshot = context._freeze_and_revoke()
                self.assertEqual(snapshot.base_block_registration_attempt_count, 1)
                self.assertFalse(snapshot.base_block_registration_completed)
                self.assertTrue(snapshot.poisoned)
                self.assertEqual(model_calls, [])
                self.assertEqual(recall_calls, [])

    def test_second_base_seal_poisons_prior_success(self) -> None:
        context, _controller, model_calls, _recall_calls = build_context()
        context.seal_base_blocks(text_blocks("first"))

        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            context.seal_base_blocks(text_blocks("second"))
        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            context.invoke_bound_model_inference((AgentRunFrozenBaseBlockReference(),))

        snapshot = context._freeze_and_revoke()
        self.assertEqual(snapshot.base_block_registration_attempt_count, 1)
        self.assertTrue(snapshot.poisoned)
        self.assertEqual(model_calls, [])


class MemoryAwareAgentRecallTests(unittest.TestCase):
    def test_recall_aggregate_item_count_and_text_use_exact_existing_contract_bounds(
        self,
    ) -> None:
        maximum_slots = tuple(
            AgentRunMemoryRecallSlot(
                provider_id=f"memory.provider.p{ordinal}",
                provider_plugin_id=f"memory.plugin.p{ordinal}",
                participant_ordinal=ordinal,
                participant_required=True,
                slot_state="valid_empty",
                item_count=0,
            )
            for ordinal in range(AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS)
        )
        self.assertEqual(
            len(AgentRunMemoryRecallResult(slots=maximum_slots, items=()).slots),
            AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
        )
        one_extra_slot = AgentRunMemoryRecallSlot(
            provider_id="memory.provider.overflow",
            provider_plugin_id="memory.plugin.overflow",
            participant_ordinal=AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
            participant_required=True,
            slot_state="valid_empty",
            item_count=0,
        )
        with self.assertRaisesRegex(ValueError, "result unavailable"):
            AgentRunMemoryRecallResult(
                slots=(*maximum_slots, one_extra_slot),
                items=(),
            )

        maximum_host_slots = tuple(
            _AgentRunMemoryRecallHostSlot(
                provider_id=f"memory.provider.p{ordinal}",
                provider_plugin_id=f"memory.plugin.p{ordinal}",
                participant_ordinal=ordinal,
                participant_required=True,
                slot_state="valid_empty",
                item_count=0,
            )
            for ordinal in range(AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS + 1)
        )
        self.assertEqual(
            len(
                _AgentRunMemoryRecallHostResult(
                    fanout_state="succeeded",
                    slots=maximum_host_slots[:-1],
                    items=(),
                ).slots
            ),
            AGENT_RUN_MEMORY_RECALL_MAXIMUM_PARTICIPANTS,
        )
        with self.assertRaisesRegex(ValueError, "host result unavailable"):
            _AgentRunMemoryRecallHostResult(
                fanout_state="succeeded",
                slots=maximum_host_slots,
                items=(),
            )

        AgentRunMemoryRecallSlot(
            provider_id="memory.provider.boundary",
            provider_plugin_id="memory.plugin.boundary",
            participant_ordinal=0,
            participant_required=True,
            slot_state="contributed",
            item_count=MEMORY_RECALL_MAX_ITEM_COUNT,
        )
        with self.assertRaisesRegex(ValueError, "slot unavailable"):
            AgentRunMemoryRecallSlot(
                provider_id="memory.provider.boundary",
                provider_plugin_id="memory.plugin.boundary",
                participant_ordinal=0,
                participant_required=True,
                slot_state="contributed",
                item_count=MEMORY_RECALL_MAX_ITEM_COUNT + 1,
            )

        maximum_text = "x" * MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS
        AgentRunMemoryRecallItem(
            provider_id="memory.provider.boundary",
            provider_plugin_id="memory.plugin.boundary",
            participant_ordinal=0,
            item_ordinal=0,
            text=maximum_text,
            handle=AgentRunMemoryItemHandle(),
        )
        _AgentRunMemoryRecallHostItem(
            provider_id="memory.provider.boundary",
            provider_plugin_id="memory.plugin.boundary",
            participant_ordinal=0,
            item_ordinal=0,
            text=maximum_text,
        )
        for item_type, kwargs in (
            (
                AgentRunMemoryRecallItem,
                {"handle": AgentRunMemoryItemHandle()},
            ),
            (_AgentRunMemoryRecallHostItem, {}),
        ):
            with (
                self.subTest(item_type=item_type.__name__),
                self.assertRaisesRegex(ValueError, "item unavailable"),
            ):
                item_type(
                    provider_id="memory.provider.boundary",
                    provider_plugin_id="memory.plugin.boundary",
                    participant_ordinal=0,
                    item_ordinal=0,
                    text=maximum_text + "x",
                    **kwargs,
                )

    def test_visible_and_host_aggregates_require_dense_ordered_bounded_identity_slots(
        self,
    ) -> None:
        first = AgentRunMemoryRecallSlot(
            provider_id="memory.provider.first",
            provider_plugin_id="memory.plugin.first",
            participant_ordinal=0,
            participant_required=True,
            slot_state="valid_empty",
            item_count=0,
        )
        gapped = AgentRunMemoryRecallSlot(
            provider_id="memory.provider.second",
            provider_plugin_id="memory.plugin.second",
            participant_ordinal=2,
            participant_required=True,
            slot_state="valid_empty",
            item_count=0,
        )
        with self.assertRaisesRegex(ValueError, "result unavailable"):
            AgentRunMemoryRecallResult(slots=(first, gapped), items=())
        with self.assertRaisesRegex(ValueError, "host result unavailable"):
            _AgentRunMemoryRecallHostResult(
                fanout_state="succeeded",
                slots=(
                    _AgentRunMemoryRecallHostSlot(
                        provider_id="memory.provider.first",
                        provider_plugin_id="memory.plugin.first",
                        participant_ordinal=1,
                        participant_required=True,
                        slot_state="valid_empty",
                        item_count=0,
                    ),
                ),
                items=(),
            )
        with self.assertRaisesRegex(ValueError, "slot unavailable"):
            AgentRunMemoryRecallSlot(
                provider_id="Memory Provider With Spaces",
                provider_plugin_id="memory.plugin.first",
                participant_ordinal=0,
                participant_required=True,
                slot_state="valid_empty",
                item_count=0,
            )

        handle = AgentRunMemoryItemHandle()
        item = AgentRunMemoryRecallItem(
            provider_id="memory.provider.first",
            provider_plugin_id="memory.plugin.first",
            participant_ordinal=0,
            item_ordinal=0,
            text="memory",
            handle=handle,
        )
        contributed = AgentRunMemoryRecallSlot(
            provider_id="memory.provider.first",
            provider_plugin_id="memory.plugin.first",
            participant_ordinal=0,
            participant_required=True,
            slot_state="contributed",
            item_count=1,
        )
        self.assertEqual(
            AgentRunMemoryRecallResult(slots=(contributed,), items=(item,)).items,
            (item,),
        )

    def test_zero_lane_recall_is_a_valid_empty_visible_result(self) -> None:
        context, _controller, _model_calls, recall_calls = build_context()
        context.seal_base_blocks(text_blocks("base"))

        result = context.recall_bound_memory()
        snapshot = context._freeze_and_revoke()

        self.assertEqual(result, AgentRunMemoryRecallResult(slots=(), items=()))
        self.assertEqual(recall_calls, [None])
        self.assertTrue(snapshot.recall_callback_completed)
        self.assertEqual(snapshot.recall_slot_count, 0)
        self.assertEqual(snapshot.recalled_memory_item_count, 0)
        self.assertEqual(snapshot.recall_fanout_state, "succeeded")

    def test_valid_empty_contributed_and_optional_failed_slots_are_visible(self) -> None:
        secret_a = "private memory alpha"
        secret_b = "private memory beta"
        host_result = _AgentRunMemoryRecallHostResult(
            fanout_state="succeeded",
            slots=(
                _AgentRunMemoryRecallHostSlot(
                    provider_id="memory.provider.alpha",
                    provider_plugin_id="memory.plugin.alpha",
                    participant_ordinal=0,
                    participant_required=True,
                    slot_state="contributed",
                    item_count=2,
                ),
                _AgentRunMemoryRecallHostSlot(
                    provider_id="memory.provider.empty",
                    provider_plugin_id="memory.plugin.empty",
                    participant_ordinal=1,
                    participant_required=True,
                    slot_state="valid_empty",
                    item_count=0,
                ),
                _AgentRunMemoryRecallHostSlot(
                    provider_id="memory.provider.optional",
                    provider_plugin_id="memory.plugin.optional",
                    participant_ordinal=2,
                    participant_required=False,
                    slot_state="optional_failed",
                    item_count=0,
                ),
            ),
            items=(
                _AgentRunMemoryRecallHostItem(
                    provider_id="memory.provider.alpha",
                    provider_plugin_id="memory.plugin.alpha",
                    participant_ordinal=0,
                    item_ordinal=0,
                    text=secret_a,
                ),
                _AgentRunMemoryRecallHostItem(
                    provider_id="memory.provider.alpha",
                    provider_plugin_id="memory.plugin.alpha",
                    participant_ordinal=0,
                    item_ordinal=1,
                    text=secret_b,
                ),
            ),
        )
        context, _controller, _model_calls, _recall_calls = build_context(
            host_recall=lambda: host_result
        )
        context.seal_base_blocks(text_blocks("base"))

        result = context.recall_bound_memory()

        self.assertEqual(
            tuple(slot.slot_state for slot in result.slots),
            ("contributed", "valid_empty", "optional_failed"),
        )
        self.assertEqual(tuple(slot.item_count for slot in result.slots), (2, 0, 0))
        self.assertEqual(tuple(item.text for item in result.items), (secret_a, secret_b))
        self.assertEqual(tuple(item.item_ordinal for item in result.items), (0, 1))
        self.assertTrue(all(item.provider_id == "memory.provider.alpha" for item in result.items))
        self.assertTrue(
            all(item.provider_plugin_id == "memory.plugin.alpha" for item in result.items)
        )
        for value in (*result.slots, *result.items):
            self.assertNotIn(secret_a, repr(value))
            self.assertNotIn(secret_b, repr(value))
            self.assertNotIn("memory.provider", repr(value))

    def test_non_success_recall_states_remain_exact_and_permanently_block_model(self) -> None:
        for fanout_state in (
            "failed",
            "authority_denied",
            "unavailable",
            "outcome_unknown",
        ):
            with self.subTest(fanout_state=fanout_state):
                model_calls: list[object] = []
                context, controller, _default_model_calls, _recall_calls = build_context(
                    host_recall=lambda state=fanout_state: _AgentRunMemoryRecallHostResult(
                        fanout_state=state,
                        slots=(),
                        items=(),
                    ),
                    host_model=lambda payload, evidence, calls=model_calls: calls.append(
                        (payload, evidence)
                    ),
                )
                references = context.seal_base_blocks(text_blocks("base"))

                with self.assertRaisesRegex(
                    AgentRunMemoryAwareContextUnavailable,
                    "^Memory-aware agent run context unavailable\\.$",
                ):
                    context.recall_bound_memory()
                with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
                    context.invoke_bound_model_inference(references)

                snapshot = context._freeze_and_revoke()
                self.assertEqual(snapshot.recall_callback_attempt_count, 1)
                self.assertTrue(snapshot.recall_callback_completed)
                self.assertEqual(snapshot.recall_fanout_state, fanout_state)
                self.assertEqual(snapshot.recall_slot_count, 0)
                self.assertEqual(snapshot.recalled_memory_item_count, 0)
                self.assertTrue(snapshot.poisoned)
                self.assertEqual(controller._memory_items, {})
                self.assertEqual(model_calls, [])

    def test_non_success_host_recall_result_rejects_partial_slots_and_items(self) -> None:
        partial_secret = "partial result must never escape"
        slot = _AgentRunMemoryRecallHostSlot(
            provider_id="memory.provider.alpha",
            provider_plugin_id="memory.plugin.alpha",
            participant_ordinal=0,
            participant_required=True,
            slot_state="contributed",
            item_count=1,
        )
        item = _AgentRunMemoryRecallHostItem(
            provider_id="memory.provider.alpha",
            provider_plugin_id="memory.plugin.alpha",
            participant_ordinal=0,
            item_ordinal=0,
            text=partial_secret,
        )
        for fanout_state in (
            "failed",
            "authority_denied",
            "unavailable",
            "outcome_unknown",
        ):
            for partial_kind, slots, items in (
                ("slot", (slot,), ()),
                ("item", (), (item,)),
                ("slot and item", (slot,), (item,)),
            ):
                with (
                    self.subTest(
                        fanout_state=fanout_state,
                        partial_kind=partial_kind,
                    ),
                    self.assertRaisesRegex(ValueError, "host result unavailable"),
                ):
                    _AgentRunMemoryRecallHostResult(
                        fanout_state=fanout_state,
                        slots=slots,
                        items=items,
                    )

    def test_recall_arguments_consume_the_only_attempt_before_rejection(self) -> None:
        for args, kwargs in ((("forbidden",), {}), ((), {"query": "forbidden"})):
            with self.subTest(args=args, kwargs=kwargs):
                host_calls = 0

                def host_recall() -> _AgentRunMemoryRecallHostResult:
                    nonlocal host_calls
                    host_calls += 1
                    return empty_recall_result()

                context, _controller, _model_calls, _recall_calls = build_context(
                    host_recall=host_recall
                )
                context.seal_base_blocks(text_blocks("base"))
                with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
                    context.recall_bound_memory(*args, **kwargs)
                with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
                    context.recall_bound_memory()
                snapshot = context._freeze_and_revoke()
                self.assertEqual(host_calls, 0)
                self.assertEqual(snapshot.recall_callback_attempt_count, 1)
                self.assertTrue(snapshot.poisoned)

    def test_recall_before_base_or_after_model_and_repeated_recall_poison(self) -> None:
        before, _controller, _model_calls, recall_calls = build_context()
        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            before.recall_bound_memory()
        self.assertEqual(recall_calls, [])
        self.assertEqual(before._freeze_and_revoke().recall_callback_attempt_count, 1)

        repeated, _controller, _model_calls, _recall_calls = build_context()
        repeated.seal_base_blocks(text_blocks("base"))
        repeated.recall_bound_memory()
        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            repeated.recall_bound_memory()
        self.assertTrue(repeated._freeze_and_revoke().poisoned)

        after_model, _controller, _model_calls, recall_calls = build_context()
        refs = after_model.seal_base_blocks(text_blocks("base"))
        after_model.invoke_bound_model_inference(refs)
        with self.assertRaises(AgentRunMemoryAwareContextUnavailable):
            after_model.recall_bound_memory()
        self.assertEqual(recall_calls, [])
        self.assertTrue(after_model._freeze_and_revoke().poisoned)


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
