from __future__ import annotations

import unittest
from collections.abc import Iterator, Mapping

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractReference,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import (
    MAX_CAPABILITY_CONTRACT_AGGREGATE_BYTES,
    MAX_CAPABILITY_CONTRACT_ARRAY_ITEMS,
    MAX_CAPABILITY_CONTRACT_ENUM_STRING_BYTES,
    MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES,
    MAX_CAPABILITY_CONTRACT_PACKAGES,
    MAX_CAPABILITY_CONTRACT_PROPERTY_NAME_BYTES,
    MAX_CAPABILITY_CONTRACT_REFERENCES,
    MAX_CAPABILITY_CONTRACT_REFERENCES_PER_DECLARATION,
    MAX_CAPABILITY_CONTRACT_REQUIREMENTS,
    MAX_CAPABILITY_CONTRACT_SCHEMA_BYTES,
    MAX_CAPABILITY_CONTRACT_SCHEMA_DEPTH,
    MAX_CAPABILITY_CONTRACT_SCHEMA_ENUM_MEMBERS,
    MAX_CAPABILITY_CONTRACT_SCHEMA_NODES,
    MAX_CAPABILITY_CONTRACT_SCHEMA_PROPERTIES,
    MAX_CAPABILITY_CONTRACT_SCHEMA_REQUIRED_NAMES,
    MAX_CAPABILITY_CONTRACT_SEMANTIC_PROFILE_BYTES,
    MAX_CAPABILITY_CONTRACT_STRING_LENGTH,
    MAX_VERSION_COMPONENT,
    SIGNED_64_MAX,
    SIGNED_64_MIN,
    CapabilityContractDeclarationValidationError,
)
from tests.support.capabilities.capability_contract_fixture import (
    contract_schema,
    nested_array_schema,
    object_schema,
)


class CapabilityContractDeclarationCountLimitTests(unittest.TestCase):
    def test_normative_limit_constants_are_stable(self) -> None:
        self.assertEqual(MAX_CAPABILITY_CONTRACT_PACKAGES, 32)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_REQUIREMENTS, 32)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_REFERENCES_PER_DECLARATION, 32)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_REFERENCES, 256)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES, 255)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_SEMANTIC_PROFILE_BYTES, 32_768)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_SCHEMA_BYTES, 65_536)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_AGGREGATE_BYTES, 196_608)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_SCHEMA_DEPTH, 16)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_SCHEMA_NODES, 512)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_SCHEMA_PROPERTIES, 128)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_SCHEMA_REQUIRED_NAMES, 128)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_SCHEMA_ENUM_MEMBERS, 128)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_PROPERTY_NAME_BYTES, 128)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_ENUM_STRING_BYTES, 4_096)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_STRING_LENGTH, 3_145_728)
        self.assertEqual(MAX_CAPABILITY_CONTRACT_ARRAY_ITEMS, 10_000)
        self.assertEqual(MAX_VERSION_COMPONENT, 2_147_483_647)
        self.assertEqual(SIGNED_64_MIN, -(2**63))
        self.assertEqual(SIGNED_64_MAX, 2**63 - 1)


class CapabilityContractByteAndIdentityLimitTests(unittest.TestCase):
    def test_identifier_accepts_255_utf8_bytes_and_rejects_256(self) -> None:
        accepted = "a" + "b" * 254
        rejected = accepted + "b"
        self.assertEqual(len(accepted.encode("utf-8")), 255)
        self.assertEqual(len(rejected.encode("utf-8")), 256)

        reference = CapabilityContractReference(
            steward_plugin_id=accepted,
            contract_id="fixture.run.v1",
            contract_digest="sha256:" + "a" * 64,
        )
        self.assertEqual(reference.steward_plugin_id, accepted)
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "identifier byte limit",
        ):
            CapabilityContractReference(
                steward_plugin_id=rejected,
                contract_id="fixture.run.v1",
                contract_digest="sha256:" + "a" * 64,
            )


class CapabilityContractSchemaStructuralLimitTests(unittest.TestCase):
    def assert_schema_limit(self, accepted, rejected, pattern: str) -> None:
        contract_schema(accepted)
        with self.assertRaisesRegex(CapabilityContractDeclarationValidationError, pattern):
            contract_schema(rejected)

    def test_schema_depth_accepts_16_and_rejects_17(self) -> None:
        accepted = nested_array_schema(depth=16)
        rejected = nested_array_schema(depth=17)
        self.assert_schema_limit(accepted, rejected, "schema depth limit")

    def test_object_properties_accepts_128_and_rejects_129(self) -> None:
        accepted = object_schema(property_count=128)
        rejected = object_schema(property_count=129)
        self.assert_schema_limit(accepted, rejected, "property limit")

    def test_every_signed_64_constraint_rejects_both_out_of_range_values(self) -> None:
        for field_name in ("minimum", "maximum", "const"):
            for value in (SIGNED_64_MIN - 1, SIGNED_64_MAX + 1):
                with (
                    self.subTest(field_name=field_name, value=value),
                    self.assertRaises(CapabilityContractDeclarationValidationError),
                ):
                    contract_schema({"type": "integer", field_name: value})


class CapabilityContractDirectMappingIntegrityTests(unittest.TestCase):
    def test_canonical_json_rejects_duplicate_keys_from_custom_mapping(self) -> None:
        with self.assertRaisesRegex(
            CapabilityContractDeclarationValidationError,
            "JSON-compatible",
        ):
            canonical_json_bytes(DuplicateKeyMapping())


class DuplicateKeyMapping(Mapping[str, int]):
    def __getitem__(self, key: str) -> int:
        if key == "duplicate":
            return 2
        raise KeyError(key)

    def __iter__(self) -> Iterator[str]:
        return iter(("duplicate", "duplicate"))

    def __len__(self) -> int:
        return 2

    def items(self) -> Iterator[tuple[str, int]]:
        return iter((("duplicate", 1), ("duplicate", 2)))


if __name__ == "__main__":
    unittest.main()
