from __future__ import annotations

import unittest
from types import MappingProxyType

from branespace.app.services.construction_flows.exact_subjects import (
    CONSTRUCTION_EXACT_SUBJECT_REQUEST_SCHEMA_ID,
    CONSTRUCTION_EXACT_SUBJECT_RESULT_SCHEMA_ID,
    CONSTRUCTION_SUBJECT_ENVELOPE_SCHEMA_ID,
    MAX_CONSTRUCTION_EXACT_SUBJECT_ARRAY_ITEMS,
    MAX_CONSTRUCTION_EXACT_SUBJECT_COMMAND_BYTES,
    MAX_CONSTRUCTION_EXACT_SUBJECT_ENVELOPE_BYTES,
    MAX_CONSTRUCTION_EXACT_SUBJECT_RESULT_BYTES,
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
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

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
    def test_candidate_is_noncanonical_and_deeply_frozen(self) -> None:
        original = {"record": {"values": [1]}}

        candidate = _candidate(original)
        original["record"]["values"].append(2)  # type: ignore[index, union-attr]

        self.assertFalse(hasattr(candidate, "canonical_bytes"))
        self.assertIs(type(candidate.payload), type(MappingProxyType({})))
        record = candidate.payload["record"]
        self.assertIs(type(record), type(MappingProxyType({})))
        self.assertEqual(record["values"], FrozenJsonArray(iter((1,))))
        with self.assertRaises(TypeError):
            candidate.payload["new"] = True  # type: ignore[index]

    def test_candidate_admits_noncanonical_integer_until_codec_phase(self) -> None:
        candidate = _candidate({"value": 2**100})

        self.assertEqual(candidate.payload["value"], 2**100)
        with self.assertRaises(ExactConstructionSubjectValidationError):
            ExactConstructionSubjectEnvelope(
                subject_contract=candidate.subject_contract,
                contract_schema_id=candidate.contract_schema_id,
                payload=candidate.payload,
            )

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

    def test_request_accepts_zero_through_thirty_two_stages_only(self) -> None:
        ExactConstructionSubjectRequest(subject=_candidate(), operator_provider_ids=())
        ExactConstructionSubjectRequest(
            subject=_candidate(),
            operator_provider_ids=tuple(f"com.example.operator.p{index}" for index in range(32)),
        )
        with self.assertRaises(ExactConstructionSubjectValidationError):
            ExactConstructionSubjectRequest(
                subject=_candidate(),
                operator_provider_ids=tuple(
                    f"com.example.operator.p{index}" for index in range(33)
                ),
            )

    def test_envelope_has_one_exact_canonical_json_vector(self) -> None:
        envelope = ExactConstructionSubjectEnvelope(
            subject_contract=_identity(),
            contract_schema_id=_REQUEST_SCHEMA_ID,
            payload={"z": "é", "a": 1},
        )

        expected = (
            b'{"contract_schema_id":"construction.transform.request.record.v1",'
            b'"payload":{"a":1,"z":"\xc3\xa9"},'
            b'"schema_id":"construction.subject_envelope.v1","schema_version":1,'
            b'"subject_contract":{"contract_digest":"sha256:'
            + b"0"
            * 64
            + b'","contract_id":"construction.transform.record.v1",'
            b'"steward_plugin_id":"com.example.steward"}}'
        )
        self.assertEqual(envelope.schema_id, CONSTRUCTION_SUBJECT_ENVELOPE_SCHEMA_ID)
        self.assertEqual(envelope.canonical_bytes, expected)
        reordered = ExactConstructionSubjectEnvelope(
            subject_contract=_identity(),
            contract_schema_id=_REQUEST_SCHEMA_ID,
            payload={"a": 1, "z": "é"},
        )
        self.assertEqual(reordered.canonical_bytes, envelope.canonical_bytes)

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

    def test_released_result_has_distinct_fixed_wrapper_budget(self) -> None:
        empty_envelope = ExactConstructionSubjectEnvelope(
            subject_contract=_identity(),
            contract_schema_id=_RESPONSE_SCHEMA_ID,
            payload={"text": ""},
        )
        boundary_length = MAX_CONSTRUCTION_EXACT_SUBJECT_ENVELOPE_BYTES - len(
            empty_envelope.canonical_bytes
        )
        maximal_envelope = ExactConstructionSubjectEnvelope(
            subject_contract=_identity(),
            contract_schema_id=_RESPONSE_SCHEMA_ID,
            payload={"text": "x" * boundary_length},
        )
        result = ExactConstructionSubjectResult.released(maximal_envelope)

        self.assertEqual(
            len(maximal_envelope.canonical_bytes),
            MAX_CONSTRUCTION_EXACT_SUBJECT_ENVELOPE_BYTES,
        )
        self.assertEqual(
            MAX_CONSTRUCTION_EXACT_SUBJECT_ENVELOPE_BYTES,
            MAX_CONSTRUCTION_EXACT_SUBJECT_COMMAND_BYTES + 256,
        )
        self.assertEqual(
            MAX_CONSTRUCTION_EXACT_SUBJECT_RESULT_BYTES,
            MAX_CONSTRUCTION_EXACT_SUBJECT_ENVELOPE_BYTES + 256,
        )
        self.assertLessEqual(
            len(result.canonical_bytes),
            MAX_CONSTRUCTION_EXACT_SUBJECT_RESULT_BYTES,
        )
        self.assertLessEqual(
            len(result.canonical_bytes) - len(maximal_envelope.canonical_bytes),
            256,
        )
        with self.assertRaises(ExactConstructionSubjectValidationError):
            ExactConstructionSubjectEnvelope(
                subject_contract=_identity(),
                contract_schema_id=_RESPONSE_SCHEMA_ID,
                payload={"text": "x" * (boundary_length + 1)},
            )


if __name__ == "__main__":
    unittest.main()
