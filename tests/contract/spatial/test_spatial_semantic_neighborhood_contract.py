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
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.services.capabilities.catalog import CapabilityCatalog
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from branespace.plugin_api.contracts.spatial.semantic_neighborhood_rank_v1 import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID,
    SpatialSemanticNeighborhoodContractValidationError,
    SpatialSemanticNeighborhoodRankRequest,
    SpatialSemanticNeighborhoodRankResponse,
    validate_rank_request_payload,
    validate_rank_response_for_request,
    validate_rank_response_payload,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

PLUGIN_ROOT = REPOSITORY_ROOT / "plugins"
VALIDATION_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=200,
    max_depth=16,
    max_string_utf8_bytes=10_000,
    max_array_items=300,
    max_integer_bits=64,
)


def _uuid(value: int) -> str:
    return str(uuid.UUID(int=value))


def _request_payload() -> dict[str, object]:
    return {
        "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
        "schema_version": 1,
        "focus_session_id": _uuid(1),
        "max_neighbors": 2,
        "focus_items": [
            {
                "message_id": _uuid(2),
                "session_id": _uuid(1),
                "text": "local semantic neighborhood",
            }
        ],
        "candidate_items": [
            {
                "message_id": _uuid(4),
                "session_id": _uuid(3),
                "text": "semantic neighborhood projection",
            }
        ],
    }


def _response_payload() -> dict[str, object]:
    return {
        "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID,
        "schema_version": 1,
        "neighbors": [
            {
                "source_message_id": _uuid(2),
                "target_session_id": _uuid(3),
                "target_message_id": _uuid(4),
                "score_micros": 750_000,
            }
        ],
    }


class SpatialSemanticNeighborhoodCapabilityContractPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.discovery = discover_source_plugins([PLUGIN_ROOT])
        cls.catalog = DeclaredCapabilityContractCatalog.from_source_records(
            cls.discovery.records,
        )
        cls.package = next(
            package
            for package in cls.catalog.packages()
            if package.declared_steward_plugin_id
            == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID
        )
        cls.manifest = next(
            record.manifest
            for record in cls.discovery.records
            if record.manifest.id == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID
        )

    def test_steward_declares_one_literal_contract_package(self) -> None:
        self.assertEqual(self.discovery.errors, ())
        self.assertEqual(self.discovery.conflicts, ())
        self.assertTrue(self.catalog.structurally_valid())
        self.assertEqual(self.package.contract_id, SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_ID)
        self.assertEqual(
            self.package.capability_name,
            SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
        )
        self.assertEqual(
            self.package.contract_digest,
            SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_DIGEST,
        )
        self.assertEqual(
            self.package.request_schema_id,
            SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
        )
        self.assertEqual(
            self.package.response_schema_id,
            SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID,
        )

    def test_steward_is_inert_and_never_becomes_a_provider(self) -> None:
        capability_catalog = CapabilityCatalog.from_manifests([self.manifest])

        self.assertEqual(self.manifest.entrypoints, {})
        self.assertEqual(self.manifest.capabilities.provides, ())
        self.assertEqual(self.manifest.capabilities.requires, ())
        self.assertEqual(self.manifest.capabilities.contract_requirements, ())
        self.assertEqual(self.manifest.runtime_artifacts, ())
        self.assertEqual(
            capability_catalog.providers_for(SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME),
            (),
        )

    def test_representative_payloads_match_schema_and_domain_contract(self) -> None:
        request_payload = _request_payload()
        response_payload = _response_payload()

        validate_capability_contract_instance(
            self.package.request_schema,
            request_payload,
            budget=VALIDATION_BUDGET,
        )
        validate_rank_request_payload(request_payload)
        request = SpatialSemanticNeighborhoodRankRequest.from_payload(request_payload)

        validate_capability_contract_instance(
            self.package.response_schema,
            response_payload,
            budget=VALIDATION_BUDGET,
        )
        validate_rank_response_payload(response_payload)
        response = SpatialSemanticNeighborhoodRankResponse.from_payload(response_payload)
        validate_rank_response_for_request(request, response)

    def test_optional_focus_turn_is_omitted_not_null(self) -> None:
        request_payload = {**_request_payload(), "focus_turn_id": None}

        with self.assertRaises(CapabilityContractInstanceValidationError):
            validate_capability_contract_instance(
                self.package.request_schema,
                request_payload,
                budget=VALIDATION_BUDGET,
            )
        with self.assertRaises(SpatialSemanticNeighborhoodContractValidationError):
            validate_rank_request_payload(request_payload)


if __name__ == "__main__":
    unittest.main()
