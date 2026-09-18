from __future__ import annotations

import base64
import dataclasses
import unittest

from branespace.kernel.domain.computer.executions.execution_fact_primitives import (
    COMPUTER_EXECUTION_EVENT_SOURCE,
    COMPUTER_EXECUTION_INTENT_FACT_SCHEMA_ID,
    COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
    COMPUTER_EXECUTION_TERMINAL_FACT_SCHEMA_ID,
    COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
    ComputerExecutionFactValidationError,
    ComputerExecutionIntentFact,
    ComputerExecutionTerminalFact,
)
from branespace.kernel.domain.computer.executions.execution_intent_facts import (
    build_computer_execution_intent_fact,
    parse_computer_execution_intent_fact,
    revalidate_computer_execution_intent_fact,
    validate_computer_execution_intent_authority,
    validate_computer_execution_intent_operation,
)
from branespace.kernel.domain.computer.executions.execution_operations import (
    create_intent_computer_execution_operation,
    terminalize_computer_execution_operation,
)
from branespace.kernel.domain.computer.executions.execution_terminal_facts import (
    build_computer_execution_terminal_fact,
    parse_computer_execution_terminal_fact,
    revalidate_computer_execution_terminal_fact,
    validate_computer_execution_terminal_intent,
    validate_computer_execution_terminal_operation,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    approve_computer_supervised_challenge,
    computer_execution_http_idempotency_request_digest,
    consume_computer_supervised_challenge,
    create_prepared_computer_supervised_challenge,
    seal_computer_supervised_authority,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengeToken,
    ComputerExecutionPlan,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_ACTOR_ID,
    COMPUTER_EXECUTION_APPROVAL_METHOD,
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
    COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
    COMPUTER_EXECUTION_PRESENTER_ID,
    COMPUTER_EXECUTION_WARNING_ID,
    ComputerExecutionOperationState,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ComputerExecutionRequest,
    ComputerExecutionResponse,
)
from tests.support.computer.resources.execution import (
    HOST_GENERATION_ID,
    RESOURCE_REFERENCE,
    _limits,
    _resource_values,
)

CHALLENGE_ID = "00000000-0000-4000-8000-000000000001"
AUTHORITY_ID = "00000000-0000-4000-8000-000000000003"
OPERATION_ID = "00000000-0000-4000-8000-000000000004"
INTENT_EVENT_ID = "00000000-0000-4000-8000-000000000006"
TERMINAL_EVENT_ID = "00000000-0000-4000-8000-000000000007"
OTHER_ID = "00000000-0000-4000-8000-000000000008"
ISSUED_AT = "2026-07-22T12:00:00Z"
EXPIRES_AT = "2026-07-22T12:05:00Z"
TERMINAL_AT = "2026-07-22T12:00:01Z"


class _StringSubclass(str):
    pass


def _request(*, contract_id: str) -> ComputerExecutionRequest:
    windows = contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
    return ComputerExecutionRequest.from_payload(
        {
            "schema_version": 1,
            "executable": ("C:\\Windows\\System32\\cmd.exe" if windows else "/bin/printf"),
            "arguments": ["/c", "exit 0"] if windows else ["%s", "content-marker"],
            "cwd": "C:\\Windows" if windows else "/tmp/content-marker",
        },
        contract_id=contract_id,
    )


def _intent(
    *,
    command_origin: str = "local.cli",
    platform_family: str = "macos",
    stdout_bytes: int = 786_432,
    stderr_bytes: int = 786_432,
):
    limits, policy, binding = _resource_values(
        platform_family=platform_family,
        stdout_bytes=stdout_bytes,
        stderr_bytes=stderr_bytes,
    )
    plan = ComputerExecutionPlan(
        schema_id=COMPUTER_EXECUTION_PLAN_SCHEMA_ID,
        profile_id=COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        challenge_id=CHALLENGE_ID,
        host_generation_id=HOST_GENERATION_ID,
        command_name=COMPUTER_EXECUTION_COMMAND_NAME,
        command_origin=command_origin,
        actor_id=COMPUTER_EXECUTION_ACTOR_ID,
        authority_scope=(
            "bearer:fixture-scope" if command_origin == "local.http" else "app_home:/tmp/brane"
        ),
        presenter_id=COMPUTER_EXECUTION_PRESENTER_ID,
        approval_method=COMPUTER_EXECUTION_APPROVAL_METHOD,
        resource_reference=RESOURCE_REFERENCE,
        binding_digest=binding.digest,
        policy_digest=policy.digest,
        limits_digest=limits.digest,
        issued_at=ISSUED_AT,
        expires_at=EXPIRES_AT,
        warning_id=COMPUTER_EXECUTION_WARNING_ID,
        request_schema_id=COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
        request=_request(contract_id=binding.contract_id),
    )
    prepared = create_prepared_computer_supervised_challenge(
        plan=plan,
        physical_resource_lock_id=binding.physical_resource_lock_id,
        token=ComputerExecutionChallengeToken(bytes(range(32))),
    )
    approved = approve_computer_supervised_challenge(prepared, transitioned_at=ISSUED_AT)
    consumed = consume_computer_supervised_challenge(
        approved,
        transitioned_at=ISSUED_AT,
        authority_id=AUTHORITY_ID,
        operation_id=OPERATION_ID,
    )
    authority = seal_computer_supervised_authority(consumed)
    http_digest = (
        computer_execution_http_idempotency_request_digest(
            binding_digest=binding.digest,
            challenge_id=CHALLENGE_ID,
            plan_commitment=authority.plan_commitment,
            request_schema_id=COMPUTER_EXECUTE_REQUEST_SCHEMA_ID,
            authority_scope=authority.authority_scope,
        )
        if command_origin == "local.http"
        else None
    )
    intent = build_computer_execution_intent_fact(
        challenge=consumed,
        authority=authority,
        binding=binding,
        policy=policy,
        limits=limits,
        http_idempotency_request_digest=http_digest,
        recorded_at=ISSUED_AT,
    )
    return intent, authority, consumed


def _stream(data: bytes, *, complete: bool) -> dict[str, object]:
    return {
        "data_base64": base64.b64encode(data).decode("ascii"),
        "byte_count": len(data),
        "complete": complete,
    }


def _response(
    outcome: str,
    *,
    contract_id: str = COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    observed: bool,
    stdout: bytes = b"out-content",
    stderr: bytes = b"err-content",
    stdout_complete: bool = True,
    stderr_complete: bool = True,
    termination_kind: str = "exit_code",
    termination_code: int = 0,
) -> ComputerExecutionResponse:
    payload: dict[str, object] = {"schema_version": 1, "outcome": outcome}
    if observed:
        payload.update(
            {
                "termination": {"kind": termination_kind, "code": termination_code},
                "stdout": _stream(stdout, complete=stdout_complete),
                "stderr": _stream(stderr, complete=stderr_complete),
            }
        )
    return ComputerExecutionResponse.from_payload(payload, contract_id=contract_id)


class ComputerExecutionIntentFactTests(unittest.TestCase):
    def test_exact_identities_closed_payload_round_trip_and_immutability(self) -> None:
        self.assertEqual(COMPUTER_EXECUTION_EVENT_SOURCE, "kernel.computer.execution")
        self.assertEqual(
            COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE,
            "kernel.computer.execution.intent_recorded",
        )
        self.assertEqual(
            COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE,
            "kernel.computer.execution.terminal_recorded",
        )
        intent, authority, consumed = _intent()
        parsed = parse_computer_execution_intent_fact(
            intent.payload,
            challenge=consumed,
            authority=authority,
        )

        self.assertEqual(parsed, intent)
        self.assertEqual(intent.schema_id, COMPUTER_EXECUTION_INTENT_FACT_SCHEMA_ID)
        self.assertIs(
            revalidate_computer_execution_intent_fact(
                intent,
                challenge=consumed,
                authority=authority,
            ),
            intent,
        )
        self.assertEqual(repr(intent), "<Computer execution intent fact>")
        self.assertFalse(hasattr(intent, "__dict__"))
        self.assertEqual(
            set(intent.payload),
            {
                "schema_id",
                "operation_id",
                "profile_id",
                "command_name",
                "actor_id",
                "command_origin",
                "authority_scope",
                "challenge_id",
                "authority_id",
                "authority_digest",
                "binding",
                "policy",
                "limits",
                "plan_commitment",
                "physical_resource_lock_id",
                "request_schema_id",
                "warning_id",
                "http_idempotency_request_digest",
                "request_content_persisted",
                "response_content_persisted",
                "recorded_at",
            },
        )
        with self.assertRaises(dataclasses.FrozenInstanceError):
            intent.operation_id = OTHER_ID  # type: ignore[misc]
        with self.assertRaises(TypeError):
            ComputerExecutionIntentFact()

    def test_full_nested_provenance_digests_and_authority_are_cross_linked(self) -> None:
        intent, authority, consumed = _intent()
        validate_computer_execution_intent_authority(
            intent,
            challenge=consumed,
            authority=authority,
        )

        self.assertEqual(intent.binding.digest, authority.binding_digest)
        self.assertEqual(intent.policy.digest, authority.policy_digest)
        self.assertEqual(intent.limits.digest, authority.limits_digest)
        self.assertEqual(intent.binding.policy_digest, intent.policy.digest)
        self.assertEqual(intent.binding.limits_digest, intent.limits.digest)
        self.assertEqual(intent.policy.limits_digest, intent.limits.digest)
        self.assertFalse(intent.request_content_persisted)
        self.assertFalse(intent.response_content_persisted)

        changed = dict(intent.payload)
        changed["authority_digest"] = "sha256:" + ("f" * 64)
        with self.assertRaises(ComputerExecutionFactValidationError):
            parse_computer_execution_intent_fact(
                changed,
                challenge=consumed,
                authority=authority,
            )

    def test_http_digest_is_exact_and_cli_forbids_it(self) -> None:
        http_intent, http_authority, http_challenge = _intent(command_origin="local.http")
        self.assertIsNotNone(http_intent.http_idempotency_request_digest)
        self.assertEqual(
            http_intent.http_idempotency_request_digest,
            computer_execution_http_idempotency_request_digest(
                binding_digest=http_intent.binding.digest,
                challenge_id=http_intent.challenge_id,
                plan_commitment=http_intent.plan_commitment,
                request_schema_id=http_intent.request_schema_id,
                authority_scope=http_intent.authority_scope,
            ),
        )
        missing = dict(http_intent.payload)
        missing["http_idempotency_request_digest"] = None
        with self.assertRaises(ComputerExecutionFactValidationError):
            parse_computer_execution_intent_fact(
                missing,
                challenge=http_challenge,
                authority=http_authority,
            )

        cli_intent, cli_authority, cli_challenge = _intent()
        extra = dict(cli_intent.payload)
        extra["http_idempotency_request_digest"] = "sha256:" + ("1" * 64)
        with self.assertRaises(ComputerExecutionFactValidationError):
            parse_computer_execution_intent_fact(
                extra,
                challenge=cli_challenge,
                authority=cli_authority,
            )

    def test_intent_builder_rejects_consumed_challenge_resource_drift(self) -> None:
        intent, authority, consumed = _intent()
        forged_challenges = (
            dataclasses.replace(
                consumed,
                physical_resource_lock_id="sha256:" + ("f" * 64),
            ),
            dataclasses.replace(consumed, resource_reference=OTHER_ID),
        )
        for forged in forged_challenges:
            with self.assertRaises(ComputerExecutionFactValidationError):
                build_computer_execution_intent_fact(
                    challenge=forged,
                    authority=authority,
                    binding=intent.binding,
                    policy=intent.policy,
                    limits=intent.limits,
                    http_idempotency_request_digest=None,
                    recorded_at=ISSUED_AT,
                )

    def test_parser_rejects_unknown_missing_coerced_uuid_timestamp_and_flags(self) -> None:
        intent, authority, consumed = _intent()
        payload = dict(intent.payload)
        mutations = []
        unknown = dict(payload)
        unknown["request"] = {"executable": "/bin/false"}
        mutations.append(unknown)
        missing = dict(payload)
        del missing["schema_id"]
        mutations.append(missing)
        mutations.extend(
            (
                {**payload, "operation_id": _StringSubclass(OPERATION_ID)},
                {
                    **payload,
                    "operation_id": "ABCDEFAB-CDEF-4ABC-8ABC-ABCDEFABCDEF",
                },
                {**payload, "recorded_at": "2026-07-22T12:00:00+00:00"},
                {**payload, "request_content_persisted": 0},
                {**payload, "response_content_persisted": True},
            )
        )
        for mutation in mutations:
            with (
                self.subTest(mutation=set(mutation) ^ set(payload)),
                self.assertRaises(ComputerExecutionFactValidationError),
            ):
                parse_computer_execution_intent_fact(
                    mutation,
                    challenge=consumed,
                    authority=authority,
                )

        with self.assertRaises(ComputerExecutionFactValidationError):
            parse_computer_execution_intent_fact(
                dict(payload).items(),
                challenge=consumed,
                authority=authority,
            )
        with self.assertRaises(ComputerExecutionFactValidationError):
            revalidate_computer_execution_intent_fact(
                object(),
                challenge=consumed,
                authority=authority,
            )

        wrong_platform_limits = dict(payload)
        wrong_platform_limits["limits"] = _limits(platform_family="windows").payload
        with self.assertRaises(ComputerExecutionFactValidationError):
            parse_computer_execution_intent_fact(
                wrong_platform_limits,
                challenge=consumed,
                authority=authority,
            )

    def test_operation_projection_must_match_intent_exactly(self) -> None:
        intent, authority, consumed = _intent()
        operation = create_intent_computer_execution_operation(
            challenge=consumed,
            authority=authority,
            intent_event_id=INTENT_EVENT_ID,
            http_idempotency_request_digest=intent.http_idempotency_request_digest,
            recorded_at=ISSUED_AT,
        )
        validate_computer_execution_intent_operation(
            intent,
            operation=operation,
            intent_event_id=INTENT_EVENT_ID,
        )
        self.assertIs(operation.state, ComputerExecutionOperationState.INTENT_RECORDED)
        with self.assertRaises(ComputerExecutionFactValidationError):
            validate_computer_execution_intent_operation(
                intent,
                operation=operation,
                intent_event_id=OTHER_ID,
            )

        changed = dict(intent.payload)
        changed["recorded_at"] = TERMINAL_AT
        mismatched = parse_computer_execution_intent_fact(
            changed,
            challenge=consumed,
            authority=authority,
        )
        with self.assertRaises(ComputerExecutionFactValidationError):
            validate_computer_execution_intent_operation(
                mismatched,
                operation=operation,
                intent_event_id=INTENT_EVENT_ID,
            )


class ComputerExecutionTerminalFactTests(unittest.TestCase):
    def test_every_provider_outcome_shape_is_reduced_to_exact_metadata(self) -> None:
        intent, _, _ = _intent()
        cases = (
            ("launch_failed", False, True, True),
            ("completed", True, True, True),
            ("cancelled", False, True, True),
            ("cancelled", True, False, True),
            ("deadline_exceeded", False, True, True),
            ("deadline_exceeded", True, True, False),
            ("output_limit_exceeded", True, False, True),
        )
        for outcome, observed, stdout_complete, stderr_complete in cases:
            with self.subTest(outcome=outcome, observed=observed):
                response = _response(
                    outcome,
                    observed=observed,
                    stdout_complete=stdout_complete,
                    stderr_complete=stderr_complete,
                )
                terminal = build_computer_execution_terminal_fact(
                    intent=intent,
                    intent_event_id=INTENT_EVENT_ID,
                    response=response,
                    recorded_at=TERMINAL_AT,
                )
                self.assertEqual(terminal.provider_outcome, outcome)
                self.assertEqual(terminal.streams_present, observed)
                self.assertEqual(terminal.termination_kind, "exit_code" if observed else None)
                self.assertEqual(terminal.termination_code, 0 if observed else None)
                self.assertEqual(
                    terminal.stdout_retained_byte_count,
                    len(b"out-content") if observed else None,
                )
                self.assertEqual(terminal.stdout_complete, stdout_complete if observed else None)
                self.assertEqual(terminal.stderr_complete, stderr_complete if observed else None)
                self.assertEqual(
                    parse_computer_execution_terminal_fact(
                        terminal.payload,
                        intent=intent,
                        intent_event_id=INTENT_EVENT_ID,
                    ),
                    terminal,
                )
                validate_computer_execution_terminal_intent(
                    terminal,
                    intent=intent,
                    intent_event_id=INTENT_EVENT_ID,
                )

    def test_terminal_is_closed_immutable_repr_hidden_and_content_free(self) -> None:
        intent, _, _ = _intent()
        response = _response("completed", observed=True)
        terminal = build_computer_execution_terminal_fact(
            intent=intent,
            intent_event_id=INTENT_EVENT_ID,
            response=response,
            recorded_at=TERMINAL_AT,
        )
        self.assertEqual(terminal.schema_id, COMPUTER_EXECUTION_TERMINAL_FACT_SCHEMA_ID)
        self.assertEqual(repr(terminal), "<Computer execution terminal fact>")
        self.assertFalse(hasattr(terminal, "__dict__"))
        self.assertIs(
            revalidate_computer_execution_terminal_fact(
                terminal,
                intent=intent,
                intent_event_id=INTENT_EVENT_ID,
            ),
            terminal,
        )
        self.assertEqual(
            set(terminal.payload),
            {
                "schema_id",
                "operation_id",
                "intent_event_id",
                "authority_id",
                "authority_digest",
                "binding_digest",
                "policy_digest",
                "limits_digest",
                "provider_outcome",
                "streams_present",
                "termination_kind",
                "termination_code",
                "stdout_retained_byte_count",
                "stdout_complete",
                "stderr_retained_byte_count",
                "stderr_complete",
                "request_content_persisted",
                "response_content_persisted",
                "recorded_at",
            },
        )
        serialized = repr(dict(terminal.payload))
        for forbidden in (
            "content-marker",
            "out-content",
            "err-content",
            "data_base64",
            "executable",
            "arguments",
            "cwd",
            "challenge_token",
            "provider_response",
        ):
            self.assertNotIn(forbidden, serialized)
            self.assertFalse(hasattr(terminal, forbidden))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            terminal.provider_outcome = "cancelled"  # type: ignore[misc]
        with self.assertRaises(TypeError):
            ComputerExecutionTerminalFact()

    def test_posix_signal_observation_is_summarized_without_stream_content(self) -> None:
        intent, _, _ = _intent()
        terminal = build_computer_execution_terminal_fact(
            intent=intent,
            intent_event_id=INTENT_EVENT_ID,
            response=_response(
                "cancelled",
                observed=True,
                termination_kind="signal",
                termination_code=15,
                stdout=b"partial",
                stderr=b"",
                stdout_complete=False,
            ),
            recorded_at=TERMINAL_AT,
        )
        self.assertEqual(terminal.termination_kind, "signal")
        self.assertEqual(terminal.termination_code, 15)
        self.assertEqual(terminal.stdout_retained_byte_count, len(b"partial"))
        self.assertFalse(terminal.stdout_complete)
        self.assertNotIn("partial", repr(dict(terminal.payload)))

    def test_parser_rejects_every_contradictory_nullability_shape(self) -> None:
        intent, _, _ = _intent()
        terminal = build_computer_execution_terminal_fact(
            intent=intent,
            intent_event_id=INTENT_EVENT_ID,
            response=_response("completed", observed=True),
            recorded_at=TERMINAL_AT,
        )
        payload = dict(terminal.payload)
        mutations = []
        unknown = dict(payload)
        unknown["stdout"] = "forbidden"
        mutations.append(unknown)
        missing = dict(payload)
        del missing["streams_present"]
        mutations.append(missing)
        mutations.extend(
            (
                {
                    **payload,
                    "schema_id": _StringSubclass(COMPUTER_EXECUTION_TERMINAL_FACT_SCHEMA_ID),
                },
                {**payload, "operation_id": _StringSubclass(OPERATION_ID)},
                {
                    **payload,
                    "intent_event_id": "ABCDEFAB-CDEF-4ABC-8ABC-ABCDEFABCDEF",
                },
                {**payload, "streams_present": 1},
                {**payload, "termination_kind": None},
                {**payload, "termination_kind": []},
                {**payload, "termination_kind": {}},
                {**payload, "termination_code": None},
                {**payload, "termination_code": True},
                {**payload, "stdout_retained_byte_count": None},
                {**payload, "stdout_complete": None},
                {**payload, "stderr_retained_byte_count": None},
                {**payload, "stderr_complete": None},
                {**payload, "request_content_persisted": True},
                {**payload, "recorded_at": "2026-07-22T12:00:01.000Z"},
                {**payload, "provider_outcome": "unknown"},
                {**payload, "provider_outcome": _StringSubclass("completed")},
                {**payload, "binding_digest": _StringSubclass(payload["binding_digest"])},
                {**payload, "policy_digest": "sha256:ABC"},
                {
                    **payload,
                    "provider_outcome": "launch_failed",
                },
                {
                    **payload,
                    "provider_outcome": "completed",
                    "stdout_complete": False,
                },
                {
                    **payload,
                    "provider_outcome": "output_limit_exceeded",
                    "stdout_complete": True,
                    "stderr_complete": True,
                },
                {
                    **payload,
                    "termination_kind": "signal",
                    "termination_code": 128,
                },
                {
                    **payload,
                    "streams_present": False,
                },
            )
        )
        for mutation in mutations:
            with self.assertRaises(ComputerExecutionFactValidationError):
                parse_computer_execution_terminal_fact(
                    mutation,
                    intent=intent,
                    intent_event_id=INTENT_EVENT_ID,
                )

        streamless = build_computer_execution_terminal_fact(
            intent=intent,
            intent_event_id=INTENT_EVENT_ID,
            response=_response("launch_failed", observed=False),
            recorded_at=TERMINAL_AT,
        )
        forbidden_streamless_values = {
            "termination_kind": "exit_code",
            "termination_code": 0,
            "stdout_retained_byte_count": 0,
            "stdout_complete": True,
            "stderr_retained_byte_count": 0,
            "stderr_complete": True,
        }
        for field_name, field_value in forbidden_streamless_values.items():
            bad_streamless = dict(streamless.payload)
            bad_streamless[field_name] = field_value
            with (
                self.subTest(streamless_field=field_name),
                self.assertRaises(ComputerExecutionFactValidationError),
            ):
                parse_computer_execution_terminal_fact(
                    bad_streamless,
                    intent=intent,
                    intent_event_id=INTENT_EVENT_ID,
                )
        output_limit_streamless = dict(streamless.payload)
        output_limit_streamless["provider_outcome"] = "output_limit_exceeded"
        with self.assertRaises(ComputerExecutionFactValidationError):
            parse_computer_execution_terminal_fact(
                output_limit_streamless,
                intent=intent,
                intent_event_id=INTENT_EVENT_ID,
            )

    def test_contextual_parser_enforces_posix_and_windows_termination_boundaries(self) -> None:
        posix_intent, _, _ = _intent()
        posix_terminal = build_computer_execution_terminal_fact(
            intent=posix_intent,
            intent_event_id=INTENT_EVENT_ID,
            response=_response(
                "completed",
                observed=True,
                termination_code=255,
            ),
            recorded_at=TERMINAL_AT,
        )
        self.assertEqual(
            parse_computer_execution_terminal_fact(
                posix_terminal.payload,
                intent=posix_intent,
                intent_event_id=INTENT_EVENT_ID,
            ),
            posix_terminal,
        )
        exit_256 = dict(posix_terminal.payload)
        exit_256["termination_code"] = 256
        with self.assertRaises(ComputerExecutionFactValidationError):
            parse_computer_execution_terminal_fact(
                exit_256,
                intent=posix_intent,
                intent_event_id=INTENT_EVENT_ID,
            )

        signal_127 = dict(posix_terminal.payload)
        signal_127["termination_kind"] = "signal"
        signal_127["termination_code"] = 127
        parse_computer_execution_terminal_fact(
            signal_127,
            intent=posix_intent,
            intent_event_id=INTENT_EVENT_ID,
        )
        signal_128 = dict(signal_127)
        signal_128["termination_code"] = 128
        with self.assertRaises(ComputerExecutionFactValidationError):
            parse_computer_execution_terminal_fact(
                signal_128,
                intent=posix_intent,
                intent_event_id=INTENT_EVENT_ID,
            )

        windows_intent, _, _ = _intent(platform_family="windows")
        windows_terminal = build_computer_execution_terminal_fact(
            intent=windows_intent,
            intent_event_id=INTENT_EVENT_ID,
            response=_response(
                "completed",
                contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID),
                observed=True,
                termination_code=4_294_967_295,
            ),
            recorded_at=TERMINAL_AT,
        )
        parse_computer_execution_terminal_fact(
            windows_terminal.payload,
            intent=windows_intent,
            intent_event_id=INTENT_EVENT_ID,
        )
        windows_signal = dict(windows_terminal.payload)
        windows_signal["termination_kind"] = "signal"
        windows_signal["termination_code"] = 1
        with self.assertRaises(ComputerExecutionFactValidationError):
            parse_computer_execution_terminal_fact(
                windows_signal,
                intent=windows_intent,
                intent_event_id=INTENT_EVENT_ID,
            )
        windows_overflow = dict(windows_terminal.payload)
        windows_overflow["termination_code"] = 4_294_967_296
        with self.assertRaises(ComputerExecutionFactValidationError):
            parse_computer_execution_terminal_fact(
                windows_overflow,
                intent=windows_intent,
                intent_event_id=INTENT_EVENT_ID,
            )

    def test_response_contract_effective_limits_and_fact_timestamps_are_enforced(self) -> None:
        intent, _, _ = _intent(stdout_bytes=1, stderr_bytes=1)
        with self.assertRaises(ComputerExecutionFactValidationError):
            build_computer_execution_terminal_fact(
                intent=intent,
                intent_event_id=INTENT_EVENT_ID,
                response=_response("completed", observed=True, stdout=b"ab", stderr=b""),
                recorded_at=TERMINAL_AT,
            )
        with self.assertRaises(ComputerExecutionFactValidationError):
            build_computer_execution_terminal_fact(
                intent=intent,
                intent_event_id=INTENT_EVENT_ID,
                response=_response("completed", observed=True, stdout=b"", stderr=b"ab"),
                recorded_at=TERMINAL_AT,
            )
        with self.assertRaises(ComputerExecutionFactValidationError):
            build_computer_execution_terminal_fact(
                intent=intent,
                intent_event_id=INTENT_EVENT_ID,
                response=_response("completed", observed=True, stdout=b"", stderr=b""),
                recorded_at="2026-07-21T23:59:59Z",
            )
        with self.assertRaises(ComputerExecutionFactValidationError):
            build_computer_execution_terminal_fact(
                intent=intent,
                intent_event_id="not-a-uuid",
                response=_response("completed", observed=True, stdout=b"", stderr=b""),
                recorded_at=TERMINAL_AT,
            )

    def test_contract_specific_termination_and_response_binding_are_enforced(self) -> None:
        windows_intent, _, _ = _intent(platform_family="windows")
        with self.assertRaises(ComputerExecutionFactValidationError):
            build_computer_execution_terminal_fact(
                intent=windows_intent,
                intent_event_id=INTENT_EVENT_ID,
                response=_response("completed", observed=True),
                recorded_at=TERMINAL_AT,
            )

        response = _response(
            "completed",
            contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
            observed=True,
            termination_code=4_294_967_295,
        )
        terminal = build_computer_execution_terminal_fact(
            intent=windows_intent,
            intent_event_id=INTENT_EVENT_ID,
            response=response,
            recorded_at=TERMINAL_AT,
        )
        self.assertEqual(terminal.termination_code, 4_294_967_295)

        forged = dict(terminal.payload)
        forged["termination_kind"] = "signal"
        forged["termination_code"] = 1
        with self.assertRaises(ComputerExecutionFactValidationError):
            parse_computer_execution_terminal_fact(
                forged,
                intent=windows_intent,
                intent_event_id=INTENT_EVENT_ID,
            )

        mismatched_digest = dict(terminal.payload)
        mismatched_digest["binding_digest"] = "sha256:" + ("f" * 64)
        with self.assertRaises(ComputerExecutionFactValidationError):
            parse_computer_execution_terminal_fact(
                mismatched_digest,
                intent=windows_intent,
                intent_event_id=INTENT_EVENT_ID,
            )

    def test_terminal_projection_must_match_fact_exactly(self) -> None:
        intent, authority, consumed = _intent()
        operation = create_intent_computer_execution_operation(
            challenge=consumed,
            authority=authority,
            intent_event_id=INTENT_EVENT_ID,
            http_idempotency_request_digest=None,
            recorded_at=ISSUED_AT,
        )
        terminal = build_computer_execution_terminal_fact(
            intent=intent,
            intent_event_id=INTENT_EVENT_ID,
            response=_response("completed", observed=True),
            recorded_at=TERMINAL_AT,
        )
        operation = terminalize_computer_execution_operation(
            operation,
            terminal_event_id=TERMINAL_EVENT_ID,
            provider_outcome=terminal.provider_outcome,
            recorded_at=TERMINAL_AT,
        )
        validate_computer_execution_terminal_operation(
            terminal,
            intent=intent,
            intent_event_id=INTENT_EVENT_ID,
            operation=operation,
            terminal_event_id=TERMINAL_EVENT_ID,
        )
        with self.assertRaises(ComputerExecutionFactValidationError):
            validate_computer_execution_terminal_operation(
                terminal,
                intent=intent,
                intent_event_id=INTENT_EVENT_ID,
                operation=operation,
                terminal_event_id=OTHER_ID,
            )


class ComputerExecutionFactContentExclusionTests(unittest.TestCase):
    def test_intent_and_terminal_expose_only_metadata_not_request_response_or_token(self) -> None:
        intent, _, _ = _intent()
        terminal = build_computer_execution_terminal_fact(
            intent=intent,
            intent_event_id=INTENT_EVENT_ID,
            response=_response("completed", observed=True),
            recorded_at=TERMINAL_AT,
        )
        for fact in (intent, terminal):
            tree = repr(dict(fact.payload))
            for forbidden in (
                "content-marker",
                "out-content",
                "err-content",
                "data_base64",
                "challenge_token",
                "provider_response",
                "callable",
                "source_path",
                "environment",
                "pid",
            ):
                self.assertNotIn(forbidden, tree)
            for attribute in (
                "request",
                "response",
                "stdout",
                "stderr",
                "token",
                "provider_response",
                "callable",
            ):
                self.assertFalse(hasattr(fact, attribute))


if __name__ == "__main__":
    unittest.main()
