"""Function-tool consent is an exact variant of the existing one-use ceremony."""

from __future__ import annotations

import json
import unittest
from copy import deepcopy
from uuid import uuid4

from branespace.app.services.agent_runs.sequential.initial_challenge_presenter import (
    render_sequential_run_initial_challenge,
)
from branespace.kernel.domain.agent_tools.authority import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.agent_tools.bindings import SavedToolBinding, SavedToolBindingSet
from branespace.kernel.domain.agent_tools.initial_consent import (
    validate_function_tool_turn_run_bound,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunApprovalDecision,
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeToken,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    SequentialRunSupervisedChallengeState,
    build_sequential_run_prepare_result,
    consume_sequential_run_challenge,
    decide_sequential_run_challenge_cli,
    expire_sequential_run_challenge,
    new_prepared_sequential_run_challenge,
    new_sequential_run_challenge_packet,
    parse_sequential_run_approval_decision,
    parse_sequential_run_prepare_result,
    sequential_run_cli_approval_phrase,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.contract.tools.test_binding_authority import (
    remote_binding_payload,
    typed_binding_payload,
)
from tests.unit.kernel.domain.agents import test_sequential_run_challenges as fixture

SUFFIX = "sequential_function_tools_trusted_host.v1"
WARNING_ID = "agent.run.warning.function_tools_trusted_host.v1"


def payloads(profile=FUNCTION_TOOLS_PROFILE):
    descriptor = fixture._descriptor()
    request = to_json_compatible(fixture._prepare_request().payload)
    request.update(
        schema_id=f"agent.run.prepare_request.{SUFFIX}",
        memory_mode="disabled",
        memory_recall_provider_id=None,
        memory_observe_provider_id=None,
        memory_scope_id=None,
        computer_cwd="/tmp/conversation/work",
    )
    for prefix in ("image_generation", "web_search"):
        for field in ("provider_id", "provider_plugin_id", "model_id"):
            request[f"{prefix}_{field}"] = None
    request["request"]["metadata"] = fixture._conversation_metadata()
    bindings = SavedToolBindingSet((SavedToolBinding(remote_binding_payload()),))
    request.update(
        saved_profile_id="preset_" + "1" * 32,
        saved_profile_revision="rev_" + "2" * 32,
        function_tool_binding_set_digest=bindings.digest,
    )
    plan = fixture._plan_payload(descriptor_digest=descriptor.descriptor_digest)
    for name in tuple(plan):
        if name in request and name not in ("schema_id", "schema_version"):
            plan[name] = deepcopy(request[name])
    plan.update(
        schema_id=f"agent.run.plan.{SUFFIX}",
        execution_profile=profile,
        memory_plugin_id=None,
        request_schema_id=(
            "agent.run.request.sequential_conversation.v2"
            if profile == FUNCTION_TOOLS_PROFILE
            else "agent.run.request.sequential_conversation_contextual.v3"
        ),
        saved_profile_id=request["saved_profile_id"],
        saved_profile_revision=request["saved_profile_revision"],
        function_tool_binding_set_digest=bindings.digest,
        function_tool_bindings=[to_json_compatible(item.payload) for item in bindings.bindings],
        function_tool_warning_id=WARNING_ID,
    )
    return descriptor, request, plan


def prepared(profile=FUNCTION_TOOLS_PROFILE):
    descriptor, request, plan = payloads(profile)
    packet = new_sequential_run_challenge_packet(
        challenge_id=plan["challenge_id"],
        safe_computer_resource_descriptor=descriptor,
        prepare_request=SequentialRunPrepareRequest(request),
        challenge_token=SequentialRunChallengeToken.from_transport_value(fixture._TOKEN_TEXT),
    )
    return build_sequential_run_prepare_result(packet, SequentialRunDisplayedPlan(plan))


def turn_run_binding_payload(profile=FUNCTION_TOOLS_PROFILE):
    result = prepared(profile)
    plan = result.plan.payload
    return {
        "schema_version": 1,
        "previous_revision": 2,
        "execution_profile": profile,
        "preset_id": plan["saved_profile_id"],
        "preset_revision": plan["saved_profile_revision"],
        "agent_run_invocation_id": plan["invocation_id"],
        "agent_binding_digest": plan["agent_binding_digest"],
        "initial_challenge_id": plan["challenge_id"],
        "plan_commitment": result.plan_commitment,
        **{
            key: str(uuid4())
            for key in (
                "turn_id",
                "conversation_id",
                "accepted_event_id",
                "generation_id",
                "host_generation_id",
                "job_id",
                "run_id",
            )
        },
    }


class FunctionToolInitialChallengeTests(unittest.TestCase):
    def test_turn_run_binding_is_closed_content_free_metadata_for_exact_profiles(self):
        for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE):
            value = turn_run_binding_payload(profile)
            self.assertEqual(validate_function_tool_turn_run_bound(value), value)
            for key, invalid in (
                ("schema_version", True),
                ("previous_revision", True),
                ("previous_revision", 0),
                ("previous_revision", 2**63 - 1),
                ("execution_profile", "agent.run.sequential.conversation_trusted_host.v1"),
                ("turn_id", None),
                ("job_id", "not-a-job"),
                ("preset_id", "anything"),
                ("agent_binding_digest", "sha256:bad"),
                ("plan_commitment", "not-approved"),
                ("arguments", {"private": "input"}),
            ):
                with (
                    self.subTest(profile=profile, key=key, invalid=invalid),
                    self.assertRaisesRegex(ValueError, "^function_tool_turn_run_binding_invalid$"),
                ):
                    validate_function_tool_turn_run_bound(dict(value) | {key: invalid})

    def test_two_exact_profiles_round_trip_and_preserve_the_one_use_state_machine(self):
        for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE):
            with self.subTest(profile=profile):
                result = prepared(profile)
                self.assertEqual(result.schema_id, f"agent.run.prepare_result.{SUFFIX}")
                self.assertEqual(
                    result.challenge_packet.schema_id, f"agent.run.challenge_packet.{SUFFIX}"
                )
                self.assertEqual(
                    parse_sequential_run_prepare_result(result.to_transport_payload()), result
                )
                challenge = new_prepared_sequential_run_challenge(
                    result, physical_resource_lock_id=fixture._DIGEST_2
                )
                decision = SequentialRunApprovalDecision(
                    schema_id=f"agent.run.approval_decision.{SUFFIX}",
                    challenge_packet=result.challenge_packet,
                    decision=SequentialRunApprovalDecisionValue.APPROVE,
                )
                self.assertEqual(
                    parse_sequential_run_approval_decision(decision.to_transport_payload()),
                    decision,
                )
                approved = decide_sequential_run_challenge_cli(
                    challenge,
                    prepare_result=result,
                    decision=decision,
                    approval_phrase=sequential_run_cli_approval_phrase(result.plan_commitment),
                    transitioned_at="2026-07-26T12:00:01Z",
                )
                consumed = consume_sequential_run_challenge(
                    approved,
                    prepare_result=result,
                    job_id=fixture._id(31),
                    run_id=fixture._id(32),
                    delegation_id=fixture._id(33),
                    transitioned_at="2026-07-26T12:00:02Z",
                )
                self.assertIs(consumed.state, SequentialRunSupervisedChallengeState.CONSUMED)
                durable = json.dumps(to_json_compatible(consumed.payload))
                for private in (fixture._TOKEN_TEXT, "Earlier request", "Read one local document."):
                    self.assertNotIn(private, durable)
                with self.assertRaises(ValueError):
                    consume_sequential_run_challenge(
                        consumed,
                        prepare_result=result,
                        job_id=fixture._id(31),
                        run_id=fixture._id(32),
                        delegation_id=fixture._id(33),
                        transitioned_at="2026-07-26T12:00:03Z",
                    )

    def test_mixed_legacy_and_function_tool_envelopes_are_rejected(self):
        result = prepared()
        value = to_json_compatible(result.to_transport_payload())
        for target, field, replacement in (
            ((), "schema_id", "agent.run.prepare_result.sequential_trusted_host.v1"),
            (
                ("challenge_packet",),
                "schema_id",
                "agent.run.challenge_packet.sequential_trusted_host.v1",
            ),
            (("plan",), "schema_id", "agent.run.plan.sequential_trusted_host.v1"),
            (
                ("challenge_packet", "prepare_request"),
                "schema_id",
                "agent.run.prepare_request.sequential_trusted_host.v2",
            ),
            (("plan",), "execution_profile", "agent.run.sequential.trusted_host.v1"),
            (
                ("plan",),
                "request_schema_id",
                "agent.run.request.sequential_conversation_contextual.v3",
            ),
            (("plan",), "saved_profile_revision", "rev_" + "3" * 32),
            (("plan",), "function_tool_binding_set_digest", fixture._DIGEST_1),
            (("plan",), "function_tool_warning_id", "untrusted.warning"),
            (("plan",), "schema_version", True),
        ):
            with self.subTest(target=target, field=field):
                changed = deepcopy(value)
                item = changed
                for key in target:
                    item = item[key]
                item[field] = replacement
                with self.assertRaises(ValueError):
                    parse_sequential_run_prepare_result(changed)

    def test_profile_identity_is_bound_to_the_actual_conversation_request(self):
        for field, replacement in (
            ("saved_profile_id", "preset_" + "9" * 32),
            ("saved_profile_revision", "rev_" + "9" * 32),
        ):
            _, request, plan = payloads()
            request[field] = replacement
            plan[field] = replacement
            with self.subTest(field=field), self.assertRaises(ValueError):
                SequentialRunPrepareRequest(request)
            with self.subTest(field=field), self.assertRaises(ValueError):
                SequentialRunDisplayedPlan(plan)

    def test_first_lane_refuses_unsealed_delegation_and_unimplemented_roles(self):
        _, request, plan = payloads()
        changed = deepcopy(request)
        changed["image_generation_provider_id"] = "image.example"
        changed["image_generation_provider_plugin_id"] = "plugin.image.example"
        changed["image_generation_model_id"] = "image-model"
        with self.assertRaises(ValueError):
            SequentialRunPrepareRequest(changed)
        changed = deepcopy(plan)
        changed["function_tool_bindings"][0]["effective_policy"]["operation_approval_class"] = (
            "run_delegated"
        )
        with self.assertRaises(ValueError):
            SequentialRunDisplayedPlan(changed)
        typed = typed_binding_payload()
        typed["effective_policy"]["operation_approval_class"] = "run_delegated"
        bindings = SavedToolBindingSet((SavedToolBinding(typed),))
        changed = deepcopy(plan)
        changed["function_tool_bindings"] = [
            to_json_compatible(item.payload) for item in bindings.bindings
        ]
        changed["function_tool_binding_set_digest"] = bindings.digest
        with self.assertRaises(ValueError):
            SequentialRunDisplayedPlan(changed)
        changed = deepcopy(request)
        changed["request"]["attachments"] = [fixture._attachment()]
        with self.assertRaises(ValueError):
            SequentialRunPrepareRequest(changed)

    def test_expiry_and_wrong_phrase_do_not_produce_consumable_approval(self):
        result = prepared()
        challenge = new_prepared_sequential_run_challenge(
            result, physical_resource_lock_id=fixture._DIGEST_2
        )
        expired = expire_sequential_run_challenge(challenge, transitioned_at="2026-07-26T12:05:00Z")
        decision = SequentialRunApprovalDecision(
            schema_id=f"agent.run.approval_decision.{SUFFIX}",
            challenge_packet=result.challenge_packet,
            decision="approve",
        )
        with self.assertRaises(ValueError):
            decide_sequential_run_challenge_cli(
                expired,
                prepare_result=result,
                decision=decision,
                approval_phrase=sequential_run_cli_approval_phrase(result.plan_commitment),
                transitioned_at="2026-07-26T12:05:00Z",
            )
        denied = decide_sequential_run_challenge_cli(
            challenge,
            prepare_result=result,
            decision=decision,
            approval_phrase="yes",
            transitioned_at="2026-07-26T12:00:01Z",
        )
        self.assertIs(denied.state, SequentialRunSupervisedChallengeState.INVALIDATED)

    def test_trusted_presenter_displays_tool_approval_and_egress_without_token(self):
        result = prepared()
        display, phrase = render_sequential_run_initial_challenge(result)
        self.assertTrue(display.isascii())
        for value in (
            b"per_operation",
            b"unclassified_external",
            b"read_document",
            b"function_tool_binding_set_digest",
            b"saved_profile_revision",
            b"model.example",
            b"tool definitions",
            b"destructive, financial, or physical",
        ):
            self.assertIn(value, display)
        self.assertNotIn(fixture._TOKEN_TEXT.encode(), display)
        self.assertEqual(
            phrase.decode(), sequential_run_cli_approval_phrase(result.plan_commitment)
        )
