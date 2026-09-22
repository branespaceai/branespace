"""Function-tool consent is an exact variant of the existing one-use ceremony."""

from __future__ import annotations

import json
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.preparation.initial.presenter import (
    render_sequential_run_initial_challenge,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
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
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_DELEGATED_CHALLENGE_SCHEMAS,
    validate_function_tool_turn_run_bound,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from tests.contract.tools.agent.test_binding_authority import (
    remote_binding_payload,
    typed_binding_payload,
)
from tests.unit.agents.run_contracts import test_sequential_run_challenges as fixture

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
    def test_model_round_snapshot_is_signed_rendered_and_not_a_request_override(self):
        original = prepared()
        value = to_json_compatible(original.plan.payload)
        value["agent_run_policy"] = {"revision": 7, "policy": {"maximum_model_rounds": 42}}
        captured = build_sequential_run_prepare_result(
            original.challenge_packet, SequentialRunDisplayedPlan(value)
        )
        self.assertNotEqual(captured.plan_commitment, original.plan_commitment)
        self.assertEqual(
            parse_sequential_run_prepare_result(captured.to_transport_payload()), captured
        )
        rendering, _ = render_sequential_run_initial_challenge(captured)
        self.assertIn(b"plan.agent_run_policy.policy.maximum_model_rounds", rendering)
        self.assertIn(b"42", rendering)
        substituted = to_json_compatible(captured.to_transport_payload())
        substituted["plan"]["agent_run_policy"]["policy"]["maximum_model_rounds"] = 43
        with self.assertRaises(ValueError):
            parse_sequential_run_prepare_result(substituted)
        request = to_json_compatible(original.challenge_packet.prepare_request.payload)
        request["agent_run_policy"] = value["agent_run_policy"]
        with self.assertRaises(ValueError):
            SequentialRunPrepareRequest(request)

    def test_finite_typed_read_variant_binds_complete_requests_and_preserves_old_variant(self):
        descriptor, request, plan = payloads()
        typed = typed_binding_payload()
        typed["effective_policy"]["operation_approval_class"] = "run_delegated"
        bindings = SavedToolBindingSet((SavedToolBinding(typed),))
        entries = [
            {
                "binding_id": typed["binding_id"],
                "maximum_call_count": 2,
                "requests": [{"schema_version": 1, "document_id": "approved-document"}],
            }
        ]
        request.update(
            schema_id=FUNCTION_TOOL_DELEGATED_CHALLENGE_SCHEMAS["prepare_request"],
            function_tool_binding_set_digest=bindings.digest,
            function_tool_delegations=entries,
        )
        plan.update(
            schema_id=FUNCTION_TOOL_DELEGATED_CHALLENGE_SCHEMAS["plan"],
            function_tool_binding_set_digest=bindings.digest,
            function_tool_bindings=[to_json_compatible(item.payload) for item in bindings.bindings],
            function_tool_delegations=[{**entries[0], "destination": "exact-local-reader"}],
            function_tool_delegation_deadline=(
                datetime.fromisoformat(plan["issued_at"])
                + timedelta(seconds=plan["delegation_lifetime_seconds"])
            ).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        packet = new_sequential_run_challenge_packet(
            challenge_id=plan["challenge_id"],
            safe_computer_resource_descriptor=descriptor,
            prepare_request=SequentialRunPrepareRequest(request),
            challenge_token=SequentialRunChallengeToken.generate(),
        )
        result = build_sequential_run_prepare_result(packet, SequentialRunDisplayedPlan(plan))
        self.assertEqual(
            result.schema_id, FUNCTION_TOOL_DELEGATED_CHALLENGE_SCHEMAS["prepare_result"]
        )
        display, _ = render_sequential_run_initial_challenge(result)
        self.assertIn(b"approved-document", display)
        self.assertIn(b"exact-local-reader", display)
        self.assertIn(b"maximum_call_count", display)
        self.assertTrue(display.isascii())
        changed = deepcopy(plan)
        changed["function_tool_delegations"][0]["requests"][0]["document_id"] = "unapproved"
        with self.assertRaises(ValueError):
            build_sequential_run_prepare_result(packet, SequentialRunDisplayedPlan(changed))
        for mutation in ("empty", "duplicate", "count", "binding", "deadline", "old"):
            changed = deepcopy(plan)
            entry = changed["function_tool_delegations"][0]
            if mutation == "empty":
                entry["requests"] = []
            elif mutation == "duplicate":
                entry["requests"] *= 2
            elif mutation == "count":
                entry["maximum_call_count"] = 33
            elif mutation == "binding":
                entry["binding_id"] = str(uuid4())
            elif mutation == "deadline":
                changed["function_tool_delegation_deadline"] = plan["issued_at"]
            else:
                changed["schema_id"] = f"agent.run.plan.{SUFFIX}"
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                SequentialRunDisplayedPlan(changed)

    def test_bound_memory_pair_must_be_complete_and_correlate_with_the_plan(self):
        descriptor, request, plan = payloads()
        selected = dict(
            memory_mode="bound",
            memory_recall_provider_id="ai.fixture.memory.recall",
            memory_observe_provider_id="ai.fixture.memory.observe",
            memory_scope_id="fixture.memory.scope.v1",
        )
        request.update(selected)
        plan.update(selected, memory_plugin_id="ai.fixture.memory")
        packet = new_sequential_run_challenge_packet(
            challenge_id=plan["challenge_id"],
            safe_computer_resource_descriptor=descriptor,
            prepare_request=SequentialRunPrepareRequest(request),
            challenge_token=SequentialRunChallengeToken.from_transport_value(fixture._TOKEN_TEXT),
        )
        result = build_sequential_run_prepare_result(packet, SequentialRunDisplayedPlan(plan))
        self.assertEqual(parse_sequential_run_prepare_result(result.to_transport_payload()), result)
        for field in ("memory_recall_provider_id", "memory_observe_provider_id", "memory_scope_id"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                SequentialRunPrepareRequest(request | {field: None})
        with self.assertRaises(ValueError):
            build_sequential_run_prepare_result(
                packet,
                SequentialRunDisplayedPlan(plan | {"memory_scope_id": "fixture.memory.other.v1"}),
            )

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

    def test_native_selection_is_complete_and_does_not_enable_unsealed_delegation(self):
        _, request, plan = payloads()
        changed = deepcopy(request)
        changed["image_generation_provider_id"] = "image.example"
        changed["image_generation_provider_plugin_id"] = "plugin.image.example"
        changed["image_generation_model_id"] = "image-model"
        self.assertEqual(
            SequentialRunPrepareRequest(changed).payload["image_generation_model_id"], "image-model"
        )
        for field in (
            "image_generation_provider_id",
            "image_generation_provider_plugin_id",
            "image_generation_model_id",
        ):
            incomplete = changed | {field: None}
            with self.subTest(field=field), self.assertRaises(ValueError):
                SequentialRunPrepareRequest(incomplete)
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
