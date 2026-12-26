from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.core import terminal_values as agent_run_terminal_values
from branespace.app.services.agents.runs.core import (
    terminalization as agent_run_terminalization,
)
from branespace.app.services.agents.runs.core.model_child import incomplete_attempt
from branespace.app.services.agents.runs.memory_aware import (
    coordinator as memory_aware_coordinator,
)
from branespace.app.services.agents.runs.memory_aware.bindings import (
    _AgentRunMemoryAwareOuterInvocationCustody,
)
from branespace.app.services.agents.runs.memory_aware.selection import (
    _AgentRunMemorySelectionWriteResult,
)
from branespace.app.services.memory.operation_invocations.fanout_types import (
    _MemoryRecallFanoutLaneResult,
    _MemoryRecallFanoutResult,
)
from tests.integration.agents.runs.lifecycle.test_terminalization import (
    lose_terminal_commit_acknowledgement,
)
from tests.support.agents.memory_aware.coordination import (
    _ORIGINAL_PROMPT,
    _build_profile_fixture_with_model,
    _coordinate_with_observe_probe,
    _prepared_execution,
)
from tests.support.agents.memory_aware.execution import (
    _agent_runtime_source,
    _request,
)
from tests.support.extensions.runtime_loading import mount_handoff
from tests.support.memory.profiles.profile_fanout import (
    _build_profile_fixture,
    _memory_events,
)


class _CoordinatorFatal(BaseException):
    pass


class MemoryAwareAgentCoordinatorBarrierTests(unittest.TestCase):
    def test_non_success_recall_provenance_mismatch_is_protocol_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
                agent_runtime_source=_catch_recall_then_attempt_model_source(),
            )
            with mount_handoff(joined.fixture.mounted_runtime):
                invocation_id = str(uuid4())
                mismatched = _MemoryRecallFanoutResult(
                    fanout_state="failed",
                    fanout_reason="Memory recall fan-out failed.",
                    lanes=(
                        _MemoryRecallFanoutLaneResult(
                            provider_id="ai.example.foreign_memory.recall",
                            provider_plugin_id="ai.example.foreign_memory",
                            participant_ordinal=0,
                            participant_required=True,
                            lane_state="failed",
                            invocation_state="provider_failed",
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
                result, observations = _coordinate_with_observe_probe(
                    joined=joined,
                    prepared=prepared,
                    invocation_id=invocation_id,
                )

            model_attempt.assert_not_called()
            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(result.invocation_reason, "memory_aware_context_invalid")
            self.assertEqual(observations, (("failed", (_ORIGINAL_PROMPT,), invocation_id),))
            facts = agent_run_terminalization.read_agent_run_facts(
                app_home=joined.fixture.memory.app_home,
                job_id=result.job_id,
            )
            self.assertEqual(facts.validation_state, "failed", facts.errors)
            self.assertEqual(facts.reason_code, "memory_aware_context_invalid")
            self.assertEqual(facts.memory_recall_events, ())
            self.assertIsNone(facts.memory_selection_event)

    def test_recall_outcome_unknown_is_sticky_and_never_observes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
                agent_runtime_source=_catch_recall_then_attempt_model_source(),
            )
            with mount_handoff(joined.fixture.mounted_runtime):
                invocation_id = str(uuid4())
                entry = joined.binding.payload["memory_recall_providers"][0]["binding"]
                provider = entry["provider"]
                participant = entry["participant"]
                unknown = _MemoryRecallFanoutResult(
                    fanout_state="outcome_unknown",
                    fanout_reason="Memory recall fan-out outcome is unknown.",
                    lanes=(
                        _MemoryRecallFanoutLaneResult(
                            provider_id=provider["provider_id"],
                            provider_plugin_id=provider["provider_plugin_id"],
                            participant_ordinal=0,
                            participant_required=participant["required"],
                            lane_state="failed",
                            invocation_state="outcome_unknown",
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
                    return_value=unknown,
                ),
                patch.object(
                    memory_aware_coordinator,
                    "_write_agent_run_memory_selection",
                    side_effect=AssertionError("selection must remain unreachable"),
                ) as selection,
                patch.object(
                    memory_aware_coordinator,
                    "_invoke_bound_model_after_selection",
                    side_effect=AssertionError("model effect must remain unreachable"),
                ) as model_attempt,
                patch.object(
                    memory_aware_coordinator,
                    "_invoke_memory_observe_profile_plan",
                    side_effect=AssertionError("Observe must remain unreachable"),
                ) as observe,
            ):
                result = _coordinate(prepared, invocation_id=invocation_id)

            selection.assert_not_called()
            model_attempt.assert_not_called()
            observe.assert_not_called()
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(
                result.invocation_reason,
                agent_run_terminal_values.OUTCOME_UNKNOWN_REASON,
            )
            self.assertIsNone(result.response_envelope)
            self.assertIsNone(result.trace_event_id)
            self.assertEqual(_memory_events(joined), ())
            _assert_interrupted_without_outer_terminal(self, joined, result.job_id)
            _assert_execution_released(self, joined, prepared)

    def test_selection_outcome_unknown_is_sticky_and_never_dispatches_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                agent_runtime_source=_catch_model_then_return_source(),
            )
            with mount_handoff(joined.fixture.mounted_runtime):
                invocation_id = str(uuid4())

            with (
                _prepared_execution(joined) as prepared,
                patch.object(
                    memory_aware_coordinator,
                    "_write_agent_run_memory_selection",
                    return_value=_AgentRunMemorySelectionWriteResult(state="outcome_unknown"),
                ) as selection,
                patch.object(
                    memory_aware_coordinator,
                    "_invoke_bound_model_after_selection",
                    side_effect=AssertionError("model effect must remain unreachable"),
                ) as model_attempt,
                patch.object(
                    memory_aware_coordinator,
                    "_invoke_memory_observe_profile_plan",
                    side_effect=AssertionError("Observe must remain unreachable"),
                ) as observe,
            ):
                result = _coordinate(prepared, invocation_id=invocation_id)

            selection.assert_called_once()
            model_attempt.assert_not_called()
            observe.assert_not_called()
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertIsNone(result.response_envelope)
            self.assertIsNone(result.child_model_invocation_id)
            _assert_interrupted_without_outer_terminal(self, joined, result.job_id)
            _assert_execution_released(self, joined, prepared)

    def test_strict_child_outcome_unknown_is_sticky_and_never_observes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                agent_runtime_source=_catch_model_then_return_source(),
            )
            with mount_handoff(joined.fixture.mounted_runtime):
                invocation_id = str(uuid4())
                child_invocation_id = str(uuid4())

            with (
                _prepared_execution(joined) as prepared,
                patch.object(
                    memory_aware_coordinator,
                    "_invoke_bound_model_after_selection",
                    return_value=incomplete_attempt(
                        "outcome_unknown",
                        child_model_invocation_id=child_invocation_id,
                    ),
                ) as model_attempt,
                patch.object(
                    memory_aware_coordinator,
                    "_invoke_memory_observe_profile_plan",
                    side_effect=AssertionError("Observe must remain unreachable"),
                ) as observe,
            ):
                result = _coordinate(prepared, invocation_id=invocation_id)

            model_attempt.assert_called_once()
            observe.assert_not_called()
            self.assertEqual(result.invocation_state, "outcome_unknown")
            self.assertEqual(result.child_model_invocation_id, child_invocation_id)
            self.assertIsNone(result.response_envelope)
            _assert_interrupted_without_outer_terminal(self, joined, result.job_id)
            _assert_execution_released(self, joined, prepared)

    def test_exact_model_payload_drift_never_reaches_the_strict_child(self) -> None:
        for drift in ("memory_metadata", "wrong_model"):
            with self.subTest(drift=drift), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                model_calls = root / "model-calls.log"
                joined = _build_profile_fixture_with_model(
                    root,
                    model_calls=model_calls,
                    recall_count=0,
                    observe_count=1,
                    agent_runtime_source=_catch_model_then_return_source(),
                )
                with mount_handoff(joined.fixture.mounted_runtime):
                    invocation_id = str(uuid4())
                    original_prepare = (
                        memory_aware_coordinator.prepare_model_inference_provider_invocation
                    )

                def prepare_tampered_child(
                    *,
                    _original=original_prepare,
                    _drift=drift,
                    **arguments,
                ):
                    child = _original(**arguments)
                    envelope = child.request_envelope
                    payload = dict(envelope.payload)
                    if _drift == "memory_metadata":
                        payload["metadata"] = {
                            "memory_provider_id": "ai.example.forbidden_memory",
                        }
                    else:
                        payload["model"] = {"requested_model_id": "forged-model"}
                    tampered_envelope = replace(envelope, payload=payload)
                    tampered_preparation = replace(
                        child.preparation,
                        request_envelope=tampered_envelope,
                    )
                    return replace(
                        child,
                        preparation=tampered_preparation,
                        request_envelope=tampered_envelope,
                    )

                with (
                    _prepared_execution(joined) as prepared,
                    patch.object(
                        memory_aware_coordinator,
                        "prepare_model_inference_provider_invocation",
                        side_effect=prepare_tampered_child,
                    ),
                    patch.object(
                        memory_aware_coordinator,
                        "execute_strict_model_child",
                        side_effect=AssertionError("tampered child must remain unreachable"),
                    ) as strict_child,
                ):
                    result, observations = _coordinate_with_observe_probe(
                        joined=joined,
                        prepared=prepared,
                        invocation_id=invocation_id,
                    )

                strict_child.assert_not_called()
                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(result.invocation_reason, "bound_model_unavailable")
                self.assertEqual(
                    observations,
                    (("failed", (_ORIGINAL_PROMPT,), invocation_id),),
                )
                self.assertFalse(model_calls.exists())
                facts = agent_run_terminalization.read_agent_run_facts(
                    app_home=joined.fixture.memory.app_home,
                    job_id=result.job_id,
                )
                self.assertEqual(facts.validation_state, "failed", facts.errors)
                self.assertIsNotNone(facts.memory_selection_event)
                self.assertIsNone(facts.intent_event)

    def test_terminal_commit_unknown_never_observes(self) -> None:
        for expected_durable_state in ("completed", "failed"):
            with (
                self.subTest(expected_durable_state=expected_durable_state),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                root = Path(tmpdir)
                if expected_durable_state == "completed":
                    joined = _build_profile_fixture_with_model(
                        root,
                        model_calls=root / "model-calls.log",
                        recall_count=0,
                        observe_count=1,
                        agent_runtime_source=_successful_model_agent_source(),
                    )
                else:
                    joined = _build_profile_fixture(
                        root,
                        recall_count=0,
                        observe_count=1,
                        agent_runtime_source=_invalid_agent_source(),
                    )
                with mount_handoff(joined.fixture.mounted_runtime):
                    invocation_id = str(uuid4())
                with (
                    _prepared_execution(joined) as prepared,
                    lose_terminal_commit_acknowledgement(),
                    patch.object(
                        memory_aware_coordinator,
                        "_invoke_memory_observe_profile_plan",
                        side_effect=AssertionError("Observe must remain unreachable"),
                    ) as observe,
                ):
                    result = _coordinate(prepared, invocation_id=invocation_id)

                observe.assert_not_called()
                self.assertEqual(result.invocation_state, "outcome_unknown")
                self.assertEqual(
                    result.invocation_reason,
                    agent_run_terminal_values.OUTCOME_UNKNOWN_REASON,
                )
                self.assertIsNone(result.response_envelope)
                self.assertIsNone(result.trace_event_id)
                facts = agent_run_terminalization.read_agent_run_facts(
                    app_home=joined.fixture.memory.app_home,
                    job_id=result.job_id,
                )
                self.assertEqual(
                    facts.validation_state,
                    expected_durable_state,
                    facts.errors,
                )
                _assert_execution_released(self, joined, prepared)

    def test_observe_baseexception_preserves_terminal_and_exact_fatal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            joined = _build_profile_fixture_with_model(
                root,
                model_calls=root / "model-calls.log",
                recall_count=0,
                observe_count=1,
                agent_runtime_source=_successful_model_agent_source(),
            )
            with mount_handoff(joined.fixture.mounted_runtime):
                invocation_id = str(uuid4())
                fatal = _CoordinatorFatal()
                observed_inputs: list[tuple[str, ...]] = []

            def raise_observe_fatal(**arguments):
                observed_inputs.append(arguments["envelope"].request.text_inputs)
                raise fatal

            with _prepared_execution(joined) as prepared:
                with (
                    patch.object(
                        memory_aware_coordinator,
                        "_invoke_memory_observe_profile_plan",
                        side_effect=raise_observe_fatal,
                    ),
                    self.assertRaises(_CoordinatorFatal) as raised,
                ):
                    _coordinate(prepared, invocation_id=invocation_id)
                self.assertIs(raised.exception, fatal)
                lifecycle = object.__getattribute__(
                    prepared,
                    "_PreparedAgentRunMemoryAwareExecution__lifecycle",
                )

            self.assertEqual(observed_inputs, [(_ORIGINAL_PROMPT,)])
            facts = agent_run_terminalization.read_agent_run_facts(
                app_home=joined.fixture.memory.app_home,
                job_id=lifecycle.job_id,
            )
            self.assertEqual(facts.validation_state, "completed", facts.errors)
            self.assertIsNotNone(facts.outer_trace_event)
            self.assertIsNone(facts.failure_closure_event)
            _assert_execution_released(self, joined, prepared)

    def test_standalone_final_cleanup_fatal_is_rethrown_after_known_terminal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            joined = _build_profile_fixture_with_model(
                root,
                model_calls=root / "model-calls.log",
                recall_count=0,
                observe_count=1,
                agent_runtime_source=_successful_model_agent_source(),
            )
            with mount_handoff(joined.fixture.mounted_runtime):
                invocation_id = str(uuid4())
                fatal = _CoordinatorFatal()
                release_states: list[str] = []
                original_release = _AgentRunMemoryAwareOuterInvocationCustody._release

            def fail_final_release(custody):
                state = object.__getattribute__(
                    custody,
                    "_AgentRunMemoryAwareOuterInvocationCustody__state",
                )
                release_states.append(state)
                raise fatal

            with _prepared_execution(joined) as prepared:
                with (
                    patch.object(
                        _AgentRunMemoryAwareOuterInvocationCustody,
                        "_release",
                        new=fail_final_release,
                    ),
                    self.assertRaises(_CoordinatorFatal) as raised,
                ):
                    _coordinate(prepared, invocation_id=invocation_id)
                self.assertIs(raised.exception, fatal)
                lifecycle = object.__getattribute__(
                    prepared,
                    "_PreparedAgentRunMemoryAwareExecution__lifecycle",
                )
                recall = object.__getattribute__(
                    prepared,
                    "_PreparedAgentRunMemoryAwareExecution__recall",
                )
                observe = object.__getattribute__(
                    prepared,
                    "_PreparedAgentRunMemoryAwareExecution__observe",
                )
                self.assertEqual(
                    object.__getattribute__(
                        recall,
                        "_PreparedMemoryProfileCoordination__state",
                    ),
                    "revoked",
                )
                self.assertEqual(
                    object.__getattribute__(
                        observe,
                        "_PreparedMemoryProfileCoordination__state",
                    ),
                    "revoked",
                )
                original_release(
                    object.__getattribute__(
                        prepared,
                        "_PreparedAgentRunMemoryAwareExecution__custody",
                    )
                )

            self.assertEqual(release_states, ["observe_pending"])
            facts = agent_run_terminalization.read_agent_run_facts(
                app_home=joined.fixture.memory.app_home,
                job_id=lifecycle.job_id,
            )
            self.assertEqual(facts.validation_state, "completed", facts.errors)
            self.assertIsNotNone(facts.outer_trace_event)
            _assert_execution_released(self, joined, prepared)


def _coordinate(prepared, *, invocation_id: str):
    return memory_aware_coordinator._coordinate_agent_run_memory_aware_execution(
        prepared_execution=prepared,
        request=_request(),
        agent_run_invocation_id=invocation_id,
        vault=None,
    )


def _assert_interrupted_without_outer_terminal(
    test: unittest.TestCase,
    joined,
    job_id: str | None,
) -> None:
    test.assertIs(type(job_id), str)
    facts = agent_run_terminalization.read_agent_run_facts(
        app_home=joined.fixture.memory.app_home,
        job_id=job_id,
    )
    test.assertEqual(facts.validation_state, "interrupted", facts.errors)
    test.assertIsNone(facts.failure_closure_event)
    test.assertIsNone(facts.outer_trace_event)
    test.assertIsNone(facts.relation)


def _assert_execution_released(
    test: unittest.TestCase,
    joined,
    prepared,
) -> None:
    custody = object.__getattribute__(
        prepared,
        "_PreparedAgentRunMemoryAwareExecution__custody",
    )
    test.assertEqual(
        object.__getattribute__(
            custody,
            "_AgentRunMemoryAwareOuterInvocationCustody__state",
        ),
        "released",
    )
    test.assertEqual(
        object.__getattribute__(
            joined.fixture.outer_prebinding,
            "_AgentRunMemoryAwareOuterPrebinding__state",
        ),
        "revoked",
    )


def _catch_recall_then_attempt_model_source() -> str:
    return _agent_runtime_source(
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
        "output": [{"type": "text", "text": "provider caught Recall stop"}],
    }"""
    )


def _catch_model_then_return_source() -> str:
    return _agent_runtime_source(
        """    base = context.seal_base_blocks(tuple(request.payload["goal"]))
    try:
        context.invoke_bound_model_inference(layout=base, generation={})
    except Exception:
        pass
    return {
        "schema_version": 1,
        "output": [{"type": "text", "text": "provider caught model stop"}],
    }"""
    )


def _successful_model_agent_source() -> str:
    return _agent_runtime_source(
        """    base = context.seal_base_blocks(tuple(request.payload["goal"]))
    delegated = context.invoke_bound_model_inference(layout=base, generation={})
    if delegated.invocation_state != "succeeded":
        raise RuntimeError("bound model unavailable")
    return {
        "schema_version": 1,
        "output": delegated.response_envelope.data["output"],
    }"""
    )


def _invalid_agent_source() -> str:
    return _agent_runtime_source(
        """    context.seal_base_blocks(tuple(request.payload["goal"]))
    return {
        "schema_version": 1,
        "output": [{"type": "text", "text": "model was not attempted"}],
    }"""
    )


if __name__ == "__main__":
    unittest.main()
