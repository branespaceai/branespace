from __future__ import annotations

import unittest

from pydantic import ValidationError

from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.agents.agent_runs.sequential.response_construction_schemas import (
    SequentialRunResponseConstructionChallengePacketSchema,
    SequentialRunResponseConstructionDisplayedPlanSchema,
    SequentialRunResponseConstructionInitialApprovalHttpRequestSchema,
    SequentialRunResponseConstructionPrepareRequestSchema,
    SequentialRunResponseConstructionPrepareResultResponse,
)
from tests.unit.agents.run_contracts.test_sequential_response_construction_challenge_states import (
    _fixture,
    _id,
)
from tests.unit.agents.run_contracts.test_sequential_run_challenges import (
    _fixture as _v1_fixture,
)


class SequentialResponseConstructionHttpCeremonySchemaTests(unittest.TestCase):
    def test_constructed_request_and_plan_keep_exact_large_limits(self):
        packet, _, result, _ = _http_fixture()
        for schema, base in (
            (SequentialRunResponseConstructionPrepareRequestSchema, packet.prepare_request.payload),
            (SequentialRunResponseConstructionDisplayedPlanSchema, result.plan.payload),
        ):
            payload = to_json_compatible(base)
            for allowance, lifetime in ((17, 3601), (MAX_EXACT_INTEGER, MAX_EXACT_INTEGER)):
                with self.subTest(schema=schema.__name__, allowance=allowance):
                    parsed = schema.model_validate(
                        {
                            **payload,
                            "computer_allowance": allowance,
                            "delegation_lifetime_seconds": lifetime,
                        }
                    )
                    self.assertEqual(parsed.computer_allowance, allowance)
                    self.assertEqual(parsed.delegation_lifetime_seconds, lifetime)
            for key in ("computer_allowance", "delegation_lifetime_seconds"):
                for value in (True, 0, -1, 1.5, "17", MAX_EXACT_INTEGER + 1):
                    with (
                        self.subTest(schema=schema.__name__, key=key, value=value),
                        self.assertRaises(ValidationError),
                    ):
                        schema.model_validate({**payload, key: value})

    def test_exact_http_v2_prepare_request_packet_and_result_round_trip(self) -> None:
        packet, _, result, _ = _http_fixture()

        request = SequentialRunResponseConstructionPrepareRequestSchema.model_validate(
            to_json_compatible(packet.prepare_request.payload)
        )
        packet_schema = SequentialRunResponseConstructionChallengePacketSchema.model_validate(
            to_json_compatible(packet.to_transport_payload())
        )
        response = SequentialRunResponseConstructionPrepareResultResponse.from_domain(result)

        self.assertEqual(request.to_payload(), packet.prepare_request.payload)
        self.assertEqual(packet_schema.to_payload(), packet.to_transport_payload())
        self.assertEqual(
            response.model_dump(mode="json", exclude_unset=True),
            result.to_transport_payload(),
        )
        self.assertEqual(
            response.plan.response_construction.sink_adapter_id,
            "agent.run.sequential.public_response_sink.local_http.v1",
        )

    def test_v1_packet_and_local_cli_v2_packet_cannot_cross_http_v2_schema(self) -> None:
        v1_packet = _v1_fixture()[0]
        _, _, local_cli_result, _ = _fixture()

        with self.assertRaises(ValidationError):
            SequentialRunResponseConstructionChallengePacketSchema.model_validate(
                v1_packet.to_transport_payload()
            )
        with self.assertRaises(ValidationError):
            SequentialRunResponseConstructionPrepareResultResponse.model_validate(
                local_cli_result.to_transport_payload()
            )

    def test_http_v2_initial_approval_requires_correlated_web_proof_shape(self) -> None:
        packet, _, result, _ = _http_fixture()
        proof = _proof(result=result, decision="approve")
        payload = {
            "schema_id": "agent.run.approval_decision.sequential_trusted_host.v2",
            "schema_version": 2,
            "challenge_packet": to_json_compatible(packet.to_transport_payload()),
            "decision": "approve",
            "presenter_proof": proof,
        }

        parsed = SequentialRunResponseConstructionInitialApprovalHttpRequestSchema.model_validate(
            payload
        )
        self.assertEqual(parsed.to_payload(), payload)

        for changed_proof in (
            {**proof, "target_id": _id(99)},
            {**proof, "presenter_session_id": _id(98)},
            {**proof, "decision": "deny"},
        ):
            with self.subTest(changed_proof=changed_proof), self.assertRaises(ValidationError):
                SequentialRunResponseConstructionInitialApprovalHttpRequestSchema.model_validate(
                    {**payload, "presenter_proof": changed_proof}
                )


def _http_fixture():
    return _fixture(
        command_origin="local.http",
        presenter_id=SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
        approval_method=SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
        presenter_session_id=_id(14),
    )


def _proof(*, result, decision: str) -> dict[str, object]:
    plan = result.plan.payload
    return {
        "schema_id": "agent.run.web_shell_presenter_proof.v1",
        "schema_version": 1,
        "presenter_session_id": plan["presenter_session_id"],
        "target_kind": "run_plan",
        "target_id": plan["challenge_id"],
        "decision": decision,
        "target_commitment": result.plan_commitment,
        "fingerprint": result.fingerprint,
        "actor_id": plan["actor_id"],
        "authority_scope": plan["authority_scope"],
        "shell_origin": "http://127.0.0.1:8765",
        "presenter_nonce": plan["presenter_nonce"],
        "issued_at": plan["issued_at"],
        "expires_at": plan["challenge_expires_at"],
        "mac": "hmac-sha256:" + ("0" * 64),
    }


if __name__ == "__main__":
    unittest.main()
