from __future__ import annotations

import hashlib
import logging
import pickle
import unittest
from dataclasses import FrozenInstanceError, fields, replace

from branespace.kernel.domain.capability_contracts import (
    CANONICAL_JSON_PROTOCOL,
    canonical_json_bytes,
)
from branespace.kernel.domain.computer_execution_supervision import (
    COMPUTER_EXECUTION_ACTOR_ID,
    COMPUTER_EXECUTION_APPROVAL_METHOD,
    COMPUTER_EXECUTION_CHALLENGE_PACKET_SCHEMA_ID,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
    COMPUTER_EXECUTION_HTTP_REQUEST_DIGEST_PROTOCOL,
    COMPUTER_EXECUTION_MAX_CHALLENGE_PACKET_BYTES,
    COMPUTER_EXECUTION_MAX_PREPARE_RESULT_BYTES,
    COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
    COMPUTER_EXECUTION_PLAN_COMMITMENT_PROTOCOL,
    COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
    COMPUTER_EXECUTION_PREPARE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID,
    COMPUTER_EXECUTION_PRESENTER_ID,
    COMPUTER_EXECUTION_WARNING_ID,
    COMPUTER_SUPERVISED_AUTHORITY_DIGEST_PROTOCOL,
    ComputerExecutionChallengePacket,
    ComputerExecutionChallengeToken,
    ComputerExecutionDirectResult,
    ComputerExecutionDirectResultState,
    ComputerExecutionDuplicateState,
    ComputerExecutionOperationInspection,
    ComputerExecutionOperationRecord,
    ComputerExecutionOperationState,
    ComputerExecutionPlan,
    ComputerExecutionPrepareRequest,
    ComputerExecutionPrepareResult,
    ComputerExecutionSupervisionValidationError,
    ComputerResourceQuarantine,
    ComputerSupervisedAuthority,
    ComputerSupervisedChallenge,
    ComputerSupervisedChallengeInvalidationCode,
    ComputerSupervisedChallengeState,
    approve_computer_supervised_challenge,
    computer_execution_http_idempotency_request_digest,
    computer_execution_plan_commitment,
    computer_execution_plan_commitment_matches,
    computer_execution_plan_fingerprint,
    computer_resource_quarantine_for_operation,
    computer_supervised_authority_digest,
    consume_computer_supervised_challenge,
    create_intent_computer_execution_operation,
    create_prepared_computer_supervised_challenge,
    expire_computer_supervised_challenge,
    invalidate_computer_supervised_challenge,
    parse_computer_execution_challenge_packet,
    parse_computer_execution_direct_result,
    parse_computer_execution_operation_inspection,
    parse_computer_execution_operation_record,
    parse_computer_execution_plan,
    parse_computer_execution_prepare_request,
    parse_computer_execution_prepare_result,
    parse_computer_resource_quarantine,
    parse_computer_supervised_authority,
    parse_computer_supervised_challenge,
    revalidate_computer_execution_direct_result,
    revalidate_computer_execution_operation_inspection,
    revalidate_computer_execution_operation_record,
    revalidate_computer_resource_quarantine,
    revalidate_computer_supervised_authority,
    revalidate_computer_supervised_challenge,
    seal_computer_supervised_authority,
    terminalize_computer_execution_operation,
)
from branespace.kernel.domain.computer_resource_bindings import (
    COMPUTER_EXECUTION_BINDING_DIGEST_PROTOCOL,
    COMPUTER_EXECUTION_BINDING_SCHEMA_ID,
    COMPUTER_EXECUTION_DIRECT_POLICY_SCHEMA_ID,
    COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
    COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
    COMPUTER_RESOURCE_CONTAINMENT_NONE,
    COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
    COMPUTER_RESOURCE_PLATFORM_MACOS,
    COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
    COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST,
    COMPUTER_RESOURCE_TRUSTED_HOST,
    ComputerExecutionLimits,
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
    parse_computer_execution_binding,
    seal_computer_execution_binding,
    seal_computer_execution_direct_policy,
    seal_mounted_computer_resource,
)
from branespace.kernel.domain.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    ComputerExecutionRequest,
    ComputerExecutionResponse,
)

CHALLENGE_ID = "00000000-0000-4000-8000-000000000001"
HOST_GENERATION_ID = "00000000-0000-4000-8000-000000000002"
AUTHORITY_ID = "00000000-0000-4000-8000-000000000003"
OPERATION_ID = "00000000-0000-4000-8000-000000000004"
RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000005"
INTENT_EVENT_ID = "00000000-0000-4000-8000-000000000006"
TERMINAL_EVENT_ID = "00000000-0000-4000-8000-000000000007"
OTHER_ID = "00000000-0000-4000-8000-000000000008"
ISSUED_AT = "2026-07-22T12:00:00Z"
EXPIRES_AT = "2026-07-22T12:05:00Z"
DIGEST_2 = "sha256:" + ("2" * 64)
DIGEST_3 = "sha256:" + ("3" * 64)
DIGEST_6 = "sha256:" + ("6" * 64)


def _request(*, arguments: list[str] | None = None) -> ComputerExecutionRequest:
    return ComputerExecutionRequest.from_payload(
        {
            "schema_version": 1,
            "executable": "/bin/printf",
            "arguments": ["%s", "hello"] if arguments is None else arguments,
            "cwd": "/tmp",
        },
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    )


def _plan(
    *,
    request: ComputerExecutionRequest | None = None,
    command_origin: str = "local.cli",
    authority_scope: str = "app_home:/tmp/brane",
    binding_digest: str = DIGEST_6,
    policy_digest: str = DIGEST_3,
    limits_digest: str = DIGEST_2,
) -> ComputerExecutionPlan:
    return ComputerExecutionPlan(
        schema_id=COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
        profile_id=COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        challenge_id=CHALLENGE_ID,
        host_generation_id=HOST_GENERATION_ID,
        command_name=COMPUTER_EXECUTION_COMMAND_NAME,
        command_origin=command_origin,
        actor_id=COMPUTER_EXECUTION_ACTOR_ID,
        authority_scope=authority_scope,
        presenter_id=COMPUTER_EXECUTION_PRESENTER_ID,
        approval_method=COMPUTER_EXECUTION_APPROVAL_METHOD,
        resource_reference=RESOURCE_REFERENCE,
        binding_digest=binding_digest,
        policy_digest=policy_digest,
        limits_digest=limits_digest,
        issued_at=ISSUED_AT,
        expires_at=EXPIRES_AT,
        warning_id=COMPUTER_EXECUTION_WARNING_ID,
        request_schema_id=COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
        request=_request() if request is None else request,
    )


def _prepared(
    *,
    plan: ComputerExecutionPlan | None = None,
    token: ComputerExecutionChallengeToken | None = None,
    physical_resource_lock_id: str = DIGEST_2,
) -> ComputerSupervisedChallenge:
    actual_plan = _plan() if plan is None else plan
    actual_token = ComputerExecutionChallengeToken(bytes(range(32))) if token is None else token
    return create_prepared_computer_supervised_challenge(
        plan=actual_plan,
        physical_resource_lock_id=physical_resource_lock_id,
        token=actual_token,
    )


def _consumed(
    *,
    plan: ComputerExecutionPlan | None = None,
    physical_resource_lock_id: str = DIGEST_2,
) -> tuple[ComputerSupervisedChallenge, ComputerSupervisedAuthority]:
    prepared = _prepared(plan=plan, physical_resource_lock_id=physical_resource_lock_id)
    approved = approve_computer_supervised_challenge(prepared, transitioned_at=ISSUED_AT)
    consumed = consume_computer_supervised_challenge(
        approved,
        transitioned_at=ISSUED_AT,
        authority_id=AUTHORITY_ID,
        operation_id=OPERATION_ID,
    )
    return consumed, seal_computer_supervised_authority(consumed)


def _resource_values():
    limits = ComputerExecutionLimits(
        schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
        deadline_milliseconds=120_000,
        stdout_bytes=786_432,
        stderr_bytes=786_432,
        argument_count=128,
        argument_bytes=8_192,
        aggregate_argument_bytes=65_536,
        command_line_limit=None,
        command_line_unit="none",
        concurrency=1,
    )
    affordances = ComputerResourceAffordances(
        filesystem="ambient",
        network="ambient",
        persistence="ambient",
        stdin="eof",
        pty="unsupported",
        streaming="buffered",
        background="unsupported",
        descendant_lifetime="unmanaged",
    )
    declaration = ComputerResourceDescriptorDeclaration(
        schema_id=COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
        provider_resource_id="local.macos.current_user",
        provider_principal_revision="provider-principal-revision",
        display_label="Local macOS computer",
        target_kind=COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST,
        platform_family=COMPUTER_RESOURCE_PLATFORM_MACOS,
        platform_release="15.5",
        platform_build="24F74",
        architecture="arm64",
        shell_profiles=(
            ComputerResourceShellProfile(
                shell_profile_id="local.zsh",
                executable="/bin/zsh",
                executable_revision="darwin-zsh-v1",
                dialect_id="posix.shell",
            ),
        ),
        principal_class=COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
        trust_class=COMPUTER_RESOURCE_TRUSTED_HOST,
        containment=COMPUTER_RESOURCE_CONTAINMENT_NONE,
        affordances=affordances,
        limits=limits,
    )
    mounted_resource = seal_mounted_computer_resource(
        host_generation_id=HOST_GENERATION_ID,
        declaration=declaration,
        resource_reference=RESOURCE_REFERENCE,
        provider_id="computer.local_macos",
        provider_plugin_id="ai.branespace.computer.local_macos",
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class="critical",
        activated_manifest_digest="sha256:" + ("a" * 64),
        runtime_artifact_revision="sha256:" + ("b" * 64),
        contract_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        runtime_sidecar_steward_plugin_id=COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        runtime_sidecar_contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        runtime_sidecar_contract_digest=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
        argument_transport_id=COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
        host_platform_family=COMPUTER_RESOURCE_PLATFORM_MACOS,
        host_platform_release="15.5",
        host_platform_build="24F74",
        host_architecture="arm64",
    )
    policy = seal_computer_execution_direct_policy(limits=limits)
    binding = seal_computer_execution_binding(
        mounted_resource=mounted_resource,
        policy=policy,
        host_principal_revision="uid:501",
    )
    return limits, policy, binding


class ChallengeTokenTests(unittest.TestCase):
    def test_strict_round_trip_redaction_immutability_and_non_pickling(self) -> None:
        token = ComputerExecutionChallengeToken(bytes(range(32)))
        encoded = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
        self.assertEqual(token.to_transport_value(), encoded)
        self.assertEqual(ComputerExecutionChallengeToken.from_transport_value(encoded), token)
        self.assertEqual(str(token), "<redacted>")
        self.assertNotIn(encoded, repr(token))
        self.assertFalse(hasattr(token, "payload"))
        self.assertFalse(hasattr(token, "value"))
        with self.assertRaises(TypeError):
            hash(token)
        with self.assertRaises(TypeError):
            pickle.dumps(token)
        with self.assertRaises(AttributeError):
            token.anything = "no"  # type: ignore[attr-defined]
        with self.assertLogs("branespace.tests.challenge_token", level="INFO") as captured:
            logging.getLogger("branespace.tests.challenge_token").info(
                "token repr=%r str=%s",
                token,
                token,
            )
        rendered_log = "\n".join(captured.output)
        self.assertNotIn(encoded, rendered_log)
        self.assertIn("redacted", rendered_log)

    def test_strict_token_input_rejects_noncanonical_or_coerced_values(self) -> None:
        encoded = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"

        class StringSubclass(str):
            pass

        for value in (
            encoded + "=",
            encoded[:-1],
            encoded[:-1] + "+",
            StringSubclass(encoded),
        ):
            with (
                self.subTest(value=value),
                self.assertRaises(ComputerExecutionSupervisionValidationError),
            ):
                ComputerExecutionChallengeToken.from_transport_value(value)
        for value in (bytes(31), bytes(33), bytearray(32)):
            with (
                self.subTest(value_type=type(value), value_length=len(value)),
                self.assertRaises(ComputerExecutionSupervisionValidationError),
            ):
                ComputerExecutionChallengeToken(value)  # type: ignore[arg-type]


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
                        "sensitive dto=%r",
                        value,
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


class ChallengeStateTests(unittest.TestCase):
    def test_same_second_prepare_approve_consume_is_valid(self) -> None:
        prepared = _prepared()
        self.assertEqual(prepared.state_changed_at, prepared.issued_at)
        approved = approve_computer_supervised_challenge(prepared, transitioned_at=ISSUED_AT)
        self.assertEqual(approved.approved_at, ISSUED_AT)
        consumed = consume_computer_supervised_challenge(
            approved,
            transitioned_at=ISSUED_AT,
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
        )
        self.assertEqual(consumed.consumed_at, ISSUED_AT)
        self.assertEqual(consumed.authority_id, AUTHORITY_ID)
        self.assertEqual(consumed.operation_id, OPERATION_ID)

    def test_expiry_from_each_active_state_and_retained_approval(self) -> None:
        prepared = _prepared()
        expired = expire_computer_supervised_challenge(
            prepared,
            transitioned_at=EXPIRES_AT,
        )
        self.assertIs(expired.state, ComputerSupervisedChallengeState.EXPIRED)
        self.assertIs(
            expired.invalidation_code,
            ComputerSupervisedChallengeInvalidationCode.EXPIRED,
        )
        approved = approve_computer_supervised_challenge(prepared, transitioned_at=ISSUED_AT)
        expired_approved = expire_computer_supervised_challenge(
            approved,
            transitioned_at=EXPIRES_AT,
        )
        self.assertEqual(expired_approved.approved_at, ISSUED_AT)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(expired_approved, approved_at=EXPIRES_AT)

    def test_invalidation_codes_are_legal_only_from_their_exact_active_state(self) -> None:
        prepared = _prepared()
        approved = approve_computer_supervised_challenge(prepared, transitioned_at=ISSUED_AT)
        prepared_codes = (
            ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
            ComputerSupervisedChallengeInvalidationCode.REPLACED,
        )
        approved_codes = (
            ComputerSupervisedChallengeInvalidationCode.GENERATION_CHANGED,
            ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED,
            ComputerSupervisedChallengeInvalidationCode.POLICY_CHANGED,
            ComputerSupervisedChallengeInvalidationCode.LIMITS_CHANGED,
        )
        for state, allowed, denied in (
            (prepared, prepared_codes, approved_codes),
            (approved, approved_codes, prepared_codes),
        ):
            for code in allowed:
                with self.subTest(state=state.state, code=code):
                    invalidated = invalidate_computer_supervised_challenge(
                        state,
                        transitioned_at=ISSUED_AT,
                        invalidation_code=code,
                    )
                    self.assertIs(
                        invalidated.state,
                        ComputerSupervisedChallengeState.INVALIDATED,
                    )
                    self.assertIs(invalidated.invalidation_code, code)
            for code in denied:
                with (
                    self.subTest(state=state.state, denied_code=code),
                    self.assertRaises(ComputerExecutionSupervisionValidationError),
                ):
                    invalidate_computer_supervised_challenge(
                        state,
                        transitioned_at=ISSUED_AT,
                        invalidation_code=code,
                    )

    def test_illegal_or_late_transitions_fail_closed(self) -> None:
        prepared = _prepared()
        approved = approve_computer_supervised_challenge(prepared, transitioned_at=ISSUED_AT)
        consumed = consume_computer_supervised_challenge(
            approved,
            transitioned_at=ISSUED_AT,
            authority_id=AUTHORITY_ID,
            operation_id=OPERATION_ID,
        )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            approve_computer_supervised_challenge(approved, transitioned_at=ISSUED_AT)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            expire_computer_supervised_challenge(consumed, transitioned_at=EXPIRES_AT)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            approve_computer_supervised_challenge(prepared, transitioned_at=EXPIRES_AT)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            invalidate_computer_supervised_challenge(
                prepared,
                transitioned_at=EXPIRES_AT,
                invalidation_code=ComputerSupervisedChallengeInvalidationCode.REPLACED,
            )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            expire_computer_supervised_challenge(prepared, transitioned_at=ISSUED_AT)

    def test_state_dependent_nullability_is_enforced(self) -> None:
        prepared = _prepared()
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(prepared, approved_at=ISSUED_AT)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(
                prepared,
                state=ComputerSupervisedChallengeState.CONSUMED,
                state_changed_at=ISSUED_AT,
            )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(
                prepared,
                state=ComputerSupervisedChallengeState.EXPIRED,
                state_changed_at=EXPIRES_AT,
                invalidation_code=ComputerSupervisedChallengeInvalidationCode.REPLACED,
            )

    def test_reconstructed_invalidated_state_cannot_bypass_reason_matrix(self) -> None:
        prepared = _prepared()
        prepared_invalidated = invalidate_computer_supervised_challenge(
            prepared,
            transitioned_at=ISSUED_AT,
            invalidation_code=ComputerSupervisedChallengeInvalidationCode.REPLACED,
        )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(
                prepared_invalidated,
                invalidation_code=ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED,
            )
        approved = approve_computer_supervised_challenge(prepared, transitioned_at=ISSUED_AT)
        approved_invalidated = invalidate_computer_supervised_challenge(
            approved,
            transitioned_at=ISSUED_AT,
            invalidation_code=ComputerSupervisedChallengeInvalidationCode.BINDING_CHANGED,
        )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(
                approved_invalidated,
                invalidation_code=ComputerSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
            )

    def test_timestamp_and_expiry_are_exact(self) -> None:
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(_plan(), expires_at="2026-07-22T12:04:59Z")
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(_plan(), issued_at="2026-07-22T12:00:00+00:00")
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(_prepared(), state_changed_at="2026-07-22T11:59:59Z")

    def test_prepared_factory_derives_commitment_from_the_exact_token_and_plan(self) -> None:
        plan = _plan()
        first_token = ComputerExecutionChallengeToken(bytes(range(32)))
        second_token = ComputerExecutionChallengeToken(bytes(reversed(range(32))))
        first = _prepared(plan=plan, token=first_token)
        second = _prepared(plan=plan, token=second_token)
        self.assertEqual(
            first.plan_commitment,
            computer_execution_plan_commitment(plan, first_token),
        )
        self.assertEqual(
            second.plan_commitment,
            computer_execution_plan_commitment(plan, second_token),
        )
        self.assertNotEqual(first.plan_commitment, second.plan_commitment)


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


class InspectionTests(unittest.TestCase):
    def _inspection_parts(self):
        limits, policy, binding = _resource_values()
        plan = _plan(
            binding_digest=binding.digest,
            policy_digest=policy.digest,
            limits_digest=limits.digest,
        )
        challenge, authority = _consumed(
            plan=plan,
            physical_resource_lock_id=binding.physical_resource_lock_id,
        )
        operation = create_intent_computer_execution_operation(
            challenge=challenge,
            authority=authority,
            intent_event_id=INTENT_EVENT_ID,
            http_idempotency_request_digest=None,
            recorded_at=ISSUED_AT,
        )
        return limits, policy, binding, authority, operation

    def test_intent_inspection_requires_exact_quarantine_links(self) -> None:
        limits, policy, binding, authority, operation = self._inspection_parts()
        quarantine = computer_resource_quarantine_for_operation(operation)
        inspection = ComputerExecutionOperationInspection(
            schema_id=COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
            operation=operation,
            authority=authority,
            binding=binding,
            policy=policy,
            limits=limits,
            quarantine=quarantine,
            terminal_present=False,
        )
        self.assertEqual(
            parse_computer_execution_operation_inspection(inspection.to_payload()),
            inspection,
        )
        self.assertIs(
            revalidate_computer_execution_operation_inspection(inspection),
            inspection,
        )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            parse_computer_execution_operation_inspection(
                {**inspection.to_payload(), "unknown": True}
            )
        self.assertEqual(inspection.binding.schema_id, COMPUTER_EXECUTION_BINDING_SCHEMA_ID)
        self.assertEqual(inspection.policy.schema_id, COMPUTER_EXECUTION_DIRECT_POLICY_SCHEMA_ID)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(inspection, quarantine=replace(quarantine, operation_id=OTHER_ID))
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(inspection, terminal_present=True, quarantine=None)
        predating_operation = replace(
            operation,
            created_at="2026-07-22T11:59:59Z",
            updated_at="2026-07-22T11:59:59Z",
        )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(
                inspection,
                operation=predating_operation,
                quarantine=computer_resource_quarantine_for_operation(predating_operation),
            )

    def test_terminal_inspection_rejects_quarantine(self) -> None:
        limits, policy, binding, authority, operation = self._inspection_parts()
        terminal = terminalize_computer_execution_operation(
            operation,
            terminal_event_id=TERMINAL_EVENT_ID,
            provider_outcome="completed",
            recorded_at=ISSUED_AT,
        )
        ComputerExecutionOperationInspection(
            schema_id=COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
            operation=terminal,
            authority=authority,
            binding=binding,
            policy=policy,
            limits=limits,
            quarantine=None,
            terminal_present=True,
        )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            ComputerExecutionOperationInspection(
                schema_id=COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
                operation=terminal,
                authority=authority,
                binding=binding,
                policy=policy,
                limits=limits,
                quarantine=computer_resource_quarantine_for_operation(operation),
                terminal_present=True,
            )

    def test_operation_authority_digest_mismatch_is_rejected(self) -> None:
        limits, policy, binding, authority, operation = self._inspection_parts()
        mismatched = replace(operation, authority_digest=DIGEST_2)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            ComputerExecutionOperationInspection(
                schema_id=COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
                operation=mismatched,
                authority=authority,
                binding=binding,
                policy=policy,
                limits=limits,
                quarantine=computer_resource_quarantine_for_operation(mismatched),
                terminal_present=False,
            )

    def test_inspection_rejects_limits_for_another_platform_even_when_digests_link(self) -> None:
        _, _, binding = _resource_values()
        windows_limits = ComputerExecutionLimits(
            schema_id=COMPUTER_EXECUTION_LIMITS_SCHEMA_ID,
            deadline_milliseconds=120_000,
            stdout_bytes=786_432,
            stderr_bytes=786_432,
            argument_count=128,
            argument_bytes=8_192,
            aggregate_argument_bytes=65_536,
            command_line_limit=32_767,
            command_line_unit="utf16_code_units",
            concurrency=1,
        )
        windows_policy = seal_computer_execution_direct_policy(limits=windows_limits)
        binding_payload = dict(binding.payload)
        binding_payload["policy_digest"] = windows_policy.digest
        binding_payload["limits_digest"] = windows_limits.digest
        digest_input = dict(binding_payload)
        digest_input.pop("binding_digest")
        envelope = {
            "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
            "digest_protocol": COMPUTER_EXECUTION_BINDING_DIGEST_PROTOCOL,
            "binding": digest_input,
        }
        binding_payload["binding_digest"] = (
            "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()
        )
        mismatched_binding = parse_computer_execution_binding(binding_payload)
        plan = _plan(
            binding_digest=mismatched_binding.digest,
            policy_digest=windows_policy.digest,
            limits_digest=windows_limits.digest,
        )
        challenge, authority = _consumed(
            plan=plan,
            physical_resource_lock_id=mismatched_binding.physical_resource_lock_id,
        )
        operation = create_intent_computer_execution_operation(
            challenge=challenge,
            authority=authority,
            intent_event_id=INTENT_EVENT_ID,
            http_idempotency_request_digest=None,
            recorded_at=ISSUED_AT,
        )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            ComputerExecutionOperationInspection(
                schema_id=COMPUTER_EXECUTION_OPERATION_INSPECTION_SCHEMA_ID,
                operation=operation,
                authority=authority,
                binding=mismatched_binding,
                policy=windows_policy,
                limits=windows_limits,
                quarantine=computer_resource_quarantine_for_operation(operation),
                terminal_present=False,
            )


class DigestAndResultTests(unittest.TestCase):
    def test_http_digest_has_the_exact_content_free_envelope(self) -> None:
        commitment = "hmac-sha256:" + ("c" * 64)
        authority_scope = "bearer:principal"
        expected_envelope = {
            "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
            "digest_protocol": COMPUTER_EXECUTION_HTTP_REQUEST_DIGEST_PROTOCOL,
            "request": {
                "binding_digest": DIGEST_6,
                "challenge_id": CHALLENGE_ID,
                "plan_commitment": commitment,
                "request_schema_id": COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
            },
            "scope": {
                "authority_scope": authority_scope,
                "command_name": COMPUTER_EXECUTION_COMMAND_NAME,
                "command_origin": "local.http",
                "profile_id": COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
            },
        }
        expected = "sha256:" + hashlib.sha256(canonical_json_bytes(expected_envelope)).hexdigest()
        self.assertEqual(
            computer_execution_http_idempotency_request_digest(
                binding_digest=DIGEST_6,
                challenge_id=CHALLENGE_ID,
                plan_commitment=commitment,
                request_schema_id=COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
                authority_scope=authority_scope,
            ),
            expected,
        )
        self.assertNotIn("selected_provider_id", canonical_json_bytes(expected_envelope).decode())

    def test_every_result_state_validates_its_exact_matrix(self) -> None:
        response = ComputerExecutionResponse.from_payload(
            {"schema_version": 1, "outcome": "launch_failed"},
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        for state in ComputerExecutionDirectResultState:
            duplicate_state = None
            operation_id = None
            resource_quarantined = False
            provider_response = None
            if state is ComputerExecutionDirectResultState.DUPLICATE_IN_PROGRESS:
                duplicate_state = ComputerExecutionDuplicateState.IN_PROGRESS
                operation_id = OPERATION_ID
                resource_quarantined = True
            elif state is ComputerExecutionDirectResultState.DUPLICATE_COMPLETED:
                duplicate_state = ComputerExecutionDuplicateState.COMPLETED
                operation_id = OPERATION_ID
            elif state in {
                ComputerExecutionDirectResultState.RESOURCE_QUARANTINED,
                ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
            }:
                operation_id = OPERATION_ID
                resource_quarantined = True
            elif state is ComputerExecutionDirectResultState.SUCCEEDED:
                operation_id = OPERATION_ID
                provider_response = response
            with self.subTest(state=state):
                result = ComputerExecutionDirectResult(
                    schema_id=COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
                    state=state,
                    challenge_id=CHALLENGE_ID,
                    operation_id=operation_id,
                    reason_code="bounded_reason",
                    resource_quarantined=resource_quarantined,
                    duplicate_state=duplicate_state,
                    provider_response=provider_response,
                )
                self.assertIs(result.state, state)
                parsed = parse_computer_execution_direct_result(
                    result.to_payload(),
                    contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
                )
                self.assertEqual(parsed, result)
                self.assertIs(revalidate_computer_execution_direct_result(result), result)
                with self.assertRaises(ComputerExecutionSupervisionValidationError):
                    parse_computer_execution_direct_result(
                        {**result.to_payload(), "unknown": True},
                        contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
                    )

    def test_result_rejects_bad_reason_nullability_and_response_replay(self) -> None:
        base = ComputerExecutionDirectResult(
            schema_id=COMPUTER_EXECUTION_DIRECT_RESULT_SCHEMA_ID,
            state=ComputerExecutionDirectResultState.UNAVAILABLE,
            challenge_id=None,
            operation_id=None,
            reason_code=None,
            resource_quarantined=False,
            duplicate_state=None,
            provider_response=None,
        )
        for reason in ("", "Uppercase", "has-dash", "a" * 65):
            with (
                self.subTest(reason=reason),
                self.assertRaises(ComputerExecutionSupervisionValidationError),
            ):
                replace(base, reason_code=reason)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(
                base,
                state=ComputerExecutionDirectResultState.OUTCOME_UNKNOWN,
                resource_quarantined=True,
            )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(
                base,
                state=ComputerExecutionDirectResultState.DUPLICATE_COMPLETED,
                operation_id=OPERATION_ID,
            )
        response = ComputerExecutionResponse.from_payload(
            {"schema_version": 1, "outcome": "launch_failed"},
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
        )
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            replace(base, provider_response=response)
        with self.assertRaises(ComputerExecutionSupervisionValidationError):
            parse_computer_execution_direct_result(
                base.to_payload(),
                contract_id="computer.execute.unsupported.v1",
            )


if __name__ == "__main__":
    unittest.main()
