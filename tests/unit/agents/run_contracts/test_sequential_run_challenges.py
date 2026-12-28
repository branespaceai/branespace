from __future__ import annotations

import pickle
import unittest
from copy import deepcopy
from unittest.mock import patch

from branespace.kernel.domain.agents.sequential.admission import (
    sequential_run_challenge_custody as custody_module,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecision,
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeToken,
    SequentialRunChallengeTokenCustody,
    SequentialRunChallengeValidationError,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    SequentialRunSupervisedChallenge,
    approve_sequential_run_challenge,
    build_sequential_run_prepare_result,
    consume_sequential_run_challenge,
    generate_sequential_run_presenter_nonce,
    new_prepared_sequential_run_challenge,
    new_sequential_run_challenge_packet,
    sequential_run_cli_approval_phrase,
)
from tests.support.agents.sequential.challenge_vectors import (
    _NONCE,
    _id,
    _request,
    prepare_payload,
)
from tests.support.agents.sequential.challenge_vectors import (
    plan_payload as _plan_payload,
)
from tests.support.computer.resources.descriptors import _descriptor
from tests.unit.agents.run_contracts import _challenge_token_custody as threads

_TOKEN_TEXT = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_DIGEST_2 = "sha256:" + ("2" * 64)


def _conversation_metadata() -> dict[str, object]:
    return {
        "branespace.conversation_turn.v1": {
            "schema_version": 1,
            "turn_id": _id(11),
            "conversation_id": _id(12),
            "preset_id": "preset_" + ("1" * 32),
            "preset_revision": "rev_" + ("2" * 32),
            "conversation_authority_agent_provider_id": "agent.example",
            "conversation_authority_agent_provider_plugin_id": "plugin.agent.example",
            "accepted_event_id": _id(13),
            "claimed_generation_id": _id(14),
        },
        "branespace.conversation_context.v2": {
            "schema_version": 2,
            "message_count": 2,
            "coverage_digest": "sha256:" + ("3" * 64),
        },
        "branespace.operation_workspace.v1": {
            "schema_version": 1,
            "working_directory": "/tmp/conversation/work",
            "input_directory": "/tmp/conversation/inputs",
            "output_directory": "/tmp/conversation/outputs",
            "input_files": ["01-input.txt"],
            "output_limits": {
                "max_files": 4,
                "max_file_bytes": 786_432,
                "max_aggregate_bytes": 2_097_152,
            },
        },
    }


def _prepare_request(*, presenter_session_id: str | None = None) -> SequentialRunPrepareRequest:
    return SequentialRunPrepareRequest(prepare_payload(presenter_session_id=presenter_session_id))


def _fixture():
    descriptor = _descriptor()
    token = SequentialRunChallengeToken.from_transport_value(_TOKEN_TEXT)
    prepare = _prepare_request()
    packet = new_sequential_run_challenge_packet(
        challenge_id=_id(1),
        safe_computer_resource_descriptor=descriptor,
        prepare_request=prepare,
        challenge_token=token,
    )
    plan = SequentialRunDisplayedPlan(_plan_payload(descriptor_digest=descriptor.descriptor_digest))
    result = build_sequential_run_prepare_result(packet, plan)
    challenge = new_prepared_sequential_run_challenge(
        result,
        physical_resource_lock_id=_DIGEST_2,
    )
    return packet, plan, result, challenge


class SequentialRunChallengeTests(unittest.TestCase):
    def test_prepare_rejects_noncanonical_or_unrelated_workspace_paths(self) -> None:
        cases = (
            ("working_directory", "/tmp/conversation/work\x00"),
            ("working_directory", "tmp/conversation/work"),
            ("working_directory", "/tmp/conversation/../conversation/work"),
            ("input_directory", "/tmp/unrelated/inputs"),
            ("output_directory", "/tmp/unrelated/outputs"),
        )
        for field_name, value in cases:
            with self.subTest(field_name=field_name, value=value):
                payload = dict(_prepare_request().payload)
                payload["computer_cwd"] = "/tmp/conversation/work"
                metadata = deepcopy(_conversation_metadata())
                workspace = metadata["branespace.operation_workspace.v1"]
                workspace[field_name] = value  # type: ignore[index]
                payload["request"] = {**_request(), "metadata": metadata}

                with self.assertRaises(SequentialRunChallengeValidationError):
                    SequentialRunPrepareRequest(payload)

    def test_token_and_nonce_are_canonical_redacted_and_nonserializable(self) -> None:
        token = SequentialRunChallengeToken.generate(lambda count: bytes(range(count)))
        self.assertEqual(token.to_transport_value(), _TOKEN_TEXT)
        self.assertNotIn(_TOKEN_TEXT, repr(token))
        self.assertEqual(str(token), "<redacted>")
        with self.assertRaises(TypeError):
            pickle.dumps(token)
        self.assertEqual(
            generate_sequential_run_presenter_nonce(lambda count: bytes(count)),
            _NONCE,
        )
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunChallengeToken.from_transport_value(_TOKEN_TEXT + "=")

    def test_token_custody_rejects_every_cross_thread_access_before_owner_claim(self) -> None:
        custody, consumed = _consumable_token_custody()
        threads.assert_foreign_access_rejected(self, custody, consumed, _TOKEN_TEXT)

    def test_token_custody_serializes_concurrent_claims_to_exactly_one_winner(self) -> None:
        owner_identity = 987654321
        with patch.object(custody_module, "get_ident", return_value=owner_identity):
            custody, consumed = _consumable_token_custody()
            threads.assert_single_winner(self, custody, consumed)


def _approved_token_custody():
    packet, _, result, prepared = _fixture()
    custody = SequentialRunChallengeTokenCustody(
        prepare_result=result,
        prepared_challenge=prepared,
    )
    approved = approve_sequential_run_challenge(
        prepared,
        prepare_result=result,
        decision=SequentialRunApprovalDecision(
            challenge_packet=packet,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
        ),
        approval_phrase=sequential_run_cli_approval_phrase(result.plan_commitment),
        transitioned_at="2026-07-26T12:00:01Z",
    )
    return packet, result, custody, approved


def _consume(approved, result) -> SequentialRunSupervisedChallenge:
    return consume_sequential_run_challenge(
        approved,
        prepare_result=result,
        job_id=_id(20),
        run_id=_id(21),
        delegation_id=_id(22),
        transitioned_at="2026-07-26T12:00:02Z",
    )


def _consumable_token_custody() -> tuple[
    SequentialRunChallengeTokenCustody,
    SequentialRunSupervisedChallenge,
]:
    _, result, custody, approved = _approved_token_custody()
    return custody, _consume(approved, result)


if __name__ == "__main__":
    unittest.main()
