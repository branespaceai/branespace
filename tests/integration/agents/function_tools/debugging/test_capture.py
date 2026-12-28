"""Capture observes approved portable input without changing model execution."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
)
from branespace.app.services.agents.debugging.capture import AgentModelInputCaptureStore
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackUnavailable,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_web_controls as hosted,
)
from tests.integration.agents.function_tools.execution import test_model_moves as fixture
from tests.integration.agents.function_tools.instructions.test_model_input import selected_layout
from tests.integration.agents.runs.sequential.execution import test_model_callback as sequential

PROFILE = {
    "preset_id": "diagnostic-fixture",
    "preset_revision": "sha256:" + "a" * 64,
    "session_id": None,
    "turn_id": None,
}


class ModelCaptureIntegrationTests(unittest.TestCase):
    def harness(self):
        value = fixture.FunctionToolModelMoveTests()
        self.addCleanup(value.doCleanups)
        value.setUp(profile=INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE)
        self.store = AgentModelInputCaptureStore()
        # This lower-level fixture intentionally has no saved Profile/accepted turn.
        # Production launch derives these coordinates from the configured Profile.
        value.bound._capture_profile = PROFILE
        value.bound._model_input_capture = self.store
        return value

    def enable(self):
        self.store.enable(PROFILE["preset_id"], PROFILE["preset_revision"])

    def test_active_run_only_captures_future_calls_and_keeps_native_contract(self):
        harness = self.harness()
        first = harness.invoke(layout=selected_layout())
        self.assertIsNone(self.store.snapshot(first.move.id))
        self.enable()
        second = harness.invoke(layout=selected_layout())
        captured = self.store.snapshot(second.move.id)
        actual = harness.requests()[-1]
        self.assertEqual(captured["request"], {k: v for k, v in actual.items() if k != "metadata"})
        self.assertEqual(captured["run_id"], harness.run.id)
        self.assertEqual(captured["move_id"], second.move.id)
        self.assertEqual(captured["callback_ordinal"], second.move.sequence)
        self.assertEqual(captured["preset_revision"], PROFILE["preset_revision"])
        self.assertEqual(
            captured["layout"]["instructions"][0]["text"], selected_layout().instruction_texts[0]
        )
        self.assertIs(second.move.state, MoveState.COMPLETED)
        self.assertNotIn(selected_layout().instruction_texts[0], repr(harness.events.list_events()))

    def test_failed_final_currentness_fence_does_not_capture_or_invoke(self):
        harness = self.harness()
        self.enable()
        current, count = harness.bound.require_current, 0

        def fail_final(*args):
            nonlocal count
            count += 1
            if count > 1:
                raise SequentialAgentModelCallbackUnavailable("authority_denied")
            return current(*args)

        with (
            patch.object(harness.bound, "require_current", fail_final),
            self.assertRaises(SequentialAgentModelCallbackUnavailable),
        ):
            harness.invoke(layout=selected_layout())
        self.assertEqual(harness.requests(), [])
        self.assertEqual(self.store.snapshots(PROFILE["preset_id"]), [])

    def test_capture_fault_cannot_change_success_or_repeat_provider(self):
        harness = self.harness()
        self.enable()
        with patch.object(self.store, "record", side_effect=RuntimeError("diagnostic failure")):
            result = harness.invoke(layout=selected_layout())
        self.assertIs(result.move.state, MoveState.COMPLETED)
        self.assertEqual(len(harness.requests()), 1)
        self.assertEqual(self.store.snapshots(PROFILE["preset_id"]), [])

    def test_ordinary_sequential_request_uses_same_passive_typed_boundary(self):
        self.store = AgentModelInputCaptureStore()
        self.enable()
        with tempfile.TemporaryDirectory() as tmp, sequential._model_harness(Path(tmp)) as harness:
            harness.callback._model_input_capture = self.store
            harness.callback._capture_profile = PROFILE
            result = harness.callback.invoke(layout=sequential._layout(), generation={})
            self.assertIsNotNone(result)
            moves = harness.runtime_store.list_moves_for_run(harness.run_id)
            captured = self.store.snapshot(moves[0].id)
            self.assertEqual(captured["request"]["input"][0]["text"], sequential._INPUT_SENTINEL)
            self.assertNotIn("instructions", captured["request"])
            self.assertEqual(captured["run_id"], harness.run_id)

    def test_revocation_during_observation_prevents_sequential_entry_and_capture(self):
        self.store = AgentModelInputCaptureStore()
        self.enable()
        with sequential._model_harness() as harness:
            harness.callback._model_input_capture = self.store
            harness.callback._capture_profile = PROFILE
            record = self.store.record

            def revoke(**values):
                copy = record(**values)
                harness.session.effect_state = "binding_changed"
                return copy

            with (
                patch.object(self.store, "record", side_effect=revoke) as observed,
                self.assertRaises(SequentialAgentModelCallbackUnavailable) as failure,
            ):
                harness.callback.invoke(layout=sequential._layout(), generation={})
            observed.assert_called_once()
            self.assertEqual(failure.exception.reason_code, "binding_changed")
            self.assertEqual(harness.provider_call_count, 0)
            self.assertEqual(self.store.snapshots(PROFILE["preset_id"]), [])

    def test_hosted_worker_derives_profile_and_turn_coordinates_without_fixture_override(self):
        harness = hosted.FunctionToolWebHttpWorkerTests()
        self.addCleanup(harness.doCleanups)
        store = AgentModelInputCaptureStore()
        original = AppFunctionToolWebEndpoint.__init__

        def configure(endpoint, **options):
            original(endpoint, **options, model_input_capture=store)

        with patch.object(AppFunctionToolWebEndpoint, "__init__", configure):
            harness.setUp()
        record = harness.f.roles.profile.record
        store.enable(record.preset_id, record.revision)
        harness.test_hosted_endpoint_completes_the_real_model_tool_model_worker_flow()
        captured = store.snapshots(record.preset_id, record.revision)
        self.assertEqual(len(captured), 2)
        turn = harness.f.f.sessions.get_session(session_id=harness.f.f.session_id).turns[-1]
        self.assertTrue(all(item["session_id"] == harness.f.f.session_id for item in captured))
        self.assertTrue(all(item["turn_id"] == turn.turn_id for item in captured))
        self.assertTrue(all(item["run_id"] == turn.run_id for item in captured))
        self.assertTrue(all(item["job_id"] == turn.job_id for item in captured))
        self.assertTrue(all(item["preset_revision"] == record.revision for item in captured))
