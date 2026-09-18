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
from branespace.kernel.services.capabilities.catalog import CapabilityCatalog
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from branespace.plugin_api.contracts.spatial.semantic_neighborhood_rank_v2 import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
    SpatialSemanticNeighborhoodRankV2Request,
    SpatialSemanticNeighborhoodRankV2Response,
    spatial_semantic_neighborhood_focus_batch_digest,
    validate_rank_v2_response_for_request,
)
from branespace.plugin_api.contracts.spatial.semantic_record_neighborhood_rank_v2 import (
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
    SpatialSemanticRecordNeighborhoodRankV2Request,
    SpatialSemanticRecordNeighborhoodRankV2Response,
    spatial_semantic_record_neighborhood_focus_batch_digest,
    validate_semantic_record_rank_v2_response_for_request,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

_PLUGIN_ROOT = REPOSITORY_ROOT / "plugins"
_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=1_000,
    max_depth=16,
    max_string_utf8_bytes=700_000,
    max_array_items=600,
    max_integer_bits=64,
)


class SpatialSemanticRankV2ContractPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.discovery = discover_source_plugins([_PLUGIN_ROOT])
        cls.catalog = DeclaredCapabilityContractCatalog.from_source_records(cls.discovery.records)
        cls.packages = {
            package.contract_id: package
            for package in cls.catalog.packages()
            if package.declared_steward_plugin_id
            == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID
        }
        cls.manifest = next(
            record.manifest
            for record in cls.discovery.records
            if record.manifest.id
            == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID
        )

    def test_steward_keeps_v1_and_adds_two_exact_v2_packages(self) -> None:
        self.assertEqual(self.discovery.errors, ())
        self.assertEqual(self.discovery.conflicts, ())
        self.assertTrue(self.catalog.structurally_valid())
        self.assertEqual(self.manifest.version, "0.3.0")
        self.assertEqual(
            set(self.packages),
            {
                "spatial.semantic_neighborhood.rank.v1",
                "spatial.semantic_record_neighborhood.rank.v1",
                SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
                SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
            },
        )
        self.assertEqual(
            self.packages["spatial.semantic_neighborhood.rank.v1"].contract_digest,
            "sha256:6c19f983f53e37e8e3eccd887934496244e28afc905fded1b413d2e56a5f4056",
        )
        self.assertEqual(
            self.packages["spatial.semantic_record_neighborhood.rank.v1"].contract_digest,
            "sha256:6e49fc0ef6f48dc2cefd28743c608392a83eb635366ffbcd9846519f169e3dee",
        )
        message = self.packages[SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_ID]
        record = self.packages[SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID]
        self.assertEqual(
            message.contract_digest, SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST
        )
        self.assertEqual(
            record.contract_digest, SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST
        )
        self.assertEqual(
            message.capability_name, SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME
        )
        self.assertEqual(
            record.capability_name,
            SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
        )
        replay_rule = (
            "Only an exact repeat of the latest accepted ordinal and digest, before any "
            "later append advances the snapshot, is idempotent."
        )
        self.assertIn(replay_rule, message.semantic_profile_document)
        self.assertIn(replay_rule, record.semantic_profile_document)
        self.assertNotIn(
            "Repeating the same ordinal and digest is idempotent",
            message.semantic_profile_document,
        )
        self.assertNotIn(
            "Repeating the same ordinal and digest is idempotent",
            record.semantic_profile_document,
        )

    def test_steward_remains_inert(self) -> None:
        capability_catalog = CapabilityCatalog.from_manifests([self.manifest])

        self.assertEqual(self.manifest.entrypoints, {})
        self.assertEqual(self.manifest.capabilities.provides, ())
        self.assertEqual(self.manifest.capabilities.requires, ())
        self.assertEqual(self.manifest.capabilities.contract_requirements, ())
        self.assertEqual(self.manifest.runtime_artifacts, ())
        self.assertEqual(
            capability_catalog.providers_for(SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME),
            (),
        )

    def test_message_operations_match_closed_schema_and_domain_validation(self) -> None:
        package = self.packages[SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_ID]
        for request_payload, response_payload in _message_exchanges():
            validate_capability_contract_instance(
                package.request_schema,
                request_payload,
                budget=_BUDGET,
            )
            validate_capability_contract_instance(
                package.response_schema,
                response_payload,
                budget=_BUDGET,
            )
            request = SpatialSemanticNeighborhoodRankV2Request.from_payload(request_payload)
            response = SpatialSemanticNeighborhoodRankV2Response.from_payload(response_payload)
            validate_rank_v2_response_for_request(
                request,
                response,
                focus_message_ids=(_id(10),) if request.operation == "rank" else None,
            )

    def test_record_operations_match_closed_schema_and_domain_validation(self) -> None:
        package = self.packages[SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID]
        for request_payload, response_payload in _record_exchanges():
            validate_capability_contract_instance(
                package.request_schema,
                request_payload,
                budget=_BUDGET,
            )
            validate_capability_contract_instance(
                package.response_schema,
                response_payload,
                budget=_BUDGET,
            )
            request = SpatialSemanticRecordNeighborhoodRankV2Request.from_payload(request_payload)
            response = SpatialSemanticRecordNeighborhoodRankV2Response.from_payload(
                response_payload
            )
            validate_semantic_record_rank_v2_response_for_request(
                request,
                response,
                focus_message_ids=(_id(10),) if request.operation == "rank" else None,
            )


def _message_exchanges() -> tuple[tuple[dict[str, object], dict[str, object]], ...]:
    base_request = {
        "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
        "schema_version": 2,
        "snapshot_id": _id(2),
    }
    base_response = {
        "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
        "schema_version": 2,
        "snapshot_id": _id(2),
        "provider_snapshot_id": "message-pin",
    }
    items = [{"message_id": _id(10), "session_id": _id(1), "text": "focus"}]
    digest = spatial_semantic_neighborhood_focus_batch_digest(
        snapshot_id=_id(2),
        snapshot_generation=0,
        ordinal=1,
        focus_items=items,
        final=True,
    )
    return (
        (
            {**base_request, "operation": "open", "focus_session_id": _id(1)},
            {**base_response, "operation": "open", "snapshot_generation": 0},
        ),
        (
            {
                **base_request,
                "operation": "append_focus",
                "provider_snapshot_id": "message-pin",
                "snapshot_generation": 0,
                "ordinal": 1,
                "batch_digest": digest,
                "focus_items": items,
                "final": True,
            },
            {
                **base_response,
                "operation": "append_focus",
                "snapshot_generation": 1,
                "ordinal": 1,
                "batch_digest": digest,
                "final": True,
            },
        ),
        (
            {
                **base_request,
                "operation": "rank",
                "provider_snapshot_id": "message-pin",
                "snapshot_generation": 1,
                "max_results": 256,
                "candidate_items": [],
            },
            {
                **base_response,
                "operation": "rank",
                "snapshot_generation": 1,
                "complete": True,
                "neighbors": [],
            },
        ),
        (
            {
                **base_request,
                "operation": "close",
                "provider_snapshot_id": "message-pin",
                "snapshot_generation": 1,
            },
            {
                **base_response,
                "operation": "close",
                "snapshot_generation": 1,
                "closed": True,
            },
        ),
    )


def _record_exchanges() -> tuple[tuple[dict[str, object], dict[str, object]], ...]:
    base_request = {
        "schema_id": SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
        "schema_version": 2,
        "snapshot_id": _id(2),
    }
    base_response = {
        "schema_id": SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
        "schema_version": 2,
        "snapshot_id": _id(2),
        "provider_snapshot_id": "record-pin",
    }
    items = [{"source_message_id": _id(10), "text": "focus"}]
    digest = spatial_semantic_record_neighborhood_focus_batch_digest(
        snapshot_id=_id(2),
        snapshot_generation=0,
        ordinal=1,
        focus_items=items,
        final=True,
    )
    return (
        (
            {**base_request, "operation": "open", "focus_session_id": _id(1)},
            {**base_response, "operation": "open", "snapshot_generation": 0},
        ),
        (
            {
                **base_request,
                "operation": "append_focus",
                "provider_snapshot_id": "record-pin",
                "snapshot_generation": 0,
                "ordinal": 1,
                "batch_digest": digest,
                "focus_items": items,
                "final": True,
            },
            {
                **base_response,
                "operation": "append_focus",
                "snapshot_generation": 1,
                "ordinal": 1,
                "batch_digest": digest,
                "final": True,
            },
        ),
        (
            {
                **base_request,
                "operation": "rank",
                "provider_snapshot_id": "record-pin",
                "snapshot_generation": 1,
                "max_results": 256,
                "record_items": [],
            },
            {
                **base_response,
                "operation": "rank",
                "snapshot_generation": 1,
                "complete": True,
                "neighbors": [],
            },
        ),
        (
            {
                **base_request,
                "operation": "close",
                "provider_snapshot_id": "record-pin",
                "snapshot_generation": 1,
            },
            {
                **base_response,
                "operation": "close",
                "snapshot_generation": 1,
                "closed": True,
            },
        ),
    )


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


if __name__ == "__main__":
    unittest.main()
