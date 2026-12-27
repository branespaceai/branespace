from __future__ import annotations

import unittest
from contextlib import contextmanager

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

from .test_plugin_domain_record_types_manifest import manifest_data as record_manifest_data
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

    @contextmanager
    def _invalid(self, case: str, data: dict[str, object]):
        with self.subTest(case=case):
            yield data
            with self.assertRaises(PluginManifestValidationError):
                PluginManifest.from_source_mapping(data)

    def test_declaration_and_modes_are_closed_and_local_mode_is_the_default(self) -> None:
        with self._invalid("unknown declaration field", _manifest_data()) as data:
            data["domain_record_authority"]["backend"] = "postgres"
        with self._invalid("external default", _manifest_data()) as data:
            data["domain_record_authority"]["default_mode"] = "remote"
        with self._invalid("local provider fields", _manifest_data()) as data:
            data["domain_record_authority"]["modes"][0].update(
                provider_id="fixture.local", connection_type_id="fixture.database"
            )

    def test_selector_is_required_closed_exact_enum_without_schema_default(self) -> None:
        with self._invalid("optional selector", _manifest_data()) as data:
            data["settings_schema"]["required"] = []
        with self._invalid("unknown mode", _manifest_data()) as data:
            data["settings_schema"]["properties"]["storage_mode"]["enum"] = [
                "local",
                "remote",
                "other",
            ]
        with self._invalid("schema default", _manifest_data()) as data:
            data["settings_schema"]["properties"]["storage_mode"]["default"] = "local"
        with self._invalid("open schema", _manifest_data()) as data:
            data["settings_schema"]["additionalProperties"] = True

    def test_external_mode_requires_records_runtime_and_matching_connection_role(self) -> None:
        for field in ("domain_record_types", "runtime_artifacts", "connection_types"):
            with self._invalid(field, _manifest_data()) as data:
                data[field] = []
        with self._invalid("wrong connection role", _manifest_data()) as data:
            data["connection_types"][0]["advertised_roles"] = [
                "domain.records.external_authority.v1"
            ]

    def test_external_provider_contract_identity_and_high_risk_are_exact(self) -> None:
        with self._invalid("medium risk", _manifest_data()) as data:
            data["capabilities"]["provides"][0]["risk_class"] = "medium"
        with self._invalid("wrong digest", _manifest_data()) as data:
            reference = data["capabilities"]["provides"][0]["contract_references"][0]
            reference["contract_digest"] = "sha256:" + "9" * 64
        with self._invalid("missing reference", _manifest_data()) as data:
            data["capabilities"]["provides"][0]["contract_references"] = []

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

        with self._invalid("missing capability", _plugin_local_manifest_data()) as data:
            data["capabilities"]["provides"] = []
        with self._invalid("medium risk", _plugin_local_manifest_data()) as data:
            data["capabilities"]["provides"][0]["risk_class"] = "medium"
        with self._invalid("wrong digest", _plugin_local_manifest_data()) as data:
            reference = data["capabilities"]["provides"][0]["contract_references"][0]
            reference["contract_digest"] = "sha256:" + "f" * 64
        with self._invalid("wrong provider", _plugin_local_manifest_data()) as data:
            data["domain_record_authority"]["modes"][0]["provider_id"] = (
                "ai.branespace.fixture.records"
            )
        with self._invalid("missing runtime", _plugin_local_manifest_data()) as data:
            data["runtime_artifacts"] = []


def _manifest_data() -> dict[str, object]:
    record_type = valid_domain_record_type()
    return {
        **record_manifest_data(),
        "version": "1.0.0",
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
