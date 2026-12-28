"""Function-tool consent is an exact variant of the existing one-use ceremony."""

from __future__ import annotations

import unittest
from copy import deepcopy
from uuid import uuid4

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengeToken,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    build_sequential_run_prepare_result,
    new_sequential_run_challenge_packet,
    parse_sequential_run_prepare_result,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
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
