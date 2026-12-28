from __future__ import annotations

import unittest

from branespace.app.services.agents.runs.sequential.preparation.initial.presenter import (
    TRUSTED_SEQUENTIAL_RUN_WARNING,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_TEXT,
    SequentialRunResponseConstructionApprovalDecision,
    SequentialRunResponseConstructionDisplayedPlan,
    SequentialRunResponseConstructionPrepareRequest,
    build_sequential_run_response_construction_prepare_result,
    new_sequential_run_response_construction_challenge_packet,
    parse_sequential_run_response_construction_approval_decision,
    parse_sequential_run_response_construction_prepare_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeToken,
)
from tests.support.agents.sequential.challenge_vectors import _id, plan_payload, prepare_payload
from tests.support.computer.resources.descriptors import _descriptor

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_DIGEST_2 = "sha256:" + ("2" * 64)
_DISPLAY_DIGEST = "sha256:ee33c40a03237572ad13b1be5402a7e4bb570a06c8d6ce4bd550945c591bb84b"


def _selection(*provider_ids: str) -> dict[str, object]:
    return {
        "schema_id": "agent.run.sequential.response_construction_selection.v1",
        "schema_version": 1,
        "operator_provider_ids": list(provider_ids),
    }


def _stage(
    *,
    ordinal: int,
    provider_id: str,
    provider_plugin_id: str,
    activated_manifest_digit: str,
    runtime_artifact_digit: str,
) -> dict[str, object]:
    return {
        "ordinal": ordinal,
        "provider_id": provider_id,
        "provider_plugin_id": provider_plugin_id,
        "capability_name": "agent.run.sequential.response.transform",
        "risk_class": "high",
        "activated_manifest_digest": "sha256:" + (activated_manifest_digit * 64),
        "runtime_artifact_revision": "sha256:" + (runtime_artifact_digit * 64),
        "steward_plugin_id": "ai.branespace.core.agent_runtime",
        "contract_id": "agent.run.sequential.response.transform.public_text.v1",
        "contract_digest": (
            "sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b"
        ),
        "handler_shape": "immutable_subject_transform.v1",
        "configuration_digest": (
            "sha256:74535188a345f2109e368d691b2507e0aceb6fbac9211f4b2dd3285e1a1044a7"
        ),
    }


def _display(
    *, sink_adapter_id: str = "agent.run.sequential.public_response_sink.local_cli.v1"
) -> dict[str, object]:
    selection = _selection(
        "com.example.response.redact",
        "com.example.response.strip_links",
    )
    return {
        "schema_id": "agent.run.sequential.response_construction_display.v1",
        "schema_version": 1,
        "profile_id": "agent.run.sequential.response_construction.explicit.v1",
        "profile_revision": (
            "sha256:794fa721ff2d1c64b192363c414a4b94b81be43c606edc39114f560f55d59596"
        ),
        "selection": selection,
        "selection_digest": (
            "sha256:98800e840faff42479414a52c9e1cc5960c64a7feafc9e5fa1bbb08da6817598"
        ),
        "source_adapter_id": "agent.run.sequential.response_source.v1",
        "source_response_schema_id": "agent.run.sequential.response.v1",
        "construction_port_id": "agent.run.sequential.response.before_disclosure.v1",
        "subject_id": "agent.run.sequential.public_text_subject.v1",
        "operator_capability_name": "agent.run.sequential.response.transform",
        "operator_contract_id": "agent.run.sequential.response.transform.public_text.v1",
        "operator_contract_digest": (
            "sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b"
        ),
        "operator_request_schema_id": (
            "agent.run.sequential.response.transform.request.public_text.v1"
        ),
        "operator_response_schema_id": (
            "agent.run.sequential.response.transform.response.public_text.v1"
        ),
        "stages": [
            _stage(
                ordinal=1,
                provider_id="com.example.response.redact",
                provider_plugin_id="com.example.redaction",
                activated_manifest_digit="7",
                runtime_artifact_digit="9",
            ),
            _stage(
                ordinal=2,
                provider_id="com.example.response.strip_links",
                provider_plugin_id="com.example.link_policy",
                activated_manifest_digit="8",
                runtime_artifact_digit="a",
            ),
        ],
        "execution_location": "local_same_process",
        "mediated_nested_effects": "none",
        "containment": "none",
        "purpose": (
            "Transform the current public response candidate before mandatory host "
            "disclosure gating."
        ),
        "gate_id": "agent.run.sequential.public_response_gate.v1",
        "sink_contract_id": "agent.run.sequential.public_response_disclosure.v1",
        "sink_adapter_id": sink_adapter_id,
        "command_result_schema_id": "agent.run.sequential.command_result.v2",
        "failure_policy": "withhold",
        "fallback_policy": "none",
        "retry_policy": "none",
    }


def _prepare_payload() -> dict[str, object]:
    return {
        **prepare_payload(),
        "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
        "schema_version": 2,
        "response_construction_selection": _selection(
            "com.example.response.redact",
            "com.example.response.strip_links",
        ),
    }


def _plan_payload(*, descriptor_digest: str = _DIGEST_2) -> dict[str, object]:
    return {
        **plan_payload(descriptor_digest=descriptor_digest),
        "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID,
        "schema_version": 2,
        "warning_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
        "computer_output_flow_id": "computer.output_to_agent_bound_model_and_local_operator.v1",
        "response_construction": _display(),
        "response_construction_display_digest": _DISPLAY_DIGEST,
    }


def _fixture():
    descriptor = _descriptor()
    prepare = SequentialRunResponseConstructionPrepareRequest(_prepare_payload())
    packet = new_sequential_run_response_construction_challenge_packet(
        challenge_id=_id(1),
        safe_computer_resource_descriptor=descriptor,
        prepare_request=prepare,
        challenge_token=SequentialRunChallengeToken.from_transport_value(_TOKEN),
    )
    plan = SequentialRunResponseConstructionDisplayedPlan(
        _plan_payload(descriptor_digest=descriptor.descriptor_digest)
    )
    return (
        packet,
        plan,
        build_sequential_run_response_construction_prepare_result(
            packet,
            plan,
        ),
    )


class SequentialResponseConstructionChallengePlanTests(unittest.TestCase):
    def test_packet_result_and_decision_round_trip_only_v2_nested_forms(self) -> None:
        packet, _, result = _fixture()
        parsed = parse_sequential_run_response_construction_prepare_result(
            result.to_transport_payload()
        )
        self.assertEqual(parsed.to_transport_payload(), result.to_transport_payload())
        decision = SequentialRunResponseConstructionApprovalDecision(
            challenge_packet=packet,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
        )
        reparsed = parse_sequential_run_response_construction_approval_decision(
            decision.to_transport_payload(),
            expected_challenge_id=packet.challenge_id,
        )
        self.assertEqual(reparsed.to_transport_payload(), decision.to_transport_payload())
        self.assertNotIn(_TOKEN, repr(result))

    def test_warning_is_the_exact_ascii_v1_warning_plus_construction_text(self) -> None:
        construction_text = (
            "After a successful Run, the host will pass the transient response "
            "candidate through the displayed response operators in their displayed "
            "order before the mandatory host disclosure gate. Each operator receives "
            "the entire current candidate. These operators execute as trusted "
            "same-user code in the local host process with no containment; although "
            "this contract grants no nested effect authority, they may use ambient "
            "operating-system access outside it. Before a terminal release "
            "disposition, a denial, failure, invalid result, authority loss, or "
            "uncertainty releases no raw or last-good response and is not retried. "
            "The gate and operators do not guarantee detection, redaction, or safety. "
            "Review every operator, order, and final sink before approving."
        )
        self.assertEqual(
            SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_TEXT,
            f"{TRUSTED_SEQUENTIAL_RUN_WARNING} {construction_text}",
        )
        self.assertTrue(SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_TEXT.isascii())
        self.assertEqual(
            SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_TEXT,
            SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_TEXT.rstrip(),
        )


if __name__ == "__main__":
    unittest.main()
