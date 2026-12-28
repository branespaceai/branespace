from __future__ import annotations

import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.agents.runs.core.model_child as model_child
import branespace.app.services.governance.capabilities.invocations.queries as invocation_queries
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from branespace.data_layer.sqlite.substrate.events import store as event_store
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.integration.agents.runs.invocation.strict_model_child_fixture import (
    MODEL_INPUT_SENTINEL,
    StrictLeafFixture,
    child_events,
    execute_child,
    known_attempt_facts,
    prepared_child,
    prepared_leaf,
    provider_call_count,
    strict_leaf_fixture,
    strict_stage_failure,
)
from tests.support.plugins.lifecycle import (
    STRICT_INVALID_RESPONSE_SENTINEL as INVALID_RESPONSE_SENTINEL,
)
from tests.support.plugins.lifecycle import (
    STRICT_MODEL_OUTPUT_SENTINEL as MODEL_OUTPUT_SENTINEL,
)
from tests.support.plugins.lifecycle import (
    STRICT_PROVIDER_FAILURE_SENTINEL as PROVIDER_FAILURE_SENTINEL,
)

_CLAIM_EVENTS = (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)


class AgentRunStrictModelChildTests(unittest.TestCase):
    def test_child_owns_two_writers_and_one_dispatch_read_without_raw_sessions(self):
        with prepared_leaf() as (fixture, prepared):
            provider = prepared._storage_provider
            original = type(provider).phase_session
            phases, active = [], []

            @contextmanager
            def counted(owner, **kwargs):
                if owner is not provider:
                    raise AssertionError("Child opened a different storage owner")
                phases.append(kwargs.get("readonly", False))
                active.append(True)
                try:
                    with original(owner, **kwargs) as phase:
                        yield phase
                finally:
                    active.pop()

            original_invoke = model_child._invoke_untyped_prepared_capability_provider

            def invoke(*args, **kwargs):
                self.assertEqual(active, [], "Provider dispatch must follow claim cleanup")
                return original_invoke(*args, **kwargs)

            with (
                patch.object(type(provider), "phase_session", counted),
                patch.object(
                    type(provider), "session", side_effect=AssertionError("Unowned session")
                ),
                patch.object(model_child, "_invoke_untyped_prepared_capability_provider", invoke),
            ):
                attempt = execute_child(prepared)
            self.assertEqual(attempt.attempt_state, "succeeded")
            self.assertEqual(phases, [False, True, False])
            self.assertEqual(provider_call_count(fixture), 1)

    def test_postcommit_session_cleanup_failure_preserves_unknown_at_each_child_phase(self):
        for phase in range(1, 3):
            with self.subTest(phase=phase), prepared_leaf() as (fixture, prepared):
                provider = prepared._storage_provider
                original = type(provider).phase_session
                writes = 0

                @contextmanager
                def cleanup_failure(
                    owner, *, selected=provider, target=phase, original=original, **kwargs
                ):
                    nonlocal writes
                    with original(owner, **kwargs) as session:
                        yield session
                    if owner is selected and not kwargs.get("readonly", False):
                        writes += 1
                        if writes == target:
                            raise ConversationStorageError("controlled cleanup failure")

                with patch.object(type(provider), "phase_session", cleanup_failure):
                    result = execute_child(prepared)
                self.assertEqual(result.attempt_state, "outcome_unknown", result)
                self.assertEqual(writes, phase)
                self.assertEqual(provider_call_count(fixture), 0 if phase == 1 else 1)

    def test_changed_selected_route_cannot_claim_or_dispatch(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = strict_leaf_fixture(Path(tmpdir))
            for changes in (
                {"command_origin": "fixture.foreign"},
                {"command_name": "fixture.foreign.command"},
                {"selected_risk_class": "low"},
                {"selected_provider_plugin_id": "ai.branespace.fixture.foreign"},
                {"selected_provider_id": "ai.branespace.fixture.foreign.default"},
            ):
                with self.subTest(changes=changes), prepared_child(fixture) as prepared:
                    changed = replace(
                        prepared, request_envelope=replace(prepared.request_envelope, **changes)
                    )
                    attempt = execute_child(changed)
                    self.assertEqual(attempt.attempt_state, "unavailable")
                    self.assertEqual(
                        child_events(fixture, prepared.request_envelope.invocation_id), ()
                    )
                    self.assertEqual(provider_call_count(fixture), 0)

    def test_returned_outcome_unknown_keeps_only_the_pre_effect_prefix(self) -> None:
        with prepared_leaf() as (fixture, prepared):
            child_invocation_id = prepared.request_envelope.invocation_id
            unknown = replace(
                invocation_queries.handler_missing_result(preparation=prepared.preparation),
                invocation_state="outcome_unknown",
                invocation_reason="provider outcome is unknown.",
                request_envelope=prepared.request_envelope,
            )

            with patch.object(
                model_child,
                "_invoke_untyped_prepared_capability_provider",
                return_value=unknown,
            ):
                attempt = execute_child(prepared)

            events = child_events(fixture, child_invocation_id)
            self.assertEqual(attempt.attempt_state, "outcome_unknown")
            self.assertEqual(attempt.child_model_invocation_id, child_invocation_id)
            self.assertEqual(events, (attempt.intent_event, attempt.started_event))
            self.assertEqual(tuple(event.event_type for event in events), _CLAIM_EVENTS)
            self.assertIsNone(attempt.terminal_event)
            self.assertIsNone(attempt.trace_event)
            self.assertEqual(provider_call_count(fixture), 0)
            self.assert_no_later_agent_closure(fixture, child_invocation_id)
            self.assert_content_free(events)

    def test_known_rollback_at_each_stage_stops_without_reinvocation(self) -> None:
        expected = (
            ("intent", "unavailable", (), 0),
            ("started", "unavailable", (), 0),
            ("terminal", "provenance_invalid", _CLAIM_EVENTS, 1),
            ("trace", "provenance_invalid", _CLAIM_EVENTS, 1),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = strict_leaf_fixture(Path(tmpdir))
            for stage, attempt_state, expected_types, expected_calls in expected:
                with (
                    self.subTest(stage=stage),
                    prepared_child(fixture, input_text=f"known-{stage}") as prepared,
                ):
                    child_invocation_id = prepared.request_envelope.invocation_id
                    calls_before = provider_call_count(fixture)

                    with strict_stage_failure(
                        stage,
                        RuntimeError(f"known rollback at {stage}: {PROVIDER_FAILURE_SENTINEL}"),
                    ):
                        attempt = execute_child(prepared)

                    events = child_events(fixture, child_invocation_id)
                    self.assertEqual(attempt.attempt_state, attempt_state)
                    self.assertEqual(attempt.child_model_invocation_id, child_invocation_id)
                    self.assertEqual(
                        tuple(event.event_type for event in events),
                        expected_types,
                    )
                    self.assertEqual(
                        provider_call_count(fixture) - calls_before,
                        expected_calls,
                    )
                    self.assertEqual(known_attempt_facts(attempt), events)
                    self.assertIsNone(attempt.trace_event)
                    self.assertIsNone(attempt.provider_result.response_envelope)
                    self.assertNotIn(PROVIDER_FAILURE_SENTINEL, repr(attempt.provider_result))
                    self.assert_no_later_agent_closure(fixture, child_invocation_id)

    def assert_content_free(self, events: tuple[Event, ...]) -> None:
        durable_text = repr(tuple(event.payload for event in events))
        for sentinel in (
            MODEL_INPUT_SENTINEL,
            MODEL_OUTPUT_SENTINEL,
            PROVIDER_FAILURE_SENTINEL,
            INVALID_RESPONSE_SENTINEL,
        ):
            self.assertNotIn(sentinel, durable_text)
        for event in events:
            self.assertFalse(event.payload["payload_persisted"])
            self.assertFalse(event.payload["response_data_persisted"])

    def assert_no_later_agent_closure(
        self,
        fixture: StrictLeafFixture,
        child_invocation_id: str,
    ) -> None:
        parent_invocation_id = f"agent-{child_invocation_id}"
        closure_events = event_store.read_events_by_type(
            database_path(fixture.app_home),
            event_types=(AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,),
        )
        self.assertFalse(
            any(
                event.payload.get("agent_run_invocation_id") == parent_invocation_id
                for event in closure_events
            )
        )
        trace_events = event_store.read_events_by_type(
            database_path(fixture.app_home),
            event_types=(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,),
        )
        self.assertFalse(
            any(
                event.payload.get("invocation_id") == parent_invocation_id
                or event.payload.get("capability_name") == "agent.run"
                for event in trace_events
            )
        )


if __name__ == "__main__":
    unittest.main()
