from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    PluginManifestValidationError,
)

_CONSTRUCTION_CAPABILITY = "construction.transform"
_CONTRACT_REFERENCE = {
    "steward_plugin_id": "ai.example.record_contracts",
    "contract_id": "construction.transform.record.v1",
    "contract_digest": "sha256:" + "1" * 64,
}


class ConstructionOperatorManifestTests(unittest.TestCase):
    def test_exact_reserved_capability_requires_high_risk_and_one_reference(self) -> None:
        data = _manifest_data()

        manifest = PluginManifest.from_source_mapping(data)

        provided = manifest.capabilities.provides[0]
        self.assertEqual(provided.name, _CONSTRUCTION_CAPABILITY)
        self.assertEqual(provided.risk_class.value, "high")
        self.assertEqual(len(provided.contract_references), 1)

    def test_exact_reserved_capability_rejects_every_other_supported_risk(self) -> None:
        for risk_class in ("low", "medium", "critical"):
            with self.subTest(risk_class=risk_class):
                data = _manifest_data()
                data["capabilities"]["provides"][0]["risk_class"] = risk_class

                with self.assertRaisesRegex(
                    PluginManifestValidationError,
                    "must be declared at high risk",
                ):
                    PluginManifest.from_source_mapping(data)

    def test_exact_reserved_capability_rejects_an_empty_reference_set(self) -> None:
        data = _manifest_data()
        data["capabilities"]["provides"][0]["contract_references"] = []

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "at least one exact contract reference",
        ):
            PluginManifest.from_source_mapping(data)

    def test_exact_reserved_capability_uses_the_existing_exact_reference_shape(self) -> None:
        data = _manifest_data()
        data["capabilities"]["provides"][0]["contract_references"] = [
            {
                "steward_plugin_id": "ai.example.record_contracts",
                "contract_id": "construction.transform.record.v1",
            }
        ]

        with self.assertRaises(PluginManifestValidationError):
            PluginManifest.from_source_mapping(data)

    def test_exact_reserved_capability_cannot_be_declared_twice(self) -> None:
        data = _manifest_data()
        data["capabilities"]["provides"].append(
            {
                "name": _CONSTRUCTION_CAPABILITY,
                "risk_class": "high",
                "contract_references": [dict(_CONTRACT_REFERENCE)],
            }
        )

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "must not contain duplicate identifiers",
        ):
            PluginManifest.from_source_mapping(data)

    def test_neighboring_capability_and_frontend_only_app_remain_ordinary(self) -> None:
        neighboring = _manifest_data()
        neighboring["capabilities"]["provides"] = [
            {"name": "construction.transformer", "risk_class": "low"}
        ]
        frontend_only = _manifest_data()
        frontend_only["entrypoints"] = {"web": "frontend.app:mount"}
        frontend_only["capabilities"]["provides"] = []

        neighboring_manifest = PluginManifest.from_source_mapping(neighboring)
        frontend_manifest = PluginManifest.from_source_mapping(frontend_only)

        self.assertEqual(
            neighboring_manifest.capabilities.provides[0].name,
            "construction.transformer",
        )
        self.assertEqual(frontend_manifest.capabilities.provides, ())


def _manifest_data() -> dict[str, object]:
    return {
        "id": "ai.example.construction_records",
        "name": "Construction Records",
        "version": "1.0.0",
        "type": "feature",
        "entrypoints": {"python": "records_plugin:register"},
        "capabilities": {
            "provides": [
                {
                    "name": _CONSTRUCTION_CAPABILITY,
                    "risk_class": "high",
                    "contract_references": [dict(_CONTRACT_REFERENCE)],
                }
            ],
            "requires": [],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }


if __name__ == "__main__":
    unittest.main()
