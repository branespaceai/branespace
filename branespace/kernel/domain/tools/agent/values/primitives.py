from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime

from branespace.kernel.domain.capabilities.contract_primitives import (
    IDENTIFIER_PATTERN,
    VERSIONED_IDENTIFIER_PATTERN,
)

ARGUMENTS_SCHEMA_ID = "agent.tool.arguments_schema.v1"
BOUND_TOOL_DEFINITION_SCHEMA_ID = "agent.run.sequential.bound_tool_definition.v1"
MAX_SELECTED_TOOLS = 32
MAX_CATALOG_TOOLS = 128
MAX_SCHEMA_BYTES = 16_384
MAX_SCHEMA_DEPTH = 8
MAX_SCHEMA_NODES = 256
MAX_SCHEMA_PROPERTIES = 64
MAX_PROPERTY_NAME_BYTES = 128
MAX_ENUM_MEMBERS = 32
MAX_ENUM_MEMBER_BYTES = 4_096
MAX_ARRAY_ITEMS = 256
MAX_ARGUMENT_BYTES = 65_536
MAX_RESULT_BYTES = 65_536
MAX_VALUE_DEPTH = 16
MAX_VALUE_NODES = 4_096
MAX_DEFINITION_SET_BYTES = 524_288
MAX_TOOL_RESULT_BUDGET_BYTES = 262_144
MAX_PROPOSALS = 32
MAX_TOOL_CALLS = 32
MAX_WEB_TOOL_REVIEW_SECONDS = 12 * 60 * 60
MAX_OPERATION_APPROVAL_SECONDS = 120
MAX_TOOL_OPERATION_SECONDS = 60
MAX_CATALOG_AGE_SECONDS = 300
SIGNED_64_MIN = -(2**63)
SIGNED_64_MAX = 2**63 - 1

DIGEST_PATTERN = re.compile(r"sha256:[0-9a-f]{64}\Z")
TOOL_ALIAS_PATTERN = re.compile(r"tool_(?:000[1-9]|00[12][0-9]|003[0-2])\Z")


class AgentToolContractValidationError(ValueError):
    """A fixed, content-free failure; never include rejected input in diagnostics."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def require_digest(value: object) -> str:
    if not isinstance(value, str) or DIGEST_PATTERN.fullmatch(value) is None:
        raise AgentToolContractValidationError("invalid_digest")
    return value


def require_correlation_id(value: object) -> str:
    if not isinstance(value, str) or len(value) != 36:
        raise AgentToolContractValidationError("invalid_correlation")
    try:
        canonical = str(uuid.UUID(value))
    except ValueError:
        raise AgentToolContractValidationError("invalid_correlation") from None
    if canonical != value:
        raise AgentToolContractValidationError("invalid_correlation")
    return value


def require_tool_alias(value: object) -> str:
    if not isinstance(value, str) or TOOL_ALIAS_PATTERN.fullmatch(value) is None:
        raise AgentToolContractValidationError("unknown_tool_alias")
    return value


def require_identifier(value: object, *, versioned: bool = False) -> str:
    if (
        not isinstance(value, str)
        or len(value) > 255
        or IDENTIFIER_PATTERN.fullmatch(value) is None
    ):
        raise AgentToolContractValidationError("invalid_identifier")
    if versioned and VERSIONED_IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise AgentToolContractValidationError("invalid_identifier")
    return value


def tool_timestamp(value: object) -> datetime:
    if not isinstance(value, str) or len(value) != 20:
        raise AgentToolContractValidationError("invalid_tool_timestamp")
    try:
        instant = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise AgentToolContractValidationError("invalid_tool_timestamp") from None
    if instant.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise AgentToolContractValidationError("invalid_tool_timestamp")
    return instant
