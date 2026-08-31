from __future__ import annotations

import unittest
import uuid

from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    SpatialSemanticNeighborhoodContractValidationError,
    validate_rank_request_payload,
)
from branespace.kernel.domain.spatial.semantic_neighborhood_rank_v2 import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
    SpatialSemanticNeighborhoodRankV2ContractValidationError,
    SpatialSemanticNeighborhoodRankV2Request,
    SpatialSemanticNeighborhoodRankV2Response,
    spatial_semantic_neighborhood_focus_batch_digest,
    validate_rank_v2_response_for_request,
)


class SpatialSemanticNeighborhoodRankV2ContractTests(unittest.TestCase):
    def test_exact_identity_and_v1_cross_parse_rejection(self) -> None:
        self.assertEqual(
            SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
            "sha256:4e823db513a5b448a883277000811a49041b2f82337b0a25a91dd9ae062df269",
        )
        request = _open_request()
        SpatialSemanticNeighborhoodRankV2Request.from_payload(request)

        with self.assertRaises(SpatialSemanticNeighborhoodContractValidationError):
            validate_rank_request_payload(request)

    def test_open_append_rank_and_close_acknowledge_exact_snapshot(self) -> None:
        open_request = SpatialSemanticNeighborhoodRankV2Request.from_payload(_open_request())
        open_response = SpatialSemanticNeighborhoodRankV2Response.from_payload(
            _response("open", snapshot_generation=0)
        )
        validate_rank_v2_response_for_request(open_request, open_response)

        append_payload = _append_request(final=True)
        append_request = SpatialSemanticNeighborhoodRankV2Request.from_payload(append_payload)
        append_response = SpatialSemanticNeighborhoodRankV2Response.from_payload(
            {
                **_response("append_focus", snapshot_generation=1),
                "ordinal": 1,
                "batch_digest": append_payload["batch_digest"],
                "final": True,
            }
        )
        validate_rank_v2_response_for_request(append_request, append_response)

        rank_request = SpatialSemanticNeighborhoodRankV2Request.from_payload(_rank_request())
        rank_response = SpatialSemanticNeighborhoodRankV2Response.from_payload(_rank_response())
        validate_rank_v2_response_for_request(
            rank_request,
            rank_response,
            focus_message_ids=(_id(10),),
        )

        close_request = SpatialSemanticNeighborhoodRankV2Request.from_payload(_close_request())
        close_response = SpatialSemanticNeighborhoodRankV2Response.from_payload(
            {**_response("close", snapshot_generation=1), "closed": True}
        )
        validate_rank_v2_response_for_request(close_request, close_response)

    def test_append_is_exact_bounded_and_digest_bound(self) -> None:
        payload = _append_request(final=False)

        with self.assertRaises(SpatialSemanticNeighborhoodRankV2ContractValidationError):
            SpatialSemanticNeighborhoodRankV2Request.from_payload(
                {**payload, "batch_digest": "sha256:" + "0" * 64}
            )
        with self.assertRaises(SpatialSemanticNeighborhoodRankV2ContractValidationError):
            SpatialSemanticNeighborhoodRankV2Request.from_payload({**payload, "ordinal": 2})
        with self.assertRaises(SpatialSemanticNeighborhoodRankV2ContractValidationError):
            SpatialSemanticNeighborhoodRankV2Request.from_payload(
                {**payload, "authority_scope_digest": "sha256:" + "0" * 64}
            )

        oversized_items = [
            {"message_id": _id(100 + index), "session_id": _id(1), "text": "x"}
            for index in range(17)
        ]
        with self.assertRaises(SpatialSemanticNeighborhoodRankV2ContractValidationError):
            spatial_semantic_neighborhood_focus_batch_digest(
                snapshot_id=_id(2),
                snapshot_generation=0,
                ordinal=1,
                focus_items=oversized_items,
                final=True,
            )

    def test_rank_preserves_provider_order_and_rejects_rank_or_target_drift(self) -> None:
        request = SpatialSemanticNeighborhoodRankV2Request.from_payload(_rank_request())
        response_payload = _rank_response()
        response = SpatialSemanticNeighborhoodRankV2Response.from_payload(response_payload)

        # Descending score is deliberately not required in v2; rank is provider authority.
        self.assertLess(
            response.neighbors[0]["score_micros"], response.neighbors[1]["score_micros"]
        )
        validate_rank_v2_response_for_request(
            request,
            response,
            focus_message_ids=(_id(10),),
        )

        gap = {
            **response_payload,
            "neighbors": [dict(item) for item in response_payload["neighbors"]],
        }
        gap["neighbors"][1]["rank"] = 3
        with self.assertRaises(SpatialSemanticNeighborhoodRankV2ContractValidationError):
            SpatialSemanticNeighborhoodRankV2Response.from_payload(gap)

        duplicate = {
            **response_payload,
            "neighbors": [dict(item) for item in response_payload["neighbors"]],
        }
        duplicate["neighbors"][1]["target_session_id"] = _id(3)
        duplicate["neighbors"][1]["target_message_id"] = _id(20)
        with self.assertRaises(SpatialSemanticNeighborhoodRankV2ContractValidationError):
            SpatialSemanticNeighborhoodRankV2Response.from_payload(duplicate)

        with self.assertRaises(SpatialSemanticNeighborhoodRankV2ContractValidationError):
            validate_rank_v2_response_for_request(
                request,
                response,
                focus_message_ids=(_id(999),),
            )


def _open_request() -> dict[str, object]:
    return {
        "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
        "schema_version": 2,
        "operation": "open",
        "snapshot_id": _id(2),
        "focus_session_id": _id(1),
    }


def _append_request(*, final: bool) -> dict[str, object]:
    focus_items = [{"message_id": _id(10), "session_id": _id(1), "text": "focus"}]
    digest = spatial_semantic_neighborhood_focus_batch_digest(
        snapshot_id=_id(2),
        snapshot_generation=0,
        ordinal=1,
        focus_items=focus_items,
        final=final,
    )
    return {
        "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
        "schema_version": 2,
        "operation": "append_focus",
        "snapshot_id": _id(2),
        "provider_snapshot_id": "provider-pin",
        "snapshot_generation": 0,
        "ordinal": 1,
        "batch_digest": digest,
        "focus_items": focus_items,
        "final": final,
    }


def _rank_request() -> dict[str, object]:
    return {
        "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
        "schema_version": 2,
        "operation": "rank",
        "snapshot_id": _id(2),
        "provider_snapshot_id": "provider-pin",
        "snapshot_generation": 1,
        "max_results": 256,
        "candidate_items": [
            {"message_id": _id(20), "session_id": _id(3), "text": "first"},
            {"message_id": _id(21), "session_id": _id(4), "text": "second"},
        ],
    }


def _close_request() -> dict[str, object]:
    return {
        "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
        "schema_version": 2,
        "operation": "close",
        "snapshot_id": _id(2),
        "provider_snapshot_id": "provider-pin",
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
                "target_session_id": _id(3),
                "target_message_id": _id(20),
                "score_micros": 100_000,
            },
            {
                "rank": 2,
                "source_message_id": _id(10),
                "target_session_id": _id(4),
                "target_message_id": _id(21),
                "score_micros": 900_000,
            },
        ],
    }


def _response(operation: str, *, snapshot_generation: int) -> dict[str, object]:
    return {
        "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
        "schema_version": 2,
        "operation": operation,
        "snapshot_id": _id(2),
        "provider_snapshot_id": "provider-pin",
        "snapshot_generation": snapshot_generation,
    }


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


if __name__ == "__main__":
    unittest.main()
