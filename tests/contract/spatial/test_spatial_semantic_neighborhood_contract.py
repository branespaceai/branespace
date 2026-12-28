from __future__ import annotations

import unittest

from branespace.app.runtime.plugins.sources import discover_source_plugins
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
)
from tools.repository.repository_paths import REPOSITORY_ROOT

PLUGIN_ROOT = REPOSITORY_ROOT / "plugins"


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


if __name__ == "__main__":
    unittest.main()
