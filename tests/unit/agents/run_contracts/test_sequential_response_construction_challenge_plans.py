from __future__ import annotations

import json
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
    sequential_run_response_construction_cli_approval_phrase,
    sequential_run_response_construction_plan_commitment,
    sequential_run_response_construction_plan_commitment_matches,
    sequential_run_response_construction_plan_fingerprint,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_plans import (
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    sequential_run_plan_commitment,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeToken,
    SequentialRunChallengeValidationError,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from tests.support.computer.resources.descriptors import _descriptor

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_NONCE = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
_DIGEST_1 = "sha256:" + ("1" * 64)
_DIGEST_2 = "sha256:" + ("2" * 64)
_DIGEST_3 = "sha256:" + ("3" * 64)
_DIGEST_4 = "sha256:" + ("4" * 64)
_DIGEST_5 = "sha256:" + ("5" * 64)
_DIGEST_6 = "sha256:" + ("6" * 64)
_DISPLAY_DIGEST = "sha256:ee33c40a03237572ad13b1be5402a7e4bb570a06c8d6ce4bd550945c591bb84b"


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _request() -> dict[str, object]:
    return {"schema_version": 1, "goal": [{"type": "text", "text": "vector"}]}


def _predicates() -> list[dict[str, object]]:
    return [
        {
            "schema_id": "computer.execute.predicate.run_delegated.v1",
            "schema_version": 1,
            "predicate_ordinal": 1,
            "approval_requirement": "run_delegated",
            "predicate_kind": "exact_executable",
            "executable": "/bin/printf",
        }
    ]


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
        "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
        "schema_version": 2,
        "agent_provider_id": "agent.example",
        "model_provider_id": "model.example",
        "model_id": "example-model",
        "presenter_session_id": None,
        "memory_mode": "bound",
        "memory_recall_provider_id": "memory.recall.example",
        "memory_observe_provider_id": "memory.observe.example",
        "memory_scope_id": "memory.scope.example",
        "resource_reference": _id(5),
        "computer_cwd": "/tmp",
        "computer_predicates": _predicates(),
        "computer_allowance": 2,
        "delegation_lifetime_seconds": 600,
        "request": _request(),
        "response_construction_selection": _selection(
            "com.example.response.redact",
            "com.example.response.strip_links",
        ),
    }


def _plan_payload(*, descriptor_digest: str = _DIGEST_2) -> dict[str, object]:
    return {
        "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID,
        "schema_version": 2,
        "execution_profile": "agent.run.sequential.trusted_host.v1",
        "challenge_id": _id(1),
        "invocation_id": _id(2),
        "host_generation_id": _id(4),
        "command_name": "kernel.agent_runs.invoke",
        "command_origin": "local.cli",
        "actor_id": "local.node.operator",
        "authority_scope": "app_home:/tmp/brane",
        "presenter_id": SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
        "approval_method": SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
        "warning_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
        "presenter_nonce": _NONCE,
        "presenter_session_id": None,
        "agent_worker_trust_class": "trusted_local_plugin",
        "agent_worker_containment": "none",
        "agent_provider_id": "agent.example",
        "agent_provider_plugin_id": "plugin.agent.example",
        "agent_runtime_artifact_revision": _DIGEST_1,
        "model_provider_id": "model.example",
        "model_provider_plugin_id": "plugin.model.example",
        "model_id": "example-model",
        "model_provider_class": "cloud_api",
        "model_data_egress_class": "external_provider",
        "memory_mode": "bound",
        "memory_plugin_id": "plugin.memory.example",
        "memory_recall_provider_id": "memory.recall.example",
        "memory_observe_provider_id": "memory.observe.example",
        "memory_scope_id": "memory.scope.example",
        "resource_reference": _id(5),
        "resource_descriptor_digest": descriptor_digest,
        "principal_class": "current_user",
        "computer_cwd": "/tmp",
        "computer_predicates": _predicates(),
        "computer_allowance": 2,
        "delegation_lifetime_seconds": 600,
        "concurrency": 1,
        "agent_binding_digest": _DIGEST_3,
        "computer_binding_digest": _DIGEST_4,
        "policy_digest": _DIGEST_5,
        "limits_digest": _DIGEST_6,
        "computer_output_flow_id": ("computer.output_to_agent_bound_model_and_local_operator.v1"),
        "issued_at": "2026-07-26T12:00:00Z",
        "challenge_expires_at": "2026-07-26T12:05:00Z",
        "request_schema_id": "agent.run.request.v1",
        "request": _request(),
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


def _mutable(value: object) -> object:
    return json.loads(canonical_json_bytes(value))


class SequentialResponseConstructionChallengePlanTests(unittest.TestCase):
    def test_fixed_v2_plan_hmac_fingerprint_and_phrase_vector(self) -> None:
        plan = SequentialRunResponseConstructionDisplayedPlan(_plan_payload())
        commitment = sequential_run_response_construction_plan_commitment(
            plan,
            challenge_token=_TOKEN,
        )
        expected = "hmac-sha256:563c9bda91c552b091b61b60b87e15d58c39d209422149b7e820e5ac691a7570"
        self.assertEqual(commitment, expected)
        self.assertEqual(
            sequential_run_response_construction_plan_fingerprint(commitment),
            "563c9bda91c552b0",
        )
        self.assertEqual(
            sequential_run_response_construction_cli_approval_phrase(commitment),
            "run 563c9bda91c552b0",
        )
        self.assertTrue(
            sequential_run_response_construction_plan_commitment_matches(
                plan,
                challenge_token=_TOKEN,
                plan_commitment=expected,
            )
        )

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

    def test_v1_and_v2_outer_families_cannot_be_mixed(self) -> None:
        packet, plan, result = _fixture()
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunPrepareRequest(_prepare_payload())
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunDisplayedPlan(_plan_payload())
        with self.assertRaises(SequentialRunChallengeValidationError):
            sequential_run_plan_commitment(plan, challenge_token=_TOKEN)  # type: ignore[arg-type]

        nested_v1_prepare = _mutable(result.to_transport_payload())
        assert isinstance(nested_v1_prepare, dict)
        nested_v1_prepare["challenge_packet"]["prepare_request"]["schema_id"] = (
            "agent.run.prepare_request.sequential_trusted_host.v1"
        )
        nested_v1_prepare["challenge_packet"]["prepare_request"]["schema_version"] = 1
        with self.assertRaises(SequentialRunChallengeValidationError):
            parse_sequential_run_response_construction_prepare_result(nested_v1_prepare)

        nested_v1_packet = _mutable(result.to_transport_payload())
        assert isinstance(nested_v1_packet, dict)
        nested_v1_packet["challenge_packet"]["schema_id"] = (
            "agent.run.challenge_packet.sequential_trusted_host.v1"
        )
        nested_v1_packet["challenge_packet"]["schema_version"] = 1
        with self.assertRaises(SequentialRunChallengeValidationError):
            parse_sequential_run_response_construction_prepare_result(nested_v1_packet)

        nested_v1_plan = _mutable(result.to_transport_payload())
        assert isinstance(nested_v1_plan, dict)
        nested_v1_plan["plan"]["schema_id"] = "agent.run.plan.sequential_trusted_host.v1"
        nested_v1_plan["plan"]["schema_version"] = 1
        with self.assertRaises(SequentialRunChallengeValidationError):
            parse_sequential_run_response_construction_prepare_result(nested_v1_plan)
        self.assertEqual(packet.prepare_request.payload["schema_version"], 2)

    def test_display_digest_origin_sink_and_selection_are_bound(self) -> None:
        wrong_digest = _plan_payload()
        wrong_digest["response_construction_display_digest"] = _DIGEST_1
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunResponseConstructionDisplayedPlan(wrong_digest)

        wrong_sink = _plan_payload()
        wrong_sink["response_construction"] = _display(
            sink_adapter_id=("agent.run.sequential.public_response_sink.local_http.v1")
        )
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunResponseConstructionDisplayedPlan(wrong_sink)

        packet, plan, _ = _fixture()
        mismatched_prepare = _prepare_payload()
        mismatched_prepare["response_construction_selection"] = _selection()
        mismatched_packet = new_sequential_run_response_construction_challenge_packet(
            challenge_id=packet.challenge_id,
            safe_computer_resource_descriptor=packet.safe_computer_resource_descriptor,
            prepare_request=SequentialRunResponseConstructionPrepareRequest(mismatched_prepare),
            challenge_token=packet.challenge_token,
        )
        with self.assertRaises(SequentialRunChallengeValidationError):
            build_sequential_run_response_construction_prepare_result(
                mismatched_packet,
                plan,
            )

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
