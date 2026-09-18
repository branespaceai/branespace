from __future__ import annotations

import hashlib
import unittest
from dataclasses import FrozenInstanceError, fields, replace

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import (
    CANONICAL_JSON_PROTOCOL,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
    create_intent_computer_execution_operation,
    parse_computer_execution_operation_record,
    revalidate_computer_execution_operation_record,
    terminalize_computer_execution_operation,
)
from branespace.kernel.domain.computer.executions.execution_results import (
    ComputerResourceQuarantine,
    computer_resource_quarantine_for_operation,
    parse_computer_resource_quarantine,
    revalidate_computer_resource_quarantine,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    computer_execution_http_idempotency_request_digest,
    computer_supervised_authority_digest,
    parse_computer_supervised_authority,
    parse_computer_supervised_challenge,
    revalidate_computer_supervised_authority,
    revalidate_computer_supervised_challenge,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_SUPERVISED_AUTHORITY_DIGEST_PROTOCOL,
    ComputerExecutionOperationState,
    ComputerExecutionSupervisionValidationError,
)
from tests.support.computer.supervision.direct import (
    CHALLENGE_ID,
    DIGEST_2,
    INTENT_EVENT_ID,
    ISSUED_AT,
    _consumed,
    _plan,
)

TERMINAL_EVENT_ID = "00000000-0000-4000-8000-000000000007"
OTHER_ID = "00000000-0000-4000-8000-000000000008"


class DurableRecordTests(unittest.TestCase):
    def test_authority_digest_uses_exact_self_excluding_envelope(self) -> None:
        challenge, authority = _consumed()
        expected_payload = authority.to_payload()
        expected_payload.pop("authority_digest")
        expected_envelope = {
            "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
            "digest_protocol": COMPUTER_SUPERVISED_AUTHORITY_DIGEST_PROTOCOL,
            "authority": expected_payload,
        }
        expected = "sha256:" + hashlib.sha256(canonical_json_bytes(expected_envelope)).hexdigest()
        self.assertEqual(authority.authority_digest, expected)
        self.assertEqual(computer_supervised_authority_digest(authority), expected)
        self.assertEqual(authority.operation_id, challenge.operation_id)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(authority, authority_digest=DIGEST_2)

    def test_operation_quarantine_and_terminal_transitions(self) -> None:
        challenge, authority = _consumed()
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            create_intent_computer_execution_operation(
                challenge=challenge,
                authority=authority,
                intent_event_id=INTENT_EVENT_ID,
                http_idempotency_request_digest=None,
                recorded_at="2026-07-22T11:59:59Z",
            )
        operation = create_intent_computer_execution_operation(
            challenge=challenge,
            authority=authority,
            intent_event_id=INTENT_EVENT_ID,
            http_idempotency_request_digest=None,
            recorded_at=ISSUED_AT,
        )
        quarantine = computer_resource_quarantine_for_operation(operation)
        self.assertEqual(quarantine.operation_id, operation.operation_id)
        self.assertEqual(quarantine.intent_event_id, operation.intent_event_id)
        self.assertEqual(quarantine.since, operation.created_at)
        terminal = terminalize_computer_execution_operation(
            operation,
            terminal_event_id=TERMINAL_EVENT_ID,
            provider_outcome="completed",
            recorded_at=ISSUED_AT,
        )
        self.assertIs(terminal.state, ComputerExecutionOperationState.TERMINAL_RECORDED)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            terminalize_computer_execution_operation(
                terminal,
                terminal_event_id=OTHER_ID,
                provider_outcome="completed",
                recorded_at=ISSUED_AT,
            )

    def test_http_operation_requires_digest_and_cli_forbids_it(self) -> None:
        http_plan = _plan(command_origin="local.http", authority_scope="bearer:principal")
        challenge, authority = _consumed(plan=http_plan)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            create_intent_computer_execution_operation(
                challenge=challenge,
                authority=authority,
                intent_event_id=INTENT_EVENT_ID,
                http_idempotency_request_digest=None,
                recorded_at=ISSUED_AT,
            )
        expected_http_digest = computer_execution_http_idempotency_request_digest(
            binding_digest=challenge.binding_digest,
            challenge_id=challenge.challenge_id,
            plan_commitment=challenge.plan_commitment,
            request_schema_id=challenge.request_schema_id,
            authority_scope=challenge.authority_scope,
        )
        operation = create_intent_computer_execution_operation(
            challenge=challenge,
            authority=authority,
            intent_event_id=INTENT_EVENT_ID,
            http_idempotency_request_digest=expected_http_digest,
            recorded_at=ISSUED_AT,
        )
        self.assertEqual(operation.http_idempotency_request_digest, expected_http_digest)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(operation, http_idempotency_request_digest=DIGEST_2)
        cli_challenge, cli_authority = _consumed()
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            create_intent_computer_execution_operation(
                challenge=cli_challenge,
                authority=cli_authority,
                intent_event_id=INTENT_EVENT_ID,
                http_idempotency_request_digest=DIGEST_2,
                recorded_at=ISSUED_AT,
            )

    def test_durable_records_cannot_hold_sensitive_or_content_fields(self) -> None:
        forbidden = {
            "request",
            "challenge_token",
            "token",
            "executable",
            "arguments",
            "cwd",
            "stdout",
            "stderr",
            "provider_response",
            "output",
        }
        for record_type in (
            ComputerSupervisedChallenge,
            ComputerSupervisedAuthority,
            ComputerExecutionOperationRecord,
            ComputerResourceQuarantine,
        ):
            with self.subTest(record_type=record_type.__name__):
                self.assertTrue(forbidden.isdisjoint(field.name for field in fields(record_type)))
        challenge, authority = _consumed()
        operation = create_intent_computer_execution_operation(
            challenge=challenge,
            authority=authority,
            intent_event_id=INTENT_EVENT_ID,
            http_idempotency_request_digest=None,
            recorded_at=ISSUED_AT,
        )
        serialized_keys = (
            set(challenge.to_payload())
            | set(authority.to_payload())
            | set(operation.to_payload())
            | set(computer_resource_quarantine_for_operation(operation).to_payload())
        )
        self.assertTrue(forbidden.isdisjoint(serialized_keys))

    def test_durable_values_are_frozen_and_representation_hidden(self) -> None:
        challenge, authority = _consumed()
        for value in (challenge, authority):
            with self.subTest(value_type=type(value).__name__):
                self.assertNotIn(CHALLENGE_ID, repr(value))
                with self.assertRaises(FrozenInstanceError):
                    value.schema_id = "changed"  # type: ignore[misc]

    def test_durable_record_parsers_are_closed_and_revalidate_exactly(self) -> None:
        challenge, authority = _consumed()
        operation = create_intent_computer_execution_operation(
            challenge=challenge,
            authority=authority,
            intent_event_id=INTENT_EVENT_ID,
            http_idempotency_request_digest=None,
            recorded_at=ISSUED_AT,
        )
        quarantine = computer_resource_quarantine_for_operation(operation)
        self.assertEqual(parse_computer_supervised_challenge(challenge.to_payload()), challenge)
        self.assertEqual(parse_computer_supervised_authority(authority.to_payload()), authority)
        self.assertEqual(
            parse_computer_execution_operation_record(operation.to_payload()), operation
        )
        self.assertEqual(parse_computer_resource_quarantine(quarantine.to_payload()), quarantine)
        self.assertIs(revalidate_computer_supervised_challenge(challenge), challenge)
        self.assertIs(revalidate_computer_supervised_authority(authority), authority)
        self.assertIs(revalidate_computer_execution_operation_record(operation), operation)
        self.assertIs(revalidate_computer_resource_quarantine(quarantine), quarantine)
        for parser, payload in (
            (parse_computer_supervised_challenge, challenge.to_payload()),
            (parse_computer_supervised_authority, authority.to_payload()),
            (parse_computer_execution_operation_record, operation.to_payload()),
            (parse_computer_resource_quarantine, quarantine.to_payload()),
        ):
            with (
                self.subTest(parser=parser.__name__),
                self.assertRaises(ComputerExecutionSupervisionValidationError),
            ):
                parser({**payload, "unknown": True})


if __name__ == "__main__":
    unittest.main()
