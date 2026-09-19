from __future__ import annotations

import unittest
from dataclasses import replace
from typing import Any

from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID,
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
    AgentRunSequentialCommandResultState,
    AgentRunSequentialContractValidationError,
    AgentRunSequentialObservationLaneState,
    parse_agent_run_sequential_command_result,
    revalidate_agent_run_sequential_command_result,
    serialize_agent_run_sequential_command_result,
)

_COMMAND_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "state",
        "lifecycle_present",
        "challenge_id",
        "invocation_id",
        "job_id",
        "run_id",
        "delegation_id",
        "reason_code",
        "duplicate_state",
        "resource_quarantined",
        "response",
        "observation_lane_state",
    }
)
_LIFECYCLE_FALSE = frozenset(
    {
        "command_denied",
        "challenge_required",
        "challenge_expired",
        "approval_denied",
        "duplicate_failed",
        "idempotency_conflict",
    }
)
_LIFECYCLE_EITHER = frozenset({"unavailable", "duplicate_in_progress", "outcome_unknown"})
_START_PRE_LIFECYCLE_PAIR = frozenset(
    {
        "challenge_required",
        "challenge_expired",
        "approval_denied",
        "duplicate_in_progress",
    }
)
_MODE_LANE_STATES = frozenset({"already_running", "cancellation_in_progress", "revision_conflict"})
_TERMINAL_LANE_STATES = frozenset({"duplicate_completed", "cancelled", "failed", "succeeded"})
_REASONS = {
    "command_denied": "authority_denied",
    "unavailable": "unavailable",
    "challenge_required": "approval_required",
    "challenge_expired": "challenge_expired",
    "approval_denied": "approval_denied",
    "duplicate_in_progress": "duplicate_in_progress",
    "duplicate_completed": "duplicate_completed",
    "duplicate_failed": "duplicate_failed",
    "idempotency_conflict": "idempotency_conflict",
    "already_running": "already_running",
    "cancellation_in_progress": "cancellation_in_progress",
    "revision_conflict": "delegation_revision_changed",
    "already_terminal": "already_terminal",
    "cancelled": "operator_cancelled",
    "failed": "worker_failed",
    "outcome_unknown": "outcome_unknown",
    "succeeded": None,
}
_DUPLICATES = {
    "duplicate_in_progress": "in_progress",
    "duplicate_completed": "completed",
    "duplicate_failed": "failed",
}
_CANCELLATION_STATES = frozenset(
    {
        "command_denied",
        "unavailable",
        "duplicate_in_progress",
        "duplicate_completed",
        "duplicate_failed",
        "idempotency_conflict",
        "cancellation_in_progress",
        "revision_conflict",
        "already_terminal",
        "cancelled",
        "outcome_unknown",
    }
)
_FAILURE_REASONS = frozenset(
    {
        "agent_result_invalid",
        "worker_launch_failed",
        "worker_failed",
        "worker_protocol_invalid",
        "callback_invalid",
        "binding_or_authority_changed",
        "memory_recall_failed",
        "model_inference_failed",
        "computer_admission_invalid",
        "computer_delegation_expired",
        "computer_delegation_exhausted",
        "computer_operation_approval_denied",
        "computer_operation_approval_expired",
        "computer_resource_unavailable",
    }
)
_CANCELLATION_REASONS = frozenset(
    {"operator_cancelled", "outer_authority_revoked", "host_shutdown"}
)


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _response(*, output: str = "complete") -> dict[str, Any]:
    return {
        "schema_id": AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID,
        "schema_version": 1,
        "job_id": _id(3),
        "run_id": _id(4),
        "move_count": 1,
        "final_move_id": _id(6),
        "output": [{"type": "text", "text": output}],
    }


def _payload(
    state: str,
    *,
    namespace: AgentRunSequentialCommandNamespace = AgentRunSequentialCommandNamespace.START,
    lifecycle_present: bool | None = None,
    lane: str | None = None,
) -> dict[str, Any]:
    if lifecycle_present is None:
        lifecycle_present = state not in _LIFECYCLE_FALSE | _LIFECYCLE_EITHER
    if lifecycle_present:
        challenge_id = _id(1) if namespace is AgentRunSequentialCommandNamespace.START else None
        invocation_id, job_id, run_id, delegation_id = (
            _id(2),
            _id(3),
            _id(4),
            _id(5),
        )
        if lane is None:
            lane = "not_recorded" if state in _MODE_LANE_STATES else "succeeded"
    else:
        pair_present = (
            namespace is AgentRunSequentialCommandNamespace.START
            and state in _START_PRE_LIFECYCLE_PAIR
        )
        challenge_id = _id(1) if pair_present else None
        invocation_id = _id(2) if pair_present else None
        job_id = run_id = delegation_id = None
        lane = None
    return {
        "schema_id": AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
        "schema_version": 1,
        "state": state,
        "lifecycle_present": lifecycle_present,
        "challenge_id": challenge_id,
        "invocation_id": invocation_id,
        "job_id": job_id,
        "run_id": run_id,
        "delegation_id": delegation_id,
        "reason_code": _REASONS[state],
        "duplicate_state": _DUPLICATES.get(state),
        "resource_quarantined": False,
        "response": _response() if state == "succeeded" else None,
        "observation_lane_state": lane,
    }


class SequentialCommandResultContractTests(unittest.TestCase):
    def test_every_closed_state_round_trips_its_exact_start_matrix_branch(self) -> None:
        cancellation_only = {
            "cancellation_in_progress",
            "revision_conflict",
        }
        for state in AgentRunSequentialCommandResultState:
            namespace = (
                AgentRunSequentialCommandNamespace.CANCELLATION
                if state.value in cancellation_only
                else AgentRunSequentialCommandNamespace.START
            )
            with self.subTest(state=state.value, namespace=namespace.value):
                payload = _payload(state.value, namespace=namespace)
                result = parse_agent_run_sequential_command_result(
                    payload,
                    command_namespace=namespace,
                )
                self.assertIs(result.state, state)
                self.assertEqual(set(result.to_payload()), _COMMAND_FIELDS)
                self.assertEqual(serialize_agent_run_sequential_command_result(result), payload)
                self.assertIs(revalidate_agent_run_sequential_command_result(result), result)

    def test_every_shared_cancellation_state_has_its_exact_namespace_shape(self) -> None:
        for state in _CANCELLATION_STATES:
            with self.subTest(state=state):
                result = parse_agent_run_sequential_command_result(
                    _payload(
                        state,
                        namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
                    ),
                    command_namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
                )
                self.assertIsNone(result.challenge_id)
                if result.lifecycle_present:
                    self.assertIsNotNone(result.invocation_id)

    def test_variable_lifecycle_states_accept_only_the_two_exact_identity_branches(self) -> None:
        for state in _LIFECYCLE_EITHER:
            for namespace in AgentRunSequentialCommandNamespace:
                for lifecycle_present in (False, True):
                    with self.subTest(
                        state=state,
                        namespace=namespace.value,
                        lifecycle_present=lifecycle_present,
                    ):
                        result = parse_agent_run_sequential_command_result(
                            _payload(
                                state,
                                namespace=namespace,
                                lifecycle_present=lifecycle_present,
                            ),
                            command_namespace=namespace,
                        )
                        self.assertIs(result.lifecycle_present, lifecycle_present)
                        if lifecycle_present:
                            self.assertEqual(
                                all(
                                    item is not None
                                    for item in (
                                        result.invocation_id,
                                        result.job_id,
                                        result.run_id,
                                        result.delegation_id,
                                    )
                                ),
                                True,
                            )
                        else:
                            self.assertIsNone(result.job_id)
                            self.assertIsNone(result.observation_lane_state)

        invalid = _payload("unavailable", lifecycle_present=False)
        invalid["job_id"] = _id(3)
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_command_result(
                invalid,
                command_namespace=AgentRunSequentialCommandNamespace.START,
            )

        for state in AgentRunSequentialCommandResultState:
            if state.value in _LIFECYCLE_EITHER:
                continue
            namespace = (
                AgentRunSequentialCommandNamespace.CANCELLATION
                if state.value in {"cancellation_in_progress", "revision_conflict"}
                else AgentRunSequentialCommandNamespace.START
            )
            payload = _payload(state.value, namespace=namespace)
            payload["lifecycle_present"] = not payload["lifecycle_present"]
            with (
                self.subTest(fixed_lifecycle=state.value),
                self.assertRaises(AgentRunSequentialContractValidationError),
            ):
                parse_agent_run_sequential_command_result(
                    payload,
                    command_namespace=namespace,
                )
        invalid = _payload("unavailable", lifecycle_present=True)
        invalid["delegation_id"] = None
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_command_result(
                invalid,
                command_namespace=AgentRunSequentialCommandNamespace.START,
            )

    def test_namespace_context_enforces_start_and_cancellation_identity_rules(self) -> None:
        for state in ("challenge_required", "challenge_expired", "approval_denied"):
            with self.subTest(state=state):
                payload = _payload(state)
                self.assertIsNotNone(payload["challenge_id"])
                self.assertIsNotNone(payload["invocation_id"])
                invalid = dict(payload)
                invalid["invocation_id"] = None
                with self.assertRaises(AgentRunSequentialContractValidationError):
                    parse_agent_run_sequential_command_result(
                        invalid,
                        command_namespace=AgentRunSequentialCommandNamespace.START,
                    )

        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_command_result(
                _payload("succeeded"),
                command_namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
            )
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_command_result(
                _payload(
                    "revision_conflict",
                    namespace=AgentRunSequentialCommandNamespace.CANCELLATION,
                ),
                command_namespace=AgentRunSequentialCommandNamespace.START,
            )
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_command_result(
                _payload("unavailable"),
                command_namespace="start",  # type: ignore[arg-type]
            )

    def test_reason_and_duplicate_discriminants_are_exact(self) -> None:
        for reason in _FAILURE_REASONS:
            with self.subTest(failure_reason=reason):
                payload = _payload("failed")
                payload["reason_code"] = reason
                parse_agent_run_sequential_command_result(
                    payload,
                    command_namespace=AgentRunSequentialCommandNamespace.START,
                )
        for reason in _CANCELLATION_REASONS:
            with self.subTest(cancellation_reason=reason):
                payload = _payload("cancelled")
                payload["reason_code"] = reason
                parse_agent_run_sequential_command_result(
                    payload,
                    command_namespace=AgentRunSequentialCommandNamespace.START,
                )
        for state, wrong_reason in (
            ("failed", "operator_cancelled"),
            ("cancelled", "worker_failed"),
            ("succeeded", "succeeded"),
            ("revision_conflict", "revision_conflict"),
        ):
            with self.subTest(state=state, wrong_reason=wrong_reason):
                namespace = (
                    AgentRunSequentialCommandNamespace.CANCELLATION
                    if state == "revision_conflict"
                    else AgentRunSequentialCommandNamespace.START
                )
                payload = _payload(state, namespace=namespace)
                payload["reason_code"] = wrong_reason
                with self.assertRaises(AgentRunSequentialContractValidationError):
                    parse_agent_run_sequential_command_result(
                        payload,
                        command_namespace=namespace,
                    )

        for state in AgentRunSequentialCommandResultState:
            namespace = (
                AgentRunSequentialCommandNamespace.CANCELLATION
                if state.value in {"cancellation_in_progress", "revision_conflict"}
                else AgentRunSequentialCommandNamespace.START
            )
            payload = _payload(state.value, namespace=namespace)
            payload["duplicate_state"] = None if state.value.startswith("duplicate_") else "failed"
            with (
                self.subTest(duplicate_state=state.value),
                self.assertRaises(AgentRunSequentialContractValidationError),
            ):
                parse_agent_run_sequential_command_result(
                    payload,
                    command_namespace=namespace,
                )

    def test_quarantine_is_snapshot_driven_for_every_lifecycle_present_state(self) -> None:
        for state in AgentRunSequentialCommandResultState:
            if state.value in _LIFECYCLE_FALSE:
                payload = _payload(state.value)
                payload["resource_quarantined"] = True
                with (
                    self.subTest(pre_lifecycle=state.value),
                    self.assertRaises(AgentRunSequentialContractValidationError),
                ):
                    parse_agent_run_sequential_command_result(
                        payload,
                        command_namespace=AgentRunSequentialCommandNamespace.START,
                    )
                continue
            namespace = (
                AgentRunSequentialCommandNamespace.CANCELLATION
                if state.value in {"cancellation_in_progress", "revision_conflict"}
                else AgentRunSequentialCommandNamespace.START
            )
            payload = _payload(
                state.value,
                namespace=namespace,
                lifecycle_present=True,
            )
            payload["resource_quarantined"] = True
            with self.subTest(lifecycle=state.value):
                result = parse_agent_run_sequential_command_result(
                    payload,
                    command_namespace=namespace,
                )
                self.assertTrue(result.resource_quarantined)

        for state in _LIFECYCLE_EITHER:
            payload = _payload(state, lifecycle_present=False)
            payload["resource_quarantined"] = True
            with (
                self.subTest(variable_pre_lifecycle=state),
                self.assertRaises(AgentRunSequentialContractValidationError),
            ):
                parse_agent_run_sequential_command_result(
                    payload,
                    command_namespace=AgentRunSequentialCommandNamespace.START,
                )

        invalid = _payload("succeeded")
        invalid["resource_quarantined"] = 1
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_command_result(
                invalid,
                command_namespace=AgentRunSequentialCommandNamespace.START,
            )

    def test_observation_lane_matrix_distinguishes_mode_terminal_and_current_lanes(self) -> None:
        for state in _MODE_LANE_STATES:
            namespace = (
                AgentRunSequentialCommandNamespace.CANCELLATION
                if state != "already_running"
                else AgentRunSequentialCommandNamespace.START
            )
            for lane in ("disabled", "not_recorded"):
                with self.subTest(state=state, mode_lane=lane):
                    parse_agent_run_sequential_command_result(
                        _payload(state, namespace=namespace, lane=lane),
                        command_namespace=namespace,
                    )
            for lane in ("in_progress", "succeeded", "failed", "outcome_unknown"):
                with (
                    self.subTest(state=state, invalid_mode_lane=lane),
                    self.assertRaises(AgentRunSequentialContractValidationError),
                ):
                    parse_agent_run_sequential_command_result(
                        _payload(state, namespace=namespace, lane=lane),
                        command_namespace=namespace,
                    )

        for state in _TERMINAL_LANE_STATES:
            for lane in ("disabled", "succeeded", "failed", "outcome_unknown"):
                with self.subTest(state=state, terminal_lane=lane):
                    parse_agent_run_sequential_command_result(
                        _payload(state, lane=lane),
                        command_namespace=AgentRunSequentialCommandNamespace.START,
                    )
            for lane in ("in_progress", "not_recorded"):
                with (
                    self.subTest(state=state, invalid_terminal_lane=lane),
                    self.assertRaises(AgentRunSequentialContractValidationError),
                ):
                    parse_agent_run_sequential_command_result(
                        _payload(state, lane=lane),
                        command_namespace=AgentRunSequentialCommandNamespace.START,
                    )

        for lane in AgentRunSequentialObservationLaneState:
            with self.subTest(current_terminal_lane=lane.value):
                parse_agent_run_sequential_command_result(
                    _payload("already_terminal", lane=lane.value),
                    command_namespace=AgentRunSequentialCommandNamespace.START,
                )
            for state in _LIFECYCLE_EITHER:
                with self.subTest(current_lane=lane.value, state=state):
                    parse_agent_run_sequential_command_result(
                        _payload(state, lifecycle_present=True, lane=lane.value),
                        command_namespace=AgentRunSequentialCommandNamespace.START,
                    )

        missing = _payload("already_terminal")
        missing["observation_lane_state"] = None
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_command_result(
                missing,
                command_namespace=AgentRunSequentialCommandNamespace.START,
            )
        pre_lifecycle = _payload("unavailable", lifecycle_present=False)
        pre_lifecycle["observation_lane_state"] = "disabled"
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_command_result(
                pre_lifecycle,
                command_namespace=AgentRunSequentialCommandNamespace.START,
            )

    def test_response_is_success_only_exact_correlated_and_redacted_from_repr(self) -> None:
        sentinel = "TRANSIENT_PROVIDER_OUTPUT_MUST_NOT_APPEAR"
        payload = _payload("succeeded")
        payload["response"] = _response(output=sentinel)
        result = parse_agent_run_sequential_command_result(
            payload,
            command_namespace=AgentRunSequentialCommandNamespace.START,
        )
        self.assertNotIn(sentinel, repr(result))
        self.assertEqual(repr(result), "<AgentRunSequentialCommandResult redacted>")

        zero_move = _payload("succeeded")
        zero_move["response"]["move_count"] = 0
        zero_move["response"]["final_move_id"] = None
        parsed_zero = parse_agent_run_sequential_command_result(
            zero_move,
            command_namespace=AgentRunSequentialCommandNamespace.START,
        )
        assert parsed_zero.response is not None
        self.assertEqual(parsed_zero.response.payload["move_count"], 0)

        missing = _payload("succeeded")
        missing["response"] = None
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_command_result(
                missing,
                command_namespace=AgentRunSequentialCommandNamespace.START,
            )
        replay = _payload("failed")
        replay["response"] = _response()
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_command_result(
                replay,
                command_namespace=AgentRunSequentialCommandNamespace.START,
            )
        mismatch = _payload("succeeded")
        mismatch["response"]["job_id"] = _id(99)
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_command_result(
                mismatch,
                command_namespace=AgentRunSequentialCommandNamespace.START,
            )
        malformed = _payload("succeeded")
        malformed["response"]["extra"] = True
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_command_result(
                malformed,
                command_namespace=AgentRunSequentialCommandNamespace.START,
            )
        incoherent_move = _payload("succeeded")
        incoherent_move["response"]["move_count"] = 0
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_command_result(
                incoherent_move,
                command_namespace=AgentRunSequentialCommandNamespace.START,
            )

    def test_parser_rejects_unknown_missing_coerced_uuid_and_unknown_enum_values(self) -> None:
        base = _payload("succeeded")
        malformed: list[dict[str, Any]] = []
        malformed.append({**base, "unknown": True})
        missing = dict(base)
        missing.pop("reason_code")
        malformed.append(missing)
        malformed.extend(
            [
                {**base, "schema_id": "agent.run.sequential.command_result.v2"},
                {**base, "schema_version": True},
                {**base, "state": "future_state"},
                {**base, "lifecycle_present": 1},
                {**base, "challenge_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa".upper()},
                {**base, "job_id": "00000000-0000-0000-0000-000000000000"},
                {**base, "observation_lane_state": "complete"},
            ]
        )
        for ordinal, payload in enumerate(malformed):
            with (
                self.subTest(case=ordinal),
                self.assertRaises(AgentRunSequentialContractValidationError),
            ):
                parse_agent_run_sequential_command_result(
                    payload,
                    command_namespace=AgentRunSequentialCommandNamespace.START,
                )

    def test_exact_value_object_rejects_string_enums_and_serializer_subclasses(self) -> None:
        parsed = parse_agent_run_sequential_command_result(
            _payload("succeeded"),
            command_namespace=AgentRunSequentialCommandNamespace.START,
        )
        with self.assertRaises(AgentRunSequentialContractValidationError):
            replace(parsed, state="succeeded")  # type: ignore[arg-type]
        with self.assertRaises(AgentRunSequentialContractValidationError):
            replace(parsed, observation_lane_state="succeeded")  # type: ignore[arg-type]

        class _ResultSubclass(AgentRunSequentialCommandResult):
            pass

        subclass_value = _ResultSubclass(
            parsed.schema_id,
            parsed.schema_version,
            parsed.state,
            parsed.lifecycle_present,
            parsed.challenge_id,
            parsed.invocation_id,
            parsed.job_id,
            parsed.run_id,
            parsed.delegation_id,
            parsed.reason_code,
            parsed.duplicate_state,
            parsed.resource_quarantined,
            parsed.response,
            parsed.observation_lane_state,
            parsed.command_namespace,
        )
        with self.assertRaises(AgentRunSequentialContractValidationError):
            serialize_agent_run_sequential_command_result(subclass_value)


if __name__ == "__main__":
    unittest.main()
