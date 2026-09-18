from __future__ import annotations

import logging
import unittest
from dataclasses import replace

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengePacket,
    ComputerExecutionChallengeToken,
    ComputerExecutionPrepareRequest,
    ComputerExecutionPrepareResult,
    computer_execution_plan_commitment,
    computer_execution_plan_commitment_matches,
    computer_execution_plan_fingerprint,
    parse_computer_execution_challenge_packet,
    parse_computer_execution_plan,
    parse_computer_execution_prepare_request,
    parse_computer_execution_prepare_result,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
    COMPUTER_EXECUTION_MAX_CHALLENGE_PACKET_BYTES,
    COMPUTER_EXECUTION_MAX_PREPARE_RESULT_BYTES,
    COMPUTER_EXECUTION_PLAN_COMMITMENT_PROTOCOL,
    COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID,
    ComputerExecutionSupervisionValidationError,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
)
from tests.support.computer.supervision.direct import (
    CHALLENGE_ID,
    RESOURCE_REFERENCE,
    _plan,
    _request,
)

TERMINAL_EVENT_ID = "00000000-0000-4000-8000-000000000007"
OTHER_ID = "00000000-0000-4000-8000-000000000008"


class TransientContractTests(unittest.TestCase):
    def test_fixed_hmac_vector_and_fingerprint(self) -> None:
        plan = _plan()
        token = ComputerExecutionChallengeToken(bytes(range(32)))
        expected = "hmac-sha256:c2445d3a30cca3f9f8eed74c30e6bab26060a160a9d7c2ff4ecc72dfe9011221"
        self.assertEqual(computer_execution_plan_commitment(plan, token), expected)
        self.assertTrue(computer_execution_plan_commitment_matches(plan, token, expected))
        self.assertEqual(computer_execution_plan_fingerprint(expected), "c2445d3a30cca3f9")
        self.assertEqual(
            plan.commitment_envelope()["digest_protocol"],
            COMPUTER_EXECUTION_PLAN_COMMITMENT_PROTOCOL,
        )

    def test_prepare_packet_and_result_are_closed_and_cross_linked(self) -> None:
        plan = _plan()
        token = ComputerExecutionChallengeToken(bytes(range(32)))
        packet = ComputerExecutionChallengePacket(
            schema_id=COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
            challenge_id=plan.challenge_id,
            challenge_token=token,
            resource_reference=plan.resource_reference,
            request=plan.request,
        )
        commitment = computer_execution_plan_commitment(plan, token)
        result = ComputerExecutionPrepareResult(
            schema_id=COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID,
            challenge_packet=packet,
            plan=plan,
            plan_commitment=commitment,
            fingerprint=computer_execution_plan_fingerprint(commitment),
        )
        parsed = parse_computer_execution_prepare_result(
            result.to_transport_payload(),
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        self.assertEqual(parsed, result)
        self.assertNotIn("/bin/printf", repr(result))
        encoded_token = token.to_transport_value()
        for value in (packet, result):
            with self.subTest(value_type=type(value).__name__):
                self.assertNotIn(encoded_token, repr(value))
                self.assertNotIn(encoded_token, str(value))
                with self.assertLogs("branespace.tests.sensitive_dto", level="INFO") as captured:
                    logging.getLogger("branespace.tests.sensitive_dto").info(
                        "sensitive dto=%r", value
                    )
                self.assertNotIn(encoded_token, "\n".join(captured.output))
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(result, fingerprint="0" * 16)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(result, challenge_packet=replace(packet, challenge_id=OTHER_ID))

    def test_transport_parsers_reject_unknown_fields_and_subclass_coercion(self) -> None:
        request_payload = {
            "schema_id": COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
            "resource_reference": RESOURCE_REFERENCE,
            "request": {
                "schema_version": 1,
                "executable": "/bin/printf",
                "arguments": ["%s", "hello"],
                "cwd": "/tmp",
            },
        }
        parsed = parse_computer_execution_prepare_request(
            request_payload,
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        self.assertIsInstance(parsed, ComputerExecutionPrepareRequest)
        for mutation in (
            {**request_payload, "unknown": True},
            {key: value for key, value in request_payload.items() if key != "schema_id"},
        ):
            with self.assertRaises(ComputerExecutionSupervisionValidationError):
                parse_computer_execution_prepare_request(
                    mutation,
                    contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
                )

        class StringSubclass(str):
            pass

        coerced = {**request_payload, "resource_reference": StringSubclass(RESOURCE_REFERENCE)}
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            parse_computer_execution_prepare_request(
                coerced,
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            )
        nested = dict(request_payload)
        nested["request"] = {**request_payload["request"], "arguments": [StringSubclass("x")]}
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            parse_computer_execution_prepare_request(
                nested,
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            )

    def test_canonical_byte_limits_apply_after_validation(self) -> None:
        oversized = _request(arguments=["\x01" * 8_192] * 4)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            ComputerExecutionPrepareRequest(
                schema_id=COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
                resource_reference=RESOURCE_REFERENCE,
                request=oversized,
            )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            _plan(request=_request(arguments=["\x01" * 8_192] * 2))

    def test_request_parser_rejects_argument_count_before_element_traversal(self) -> None:
        payload = {
            "schema_id": COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
            "resource_reference": RESOURCE_REFERENCE,
            "request": {
                "schema_version": 1,
                "executable": "/bin/printf",
                "arguments": (["ok"] * 128) + [object()],
                "cwd": "/tmp",
            },
        }
        with self.assertRaisesRegex(
            ComputerExecutionSupervisionValidationError,
            "argument count",
        ):
            parse_computer_execution_prepare_request(
                payload,
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            )

    def test_parsers_round_trip_the_one_exact_plan_and_packet_shape(self) -> None:
        plan = _plan()
        parsed_plan = parse_computer_execution_plan(
            plan.to_payload(),
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        self.assertEqual(parsed_plan, plan)
        token = ComputerExecutionChallengeToken(bytes(range(32)))
        packet = ComputerExecutionChallengePacket(
            schema_id=COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
            challenge_id=CHALLENGE_ID,
            challenge_token=token,
            resource_reference=RESOURCE_REFERENCE,
            request=plan.request,
        )
        self.assertEqual(
            parse_computer_execution_challenge_packet(
                packet.to_transport_payload(),
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            ),
            packet,
        )

    def test_all_nested_transport_dtos_reject_unknown_fields_and_coercion(self) -> None:
        plan = _plan()
        token = ComputerExecutionChallengeToken(bytes(range(32)))
        packet = ComputerExecutionChallengePacket(
            schema_id=COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
            challenge_id=CHALLENGE_ID,
            challenge_token=token,
            resource_reference=RESOURCE_REFERENCE,
            request=plan.request,
        )
        commitment = computer_execution_plan_commitment(plan, token)
        result = ComputerExecutionPrepareResult(
            schema_id=COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID,
            challenge_packet=packet,
            plan=plan,
            plan_commitment=commitment,
            fingerprint=computer_execution_plan_fingerprint(commitment),
        )
        parse_cases = (
            (parse_computer_execution_plan, plan.to_payload()),
            (parse_computer_execution_challenge_packet, packet.to_transport_payload()),
            (parse_computer_execution_prepare_result, result.to_transport_payload()),
        )
        for parser, payload in parse_cases:
            with (
                self.subTest(parser=parser.__name__),
                self.assertRaises(ComputerExecutionSupervisionValidationError),
            ):
                parser(
                    {**payload, "unknown": True},
                    contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
                )

        class StringSubclass(str):
            pass

        coerced_plan = {**plan.to_payload(), "profile_id": StringSubclass(plan.profile_id)}
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            parse_computer_execution_plan(
                coerced_plan,
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            )
        coerced_packet = {
            **packet.to_transport_payload(),
            "resource_reference": StringSubclass(RESOURCE_REFERENCE),
        }
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            parse_computer_execution_challenge_packet(
                coerced_packet,
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            )
        coerced_result = {
            **result.to_transport_payload(),
            "plan_commitment": StringSubclass(commitment),
        }
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            parse_computer_execution_prepare_result(
                coerced_result,
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            )

    def test_packet_bound_rejects_large_canonical_content_and_result_is_bounded(self) -> None:
        oversized = _request(arguments=["\x01" * 8_192] * 4)
        token = ComputerExecutionChallengeToken(bytes(range(32)))
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            ComputerExecutionChallengePacket(
                schema_id=COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
                challenge_id=CHALLENGE_ID,
                challenge_token=token,
                resource_reference=RESOURCE_REFERENCE,
                request=oversized,
            )
        plan = _plan()
        packet = ComputerExecutionChallengePacket(
            schema_id=COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
            challenge_id=CHALLENGE_ID,
            challenge_token=token,
            resource_reference=RESOURCE_REFERENCE,
            request=plan.request,
        )
        commitment = computer_execution_plan_commitment(plan, token)
        result = ComputerExecutionPrepareResult(
            schema_id=COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID,
            challenge_packet=packet,
            plan=plan,
            plan_commitment=commitment,
            fingerprint=computer_execution_plan_fingerprint(commitment),
        )
        self.assertLessEqual(
            len(canonical_json_bytes(packet.to_transport_payload())),
            COMPUTER_EXECUTION_MAX_CHALLENGE_PACKET_BYTES,
        )
        self.assertLessEqual(
            len(canonical_json_bytes(result.to_transport_payload())),
            COMPUTER_EXECUTION_MAX_PREPARE_RESULT_BYTES,
        )


if __name__ == "__main__":
    unittest.main()
