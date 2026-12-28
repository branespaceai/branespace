from __future__ import annotations

import re
import unittest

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


def invalidate(target: dict, field: str) -> str:
    if field == UNKNOWN_FIELD:
        target[field] = True
        return "contains unknown fields."
    del target[field]
    return f"is missing fields: {field}."


class CapabilityContractPackageDeclarationMatrixTests(unittest.TestCase):
    def assert_invalid_fields(self, section: str | None, fields: tuple[str, ...]) -> None:
        for field in fields:
            with self.subTest(section=section, field=field):
                package = valid_package_value()
                target = package[section] if section else package
                assert isinstance(target, dict)
                detail = invalidate(target, field)
                label = f"contracts.{section}" if section else "contracts item"
                with self.assertRaisesRegex(
                    CapabilityContractDeclarationValidationError,
                    re.escape(f"capabilities.{label} {detail}"),
                ):
                    parse_capability_contract_packages([package])

    def test_package_rejects_every_missing_field(self) -> None:
        self.assert_invalid_fields(None, PACKAGE_FIELDS)

    def test_package_rejects_unknown_field(self) -> None:
        self.assert_invalid_fields(None, (UNKNOWN_FIELD,))

    def test_semantic_profile_rejects_every_missing_field(self) -> None:
        self.assert_invalid_fields("semantic_profile", SEMANTIC_PROFILE_FIELDS)

    def test_semantic_profile_rejects_unknown_field(self) -> None:
        self.assert_invalid_fields("semantic_profile", (UNKNOWN_FIELD,))

    def test_request_and_response_schema_wrappers_reject_every_missing_field(self) -> None:
        for role in ("request_schema", "response_schema"):
            self.assert_invalid_fields(role, SCHEMA_WRAPPER_FIELDS)

    def test_request_and_response_schema_wrappers_reject_unknown_field(self) -> None:
        for role in ("request_schema", "response_schema"):
            self.assert_invalid_fields(role, (UNKNOWN_FIELD,))


REFERENCE_PATHS = ("provides.contract_references", "contract_requirements.accepts")


class CapabilityContractManifestDeclarationMatrixTests(unittest.TestCase):
    def assert_invalid_fields(self, path: str, fields: tuple[str, ...]) -> None:
        for field in fields:
            with self.subTest(path=path, field=field):
                data = valid_manifest_data()
                provided, required = valid_reference(), valid_reference()
                requirement = {"name": "fixture.run", "accepts": [required]}
                data["capabilities"] = {
                    "contracts": [valid_package_value()],
                    "provides": [
                        {
                            "name": "fixture.run",
                            "risk_class": "high",
                            "contract_references": [provided],
                        }
                    ],
                    "requires": ["fixture.run"],
                    "contract_requirements": [requirement],
                }
                target = {
                    "provides.contract_references": provided,
                    "contract_requirements.accepts": required,
                    "contract_requirements": requirement,
                }[path]
                detail = invalidate(target, field)
                with self.assertRaisesRegex(
                    PluginManifestValidationError, re.escape(f"capabilities.{path} item {detail}")
                ):
                    PluginManifest.from_source_mapping(data)

    def test_provided_and_required_references_reject_every_missing_field(self) -> None:
        for path in REFERENCE_PATHS:
            self.assert_invalid_fields(path, REFERENCE_FIELDS)

    def test_provided_and_required_references_reject_unknown_field(self) -> None:
        for path in REFERENCE_PATHS:
            self.assert_invalid_fields(path, (UNKNOWN_FIELD,))

    def test_required_contract_requirement_rejects_every_missing_field(self) -> None:
        self.assert_invalid_fields("contract_requirements", REQUIREMENT_FIELDS)

    def test_required_contract_requirement_rejects_unknown_field(self) -> None:
        self.assert_invalid_fields("contract_requirements", (UNKNOWN_FIELD,))


if __name__ == "__main__":
    unittest.main()
