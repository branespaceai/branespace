from __future__ import annotations

import unittest
import uuid

from branespace.kernel.domain.spatial.semantic_record_neighborhood_rank import (
    SpatialSemanticRecordNeighborhoodContractValidationError,
    validate_semantic_record_rank_request_payload,
)
from branespace.kernel.domain.spatial.semantic_record_neighborhood_rank_v2 import (
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
    SpatialSemanticRecordNeighborhoodRankV2ContractValidationError,
    SpatialSemanticRecordNeighborhoodRankV2Request,
    SpatialSemanticRecordNeighborhoodRankV2Response,
    spatial_semantic_record_neighborhood_focus_batch_digest,
    validate_semantic_record_rank_v2_response_for_request,
)


class SpatialSemanticRecordNeighborhoodRankV2ContractTests(unittest.TestCase):
    def test_exact_identity_and_v1_cross_parse_rejection(self) -> None:
        self.assertEqual(
            SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
            "sha256:e0ef245c90073760be51fb5bf8dd5437cbbac8cddf48ec95c3598defc075179b",
        )
        request = _open_request()
        SpatialSemanticRecordNeighborhoodRankV2Request.from_payload(request)

        with self.assertRaises(SpatialSemanticRecordNeighborhoodContractValidationError):
            validate_semantic_record_rank_request_payload(request)

    def test_lifecycle_and_exact_record_revision_are_validated(self) -> None:
        open_request = SpatialSemanticRecordNeighborhoodRankV2Request.from_payload(_open_request())
        open_response = SpatialSemanticRecordNeighborhoodRankV2Response.from_payload(
            _response("open", snapshot_generation=0)
        )
        validate_semantic_record_rank_v2_response_for_request(open_request, open_response)

        append_payload = _append_request()
        append_request = SpatialSemanticRecordNeighborhoodRankV2Request.from_payload(append_payload)
        append_response = SpatialSemanticRecordNeighborhoodRankV2Response.from_payload(
            {
                **_response("append_focus", snapshot_generation=1),
                "ordinal": 1,
                "batch_digest": append_payload["batch_digest"],
                "final": True,
            }
        )
        validate_semantic_record_rank_v2_response_for_request(append_request, append_response)

        rank_request = SpatialSemanticRecordNeighborhoodRankV2Request.from_payload(_rank_request())
        rank_response = SpatialSemanticRecordNeighborhoodRankV2Response.from_payload(
            _rank_response()
        )
        validate_semantic_record_rank_v2_response_for_request(
            rank_request,
            rank_response,
            focus_message_ids=(_id(10),),
        )

        close_request = SpatialSemanticRecordNeighborhoodRankV2Request.from_payload(
            _close_request()
        )
        close_response = SpatialSemanticRecordNeighborhoodRankV2Response.from_payload(
            {**_response("close", snapshot_generation=1), "closed": True}
        )
        validate_semantic_record_rank_v2_response_for_request(close_request, close_response)

    def test_append_rejects_digest_drift_and_capacity_is_per_batch(self) -> None:
        payload = _append_request()
        with self.assertRaises(SpatialSemanticRecordNeighborhoodRankV2ContractValidationError):
            SpatialSemanticRecordNeighborhoodRankV2Request.from_payload(
                {**payload, "batch_digest": "sha256:" + "f" * 64}
            )

        oversized = [{"source_message_id": _id(100 + index), "text": "x"} for index in range(17)]
        with self.assertRaises(SpatialSemanticRecordNeighborhoodRankV2ContractValidationError):
            spatial_semantic_record_neighborhood_focus_batch_digest(
                snapshot_id=_id(2),
                snapshot_generation=0,
                ordinal=1,
                focus_items=oversized,
                final=True,
            )

    def test_rank_accepts_repeated_source_and_rejects_target_or_revision_drift(self) -> None:
        request = SpatialSemanticRecordNeighborhoodRankV2Request.from_payload(_rank_request())
        response_payload = _rank_response()
        response = SpatialSemanticRecordNeighborhoodRankV2Response.from_payload(response_payload)
        validate_semantic_record_rank_v2_response_for_request(
            request,
            response,
            focus_message_ids=(_id(10),),
        )

        duplicate = {
            **response_payload,
            "neighbors": [dict(item) for item in response_payload["neighbors"]],
        }
        duplicate["neighbors"][1]["target_record_type_id"] = "example.contact.v1"
        duplicate["neighbors"][1]["target_record_id"] = _record_id(20)
        with self.assertRaises(SpatialSemanticRecordNeighborhoodRankV2ContractValidationError):
            SpatialSemanticRecordNeighborhoodRankV2Response.from_payload(duplicate)

        revision_drift = {
            **response_payload,
            "neighbors": [dict(item) for item in response_payload["neighbors"]],
        }
        revision_drift["neighbors"][0]["target_revision"] = 99
        with self.assertRaises(SpatialSemanticRecordNeighborhoodRankV2ContractValidationError):
            validate_semantic_record_rank_v2_response_for_request(
                request,
                SpatialSemanticRecordNeighborhoodRankV2Response.from_payload(revision_drift),
                focus_message_ids=(_id(10),),
            )


def _open_request() -> dict[str, object]:
    return {
        "schema_id": SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
        "schema_version": 2,
        "operation": "open",
        "snapshot_id": _id(2),
        "focus_session_id": _id(1),
    }


def _append_request() -> dict[str, object]:
    focus_items = [{"source_message_id": _id(10), "text": "whole focus"}]
    digest = spatial_semantic_record_neighborhood_focus_batch_digest(
        snapshot_id=_id(2),
        snapshot_generation=0,
        ordinal=1,
        focus_items=focus_items,
        final=True,
    )
    return {
        "schema_id": SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
        "schema_version": 2,
        "operation": "append_focus",
        "snapshot_id": _id(2),
        "provider_snapshot_id": "record-provider-pin",
        "snapshot_generation": 0,
        "ordinal": 1,
        "batch_digest": digest,
        "focus_items": focus_items,
        "final": True,
    }


def _rank_request() -> dict[str, object]:
    return {
        "schema_id": SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
        "schema_version": 2,
        "operation": "rank",
        "snapshot_id": _id(2),
        "provider_snapshot_id": "record-provider-pin",
        "snapshot_generation": 1,
        "max_results": 256,
        "record_items": [
            {
                "record_type_id": "example.contact.v1",
                "record_id": _record_id(20),
                "revision": 3,
                "text": "first",
            },
            {
                "record_type_id": "example.account.v1",
                "record_id": _record_id(21),
                "revision": 7,
                "text": "second",
            },
        ],
    }


def _close_request() -> dict[str, object]:
    return {
        "schema_id": SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
        "schema_version": 2,
        "operation": "close",
        "snapshot_id": _id(2),
        "provider_snapshot_id": "record-provider-pin",
        "snapshot_generation": 1,
    }


def _rank_response() -> dict[str, object]:
    return {
        **_response("rank", snapshot_generation=1),
        "complete": True,
        "neighbors": [
            {
                "rank": 1,
                "source_message_id": _id(10),
                "target_record_type_id": "example.contact.v1",
                "target_record_id": _record_id(20),
                "target_revision": 3,
                "score_micros": 120_000,
            },
            {
                "rank": 2,
                "source_message_id": _id(10),
                "target_record_type_id": "example.account.v1",
                "target_record_id": _record_id(21),
                "target_revision": 7,
                "score_micros": 880_000,
            },
        ],
    }


def _response(operation: str, *, snapshot_generation: int) -> dict[str, object]:
    return {
        "schema_id": SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
        "schema_version": 2,
        "operation": operation,
        "snapshot_id": _id(2),
        "provider_snapshot_id": "record-provider-pin",
        "snapshot_generation": snapshot_generation,
    }


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


def _record_id(value: int) -> str:
    return f"00000000-0000-4000-8000-{value:012x}"


if __name__ == "__main__":
    unittest.main()
