from __future__ import annotations

import unittest
import uuid

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from branespace.plugin_api.contracts.spatial.semantic_record_neighborhood_rank_v1 import (
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID,
    SpatialSemanticRecordNeighborhoodContractValidationError,
    SpatialSemanticRecordNeighborhoodRankRequest,
    SpatialSemanticRecordNeighborhoodRankResponse,
    validate_semantic_record_rank_response_for_request,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

_PLUGIN_ROOT = REPOSITORY_ROOT / "plugins"
_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=300,
    max_depth=16,
    max_string_utf8_bytes=70_000,
    max_array_items=300,
    max_integer_bits=64,
)


class SpatialSemanticRecordNeighborhoodContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        discovery = discover_source_plugins([_PLUGIN_ROOT])
        if discovery.errors or discovery.conflicts:
            raise AssertionError("plugin source catalog is not structurally valid")
        catalog = DeclaredCapabilityContractCatalog.from_source_records(discovery.records)
        cls.package = next(
            package
            for package in catalog.packages()
            if package.contract_id == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_ID
        )

    def test_steward_package_has_exact_immutable_identity(self) -> None:
        self.assertEqual(
            self.package.declared_steward_plugin_id,
            SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID,
        )
        self.assertEqual(
            self.package.capability_name,
            SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
        )
        self.assertEqual(
            self.package.contract_digest,
            SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_DIGEST,
        )
        self.assertEqual(
            self.package.request_schema_id,
            SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
        )
        self.assertEqual(
            self.package.response_schema_id,
            SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID,
        )

    def test_neutral_record_payload_matches_schema_and_domain_validator(self) -> None:
        request_payload = {
            "schema_id": SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
            "schema_version": 1,
            "focus_session_id": _id(1),
            "max_neighbors": 12,
            "focus_items": [{"source_message_id": _id(2), "text": "renewable energy"}],
            "record_items": [
                {
                    "record_type_id": "example.neutral_record.v1",
                    "record_id": _record_id(3),
                    "revision": 4,
                    "text": "energy programme",
                }
            ],
        }
        response_payload = {
            "schema_id": SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID,
            "schema_version": 1,
            "neighbors": [
                {
                    "source_message_id": _id(2),
                    "target_record_type_id": "example.neutral_record.v1",
                    "target_record_id": _record_id(3),
                    "target_revision": 4,
                    "score_micros": 500_000,
                }
            ],
        }
        validate_capability_contract_instance(
            self.package.request_schema,
            request_payload,
            budget=_BUDGET,
        )
        validate_capability_contract_instance(
            self.package.response_schema,
            response_payload,
            budget=_BUDGET,
        )
        request = SpatialSemanticRecordNeighborhoodRankRequest.from_payload(request_payload)
        response = SpatialSemanticRecordNeighborhoodRankResponse.from_payload(response_payload)
        validate_semantic_record_rank_response_for_request(request, response)

        with self.assertRaises(SpatialSemanticRecordNeighborhoodContractValidationError):
            SpatialSemanticRecordNeighborhoodRankRequest.from_payload(
                {**request_payload, "focus_turn_id": None}
            )


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


def _record_id(value: int) -> str:
    return f"00000000-0000-4000-8000-{value:012x}"


if __name__ == "__main__":
    unittest.main()
