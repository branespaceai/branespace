"""Actual saved roles prepare a private packet and content-free durable consent."""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import UTC, datetime

from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    FunctionToolInitialConsentUnavailable,
    prepare_function_tool_initial_consent,
)
from branespace.app.services.agents.tools.preparation.profile import (
    prepare_function_tool_profile,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as fixture
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent_fixture


class FunctionToolInitialConsentTests(unittest.TestCase):
    def harness(self, **options):
        support = fixture.FunctionToolProfilePreparationTests()
        support.addCleanup = self.enterContext(ExitStack()).callback
        h = support.harness(**options)
        profile = prepare_function_tool_profile(**support.arguments(h))
        computer = support.computer(h)
        _, request, _ = consent_fixture.payloads(h.profile)
        turn = request["request"]["metadata"]["branespace.conversation_turn.v1"]
        turn.update(
            preset_id=h.preset.preset_id,
            preset_revision=h.preset.revision,
            conversation_authority_agent_provider_id=h.document.agent_provider_id,
            conversation_authority_agent_provider_plugin_id=h.document.agent_provider_plugin_id,
        )
        inputs = dict(
            profile=profile,
            computer=computer,
            request=request["request"],
            computer_cwd=request["computer_cwd"],
            computer_predicates=request["computer_predicates"],
        )
        return support, h, inputs

    def test_profile_and_computer_drift_expiry_and_foreign_thread_refuse_currentness(self):
        support, h, inputs = self.harness()
        prepared = prepare_function_tool_initial_consent(**inputs)
        prepared.require_current()
        deadline = datetime.fromisoformat(
            prepared.prepare_result.plan.payload["challenge_expires_at"]
        )
        with self.assertRaisesRegex(
            FunctionToolInitialConsentUnavailable, "^function_tool_initial_consent_unavailable$"
        ):
            prepared.require_current(now=deadline)
        with (
            ThreadPoolExecutor(max_workers=1) as worker,
            self.assertRaises(FunctionToolInitialConsentUnavailable),
        ):
            worker.submit(prepared.require_current).result()
        support.replace_profile(h, display_name="Revised tools")
        before = h.events.list_events()
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            prepared.require_current()
        self.assertEqual(h.events.list_events(), before)
        self.assertEqual(h.requests(), [])
        self.assertFalse(h.computer_calls.exists())

    def test_supported_native_roles_remain_in_consent_and_naive_clock_is_refused(self):
        _, h, inputs = self.harness(native=True)
        before = h.events.list_events()
        prepared = prepare_function_tool_initial_consent(**inputs)
        for name in ("image_generation", "web_search"):
            role = getattr(prepared.profile, name)
            self.assertIsNotNone(role)
            self.assertEqual(getattr(prepared.binding, name + "_binding"), role.binding)
            for field in ("provider_id", "provider_plugin_id", "model_id"):
                self.assertEqual(
                    prepared.prepare_result.challenge_packet.prepare_request.payload[
                        name + "_" + field
                    ],
                    role.binding.payload[field],
                )
        self.assertEqual(
            prepared.prepare_result.plan.payload["agent_binding_digest"], prepared.binding.digest
        )
        self.assertEqual(h.events.list_events(), before)
        self.assertEqual(h.requests(), [])
        self.assertFalse(h.computer_calls.exists())
        # A caller-supplied local/naive clock cannot be mistaken for UTC authority.
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            prepare_function_tool_initial_consent(
                **inputs, now=datetime.now(UTC).replace(tzinfo=None)
            )
