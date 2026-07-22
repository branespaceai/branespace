from __future__ import annotations

import ast
import asyncio
import tempfile
import unittest
from contextlib import closing, contextmanager, suppress
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from branespace.app.services.agent_runs import commands as agent_run_commands
from branespace.app.services.agent_runs import memory_aware_coordinator
from branespace.app.services.memory_operations.fanout import (
    _MemoryRecallFanoutLaneResult,
    _MemoryRecallFanoutResult,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.kernel.domain.agent_runs import AgentRunResponse
from branespace.kernel.domain.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from tests import test_memory_operation_plans as plan_fixtures
from tests import test_memory_profile_operation_fanout as fanout_fixtures
from tests.test_memory_aware_agent_execution_preparation import (
    _agent_runtime_source,
    _grant_final_model_authority,
    _prepare,
    _request,
)
from tests.test_memory_profile_finalized_coordination import _prepare_joined
from tests.test_memory_profile_operation_fanout import (
    _build_profile_fixture,
    _grant_plan_authorities,
    _marker,
    _memory_events,
    _read_private_items,
    _seed_private_item,
)

_MODEL_OUTPUT_SENTINEL = "Memory-aware coordinator model output 8cb7f"
_MEMORY_ONE_SENTINEL = "Memory-aware coordinator recalled item one 8cb7f"
_MEMORY_TWO_SENTINEL = "Memory-aware coordinator recalled item two 8cb7f"
_ORIGINAL_PROMPT = "fixture input"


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
            facts = agent_run_commands.read_agent_run_facts(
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

            with _prepared_execution(joined) as prepared:
                result, observe_probes = _coordinate_with_observe_probe(
                    joined=joined,
                    prepared=prepared,
                    invocation_id=invocation_id,
                )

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

            facts = agent_run_commands.read_agent_run_facts(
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

            facts = agent_run_commands.read_agent_run_facts(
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
            _seed_private_item(
                joined,
                plan_fixtures.PROVIDER_ONE_PLUGIN_ID,
                _MEMORY_ONE_SENTINEL,
            )
            _seed_private_item(
                joined,
                plan_fixtures.PROVIDER_TWO_PLUGIN_ID,
                _MEMORY_TWO_SENTINEL,
            )

            with _prepared_execution(joined) as prepared:
                result, observe_probes = _coordinate_with_observe_probe(
                    joined=joined,
                    prepared=prepared,
                    invocation_id=invocation_id,
                )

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
                    _read_private_items(
                        joined,
                        plan_fixtures.PROVIDER_ONE_PLUGIN_ID,
                    )
                ),
                {_MEMORY_ONE_SENTINEL, _marker(1)},
            )
            self.assertEqual(
                set(
                    _read_private_items(
                        joined,
                        plan_fixtures.PROVIDER_TWO_PLUGIN_ID,
                    )
                ),
                {_MEMORY_TWO_SENTINEL, _marker(2)},
            )

            facts = agent_run_commands.read_agent_run_facts(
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


@contextmanager
def _prepared_execution(joined):
    recall = observe = prepared = None
    try:
        recall, observe = _prepare_joined(joined)
        _grant_plan_authorities(joined)
        _grant_final_model_authority(joined)
        prepared = _prepare(joined, recall=recall, observe=observe)
        yield prepared
    finally:
        if prepared is not None:
            with suppress(BaseException):
                prepared._revoke()
        else:
            for coordination in (recall, observe):
                if coordination is not None:
                    with suppress(BaseException):
                        coordination._revoke()
        asyncio.run(joined.fixture.mounted_runtime.stop())


def _coordinate_with_observe_probe(*, joined, prepared, invocation_id: str):
    observations: list[tuple[str, tuple[str, ...], str]] = []
    invoke_observe = memory_aware_coordinator._invoke_memory_observe_profile_plan

    def observe_after_terminal(**arguments):
        custody = object.__getattribute__(
            prepared,
            "_PreparedAgentRunMemoryAwareExecution__custody",
        )
        custody_state = object.__getattribute__(
            custody,
            "_AgentRunMemoryAwareOuterInvocationCustody__state",
        )
        runtime_scope = object.__getattribute__(
            custody,
            "_AgentRunMemoryAwareOuterInvocationCustody__runtime_scope",
        )
        if custody_state != "observe_pending" or runtime_scope.active:
            raise AssertionError("handler custody was not quiesced before Observe")
        owner_state = object.__getattribute__(
            arguments["prepared_owner"],
            "_PreparedMemoryProfileCoordination__state",
        )
        if owner_state != "ready":
            raise AssertionError("Observe owner was not live at the terminal boundary")
        observations.append(
            (
                _single_job_state(joined),
                arguments["envelope"].request.text_inputs,
                arguments["envelope"].causal_exclusion_id,
            )
        )
        result = invoke_observe(**arguments)
        if result.fanout_state != "completed":
            raise AssertionError(
                "Observe did not complete: "
                f"{result.fanout_state} {tuple(lane.lane_state for lane in result.lanes)}"
            )
        return result

    with patch.object(
        memory_aware_coordinator,
        "_invoke_memory_observe_profile_plan",
        side_effect=observe_after_terminal,
    ) as observe:
        result = memory_aware_coordinator._coordinate_agent_run_memory_aware_execution(
            prepared_execution=prepared,
            request=_request(),
            agent_run_invocation_id=invocation_id,
            vault=None,
        )
    custody = object.__getattribute__(
        prepared,
        "_PreparedAgentRunMemoryAwareExecution__custody",
    )
    if (
        object.__getattribute__(
            custody,
            "_AgentRunMemoryAwareOuterInvocationCustody__state",
        )
        != "released"
        or object.__getattribute__(
            joined.fixture.outer_prebinding,
            "_AgentRunMemoryAwareOuterPrebinding__state",
        )
        != "revoked"
    ):
        raise AssertionError("final execution cleanup did not revoke outer custody evidence")
    if observe.call_count != 1:
        raise AssertionError(f"expected one post-terminal Observe, got {observe.call_count}")
    return result, tuple(observations)


def _single_job_state(joined) -> str:
    with closing(
        connect_readonly_database(database_path(joined.fixture.memory.app_home))
    ) as connection:
        jobs = SQLiteRuntimeStore(connection).list_jobs()
    if len(jobs) != 1:
        raise AssertionError(f"expected one Job before Observe, got {len(jobs)}")
    return jobs[0].state.value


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


def _build_profile_fixture_with_model(
    root: Path,
    *,
    model_calls: Path,
    recall_count: int,
    observe_count: int,
    agent_runtime_source: str,
):
    original_writer = fanout_fixtures._ORIGINAL_OUTER_PLUGIN_WRITER

    def write_outer_plugins(source_root: Path) -> None:
        original_writer(source_root)
        model_runtime = source_root / "memory_profile_model" / "runtime.py"
        source = model_runtime.read_text(encoding="utf-8")
        original_handler = """async def handle(request, context):
    raise AssertionError("model handler must not be called")"""
        replacement_handler = f"""def handle(request, context):
    if (
        set(request.payload) != {{"schema_version", "input", "generation", "metadata", "model"}}
        or request.payload["schema_version"] != 1
        or request.payload["generation"] != {{}}
        or request.payload["metadata"] != {{}}
        or set(request.payload["model"]) != {{"requested_model_id"}}
        or any(set(block) != {{"type", "text"}} or block["type"] != "text" for block in request.payload["input"])
    ):
        raise AssertionError("model provider received a non-ordinary or attributed payload")
    with open({str(model_calls)!r}, "a", encoding="utf-8") as stream:
        stream.write(repr(tuple(block["text"] for block in request.payload["input"])) + "\\n")
    return {{
        "schema_version": 1,
        "output": [{{"type": "text", "text": {_MODEL_OUTPUT_SENTINEL!r}}}],
    }}"""
        if source.count(original_handler) != 1:
            raise AssertionError("profile model handler fixture changed")
        model_runtime.write_text(
            source.replace(original_handler, replacement_handler, 1),
            encoding="utf-8",
        )

    with patch.object(
        fanout_fixtures,
        "_ORIGINAL_OUTER_PLUGIN_WRITER",
        new=write_outer_plugins,
    ):
        return _build_profile_fixture(
            root,
            recall_count=recall_count,
            observe_count=observe_count,
            agent_runtime_source=agent_runtime_source,
        )


if __name__ == "__main__":
    unittest.main()
