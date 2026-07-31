from __future__ import annotations

import unittest
from copy import deepcopy
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractDeclarationValidationError,
)
from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    PluginManifestValidationError,
)
from tests.support.capabilities.capability_contract_fixture import (
    valid_manifest_data,
    valid_package_value,
    valid_reference,
)

PACKAGE_FIELDS = (
    "contract_id",
    "capability_name",
    "semantic_profile",
    "request_schema",
    "response_schema",
)
SEMANTIC_PROFILE_FIELDS = ("profile_id", "media_type", "document")
SCHEMA_WRAPPER_FIELDS = ("schema_id", "schema_language", "schema")
REFERENCE_FIELDS = ("steward_plugin_id", "contract_id", "contract_digest")
REQUIREMENT_FIELDS = ("name", "accepts")
UNKNOWN_FIELD = "unexpected_adr117_field"


class CapabilityContractPackageDeclarationMatrixTests(unittest.TestCase):
    def test_package_rejects_every_missing_field(self) -> None:
        for field_name in PACKAGE_FIELDS:
            package = valid_package_value()
            del package[field_name]

            with (
                self.subTest(field_name=field_name),
                self.assertRaisesRegex(
                    CapabilityContractDeclarationValidationError,
                    rf"capabilities\.contracts item is missing fields: {field_name}\.",
                ),
            ):
                parse_capability_contract_packages([package])

    def test_package_rejects_unknown_field(self) -> None:
        package = valid_package_value()
        package[UNKNOWN_FIELD] = True

        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            r"capabilities\.contracts item contains unknown fields\.",
        ):
            parse_capability_contract_packages([package])

    def test_semantic_profile_rejects_every_missing_field(self) -> None:
        for field_name in SEMANTIC_PROFILE_FIELDS:
            package = valid_package_value()
            semantic_profile = package["semantic_profile"]
            assert isinstance(semantic_profile, dict)
            del semantic_profile[field_name]

            with (
                self.subTest(field_name=field_name),
                self.assertRaisesRegex(
                    CapabilityContractDeclarationValidationError,
                    rf"capabilities\.contracts\.semantic_profile is missing fields: "
                    rf"{field_name}\.",
                ),
            ):
                parse_capability_contract_packages([package])

    def test_semantic_profile_rejects_unknown_field(self) -> None:
        package = valid_package_value()
        semantic_profile = package["semantic_profile"]
        assert isinstance(semantic_profile, dict)
        semantic_profile[UNKNOWN_FIELD] = True

        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            r"capabilities\.contracts\.semantic_profile contains unknown fields\.",
        ):
            parse_capability_contract_packages([package])

    def test_request_and_response_schema_wrappers_reject_every_missing_field(self) -> None:
        for role in ("request", "response"):
            for field_name in SCHEMA_WRAPPER_FIELDS:
                package = valid_package_value()
                schema_wrapper = package[f"{role}_schema"]
                assert isinstance(schema_wrapper, dict)
                del schema_wrapper[field_name]

                with (
                    self.subTest(role=role, field_name=field_name),
                    self.assertRaisesRegex(
                        CapabilityContractDeclarationValidationError,
                        rf"capabilities\.contracts\.{role}_schema is missing fields: "
                        rf"{field_name}\.",
                    ),
                ):
                    parse_capability_contract_packages([package])

    def test_request_and_response_schema_wrappers_reject_unknown_field(self) -> None:
        for role in ("request", "response"):
            package = valid_package_value()
            schema_wrapper = package[f"{role}_schema"]
            assert isinstance(schema_wrapper, dict)
            schema_wrapper[UNKNOWN_FIELD] = True

            with (
                self.subTest(role=role),
                self.assertRaisesRegex(
                    CapabilityContractDeclarationValidationError,
                    rf"capabilities\.contracts\.{role}_schema contains unknown fields\.",
                ),
            ):
                parse_capability_contract_packages([package])


class CapabilityContractManifestDeclarationMatrixTests(unittest.TestCase):
    def test_provided_and_required_references_reject_every_missing_field(self) -> None:
        for path in ("provided", "required"):
            for field_name in REFERENCE_FIELDS:
                manifest_data = valid_contract_manifest_data()
                reference = reference_at_path(manifest_data, path=path)
                del reference[field_name]

                with (
                    self.subTest(path=path, field_name=field_name),
                    self.assertRaisesRegex(
                        PluginManifestValidationError,
                        rf"{reference_field_name(path)} item is missing fields: {field_name}\.",
                    ),
                ):
                    PluginManifest.from_source_mapping(manifest_data)

    def test_provided_and_required_references_reject_unknown_field(self) -> None:
        for path in ("provided", "required"):
            manifest_data = valid_contract_manifest_data()
            reference = reference_at_path(manifest_data, path=path)
            reference[UNKNOWN_FIELD] = True

            with (
                self.subTest(path=path),
                self.assertRaisesRegex(
                    PluginManifestValidationError,
                    rf"{reference_field_name(path)} item contains unknown fields\.",
                ),
            ):
                PluginManifest.from_source_mapping(manifest_data)

    def test_required_contract_requirement_rejects_every_missing_field(self) -> None:
        for field_name in REQUIREMENT_FIELDS:
            manifest_data = valid_contract_manifest_data()
            requirement = contract_requirement(manifest_data)
            del requirement[field_name]

            with (
                self.subTest(field_name=field_name),
                self.assertRaisesRegex(
                    PluginManifestValidationError,
                    rf"capabilities\.contract_requirements item is missing fields: "
                    rf"{field_name}\.",
                ),
            ):
                PluginManifest.from_source_mapping(manifest_data)

    def test_required_contract_requirement_rejects_unknown_field(self) -> None:
        manifest_data = valid_contract_manifest_data()
        requirement = contract_requirement(manifest_data)
        requirement[UNKNOWN_FIELD] = True

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            r"capabilities\.contract_requirements item contains unknown fields\.",
        ):
            PluginManifest.from_source_mapping(manifest_data)


def valid_contract_manifest_data() -> dict[str, Any]:
    data = deepcopy(valid_manifest_data())
    data["capabilities"] = {
        "contracts": [valid_package_value()],
        "provides": [
            {
                "name": "fixture.run",
                "risk_class": "high",
                "contract_references": [valid_reference()],
            }
        ],
        "requires": ["fixture.run"],
        "contract_requirements": [
            {
                "name": "fixture.run",
                "accepts": [valid_reference()],
            }
        ],
    }
    return data


def reference_at_path(manifest_data: dict[str, Any], *, path: str) -> dict[str, Any]:
    capabilities = manifest_data["capabilities"]
    if path == "provided":
        return capabilities["provides"][0]["contract_references"][0]
    if path == "required":
        return capabilities["contract_requirements"][0]["accepts"][0]
    raise AssertionError(f"unsupported fixture path: {path}")


def reference_field_name(path: str) -> str:
    if path == "provided":
        return r"capabilities\.provides\.contract_references"
    if path == "required":
        return r"capabilities\.contract_requirements\.accepts"
    raise AssertionError(f"unsupported fixture path: {path}")


def contract_requirement(manifest_data: dict[str, Any]) -> dict[str, Any]:
    return manifest_data["capabilities"]["contract_requirements"][0]


if __name__ == "__main__":
    unittest.main()
