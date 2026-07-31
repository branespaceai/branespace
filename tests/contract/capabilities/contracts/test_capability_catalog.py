from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.catalog import CapabilityCatalog
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityRegistry,
    CapabilityNotFoundError,
)


class CapabilityCatalogTests(unittest.TestCase):
    def test_catalog_lists_declared_capabilities_without_activating_providers(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture.fake",
            provides=("fixture.fake.run",),
            requires=("fixture.fake.read",),
        )

        catalog = CapabilityCatalog.from_manifests([manifest])
        active_registry = ActiveCapabilityRegistry()

        self.assertEqual(catalog.providers_for("fixture.fake.run"), ("ai.branespace.fixture.fake",))
        self.assertEqual(catalog.required_by("fixture.fake.read"), ("ai.branespace.fixture.fake",))
        self.assertEqual(active_registry.providers_for("fixture.fake.run"), ())
        with self.assertRaises(CapabilityNotFoundError):
            active_registry.provider_for("fixture.fake.run")

    def test_catalog_exposes_declared_provider_metadata(self) -> None:
        manifest = plugin_manifest("ai.branespace.fixture.fake", provides=("fixture.fake.run",))

        catalog = CapabilityCatalog.from_manifests([manifest])
        declarations = catalog.provided_declarations_for("fixture.fake.run")

        self.assertEqual(len(declarations), 1)
        self.assertEqual(declarations[0].capability_name, "fixture.fake.run")
        self.assertEqual(declarations[0].plugin_id, "ai.branespace.fixture.fake")
        self.assertEqual(declarations[0].risk_class, RiskClass.LOW)


def plugin_manifest(
    plugin_id: str,
    *,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
) -> PluginManifest:
    return PluginManifest.from_source_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {},
            "capabilities": {
                "provides": [
                    {"name": capability_name, "risk_class": RiskClass.LOW.value}
                    for capability_name in provides
                ],
                "requires": list(requires),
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


if __name__ == "__main__":
    unittest.main()
