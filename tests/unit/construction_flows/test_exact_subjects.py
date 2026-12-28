from __future__ import annotations

import unittest

from branespace.app.services.construction_flows.exact_subjects import (
    CONSTRUCTION_EXACT_SUBJECT_REQUEST_SCHEMA_ID,
    CONSTRUCTION_EXACT_SUBJECT_RESULT_SCHEMA_ID,
    MAX_CONSTRUCTION_EXACT_SUBJECT_ARRAY_ITEMS,
    ExactConstructionSubjectCandidate,
    ExactConstructionSubjectDisposition,
    ExactConstructionSubjectEnvelope,
    ExactConstructionSubjectRequest,
    ExactConstructionSubjectResult,
    ExactConstructionSubjectValidationError,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionContractIdentity,
    ConstructionWithholdReason,
    Sha256Digest,
)

_REQUEST_SCHEMA_ID = "construction.transform.request.record.v1"
_RESPONSE_SCHEMA_ID = "construction.transform.response.record.v1"


def _identity() -> ConstructionContractIdentity:
    return ConstructionContractIdentity(
        steward_id="com.example.steward",
        contract_id="construction.transform.record.v1",
        contract_digest=Sha256Digest("sha256:" + "0" * 64),
    )


def _candidate(payload: dict[str, object] | None = None) -> ExactConstructionSubjectCandidate:
    return ExactConstructionSubjectCandidate(
        subject_contract=_identity(),
        contract_schema_id=_REQUEST_SCHEMA_ID,
        payload={} if payload is None else payload,
    )


class ExactConstructionSubjectValueTests(unittest.TestCase):
    def test_candidate_enforces_depth_array_and_integer_work_budgets(self) -> None:
        at_depth: dict[str, object] = {}
        for _ in range(15):
            at_depth = {"nested": at_depth}
        _candidate(at_depth)

        over_depth: dict[str, object] = {}
        for _ in range(16):
            over_depth = {"nested": over_depth}
        with self.assertRaises(ExactConstructionSubjectValidationError):
            _candidate(over_depth)

        _candidate({"items": [None] * MAX_CONSTRUCTION_EXACT_SUBJECT_ARRAY_ITEMS})
        with self.assertRaises(ExactConstructionSubjectValidationError):
            _candidate({"items": [None] * (MAX_CONSTRUCTION_EXACT_SUBJECT_ARRAY_ITEMS + 1)})
        with self.assertRaises(ExactConstructionSubjectValidationError):
            _candidate({"value": 2**4_096})

    def test_request_preserves_repeated_provider_ordinals(self) -> None:
        provider_id = "com.example.operator.redactor"
        request = ExactConstructionSubjectRequest(
            subject=_candidate(),
            operator_provider_ids=(provider_id, provider_id),
        )

        self.assertEqual(request.schema_id, CONSTRUCTION_EXACT_SUBJECT_REQUEST_SCHEMA_ID)
        self.assertEqual(request.operator_provider_ids, (provider_id, provider_id))
        self.assertEqual(
            request.to_payload()["operator_provider_ids"],
            [provider_id, provider_id],
        )

    def test_result_is_closed_and_only_released_contains_subject(self) -> None:
        envelope = ExactConstructionSubjectEnvelope(
            subject_contract=_identity(),
            contract_schema_id=_RESPONSE_SCHEMA_ID,
            payload={},
        )
        released = ExactConstructionSubjectResult.released(envelope)
        withheld = ExactConstructionSubjectResult.withheld(ConstructionWithholdReason.GATE_DENIED)

        self.assertEqual(released.schema_id, CONSTRUCTION_EXACT_SUBJECT_RESULT_SCHEMA_ID)
        self.assertIs(released.disposition, ExactConstructionSubjectDisposition.RELEASED)
        self.assertIs(released.subject, envelope)
        self.assertIsNone(withheld.subject)
        self.assertEqual(
            withheld.to_payload(),
            {
                "schema_id": CONSTRUCTION_EXACT_SUBJECT_RESULT_SCHEMA_ID,
                "schema_version": 1,
                "disposition": "withheld",
                "subject": None,
                "withhold_reason": "gate_denied",
            },
        )
        for result in (
            ExactConstructionSubjectResult.failed(),
            ExactConstructionSubjectResult.outcome_unknown(),
            ExactConstructionSubjectResult.inapplicable(),
        ):
            self.assertIsNone(result.subject)
            self.assertIsNone(result.withhold_reason)
        with self.assertRaises(ExactConstructionSubjectValidationError):
            ExactConstructionSubjectResult(
                ExactConstructionSubjectDisposition.FAILED,
                subject=envelope,
            )
        with self.assertRaises(ExactConstructionSubjectValidationError):
            ExactConstructionSubjectResult(ExactConstructionSubjectDisposition.WITHHELD)


if __name__ == "__main__":
    unittest.main()
