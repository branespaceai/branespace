"""Actual saved roles prepare a private packet and content-free durable consent."""

from __future__ import annotations

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    FunctionToolInitialConsentUnavailable,
    prepare_function_tool_initial_consent,
    prepare_function_tool_web_initial_consent,
)
from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    FunctionToolInitialOwnerUnavailable,
    prepare_function_tool_cli_initial_run,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    apply_cli_sequential_run_challenge_decision_with_receipt,
    prepare_durable_sequential_run_challenge,
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.presenter import (
    render_sequential_run_initial_challenge,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_web_roles,
)
from branespace.app.services.agents.tools.preparation.profile import (
    prepare_function_tool_profile,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    SequentialRunSupervisedChallengeState,
    build_sequential_run_prepare_result,
    new_prepared_sequential_run_challenge,
    new_sequential_run_challenge_packet,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBindingSet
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

    def test_web_packet_binds_actual_presenter_and_cannot_cross_the_cli_surface(self):
        support, h, cli_inputs = self.harness()
        origin, scope = "http://127.0.0.1:18873", f"app_home:{h.home}"
        generation = h.mounted.computer_resources.host_generation_id
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=generation,
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
        )
        self.addCleanup(registry.close)
        session = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code),
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
            host_generation_id=generation,
        )
        before = h.events.list_events()
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            prepare_function_tool_web_initial_consent(**cli_inputs)
        with prepare_function_tool_web_roles(
            **support.arguments(h),
            predicate_count=1,
            computer_allowance=1,
            delegation_lifetime_seconds=600,
            verified_authority_scope=scope,
            shell_origin=origin,
            presenter_registry=registry,
            presenter_session_id=session.presenter_session_id,
        ) as roles:
            inputs = cli_inputs | {"profile": roles.profile, "computer": roles.computer}
            with self.assertRaises(FunctionToolInitialConsentUnavailable):
                prepare_function_tool_initial_consent(**inputs)
            prepared = prepare_function_tool_web_initial_consent(**inputs)
            prepared.require_current()
            plan = prepared.prepare_result.plan.payload
            request = prepared.prepare_result.challenge_packet.prepare_request.payload
            self.assertEqual(plan["command_origin"], "local.http")
            self.assertEqual(plan["presenter_session_id"], session.presenter_session_id)
            self.assertEqual(request["presenter_session_id"], session.presenter_session_id)
            self.assertEqual(plan["authority_scope"], scope)
            self.assertEqual(plan["saved_profile_revision"], h.preset.revision)
            self.assertEqual(h.events.list_events(), before)
            with patch(
                "branespace.app.services.agents.runs.function_tools.preparation.owner."
                "FunctionToolInitialRunOwner",
                side_effect=AssertionError("Web custody reached the CLI owner"),
            ) as owner:
                with self.assertRaises(FunctionToolInitialOwnerUnavailable):
                    prepare_function_tool_cli_initial_run(prepared)
                owner.assert_not_called()
            registry.close()
            with self.assertRaises(FunctionToolInitialConsentUnavailable):
                prepared.require_current()
        self.assertEqual(h.events.list_events(), before)
        self.assertFalse(h.computer_calls.exists())

    def test_actual_profile_packet_persists_and_decides_without_creating_a_run_or_effect(self):
        _, h, inputs = self.harness()
        before = h.events.list_events()
        prepared = prepare_function_tool_initial_consent(**inputs)
        prepared.require_current()
        self.assertEqual(h.events.list_events(), before)
        result = prepared.prepare_result
        self.assertEqual(result.plan.payload["function_tool_binding_set_digest"], h.bindings.digest)
        self.assertEqual(result.plan.payload["saved_profile_revision"], h.preset.revision)
        display, phrase = render_sequential_run_initial_challenge(result)
        self.assertIn(b"document.read", display)
        self.assertNotIn(
            result.challenge_packet.challenge_token.to_transport_value().encode(), display
        )
        challenge = new_prepared_sequential_run_challenge(
            result,
            physical_resource_lock_id=inputs["computer"].physical_resource_lock_id,
        )
        stored = prepare_durable_sequential_run_challenge(
            app_home=h.home,
            challenge=challenge,
            now=result.plan.payload["issued_at"],
        )
        self.assertEqual(stored.challenge, challenge)
        receipt = apply_cli_sequential_run_challenge_decision_with_receipt(
            app_home=h.home,
            expected=challenge,
            prepare_result=result,
            approval_phrase=phrase.decode(),
            transitioned_at=result.plan.payload["issued_at"],
        )
        self.assertTrue(receipt.applied)
        self.assertIs(receipt.challenge.state, SequentialRunSupervisedChallengeState.APPROVED)
        self.assertEqual(
            read_durable_sequential_run_challenge(
                app_home=h.home,
                challenge_id=challenge.challenge_id,
            ),
            receipt.challenge,
        )
        again = apply_cli_sequential_run_challenge_decision_with_receipt(
            app_home=h.home,
            expected=challenge,
            prepare_result=result,
            approval_phrase=phrase.decode(),
            transitioned_at=result.plan.payload["issued_at"],
        )
        self.assertFalse(again.applied)
        self.assertEqual(again.challenge, receipt.challenge)
        self.assertEqual(h.events.list_events(), before)
        self.assertEqual(h.requests(), [])
        self.assertFalse(h.computer_calls.exists())
        durable = json.dumps(to_json_compatible(receipt.challenge.payload))
        for private in (
            "Earlier request",
            "Read one local document.",
            result.challenge_packet.challenge_token.to_transport_value(),
        ):
            self.assertNotIn(private, durable)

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

    def test_authenticated_but_substituted_tool_inventory_and_revoked_resource_are_refused(self):
        _, h, inputs = self.harness()
        prepared = prepare_function_tool_initial_consent(**inputs)
        result = prepared.prepare_result
        request = to_json_compatible(result.challenge_packet.prepare_request.payload)
        plan = to_json_compatible(result.plan.payload)
        request["function_tool_binding_set_digest"] = SavedToolBindingSet(()).digest
        plan.update(
            function_tool_binding_set_digest=request["function_tool_binding_set_digest"],
            function_tool_bindings=[],
        )
        packet = new_sequential_run_challenge_packet(
            challenge_id=result.challenge_packet.challenge_id,
            safe_computer_resource_descriptor=result.challenge_packet.safe_computer_resource_descriptor,
            challenge_token=result.challenge_packet.challenge_token,
            prepare_request=SequentialRunPrepareRequest(request),
        )
        forged = replace(
            prepared,
            prepare_result=build_sequential_run_prepare_result(
                packet, SequentialRunDisplayedPlan(plan)
            ),
        )
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            forged.require_current()
        changed_computer = to_json_compatible(prepared.computer_plan.payload)
        changed_computer["approved_cwd"] = "/another/path"
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            replace(
                prepared, computer_plan=type(prepared.computer_plan)(changed_computer)
            ).require_current()
        before = h.events.list_events()
        inputs["computer"]._revoke_initial_challenge_preparation()
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            prepared.require_current()
        self.assertEqual(h.events.list_events(), before)
        self.assertEqual(h.requests(), [])

    def test_attachment_required_profile_refuses_missing_artifact_inputs(self):
        _, h, inputs = self.harness(profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE)
        before = h.events.list_events()
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            prepare_function_tool_initial_consent(**inputs)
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
