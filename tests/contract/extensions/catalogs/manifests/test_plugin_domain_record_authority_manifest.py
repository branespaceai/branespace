from __future__ import annotations

import unittest

from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
)
from branespace.kernel.domain.domain_records.plugin_local_authority import (
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_DIGEST,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
)
from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_payload

from .test_plugin_domain_record_types_manifest import valid_domain_record_type


class PluginDomainRecordAuthorityManifestTests(unittest.TestCase):
    def test_exact_closed_declaration_parses_and_is_release_bound(self) -> None:
        manifest = PluginManifest.from_source_mapping(_manifest_data())

        declaration = manifest.domain_record_authority
        self.assertIsNotNone(declaration)
        assert declaration is not None
        self.assertEqual(declaration.selector_setting, "/storage_mode")
        self.assertEqual(declaration.default_mode, "local")
        self.assertIs(declaration.modes[0].kind, DomainRecordAuthorityKind.CORE_LOCAL)
        self.assertEqual(declaration.modes[1].provider_id, "fixture.records.remote")
        self.assertEqual(
            manifest_contract_payload(manifest)["domain_record_authority"],
            {
                "selector_setting": "/storage_mode",
                "default_mode": "local",
                "modes": [
                    {"id": "local", "kind": "core_local"},
                    {
                        "id": "remote",
                        "kind": "external_provider",
                        "provider_id": "fixture.records.remote",
                        "connection_type_id": "fixture.database",
                    },
                ],
            },
        )

    def test_absent_declaration_preserves_existing_manifest(self) -> None:
        data = _manifest_data()
        data.pop("domain_record_authority")
        data["capabilities"] = {"provides": [], "requires": []}
        data["connection_types"] = []

        manifest = PluginManifest.from_source_mapping(data)

        self.assertIsNone(manifest.domain_record_authority)
        self.assertNotIn("domain_record_authority", manifest_contract_payload(manifest))

    def test_declaration_and_modes_are_closed_and_local_mode_is_the_default(self) -> None:
        cases = (
            (
                "unknown declaration field",
                lambda data: data["domain_record_authority"].update({"backend": "postgres"}),
            ),
            (
                "external default",
                lambda data: data["domain_record_authority"].update({"default_mode": "remote"}),
            ),
            (
                "local provider fields",
                lambda data: data["domain_record_authority"]["modes"][0].update(
                    {"provider_id": "fixture.local", "connection_type_id": "fixture.database"}
                ),
            ),
        )
        for label, mutate in cases:
            with self.subTest(label=label):
                data = _manifest_data()
                mutate(data)
                with self.assertRaises(PluginManifestValidationError):
                    PluginManifest.from_source_mapping(data)

    def test_selector_is_required_closed_exact_enum_without_schema_default(self) -> None:
        cases = (
            lambda schema: schema.update({"required": []}),
            lambda schema: schema["properties"]["storage_mode"].update(
                {"enum": ["local", "remote", "other"]}
            ),
            lambda schema: schema["properties"]["storage_mode"].update({"default": "local"}),
            lambda schema: schema.update({"additionalProperties": True}),
        )
        for mutate in cases:
            data = _manifest_data()
            mutate(data["settings_schema"])
            with self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(data)

    def test_external_mode_requires_records_runtime_and_matching_connection_role(self) -> None:
        cases = (
            lambda data: data.update({"domain_record_types": []}),
            lambda data: data.update({"runtime_artifacts": []}),
            lambda data: data.update({"connection_types": []}),
            lambda data: data["connection_types"][0].update(
                {"advertised_roles": ["domain.records.external_authority.v1"]}
            ),
        )
        for mutate in cases:
            data = _manifest_data()
            mutate(data)
            with self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(data)

    def test_external_provider_contract_identity_and_high_risk_are_exact(self) -> None:
        cases = (
            lambda provided: provided.update({"risk_class": "medium"}),
            lambda provided: provided["contract_references"][0].update(
                {"contract_digest": "sha256:" + "9" * 64}
            ),
            lambda provided: provided.update({"contract_references": []}),
        )
        for mutate in cases:
            data = _manifest_data()
            mutate(data["capabilities"]["provides"][0])
            with self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(data)

    def test_external_provider_ids_are_unique_across_modes(self) -> None:
        data = _manifest_data()
        data["domain_record_authority"]["modes"].append(
            {
                "id": "remote_secondary",
                "kind": "external_provider",
                "provider_id": "fixture.records.remote",
                "connection_type_id": "fixture.database",
            }
        )
        data["settings_schema"]["properties"]["storage_mode"]["enum"].append("remote_secondary")

        with self.assertRaisesRegex(PluginManifestValidationError, "provider ids"):
            PluginManifest.from_source_mapping(data)

    def test_plugin_local_mode_requires_exact_same_manifest_high_risk_contract(self) -> None:
        data = _plugin_local_manifest_data()

        manifest = PluginManifest.from_source_mapping(data)

        assert manifest.domain_record_authority is not None
        mode = manifest.domain_record_authority.modes[0]
        self.assertIs(mode.kind, DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER)
        self.assertEqual(mode.provider_id, "fixture.records.local")
        self.assertIsNone(mode.connection_type_id)

        cases = (
            lambda candidate: candidate["capabilities"].update({"provides": []}),
            lambda candidate: candidate["capabilities"]["provides"][0].update(
                {"risk_class": "medium"}
            ),
            lambda candidate: candidate["capabilities"]["provides"][0]["contract_references"][
                0
            ].update({"contract_digest": "sha256:" + "f" * 64}),
            lambda candidate: candidate["domain_record_authority"]["modes"][0].update(
                {"provider_id": "ai.branespace.fixture.records"}
            ),
            lambda candidate: candidate.update({"runtime_artifacts": []}),
        )
        for mutate in cases:
            with self.subTest(mutate=mutate):
                candidate = _plugin_local_manifest_data()
                mutate(candidate)
                with self.assertRaises(PluginManifestValidationError):
                    PluginManifest.from_source_mapping(candidate)


def _manifest_data() -> dict[str, object]:
    record_type = valid_domain_record_type()
    return {
        "id": "ai.branespace.fixture.records",
        "name": "Fixture Records",
        "version": "1.0.0",
        "type": "feature",
        "entrypoints": {"python": "records_provider:register"},
        "capabilities": {
            "provides": [
                {
                    "name": "domain.records.external_authority",
                    "risk_class": "high",
                    "contract_references": [
                        {
                            "steward_plugin_id": "ai.branespace.core.domain_records",
                            "contract_id": "domain.records.external_authority.v1",
                            "contract_digest": DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
                        }
                    ],
                }
            ],
            "requires": [],
        },
        "brane_types": ["fixture.record", "fixture.record_version"],
        "relation_types": ["fixture.record.has_version", "fixture.record.has_content"],
        "event_types": [
            "fixture.record.created",
            "fixture.record.replaced",
            "fixture.record.tombstoned",
        ],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "storage_mode": {
                    "type": "string",
                    "enum": ["local", "remote"],
                }
            },
            "required": ["storage_mode"],
        },
        "runtime_artifacts": ["records_provider.py"],
        "connection_types": [
            {
                "id": "fixture.database",
                "display_name": "Fixture database",
                "aliases": [],
                "settings_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"endpoint_url": {"type": "string"}},
                    "required": ["endpoint_url"],
                },
                "secret_requirements": {
                    "authority_credential": {
                        "kind": "api_key",
                        "required": True,
                        "display_name": "Authority credential",
                    }
                },
                "advertised_roles": ["domain.records.external_authority"],
                "default_recommended": True,
            }
        ],
        "domain_record_types": [record_type],
        "domain_record_authority": {
            "selector_setting": "/storage_mode",
            "default_mode": "local",
            "modes": [
                {"id": "local", "kind": "core_local"},
                {
                    "id": "remote",
                    "kind": "external_provider",
                    "provider_id": "fixture.records.remote",
                    "connection_type_id": "fixture.database",
                },
            ],
        },
    }


def _plugin_local_manifest_data() -> dict[str, object]:
    data = _manifest_data()
    data["capabilities"] = {
        "provides": [
            {
                "name": "domain.records.plugin_local_authority",
                "risk_class": "high",
                "contract_references": [
                    {
                        "steward_plugin_id": "ai.branespace.core.domain_records",
                        "contract_id": "domain.records.plugin_local_authority.v1",
                        "contract_digest": (DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CONTRACT_DIGEST),
                    }
                ],
            }
        ],
        "requires": [],
    }
    data["connection_types"] = []
    data["settings_schema"]["properties"]["storage_mode"]["enum"] = ["local"]
    data["domain_record_authority"] = {
        "selector_setting": "/storage_mode",
        "default_mode": "local",
        "modes": [
            {
                "id": "local",
                "kind": "plugin_local_provider",
                "provider_id": "fixture.records.local",
            }
        ],
    }
    return data


if __name__ == "__main__":
    unittest.main()
