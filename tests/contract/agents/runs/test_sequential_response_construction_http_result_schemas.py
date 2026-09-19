from __future__ import annotations

import unittest
from typing import Any

from pydantic import ValidationError

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_COMMAND_RESULT_SCHEMA_ID,
    AgentRunSequentialResponseConstructionCommandResultState,
    parse_agent_run_sequential_response_construction_command_result,
)
from branespace.surfaces.http.features.agents.agent_runs.sequential.schemas import (
    SequentialRunPublicResponseDisclosureResponse,
    SequentialRunResponseConstructionStartResultHttpMapping,
    SequentialRunResponseConstructionStartResultResponse,
    SequentialRunStartResultResponse,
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
_PRE_LIFECYCLE_PAIR = frozenset(
    {
        "challenge_required",
        "challenge_expired",
        "approval_denied",
        "duplicate_in_progress",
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
_HTTP_STATUS = {
    "command_denied": 422,
    "unavailable": 503,
    "challenge_required": 409,
    "challenge_expired": 410,
    "approval_denied": 403,
    "duplicate_in_progress": 202,
    "duplicate_completed": 200,
    "duplicate_failed": 200,
    "idempotency_conflict": 409,
    "already_running": 409,
    "already_terminal": 409,
    "cancelled": 200,
    "failed": 200,
    "outcome_unknown": 503,
    "succeeded": 200,
    "disclosure_withheld": 503,
}


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _disclosure(*, text: str = "released") -> dict[str, Any]:
    return {
        "schema_id": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID,
        "schema_version": 1,
        "blocks": [{"type": "text", "text": text}],
    }


def _v2_payload(
    state: str,
    *,
    lifecycle_present: bool | None = None,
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
        lane = "not_recorded" if state == "already_running" else "succeeded"
    else:
        pair_present = state in _PRE_LIFECYCLE_PAIR
        challenge_id = _id(1) if pair_present else None
        invocation_id = _id(2) if pair_present else None
        job_id = run_id = delegation_id = None
        lane = None

    if state == "succeeded":
        disposition, disclosure = "released", _disclosure()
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
        "schema_version": 2,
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


def _v1_payload() -> dict[str, Any]:
    return {
        "schema_id": "agent.run.sequential.command_result.v1",
        "schema_version": 1,
        "state": "command_denied",
        "lifecycle_present": False,
        "challenge_id": None,
        "invocation_id": None,
        "job_id": None,
        "run_id": None,
        "delegation_id": None,
        "reason_code": "authority_denied",
        "duplicate_state": None,
        "resource_quarantined": False,
        "response": None,
        "observation_lane_state": None,
    }


class SequentialResponseConstructionHttpResultSchemaTests(unittest.TestCase):
    def test_every_deliverable_v2_state_has_its_exact_legacy_or_new_status(self) -> None:
        self.assertEqual(
            set(_HTTP_STATUS),
            {
                state.value
                for state in AgentRunSequentialResponseConstructionCommandResultState
                if state
                is not AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_FAILED
            },
        )
        for state, expected_status in _HTTP_STATUS.items():
            with self.subTest(state=state):
                domain = parse_agent_run_sequential_response_construction_command_result(
                    _v2_payload(state)
                )
                mapping = SequentialRunResponseConstructionStartResultHttpMapping.from_domain(
                    domain
                )
                self.assertEqual(mapping.status_code, expected_status)
                self.assertEqual(dict(mapping.headers), {"Cache-Control": "no-store"})
                self.assertEqual(
                    mapping.response.model_dump(mode="json", exclude_unset=True),
                    domain.to_payload(),
                )
                self.assertNotIn(
                    "response",
                    SequentialRunResponseConstructionStartResultResponse.model_fields,
                )

    def test_withheld_and_preterminal_unknown_are_content_free_no_store_503(self) -> None:
        for state in ("disclosure_withheld", "outcome_unknown"):
            sentinel = "PRIVATE_CANDIDATE_MUST_NOT_CROSS_HTTP_MAPPING"
            payload = _v2_payload(state)
            domain = parse_agent_run_sequential_response_construction_command_result(payload)
            mapping = SequentialRunResponseConstructionStartResultHttpMapping.from_domain(domain)
            body = mapping.response.model_dump(mode="json", exclude_unset=True)
            with self.subTest(state=state):
                self.assertEqual(mapping.status_code, 503)
                self.assertEqual(mapping.headers["Cache-Control"], "no-store")
                self.assertIsNone(body["disclosure"])
                self.assertNotIn("response", body)
                self.assertNotIn("blocks", body)
                self.assertNotIn(sentinel, repr(mapping))
                with self.assertRaises(TypeError):
                    mapping.headers["Cache-Control"] = "public"  # type: ignore[index]

    def test_construction_custody_unknown_is_also_content_free_no_store_503(self) -> None:
        domain = parse_agent_run_sequential_response_construction_command_result(
            _v2_payload(
                "outcome_unknown",
                lifecycle_present=True,
                construction_outcome_unknown=True,
            )
        )
        mapping = SequentialRunResponseConstructionStartResultHttpMapping.from_domain(domain)
        body = mapping.response.model_dump(mode="json", exclude_unset=True)
        self.assertEqual(mapping.status_code, 503)
        self.assertEqual(dict(mapping.headers), {"Cache-Control": "no-store"})
        self.assertEqual(body["disclosure_disposition"], "outcome_unknown")
        self.assertIsNone(body["disclosure"])

    def test_disclosure_failed_has_no_http_status_or_body_mapping(self) -> None:
        payload = _v2_payload("disclosure_failed")
        domain = parse_agent_run_sequential_response_construction_command_result(payload)
        with self.assertRaisesRegex(ValueError, "no HTTP result mapping"):
            SequentialRunResponseConstructionStartResultResponse.from_domain(domain)
        with self.assertRaisesRegex(ValueError, "no HTTP result mapping"):
            SequentialRunResponseConstructionStartResultHttpMapping.from_domain(domain)
        with self.assertRaises(ValidationError):
            SequentialRunResponseConstructionStartResultResponse.model_validate(payload)

    def test_v1_and_v2_schema_identities_cannot_cross_parse(self) -> None:
        v1 = _v1_payload()
        v2 = _v2_payload("succeeded")
        SequentialRunStartResultResponse.model_validate(v1)
        SequentialRunResponseConstructionStartResultResponse.model_validate(v2)
        with self.assertRaises(ValidationError):
            SequentialRunResponseConstructionStartResultResponse.model_validate(v1)
        with self.assertRaises(ValidationError):
            SequentialRunStartResultResponse.model_validate(v2)

        for invalid_version in (True, 1, 2.0):
            with (
                self.subTest(invalid_version=invalid_version),
                self.assertRaises(ValidationError),
            ):
                SequentialRunResponseConstructionStartResultResponse.model_validate(
                    {**v2, "schema_version": invalid_version}
                )

    def test_v2_http_body_is_exact_and_revalidates_nested_disclosure(self) -> None:
        payload = _v2_payload("succeeded")
        response = SequentialRunResponseConstructionStartResultResponse.model_validate(payload)
        self.assertEqual(
            response.model_dump(mode="json", exclude_unset=True),
            payload,
        )
        self.assertIsInstance(
            response.disclosure,
            SequentialRunPublicResponseDisclosureResponse,
        )
        self.assertEqual(
            set(response.model_dump(mode="json")),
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
            },
        )

        for mutation in (
            {**payload, "response": {"output": "forbidden"}},
            {**payload, "unknown": True},
            {
                **payload,
                "disclosure": {**(payload["disclosure"] or {}), "unknown": True},
            },
            {
                **payload,
                "disclosure": {
                    **(payload["disclosure"] or {}),
                    "blocks": [{"type": "text", "text": ""}],
                },
            },
        ):
            with self.assertRaises(ValidationError):
                SequentialRunResponseConstructionStartResultResponse.model_validate(mutation)

    def test_mapping_metadata_cannot_be_forged_independently_of_the_body(self) -> None:
        domain = parse_agent_run_sequential_response_construction_command_result(
            _v2_payload("succeeded")
        )
        response = SequentialRunResponseConstructionStartResultResponse.from_domain(domain)
        with self.assertRaises(ValueError):
            SequentialRunResponseConstructionStartResultHttpMapping(
                response=response,
                status_code=503,
                headers={"Cache-Control": "no-store"},
            )
        with self.assertRaises(ValueError):
            SequentialRunResponseConstructionStartResultHttpMapping(
                response=response,
                status_code=200,
                headers={"Cache-Control": "public"},
            )


if __name__ == "__main__":
    unittest.main()
