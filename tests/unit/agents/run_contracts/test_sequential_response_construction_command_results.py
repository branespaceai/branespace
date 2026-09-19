from __future__ import annotations

import unittest
from dataclasses import replace
from typing import Any
from unittest.mock import patch

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION,
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_COMMAND_RESULT_BYTES,
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResult,
    AgentRunSequentialResponseConstructionCommandResultState,
    canonical_agent_run_sequential_response_construction_command_result_bytes,
    parse_agent_run_sequential_response_construction_command_result,
    revalidate_agent_run_sequential_response_construction_command_result,
    serialize_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandDuplicateState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    CANCELLATION_REASONS,
    FAILURE_REASONS,
    AgentRunSequentialContractValidationError,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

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
        "disclosure_disposition",
        "disclosure",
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
_TERMINAL_STATES = frozenset(
    {
        "duplicate_completed",
        "cancelled",
        "failed",
        "succeeded",
        "disclosure_withheld",
        "disclosure_failed",
    }
)
_NOT_REPLAYED = frozenset(
    {
        "duplicate_in_progress",
        "duplicate_completed",
        "duplicate_failed",
        "already_running",
        "already_terminal",
    }
)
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
    "already_terminal": "already_terminal",
    "cancelled": "operator_cancelled",
    "failed": "worker_failed",
    "outcome_unknown": "outcome_unknown",
    "succeeded": None,
    "disclosure_withheld": "disclosure_withheld",
    "disclosure_failed": "disclosure_failed",
}
_DUPLICATES = {
    "duplicate_in_progress": "in_progress",
    "duplicate_completed": "completed",
    "duplicate_failed": "failed",
}


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _disclosure(*, text: str = "released") -> dict[str, Any]:
    return {
        "schema_id": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
        "schema_version": 1,
        "blocks": [{"type": "text", "text": text}],
    }


def _payload(
    state: str,
    *,
    lifecycle_present: bool | None = None,
    lane: str | None = None,
    construction_outcome_unknown: bool = False,
) -> dict[str, Any]:
    if lifecycle_present is None:
        lifecycle_present = state not in _LIFECYCLE_FALSE | _LIFECYCLE_EITHER
    if lifecycle_present:
        challenge_id, invocation_id, job_id, run_id, delegation_id = (
            _id(1),
            _id(2),
            _id(3),
            _id(4),
            _id(5),
        )
        if lane is None:
            lane = "not_recorded" if state == "already_running" else "succeeded"
    else:
        pair_present = state in _START_PRE_LIFECYCLE_PAIR
        challenge_id = _id(1) if pair_present else None
        invocation_id = _id(2) if pair_present else None
        job_id = run_id = delegation_id = None
        lane = None

    if state == "succeeded":
        disposition = "released"
        disclosure = _disclosure()
    elif state == "disclosure_withheld":
        disposition, disclosure = "withheld", None
    elif state == "disclosure_failed":
        disposition, disclosure = "failed", None
    elif state == "outcome_unknown" and construction_outcome_unknown:
        disposition, disclosure = "outcome_unknown", None
    elif state in _NOT_REPLAYED:
        disposition, disclosure = "not_replayed", None
    else:
        disposition, disclosure = "not_applicable", None

    return {
        "schema_id": (AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID),
        "schema_version": (
            AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_VERSION
        ),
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
        "disclosure_disposition": disposition,
        "disclosure": disclosure,
        "observation_lane_state": lane,
    }


class SequentialResponseConstructionCommandResultTests(unittest.TestCase):
    def test_every_closed_v2_state_round_trips_without_a_response_field(self) -> None:
        for state in AgentRunSequentialResponseConstructionCommandResultState:
            with self.subTest(state=state.value):
                payload = _payload(state.value)
                result = parse_agent_run_sequential_response_construction_command_result(payload)
                self.assertIs(result.state, state)
                self.assertEqual(set(result.to_payload()), _COMMAND_FIELDS)
                self.assertNotIn("response", result.to_payload())
                self.assertEqual(
                    serialize_agent_run_sequential_response_construction_command_result(result),
                    payload,
                )
                self.assertEqual(
                    canonical_agent_run_sequential_response_construction_command_result_bytes(
                        result
                    ),
                    canonical_json_bytes(payload),
                )
                self.assertIs(
                    revalidate_agent_run_sequential_response_construction_command_result(result),
                    result,
                )

    def test_disclosure_disposition_matrix_and_nullability_are_exact(self) -> None:
        expected = {
            "succeeded": "released",
            "disclosure_withheld": "withheld",
            "disclosure_failed": "failed",
            "duplicate_in_progress": "not_replayed",
            "duplicate_completed": "not_replayed",
            "duplicate_failed": "not_replayed",
            "already_running": "not_replayed",
            "already_terminal": "not_replayed",
            "cancelled": "not_applicable",
            "failed": "not_applicable",
        }
        for state, disposition in expected.items():
            with self.subTest(state=state):
                result = parse_agent_run_sequential_response_construction_command_result(
                    _payload(state)
                )
                self.assertEqual(result.disclosure_disposition.value, disposition)
                self.assertEqual(result.disclosure is not None, disposition == "released")

                invalid = _payload(state)
                invalid["disclosure_disposition"] = (
                    "not_applicable" if disposition != "not_applicable" else "withheld"
                )
                with self.assertRaises(AgentRunSequentialContractValidationError):
                    parse_agent_run_sequential_response_construction_command_result(invalid)

        missing = _payload("succeeded")
        missing["disclosure"] = None
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_response_construction_command_result(missing)

        replayed = _payload("duplicate_completed")
        replayed["disclosure"] = _disclosure()
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_response_construction_command_result(replayed)

        empty = _payload("succeeded")
        empty["disclosure"] = {
            "schema_id": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
            "schema_version": 1,
            "blocks": [],
        }
        result = parse_agent_run_sequential_response_construction_command_result(empty)
        assert result.disclosure is not None
        self.assertEqual(tuple(result.disclosure.payload["blocks"]), ())

    def test_outcome_unknown_distinguishes_preconstruction_and_custody_branches(self) -> None:
        preconstruction = parse_agent_run_sequential_response_construction_command_result(
            _payload("outcome_unknown")
        )
        self.assertFalse(preconstruction.lifecycle_present)
        self.assertIs(
            preconstruction.disclosure_disposition,
            AgentRunSequentialDisclosureDisposition.NOT_APPLICABLE,
        )

        in_custody = parse_agent_run_sequential_response_construction_command_result(
            _payload(
                "outcome_unknown",
                lifecycle_present=True,
                construction_outcome_unknown=True,
            )
        )
        self.assertTrue(in_custody.lifecycle_present)
        self.assertIs(
            in_custody.disclosure_disposition,
            AgentRunSequentialDisclosureDisposition.OUTCOME_UNKNOWN,
        )
        self.assertIsNone(in_custody.disclosure)

        invalid = _payload(
            "outcome_unknown",
            construction_outcome_unknown=True,
        )
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_response_construction_command_result(invalid)

    def test_lifecycle_identity_and_quarantine_correlations_remain_exact(self) -> None:
        for state in _LIFECYCLE_EITHER:
            for lifecycle_present in (False, True):
                with self.subTest(state=state, lifecycle_present=lifecycle_present):
                    result = parse_agent_run_sequential_response_construction_command_result(
                        _payload(state, lifecycle_present=lifecycle_present)
                    )
                    self.assertIs(result.lifecycle_present, lifecycle_present)
                    pair_present = lifecycle_present or state == "duplicate_in_progress"
                    self.assertEqual(result.challenge_id is not None, pair_present)

        for state in AgentRunSequentialResponseConstructionCommandResultState:
            if state.value in _LIFECYCLE_EITHER:
                continue
            invalid = _payload(state.value)
            invalid["lifecycle_present"] = not invalid["lifecycle_present"]
            with (
                self.subTest(fixed_lifecycle=state.value),
                self.assertRaises(AgentRunSequentialContractValidationError),
            ):
                parse_agent_run_sequential_response_construction_command_result(invalid)

        missing_pair = _payload("challenge_required")
        missing_pair["invocation_id"] = None
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_response_construction_command_result(missing_pair)

        stray_identity = _payload("duplicate_failed")
        stray_identity["job_id"] = _id(3)
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_response_construction_command_result(stray_identity)

        for state in AgentRunSequentialResponseConstructionCommandResultState:
            if state.value in _LIFECYCLE_FALSE:
                payload = _payload(state.value)
                payload["resource_quarantined"] = True
                with (
                    self.subTest(pre_lifecycle_quarantine=state.value),
                    self.assertRaises(AgentRunSequentialContractValidationError),
                ):
                    parse_agent_run_sequential_response_construction_command_result(payload)
                continue
            payload = _payload(state.value, lifecycle_present=True)
            payload["resource_quarantined"] = True
            with self.subTest(quarantined_lifecycle=state.value):
                result = parse_agent_run_sequential_response_construction_command_result(payload)
                self.assertTrue(result.resource_quarantined)

        lifecycle_absent = _payload("unavailable")
        lifecycle_absent["resource_quarantined"] = True
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_response_construction_command_result(lifecycle_absent)

    def test_duplicate_rows_are_metadata_only_and_keep_v1_lifecycle_shapes(self) -> None:
        completed = parse_agent_run_sequential_response_construction_command_result(
            _payload("duplicate_completed")
        )
        self.assertTrue(completed.lifecycle_present)
        self.assertIs(
            completed.duplicate_state,
            AgentRunSequentialCommandDuplicateState.COMPLETED,
        )
        self.assertIsNone(completed.disclosure)

        failed = parse_agent_run_sequential_response_construction_command_result(
            _payload("duplicate_failed")
        )
        self.assertFalse(failed.lifecycle_present)
        self.assertIsNone(failed.challenge_id)
        self.assertIsNone(failed.invocation_id)
        self.assertIsNone(failed.observation_lane_state)

        in_progress = parse_agent_run_sequential_response_construction_command_result(
            _payload("duplicate_in_progress")
        )
        self.assertFalse(in_progress.lifecycle_present)
        self.assertIsNotNone(in_progress.challenge_id)
        self.assertIsNotNone(in_progress.invocation_id)

        wrong = _payload("duplicate_completed")
        wrong["duplicate_state"] = "failed"
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_response_construction_command_result(wrong)

    def test_observation_lanes_prove_terminal_disclosure_outcomes(self) -> None:
        terminal_lanes = ("disabled", "succeeded", "failed", "outcome_unknown")
        for state in _TERMINAL_STATES:
            for lane in terminal_lanes:
                with self.subTest(state=state, lane=lane):
                    parse_agent_run_sequential_response_construction_command_result(
                        _payload(state, lane=lane)
                    )
            for lane in ("in_progress", "not_recorded"):
                with (
                    self.subTest(state=state, invalid_lane=lane),
                    self.assertRaises(AgentRunSequentialContractValidationError),
                ):
                    parse_agent_run_sequential_response_construction_command_result(
                        _payload(state, lane=lane)
                    )

        for lane in terminal_lanes:
            with self.subTest(construction_unknown_lane=lane):
                parse_agent_run_sequential_response_construction_command_result(
                    _payload(
                        "outcome_unknown",
                        lifecycle_present=True,
                        lane=lane,
                        construction_outcome_unknown=True,
                    )
                )
        for lane in ("in_progress", "not_recorded"):
            with (
                self.subTest(construction_unknown_invalid_lane=lane),
                self.assertRaises(AgentRunSequentialContractValidationError),
            ):
                parse_agent_run_sequential_response_construction_command_result(
                    _payload(
                        "outcome_unknown",
                        lifecycle_present=True,
                        lane=lane,
                        construction_outcome_unknown=True,
                    )
                )

        parse_agent_run_sequential_response_construction_command_result(
            _payload("outcome_unknown", lifecycle_present=True, lane="in_progress")
        )
        for lane in ("disabled", "not_recorded"):
            parse_agent_run_sequential_response_construction_command_result(
                _payload("already_running", lane=lane)
            )
        invalid_running = _payload("already_running", lane="succeeded")
        with self.assertRaises(AgentRunSequentialContractValidationError):
            parse_agent_run_sequential_response_construction_command_result(invalid_running)

    def test_reason_codes_are_closed_and_content_free(self) -> None:
        for reason in FAILURE_REASONS:
            payload = _payload("failed")
            payload["reason_code"] = reason
            with self.subTest(failure_reason=reason):
                parse_agent_run_sequential_response_construction_command_result(payload)
        for reason in CANCELLATION_REASONS:
            payload = _payload("cancelled")
            payload["reason_code"] = reason
            with self.subTest(cancellation_reason=reason):
                parse_agent_run_sequential_response_construction_command_result(payload)

        for state, wrong_reason in (
            ("succeeded", "released"),
            ("disclosure_withheld", "provider leaked: secret"),
            ("disclosure_failed", "stdout write raised BrokenPipeError"),
            ("failed", "disclosure_failed"),
            ("cancelled", "worker_failed"),
        ):
            invalid = _payload(state)
            invalid["reason_code"] = wrong_reason
            with (
                self.subTest(state=state, wrong_reason=wrong_reason),
                self.assertRaises(AgentRunSequentialContractValidationError),
            ):
                parse_agent_run_sequential_response_construction_command_result(invalid)

    def test_complete_canonical_result_has_an_exact_four_mibibyte_limit(self) -> None:
        payload = _payload("succeeded")
        module = (
            "branespace.kernel.domain.agents.construction."
            "sequential_response_construction_command_results.canonical_json_bytes"
        )
        with patch(
            module,
            return_value=b"x" * AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_COMMAND_RESULT_BYTES,
        ):
            parse_agent_run_sequential_response_construction_command_result(payload)
        with (
            patch(
                module,
                return_value=b"x"
                * (AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_MAX_COMMAND_RESULT_BYTES + 1),
            ),
            self.assertRaisesRegex(
                AgentRunSequentialContractValidationError,
                "exceeds its byte limit",
            ),
        ):
            parse_agent_run_sequential_response_construction_command_result(payload)

    def test_parser_rejects_v1_cancel_only_unknown_coerced_and_extra_values(self) -> None:
        base = _payload("succeeded")
        malformed: list[dict[str, Any]] = [
            {**base, "schema_id": "agent.run.sequential.command_result.v1"},
            {**base, "schema_version": True},
            {**base, "state": "cancellation_in_progress"},
            {**base, "state": "revision_conflict"},
            {**base, "state": "future_state"},
            {**base, "lifecycle_present": 1},
            {
                **base,
                "challenge_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa".upper(),
            },
            {**base, "disclosure_disposition": "release"},
            {**base, "observation_lane_state": "complete"},
            {**base, "response": {}},
        ]
        missing = dict(base)
        missing.pop("disclosure")
        malformed.append(missing)
        for ordinal, payload in enumerate(malformed):
            with (
                self.subTest(case=ordinal),
                self.assertRaises(AgentRunSequentialContractValidationError),
            ):
                parse_agent_run_sequential_response_construction_command_result(payload)

    def test_unsupported_enum_value_is_absent_from_the_exception_graph(self) -> None:
        canary = "PRIVATE_RESULT_STATE_CANARY"
        payload = _payload("succeeded")
        payload["state"] = canary

        with self.assertRaises(AgentRunSequentialContractValidationError) as raised:
            parse_agent_run_sequential_response_construction_command_result(payload)

        caught = raised.exception
        self.assertIsNone(caught.__cause__)
        self.assertIsNone(caught.__context__)
        traceback = caught.__traceback__
        while traceback is not None:
            self.assertNotIn(canary, repr(traceback.tb_frame.f_locals))
            traceback = traceback.tb_next

    def test_exact_value_object_and_serializers_reject_substitution(self) -> None:
        result = parse_agent_run_sequential_response_construction_command_result(
            _payload("succeeded")
        )
        self.assertEqual(
            repr(result),
            "<AgentRunSequentialResponseConstructionCommandResult redacted>",
        )
        self.assertNotIn("released", repr(result))
        with self.assertRaises(AgentRunSequentialContractValidationError):
            replace(result, state="succeeded")  # type: ignore[arg-type]
        with self.assertRaises(AgentRunSequentialContractValidationError):
            replace(result, disclosure_disposition="released")  # type: ignore[arg-type]

        class _ResultSubclass(AgentRunSequentialResponseConstructionCommandResult):
            pass

        subclass_value = _ResultSubclass(
            result.schema_id,
            result.schema_version,
            result.state,
            result.lifecycle_present,
            result.challenge_id,
            result.invocation_id,
            result.job_id,
            result.run_id,
            result.delegation_id,
            result.reason_code,
            result.duplicate_state,
            result.resource_quarantined,
            result.disclosure_disposition,
            result.disclosure,
            result.observation_lane_state,
        )
        with self.assertRaises(AgentRunSequentialContractValidationError):
            serialize_agent_run_sequential_response_construction_command_result(subclass_value)
        with self.assertRaises(AgentRunSequentialContractValidationError):
            canonical_agent_run_sequential_response_construction_command_result_bytes(
                subclass_value
            )


if __name__ == "__main__":
    unittest.main()
