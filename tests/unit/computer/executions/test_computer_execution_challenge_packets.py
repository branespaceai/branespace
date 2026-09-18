from __future__ import annotations

import copy
import pickle
import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.computer_executions.approvals import packets as challenge_packets
from branespace.app.services.computer_executions.approvals.packets import (
    ParsedComputerExecutionChallengePacket,
    VerifiedComputerExecutionChallengePacket,
    parse_unique_computer_execution_challenge_packet,
    verify_computer_execution_challenge_packet,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
    approve_computer_supervised_challenge,
    create_prepared_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengePacket,
    ComputerExecutionChallengeToken,
    ComputerExecutionPlan,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_ACTOR_ID,
    COMPUTER_EXECUTION_APPROVAL_METHOD,
    COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
    COMPUTER_EXECUTION_PRESENTER_ID,
    COMPUTER_EXECUTION_WARNING_ID,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ComputerExecutionRequest,
)

CHALLENGE_ID = "00000000-0000-4000-8000-000000000201"
HOST_GENERATION_ID = "00000000-0000-4000-8000-000000000202"
RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000203"
PHYSICAL_RESOURCE_LOCK_ID = "sha256:" + ("1" * 64)
BINDING_DIGEST = "sha256:" + ("2" * 64)
POLICY_DIGEST = "sha256:" + ("3" * 64)
LIMITS_DIGEST = "sha256:" + ("4" * 64)
ISSUED_AT = "2026-07-22T12:00:00Z"
EXPIRES_AT = "2026-07-22T12:05:00Z"
APPROVED_AT = "2026-07-22T12:00:01Z"
AUTHORITY_SCOPE = "bearer:shared-packet-verifier"
TOKEN_BYTES = bytes(range(32))
TOKEN_TEXT = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
SECRET_PATH = "/tmp/challenge-packet-secret-path"


def _request_payload(*, contract_id: str) -> dict[str, object]:
    if contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID:
        return {
            "schema_version": 1,
            "executable": "C:\\Windows\\System32\\cmd.exe",
            "arguments": ["/c", "echo", "hello"],
            "cwd": "C:\\Windows",
        }
    return {
        "schema_version": 1,
        "executable": SECRET_PATH,
        "arguments": ["hello", "world"],
        "cwd": "/tmp",
    }


def _values(
    *,
    contract_id: str = COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    command_origin: str = "local.http",
    token_bytes: bytes = TOKEN_BYTES,
    request_payload: dict[str, object] | None = None,
) -> tuple[
    dict[str, object],
    ComputerExecutionChallengePacket,
    ComputerExecutionPlan,
    ComputerSupervisedChallenge,
]:
    request = ComputerExecutionRequest.from_payload(
        _request_payload(contract_id=contract_id) if request_payload is None else request_payload,
        contract_id=contract_id,
    )
    token = ComputerExecutionChallengeToken(token_bytes)
    plan = ComputerExecutionPlan(
        schema_id=COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
        profile_id=COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        challenge_id=CHALLENGE_ID,
        host_generation_id=HOST_GENERATION_ID,
        command_name=COMPUTER_EXECUTION_COMMAND_NAME,
        command_origin=command_origin,
        actor_id=COMPUTER_EXECUTION_ACTOR_ID,
        authority_scope=AUTHORITY_SCOPE,
        presenter_id=COMPUTER_EXECUTION_PRESENTER_ID,
        approval_method=COMPUTER_EXECUTION_APPROVAL_METHOD,
        resource_reference=RESOURCE_REFERENCE,
        binding_digest=BINDING_DIGEST,
        policy_digest=POLICY_DIGEST,
        limits_digest=LIMITS_DIGEST,
        issued_at=ISSUED_AT,
        expires_at=EXPIRES_AT,
        warning_id=COMPUTER_EXECUTION_WARNING_ID,
        request_schema_id=COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
        request=request,
    )
    packet = ComputerExecutionChallengePacket(
        schema_id=COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
        challenge_id=CHALLENGE_ID,
        challenge_token=token,
        resource_reference=RESOURCE_REFERENCE,
        request=request,
    )
    prepared = create_prepared_computer_supervised_challenge(
        plan=plan,
        physical_resource_lock_id=PHYSICAL_RESOURCE_LOCK_ID,
        token=token,
    )
    challenge = approve_computer_supervised_challenge(
        prepared,
        transitioned_at=APPROVED_AT,
    )
    return packet.to_transport_payload(), packet, plan, challenge


class ComputerExecutionChallengePacketParsingTests(unittest.TestCase):
    def test_posix_and_windows_each_derive_exactly_one_accepted_contract(self) -> None:
        for contract_id in (
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
        ):
            with self.subTest(contract_id=contract_id):
                payload, packet, _, _ = _values(contract_id=contract_id)

                parsed = parse_unique_computer_execution_challenge_packet(payload)

                self.assertIsInstance(parsed, ParsedComputerExecutionChallengePacket)
                assert parsed is not None
                self.assertEqual(parsed.challenge_id, CHALLENGE_ID)
                self.assertEqual(parsed.contract_id, contract_id)
                self.assertEqual(parsed.packet, packet)
                self.assertEqual(parsed.packet.request.contract_id, contract_id)

    def test_zero_and_dual_contract_matches_fail_closed_without_echo(self) -> None:
        self.assertIsNone(
            parse_unique_computer_execution_challenge_packet(
                {
                    "schema_id": "not-a-packet",
                    "challenge_token": TOKEN_TEXT,
                    "secret": SECRET_PATH,
                }
            )
        )

        payload, _, _, _ = _values()
        original_parser = challenge_packets.parse_computer_execution_challenge_packet

        def dual_parser(value: object, *, contract_id: str) -> object:
            del contract_id
            return original_parser(
                value,
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            )

        with patch.object(
            challenge_packets,
            "parse_computer_execution_challenge_packet",
            dual_parser,
        ):
            self.assertIsNone(parse_unique_computer_execution_challenge_packet(payload))

    def test_unexpected_parser_failure_is_not_misclassified_as_bad_input(self) -> None:
        payload, _, _, _ = _values()
        with (
            patch.object(
                challenge_packets,
                "parse_computer_execution_challenge_packet",
                side_effect=RuntimeError("unexpected internal parser failure"),
            ),
            self.assertRaisesRegex(RuntimeError, "unexpected internal parser failure"),
        ):
            parse_unique_computer_execution_challenge_packet(payload)

    def test_unknown_fields_coercion_and_relative_paths_are_rejected(self) -> None:
        payload, _, _, _ = _values()
        cases: list[object] = [
            {**payload, "contract_id": COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID},
            {**payload, "challenge_id": 201},
            {**payload, "request": {**payload["request"], "schema_version": True}},
            {
                **payload,
                "request": {
                    **payload["request"],
                    "executable": "relative-command",
                },
            },
        ]

        for case in cases:
            with self.subTest(case=case):
                self.assertIsNone(parse_unique_computer_execution_challenge_packet(case))


class ComputerExecutionChallengePacketVerificationTests(unittest.TestCase):
    def test_verification_returns_exact_revalidated_values_and_recomputed_proof(
        self,
    ) -> None:
        payload, packet, plan, challenge = _values()
        parsed = parse_unique_computer_execution_challenge_packet(payload)
        assert parsed is not None

        verified = verify_computer_execution_challenge_packet(
            parsed=parsed,
            challenge=challenge,
        )

        self.assertIsInstance(verified, VerifiedComputerExecutionChallengePacket)
        assert verified is not None
        self.assertIsNot(verified.challenge, challenge)
        self.assertEqual(verified.challenge, challenge)
        self.assertIsNot(verified.packet, parsed.packet)
        self.assertEqual(verified.packet, packet)
        self.assertEqual(verified.request, packet.request)
        self.assertEqual(
            verified.contract_id,
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        self.assertIsNot(verified.plan, plan)
        self.assertEqual(verified.plan, plan)
        self.assertEqual(verified.fingerprint, challenge.fingerprint)

    def test_verified_challenge_is_detached_from_the_persistence_object(self) -> None:
        payload, _, _, challenge = _values()
        parsed = parse_unique_computer_execution_challenge_packet(payload)
        assert parsed is not None
        verified = verify_computer_execution_challenge_packet(
            parsed=parsed,
            challenge=challenge,
        )
        assert verified is not None
        original_binding_digest = verified.challenge.binding_digest

        object.__setattr__(
            challenge,
            "binding_digest",
            "sha256:" + ("6" * 64),
        )

        self.assertEqual(verified.challenge.binding_digest, original_binding_digest)
        self.assertNotEqual(
            verified.challenge.binding_digest,
            challenge.binding_digest,
        )

    def test_verifier_is_origin_policy_free(self) -> None:
        for origin in ("local.cli", "local.http"):
            with self.subTest(origin=origin):
                payload, _, _, challenge = _values(command_origin=origin)
                parsed = parse_unique_computer_execution_challenge_packet(payload)
                assert parsed is not None

                verified = verify_computer_execution_challenge_packet(
                    parsed=parsed,
                    challenge=challenge,
                )

                self.assertIsNotNone(verified)
                assert verified is not None
                self.assertEqual(verified.plan.command_origin, origin)

    def test_identity_reference_request_mac_and_challenge_corruption_fail_closed(
        self,
    ) -> None:
        payload, _, _, challenge = _values()
        cases: list[tuple[dict[str, object], ComputerSupervisedChallenge]] = []

        changed_id = dict(payload)
        changed_id["challenge_id"] = "00000000-0000-4000-8000-000000000299"
        cases.append((changed_id, challenge))

        changed_reference = dict(payload)
        changed_reference["resource_reference"] = "00000000-0000-4000-8000-000000000298"
        cases.append((changed_reference, challenge))

        changed_request = dict(payload)
        changed_request["request"] = {
            **payload["request"],
            "arguments": ["different"],
        }
        cases.append((changed_request, challenge))

        changed_token = dict(payload)
        changed_token["challenge_token"] = ComputerExecutionChallengeToken(
            bytes(reversed(range(32)))
        ).to_transport_value()
        cases.append((changed_token, challenge))

        changed_binding = replace(
            challenge,
            binding_digest="sha256:" + ("5" * 64),
        )
        cases.append((payload, changed_binding))

        for packet_payload, durable_challenge in cases:
            with self.subTest(
                packet_challenge_id=packet_payload["challenge_id"],
                binding_digest=durable_challenge.binding_digest,
            ):
                parsed = parse_unique_computer_execution_challenge_packet(packet_payload)
                assert parsed is not None
                self.assertIsNone(
                    verify_computer_execution_challenge_packet(
                        parsed=parsed,
                        challenge=durable_challenge,
                    )
                )

        parsed = parse_unique_computer_execution_challenge_packet(payload)
        assert parsed is not None
        corrupted = replace(challenge)
        object.__setattr__(corrupted, "fingerprint", "0" * 16)
        self.assertIsNone(
            verify_computer_execution_challenge_packet(
                parsed=parsed,
                challenge=corrupted,
            )
        )

    def test_wrong_capsule_or_challenge_type_fails_closed(self) -> None:
        payload, _, _, challenge = _values()
        parsed = parse_unique_computer_execution_challenge_packet(payload)
        assert parsed is not None

        self.assertIsNone(
            verify_computer_execution_challenge_packet(
                parsed=object(),  # type: ignore[arg-type]
                challenge=challenge,
            )
        )
        forged = object.__new__(ParsedComputerExecutionChallengePacket)
        self.assertIsNone(
            verify_computer_execution_challenge_packet(
                parsed=forged,
                challenge=challenge,
            )
        )

        class ChallengeSubclass(ComputerSupervisedChallenge):
            pass

        subclass = ChallengeSubclass(
            **{
                field_name: getattr(challenge, field_name)
                for field_name in challenge.__dataclass_fields__
            }
        )
        self.assertIsNone(
            verify_computer_execution_challenge_packet(
                parsed=parsed,
                challenge=subclass,
            )
        )

        corrupted = replace(challenge)
        object.__setattr__(corrupted, "state", object())
        self.assertIsNone(
            verify_computer_execution_challenge_packet(
                parsed=parsed,
                challenge=corrupted,
            )
        )


class ComputerExecutionChallengePacketCapsuleTests(unittest.TestCase):
    def test_capsules_are_host_created_redacted_immutable_and_nontransferable(
        self,
    ) -> None:
        payload, _, _, challenge = _values()
        parsed = parse_unique_computer_execution_challenge_packet(payload)
        assert parsed is not None
        verified = verify_computer_execution_challenge_packet(
            parsed=parsed,
            challenge=challenge,
        )
        assert verified is not None

        for capsule in (parsed, verified):
            with self.subTest(capsule=type(capsule).__name__):
                rendered = repr(capsule)
                self.assertIn("redacted", rendered)
                self.assertNotIn(TOKEN_TEXT, rendered)
                self.assertNotIn(SECRET_PATH, rendered)
                with self.assertRaises(AttributeError):
                    capsule.injected = "mutation"  # type: ignore[attr-defined]
                with self.assertRaises(TypeError):
                    copy.copy(capsule)
                with self.assertRaises(TypeError):
                    copy.deepcopy(capsule)
                with self.assertRaises(TypeError):
                    pickle.dumps(capsule)

        with self.assertRaises(TypeError):
            ParsedComputerExecutionChallengePacket()
        with self.assertRaises(TypeError):
            VerifiedComputerExecutionChallengePacket()
