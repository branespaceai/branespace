from __future__ import annotations

import unittest

from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    CAPABILITY_MISMATCH,
    CAPABILITY_SCHEMA_IDENTITY_CONFLICT,
    CONTRACT_DIGEST_MISMATCH,
    SCHEMA_IDENTITY_CONFLICT,
    SEMANTIC_PROFILE_IDENTITY_CONFLICT,
    CapabilityContractCatalogError,
    CapabilityContractCatalogLimitError,
    DeclaredCapabilityContractCatalog,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord
from tests.support.capabilities.capability_contract_fixture import (
    valid_package_value,
    valid_reference,
)


class DeclaredCapabilityContractCatalogTests(unittest.TestCase):
    def test_catalog_orders_every_simultaneous_component_and_reference_failure(self) -> None:
        first = valid_package_value()
        second = _changed_schema_package()
        second["semantic_profile"]["document"] = "Changed semantics."
        steward = _steward(first, second)
        wrong_reference = valid_reference()
        wrong_reference["contract_digest"] = "sha256:" + "b" * 64
        provider = _provider(wrong_reference, capability_name="fixture.other")

        catalog = DeclaredCapabilityContractCatalog.from_source_records([steward, provider])

        self.assertEqual(
            catalog.references()[0].failure_codes,
            (
                SEMANTIC_PROFILE_IDENTITY_CONFLICT,
                SCHEMA_IDENTITY_CONFLICT,
                CONTRACT_DIGEST_MISMATCH,
                CAPABILITY_MISMATCH,
            ),
        )

    def test_schema_identity_conflict_is_visible_and_blocks_affected_reference(self) -> None:
        self._assert_component_conflict(
            _steward(valid_package_value(), _changed_schema_package()),
            diagnostic_code=CAPABILITY_SCHEMA_IDENTITY_CONFLICT,
            component_role="request_schema",
            component_id="fixture.run.request.v1",
            failure_code=SCHEMA_IDENTITY_CONFLICT,
        )

    def test_duplicate_steward_source_records_are_not_collapsed(self) -> None:
        record = _steward(valid_package_value())

        with self.assertRaisesRegex(CapabilityContractCatalogError, "conflict-free"):
            DeclaredCapabilityContractCatalog.from_source_records([record, record])

    def test_catalog_rejects_record_budget_before_resolution_or_sorting(self) -> None:
        records = [large_reference_record(index) for index in range(17)]

        with self.assertRaises(CapabilityContractCatalogLimitError):
            DeclaredCapabilityContractCatalog.from_source_records(records)

    def _assert_component_conflict(
        self,
        steward: SourcePluginRecord,
        *,
        diagnostic_code: str,
        component_role: str,
        component_id: str,
        failure_code: str,
    ) -> None:
        first_package = steward.manifest.capabilities.contracts[0]
        reference = valid_reference()
        reference["contract_digest"] = capability_contract_digest(
            steward_plugin_id=steward.manifest.id,
            package=first_package,
        )
        provider = _provider(reference)

        catalog = DeclaredCapabilityContractCatalog.from_source_records([steward, provider])

        self.assertFalse(catalog.structurally_valid())
        self.assertFalse(catalog.all_references_resolved())
        self.assertEqual(catalog.diagnostic_count(), 1)
        diagnostic = catalog.diagnostics()[0]
        self.assertEqual(diagnostic.code, diagnostic_code)
        self.assertEqual(diagnostic.component_role, component_role)
        self.assertEqual(diagnostic.component_id, component_id)
        self.assertEqual(
            diagnostic.affected_contract_ids,
            ("fixture.run.v1", "fixture.run.variant.v1"),
        )
        self.assertEqual(catalog.references()[0].failure_codes, (failure_code,))


def _steward(*packages: dict[str, object]) -> SourcePluginRecord:
    return source_record("ai.branespace.fixture.contracts", contracts=list(packages))


def _provider(
    reference: dict[str, str], *, capability_name: str = "fixture.run"
) -> SourcePluginRecord:
    return source_record(
        "ai.branespace.fixture.provider",
        provides=[
            {
                "name": capability_name,
                "risk_class": "high",
                "contract_references": [reference],
            }
        ],
    )


def _changed_schema_package() -> dict[str, object]:
    package = valid_package_value(
        request_schema={
            "type": "object",
            "properties": {"changed": {"type": "boolean"}},
            "required": ["changed"],
            "additionalProperties": False,
        }
    )
    package["contract_id"] = "fixture.run.variant.v1"
    return package


def source_record(
    plugin_id: str,
    *,
    version: str = "0.1.0",
    source_root: str = "/plugins",
    contracts: list[dict[str, object]] | None = None,
    provides: list[dict[str, object]] | None = None,
    requires: list[str] | None = None,
    contract_requirements: list[dict[str, object]] | None = None,
) -> SourcePluginRecord:
    manifest = PluginManifest.from_source_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": version,
            "type": "feature",
            "entrypoints": {},
            "capabilities": {
                "contracts": contracts or [],
                "provides": provides or [],
                "requires": requires or [],
                "contract_requirements": contract_requirements or [],
            },
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
        }
    )
    return SourcePluginRecord(
        source_root=source_root,
        manifest_path=f"{source_root}/{plugin_id}/plugin.json",
        manifest=manifest,
    )


def large_reference_record(index: int) -> SourcePluginRecord:
    provides = []
    for provided_index in range(8):
        references = []
        for reference_index in range(32):
            references.append(
                {
                    "steward_plugin_id": "ai.branespace.fixture.contracts",
                    "contract_id": (
                        f"fixture.contract_{index}_{provided_index}_{reference_index}.v1"
                    ),
                    "contract_digest": "sha256:" + "a" * 64,
                }
            )
        provides.append(
            {
                "name": f"fixture.run_{provided_index}",
                "risk_class": "high",
                "contract_references": references,
            }
        )
    return source_record(f"ai.branespace.fixture.provider_{index}", provides=provides)


if __name__ == "__main__":
    unittest.main()
