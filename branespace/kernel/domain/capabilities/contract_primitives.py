from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

CAPABILITY_CONTRACT_SCHEMA_LANGUAGE = "branespace.closed_json_schema.v1"
CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE = "text/markdown;charset=utf-8"
CANONICAL_JSON_PROTOCOL = "branespace.canonical_json.v1"
SEMANTIC_PROFILE_DIGEST_PROTOCOL = "branespace.capability_semantic_profile_digest.v1"
CONTRACT_SCHEMA_DIGEST_PROTOCOL = "branespace.capability_contract_schema_digest.v1"
CAPABILITY_CONTRACT_DIGEST_PROTOCOL = "branespace.capability_contract_digest.v1"

MAX_CAPABILITY_CONTRACT_PACKAGES = 32
MAX_CAPABILITY_CONTRACT_REQUIREMENTS = 32
MAX_CAPABILITY_CONTRACT_REFERENCES_PER_DECLARATION = 32
MAX_CAPABILITY_CONTRACT_REFERENCES = 256
MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES = 255
MAX_CAPABILITY_CONTRACT_SEMANTIC_PROFILE_BYTES = 32_768
MAX_CAPABILITY_CONTRACT_SCHEMA_BYTES = 65_536
MAX_CAPABILITY_CONTRACT_AGGREGATE_BYTES = 196_608
MAX_CAPABILITY_CONTRACT_SCHEMA_DEPTH = 16
MAX_CAPABILITY_CONTRACT_SCHEMA_NODES = 512
MAX_CAPABILITY_CONTRACT_SCHEMA_PROPERTIES = 128
MAX_CAPABILITY_CONTRACT_SCHEMA_REQUIRED_NAMES = 128
MAX_CAPABILITY_CONTRACT_SCHEMA_ENUM_MEMBERS = 128
MAX_CAPABILITY_CONTRACT_PROPERTY_NAME_BYTES = 128
MAX_CAPABILITY_CONTRACT_ENUM_STRING_BYTES = 4_096
MAX_CAPABILITY_CONTRACT_STRING_LENGTH = 1_048_576
MAX_CAPABILITY_CONTRACT_ARRAY_ITEMS = 10_000
MAX_VERSION_COMPONENT = 2_147_483_647

SIGNED_64_MIN = -(2**63)
SIGNED_64_MAX = 2**63 - 1

IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
VERSIONED_IDENTIFIER_PATTERN = re.compile(r"^(?P<prefix>.+)\.v(?P<version>[1-9][0-9]*)$")
DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")

CAPABILITY_CONTRACT_PACKAGE_FIELDS = frozenset(
    {
        "contract_id",
        "capability_name",
        "semantic_profile",
        "request_schema",
        "response_schema",
    }
)
SEMANTIC_PROFILE_FIELDS = frozenset({"profile_id", "media_type", "document"})
CONTRACT_SCHEMA_FIELDS = frozenset({"schema_id", "schema_language", "schema"})
CONTRACT_REFERENCE_FIELDS = frozenset({"steward_plugin_id", "contract_id", "contract_digest"})
CONTRACT_REQUIREMENT_FIELDS = frozenset({"name", "accepts"})

OBJECT_SCHEMA_FIELDS = frozenset({"type", "properties", "required", "additionalProperties"})
ARRAY_SCHEMA_FIELDS = frozenset({"type", "items", "minItems", "maxItems"})
STRING_SCHEMA_FIELDS = frozenset({"type", "minLength", "maxLength", "const", "enum", "unpadded"})
INTEGER_SCHEMA_FIELDS = frozenset({"type", "minimum", "maximum", "const"})
BOOLEAN_OR_NULL_SCHEMA_FIELDS = frozenset({"type", "const"})
SCHEMA_NODE_FIELDS = (
    OBJECT_SCHEMA_FIELDS
    | ARRAY_SCHEMA_FIELDS
    | STRING_SCHEMA_FIELDS
    | INTEGER_SCHEMA_FIELDS
    | BOOLEAN_OR_NULL_SCHEMA_FIELDS
)

UNPADDED_WHITESPACE_CODE_POINTS = frozenset(
    {
        *range(0x0009, 0x000E),
        *range(0x001C, 0x0021),
        0x0085,
        0x00A0,
        0x1680,
        *range(0x2000, 0x200B),
        0x2028,
        0x2029,
        0x202F,
        0x205F,
        0x3000,
    }
)
UNPADDED_WHITESPACE = "".join(chr(value) for value in UNPADDED_WHITESPACE_CODE_POINTS)


class CapabilityContractDeclarationValidationError(ValueError):
    """Raised when capability contract declaration data is invalid."""


class CapabilityContractInstanceValidationError(ValueError):
    """Raised when a value does not satisfy a capability contract schema."""


class CapabilityContractInstanceBudgetExceeded(ValueError):
    """Raised when finite instance-validation work limits are exhausted."""


class CapabilityContractSchemaRole(StrEnum):
    REQUEST = "request"
    RESPONSE = "response"


class CapabilityContractReferenceDirection(StrEnum):
    PROVIDES = "provides"
    REQUIRES = "requires"


@dataclass
class _SchemaValidationState:
    nodes: int = 0


@dataclass
class _InstanceValidationState:
    nodes: int = 0
    string_utf8_bytes: int = 0
    array_items: int = 0


@dataclass
class _CanonicalByteLimitState:
    maximum: int
    field_name: str
    count: int = 0

    def consume(self, amount: int) -> None:
        self.count += amount
        if self.count > self.maximum:
            raise CapabilityContractDeclarationValidationError(
                f"{self.field_name} exceeds the byte limit."
            )
