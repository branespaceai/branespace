from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

MEMORY_SCOPE_PROFILE_SCHEMA_ID = "memory.operation.scope_profile.v1"
MEMORY_RECIPIENT_PROFILE_SCHEMA_ID = "memory.operation.recipient_profile.v1"
MEMORY_DOWNSTREAM_FLOW_PROFILE_SCHEMA_ID = "memory.operation.downstream_flow_profile.v1"
MEMORY_POLICY_PROFILE_SCHEMA_ID = "memory.operation.policy_profile.v1"
MEMORY_LIMITS_PROFILE_SCHEMA_ID = "memory.operation.limits_profile.v1"
MEMORY_DEPENDENCY_PROFILE_SCHEMA_ID = "memory.operation.dependency_profile.v1"
MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_ID = "memory.operation.dependency_profile.v2"
MEMORY_OPERATION_PROFILE_SCHEMA_VERSION = 1
MEMORY_DEPENDENCY_PROFILE_V2_SCHEMA_VERSION = 2

_PROFILE_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_MAX_PROFILE_ID_UTF8_BYTES = 255


class MemoryOperationProfileValidationError(ValueError):
    """Raised when one closed host-authored Memory profile is invalid."""


@dataclass(frozen=True, slots=True)
class MemoryOperationAuthorityCommandResult:
    """Content-free result for one exact Memory authority mutation."""

    app_home: Path
    operation: str
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    provider_id: str
    provider_plugin_id: str
    participant_ordinal: int
    participant_required: bool
    binding_schema_id: str
    binding_digest: str
    authority_scope_schema_id: str
    authority_scope_digest: str
    status: str
    already_granted: bool = False
    reactivated: bool = False
    grant_found: bool = False
    already_revoked: bool = False


@dataclass(frozen=True, slots=True, repr=False)
class MemoryScopeProfile:
    """Stable content-free identity for the Memory corpus/scope plan."""

    memory_scope_id: str

    def __post_init__(self) -> None:
        validate_memory_operation_profile_id("memory_scope_id", self.memory_scope_id)


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRecipientProfile:
    """Stable content-free identity for the authorized recall recipient plan."""

    recipient_id: str

    def __post_init__(self) -> None:
        validate_memory_operation_profile_id("recipient_id", self.recipient_id)


@dataclass(frozen=True, slots=True, repr=False)
class MemoryDownstreamFlowProfile:
    """Stable content-free identity for one admitted Memory data-flow plan."""

    downstream_flow_id: str

    def __post_init__(self) -> None:
        validate_memory_operation_profile_id("downstream_flow_id", self.downstream_flow_id)


@dataclass(frozen=True, slots=True, repr=False)
class MemoryPolicyProfile:
    """Stable content-free identity for one host-owned Memory policy plan."""

    policy_id: str

    def __post_init__(self) -> None:
        validate_memory_operation_profile_id("policy_id", self.policy_id)


@dataclass(frozen=True, slots=True, repr=False)
class MemoryLimitsProfile:
    """Stable content-free identity for one host-owned Memory limits plan."""

    limits_id: str

    def __post_init__(self) -> None:
        validate_memory_operation_profile_id("limits_id", self.limits_id)


def validate_memory_operation_profile_id(field_name: str, value: object) -> str:
    if type(value) is not str or _PROFILE_ID_PATTERN.fullmatch(value) is None:
        raise MemoryOperationProfileValidationError(f"{field_name} is invalid.")
    try:
        byte_count = len(value.encode("utf-8"))
    except UnicodeEncodeError:
        raise MemoryOperationProfileValidationError(f"{field_name} is invalid.") from None
    if byte_count > _MAX_PROFILE_ID_UTF8_BYTES:
        raise MemoryOperationProfileValidationError(f"{field_name} is invalid.")
    return value
