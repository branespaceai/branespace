from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from branespace.app.runtime.storage import selection as storage_selection
from branespace.app.services.agents.runs.core import (
    terminalization as agent_run_terminalization,
)
from branespace.app.services.agents.runs.memory_aware import (
    coordinator as memory_aware_coordinator,
)
from branespace.app.services.memory.operation_invocations.fanout_types import (
    _MemoryRecallFanoutLaneResult,
    _MemoryRecallFanoutResult,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunResponse
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from tests.support.agents.memory_aware.coordination import (
    _MODEL_OUTPUT_SENTINEL,
    _ORIGINAL_PROMPT,
    _build_profile_fixture_with_model,
    _coordinate_with_observe_probe,
    _prepared_execution,
)
from tests.support.agents.memory_aware.execution import (
    _agent_runtime_source,
)
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.memory.profiles.profile_fanout import (
    _build_profile_fixture,
    _marker,
    _memory_events,
    _read_corpus_items,
    _seed_corpus_item,
)

_MEMORY_ONE_SENTINEL = "Memory-aware coordinator recalled item one 8cb7f"
_MEMORY_TWO_SENTINEL = "Memory-aware coordinator recalled item two 8cb7f"


class MemoryAwareAgentCoordinatorTests(unittest.TestCase):
    def test_recall_provenance_mismatch_is_protocol_invalid_then_observed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
                agent_runtime_source=_agent_runtime_source(
                    """    base = context.seal_base_blocks(tuple(request.payload["goal"]))
    try:
        context.recall_bound_memory()
    except Exception:
        pass
    try:
        context.invoke_bound_model_inference(layout=base, generation={})
    except Exception:
        pass
    return {
        "schema_version": 1,
        "output": [{"type": "text", "text": "must not become success"}],
    }"""
                ),
            )
            invocation_id = str(uuid4())
            mismatched = _MemoryRecallFanoutResult(
                fanout_state="succeeded",
                fanout_reason="Memory recall fan-out succeeded.",
                lanes=(
                    _MemoryRecallFanoutLaneResult(
                        provider_id="ai.example.wrong_memory.recall",
                        provider_plugin_id="ai.example.wrong_memory",
                        participant_ordinal=0,
                        participant_required=True,
                        lane_state="valid_empty",
                        invocation_state="succeeded",
                        lane_operation_id=str(uuid4()),
                        item_count=0,
                    ),
                ),
                items=(),
            )

            with (
                _prepared_execution(joined) as prepared,
                patch.object(
                    memory_aware_coordinator,
                    "_invoke_memory_recall_profile_plan",
                    return_value=mismatched,
                ),
                patch.object(
                    memory_aware_coordinator,
                    "_invoke_bound_model_after_selection",
                    side_effect=AssertionError("model effect must remain unreachable"),
                ) as model_attempt,
            ):
                result, observe_probes = _coordinate_with_observe_probe(
                    joined=joined,
                    prepared=prepared,
                    invocation_id=invocation_id,
                )

            model_attempt.assert_not_called()
            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(result.invocation_reason, "memory_aware_context_invalid")
            self.assertEqual(
                observe_probes,
                (("failed", (_ORIGINAL_PROMPT,), invocation_id),),
            )
            self.assertEqual(
                tuple(
                    path.read_text(encoding="utf-8")
                    for path in joined.fixture.memory.call_logs
                    if path.exists()
                ),
                ("observe provider call sentinel\n",),
            )
            facts = agent_run_terminalization.read_agent_run_facts(
                app_home=joined.fixture.memory.app_home,
                job_id=result.job_id,
            )
            self.assertEqual(facts.validation_state, "failed", facts.errors)
            self.assertEqual(facts.reason_code, "memory_aware_context_invalid")
            self.assertEqual(facts.memory_recall_events, ())
            self.assertIsNone(facts.memory_selection_event)
            self.assertIsNone(facts.intent_event)

    def test_zero_lane_invalid_agent_without_model_closes_then_observes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=0,
                agent_runtime_source=_agent_runtime_source(
                    """    context.seal_base_blocks(tuple(request.payload["goal"]))
    return {
        "schema_version": 1,
        "output": [],
        "job_id": "forged-job-id",
    }"""
                ),
            )
            invocation_id = str(uuid4())

            with (
                _prepared_execution(joined) as prepared,
                patch.object(
                    storage_selection,
                    "select_core_storage",
                    wraps=storage_selection.select_core_storage,
                ) as select,
            ):
                result, observe_probes = _coordinate_with_observe_probe(
                    joined=joined,
                    prepared=prepared,
                    invocation_id=invocation_id,
                )
            select.assert_not_called()

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(result.invocation_reason, "bound_model_not_attempted")
            self.assertIsNone(result.child_model_invocation_id)
            self.assertIsNone(result.response_envelope)
            _assert_result_identity(self, result, invocation_id=invocation_id)
            self.assertEqual(
                observe_probes,
                (("failed", (_ORIGINAL_PROMPT,), invocation_id),),
            )
            self.assertEqual(_memory_events(joined), ())
            self.assertTrue(all(not path.exists() for path in joined.fixture.memory.call_logs))

            facts = agent_run_terminalization.read_agent_run_facts(
                app_home=joined.fixture.memory.app_home,
                job_id=result.job_id,
            )
            self.assertEqual(facts.validation_state, "failed", facts.errors)
            self.assertEqual(facts.reason_code, "bound_model_not_attempted")
            self.assertIsNone(facts.memory_selection_event)
            self.assertEqual(facts.memory_recall_events, ())
            self.assertIsNone(facts.intent_event)
            assert facts.outer_trace_event is not None
            self.assertEqual(result.trace_event_id, facts.outer_trace_event.id)
            self.assertEqual(
                result.trace_event_sequence,
                facts.outer_trace_event.sequence,
            )

    def test_required_recall_failure_closes_with_memory_reason_then_observes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=2,
                observe_count=2,
                recall_behaviors={1: "raise"},
                agent_runtime_source=_agent_runtime_source(
                    """    context.seal_base_blocks(tuple(request.payload["goal"]))
    context.recall_bound_memory()
    raise AssertionError("failed Recall must not return to the agent")"""
                ),
            )
            invocation_id = str(uuid4())

            with _prepared_execution(joined) as prepared:
                result, observe_probes = _coordinate_with_observe_probe(
                    joined=joined,
                    prepared=prepared,
                    invocation_id=invocation_id,
                )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(result.invocation_reason, "memory_recall_failed")
            self.assertIsNone(result.child_model_invocation_id)
            self.assertIsNone(result.response_envelope)
            _assert_result_identity(self, result, invocation_id=invocation_id)
            self.assertEqual(
                observe_probes,
                (("failed", (_ORIGINAL_PROMPT,), invocation_id),),
            )

            provider_one_calls = joined.fixture.memory.call_logs[0].read_text(encoding="utf-8")
            provider_two_calls = joined.fixture.memory.call_logs[1].read_text(encoding="utf-8")
            self.assertEqual(
                provider_one_calls,
                "recall provider call sentinel\nobserve provider call sentinel\n",
            )
            self.assertEqual(provider_two_calls, "observe provider call sentinel\n")

            facts = agent_run_terminalization.read_agent_run_facts(
                app_home=joined.fixture.memory.app_home,
                job_id=result.job_id,
            )
            self.assertEqual(facts.validation_state, "failed", facts.errors)
            self.assertEqual(facts.reason_code, "memory_recall_failed")
            self.assertIsNone(facts.memory_selection_event)
            self.assertIsNone(facts.intent_event)
            self.assertEqual(len(facts.memory_recall_events), 2)
            assert facts.outer_trace_event is not None
            self.assertEqual(result.trace_event_id, facts.outer_trace_event.id)
            self.assertEqual(
                result.trace_event_sequence,
                facts.outer_trace_event.sequence,
            )

            events = _memory_events(joined)
            recall_events = _events_for_capability(events, MEMORY_RECALL_CAPABILITY_NAME)
            observe_events = _events_for_capability(events, MEMORY_OBSERVE_CAPABILITY_NAME)
            self.assertEqual(len(recall_events), 2)
            self.assertEqual(len(observe_events), 4)
            self.assertTrue(
                all(
                    event.payload["parent_operation_id"] == invocation_id
                    for event in (*recall_events, *observe_events)
                )
            )
            self.assertLess(
                facts.outer_trace_event.sequence,
                min(event.sequence for event in observe_events),
            )

    def test_two_lane_success_selects_memory_then_closes_then_observes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            model_calls = root / "coordinator-model-calls.log"
            joined = _build_profile_fixture_with_model(
                root,
                model_calls=model_calls,
                recall_count=2,
                observe_count=2,
                agent_runtime_source=_agent_runtime_source(
                    """    base = context.seal_base_blocks(tuple(request.payload["goal"]))
    recalled = context.recall_bound_memory()
    layout = tuple(item.handle for item in recalled.items) + base
    delegated = context.invoke_bound_model_inference(layout=layout, generation={})
    if delegated.invocation_state != "succeeded":
        raise RuntimeError("bound model unavailable")
    return {
        "schema_version": 1,
        "output": delegated.response_envelope.data["output"],
    }"""
                ),
            )
            invocation_id = str(uuid4())
            _seed_corpus_item(
                joined,
                plan_fixtures.PROVIDER_ONE_PLUGIN_ID,
                _MEMORY_ONE_SENTINEL,
            )
            _seed_corpus_item(
                joined,
                plan_fixtures.PROVIDER_TWO_PLUGIN_ID,
                _MEMORY_TWO_SENTINEL,
            )

            with (
                _prepared_execution(joined) as prepared,
                patch.object(
                    storage_selection,
                    "select_core_storage",
                    wraps=storage_selection.select_core_storage,
                ) as select,
            ):
                result, observe_probes = _coordinate_with_observe_probe(
                    joined=joined,
                    prepared=prepared,
                    invocation_id=invocation_id,
                )
            select.assert_not_called()

            self.assertEqual(result.invocation_state, "succeeded", result)
            self.assertEqual(result.invocation_reason, "agent run completed.")
            self.assertIsNotNone(result.child_model_invocation_id)
            self.assertIsInstance(result.response_envelope, AgentRunResponse)
            assert isinstance(result.response_envelope, AgentRunResponse)
            self.assertEqual(
                result.response_envelope.text_outputs,
                (_MODEL_OUTPUT_SENTINEL,),
            )
            self.assertEqual(
                (
                    result.response_envelope.payload["job_id"],
                    result.response_envelope.payload["run_id"],
                    result.response_envelope.payload["move_id"],
                ),
                (result.job_id, result.run_id, result.move_id),
            )
            _assert_result_identity(self, result, invocation_id=invocation_id)
            self.assertEqual(
                observe_probes,
                (("completed", (_ORIGINAL_PROMPT,), invocation_id),),
            )

            model_layout = ast.literal_eval(model_calls.read_text(encoding="utf-8").strip())
            self.assertEqual(
                model_layout,
                (
                    _MEMORY_ONE_SENTINEL,
                    _MEMORY_TWO_SENTINEL,
                    _ORIGINAL_PROMPT,
                ),
            )
            for call_log in joined.fixture.memory.call_logs:
                self.assertEqual(
                    call_log.read_text(encoding="utf-8"),
                    "recall provider call sentinel\nobserve provider call sentinel\n",
                )
            self.assertEqual(
                set(
                    _read_corpus_items(
                        joined,
                        plan_fixtures.PROVIDER_ONE_PLUGIN_ID,
                    )
                ),
                {_MEMORY_ONE_SENTINEL, _marker(1)},
            )
            self.assertEqual(
                set(
                    _read_corpus_items(
                        joined,
                        plan_fixtures.PROVIDER_TWO_PLUGIN_ID,
                    )
                ),
                {_MEMORY_TWO_SENTINEL, _marker(2)},
            )

            facts = agent_run_terminalization.read_agent_run_facts(
                app_home=joined.fixture.memory.app_home,
                job_id=result.job_id,
            )
            self.assertEqual(facts.validation_state, "completed", facts.errors)
            self.assertIsNotNone(facts.memory_selection_event)
            self.assertIsNotNone(facts.intent_event)
            self.assertIsNotNone(facts.relation)
            self.assertIsNotNone(facts.outer_trace_event)
            self.assertIsNone(facts.failure_closure_event)
            assert facts.memory_selection_event is not None
            assert facts.intent_event is not None
            assert facts.outer_trace_event is not None
            self.assertEqual(result.trace_event_id, facts.outer_trace_event.id)
            self.assertEqual(
                result.trace_event_sequence,
                facts.outer_trace_event.sequence,
            )
            self.assertEqual(
                facts.intent_event.payload["memory_selection_event_id"],
                facts.memory_selection_event.id,
            )
            slots = facts.memory_selection_event.payload["memory_recall_slots"]
            self.assertEqual(
                tuple(slot["slot_state"] for slot in slots),
                ("contributed", "contributed"),
            )
            self.assertEqual(
                tuple((slot["recalled_item_count"], slot["selected_item_count"]) for slot in slots),
                ((1, 1), (1, 1)),
            )

            events = _memory_events(joined)
            recall_events = _events_for_capability(events, MEMORY_RECALL_CAPABILITY_NAME)
            observe_events = _events_for_capability(events, MEMORY_OBSERVE_CAPABILITY_NAME)
            self.assertEqual(len(recall_events), 4)
            self.assertEqual(len(observe_events), 4)
            self.assertTrue(
                all(
                    event.payload["parent_operation_id"] == invocation_id
                    for event in (*recall_events, *observe_events)
                )
            )
            self.assertLess(
                max(event.sequence for event in recall_events),
                facts.memory_selection_event.sequence,
            )
            self.assertLess(
                facts.memory_selection_event.sequence,
                facts.intent_event.sequence,
            )
            self.assertLess(
                facts.outer_trace_event.sequence,
                min(event.sequence for event in observe_events),
            )


def _assert_result_identity(
    test: unittest.TestCase,
    result,
    *,
    invocation_id: str,
) -> None:
    test.assertEqual(result.agent_run_invocation_id, invocation_id)
    for field_name in ("job_id", "run_id", "move_id"):
        value = getattr(result, field_name)
        test.assertIs(type(value), str)
        test.assertEqual(str(UUID(value)), value)
    if result.child_model_invocation_id is not None:
        test.assertEqual(
            str(UUID(result.child_model_invocation_id)),
            result.child_model_invocation_id,
        )
    test.assertIs(type(result.trace_event_id), str)
    test.assertEqual(str(UUID(result.trace_event_id)), result.trace_event_id)
    test.assertIs(type(result.trace_event_sequence), int)
    test.assertGreater(result.trace_event_sequence, 0)


def _events_for_capability(events, capability_name: str):
    return tuple(event for event in events if event.payload["capability_name"] == capability_name)


if __name__ == "__main__":
    unittest.main()
