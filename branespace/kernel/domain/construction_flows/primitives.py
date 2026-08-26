"""Small immutable primitives for ADR-124 construction-flow custody."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from branespace.kernel.domain.capabilities.contract_primitives import (
    DIGEST_PATTERN,
    IDENTIFIER_PATTERN,
    MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES,
    MAX_VERSION_COMPONENT,
    VERSIONED_IDENTIFIER_PATTERN,
)
from branespace.kernel.domain.governance.permissions import RiskClass

CONSTRUCTION_TRANSFORM_CAPABILITY_NAME = "construction.transform"
CONSTRUCTION_TRANSFORM_REQUIRED_RISK_CLASS = RiskClass.HIGH
MAX_CONSTRUCTION_OPERATION_ID_BYTES = 255
MAX_CONSTRUCTION_SOURCE_PORTS = 64
MAX_CONSTRUCTION_STAGES = 32

_SAFE_OPAQUE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/-]*$")


class ConstructionFlowValidationError(ValueError):
    """Raised when construction-flow contract data is malformed."""


class ConstructionFlowTransitionError(RuntimeError):
    """Raised when a one-shot evaluator transition is stale or out of order."""


class ConstructionPlanState(StrEnum):
    READY = "ready"
    BLOCKED = "blocked"


class ConstructionExecutionState(StrEnum):
    AWAITING_SOURCE = "awaiting_source"
    AWAITING_STAGE_REVALIDATION = "awaiting_stage_revalidation"
    AWAITING_STAGE_RESULT = "awaiting_stage_result"
    AWAITING_GATE_REVALIDATION = "awaiting_gate_revalidation"
    AWAITING_GATE_RESULT = "awaiting_gate_result"
    AWAITING_SINK_REVALIDATION = "awaiting_sink_revalidation"
    AWAITING_SINK_RESULT = "awaiting_sink_result"
    SUCCEEDED = "succeeded"
    WITHHELD = "withheld"
    SINK_FAILED = "sink_failed"
    OUTCOME_UNKNOWN = "outcome_unknown"


class ConstructionDisposition(StrEnum):
    SUCCEEDED = "succeeded"
    WITHHELD = "withheld"
    SINK_FAILED = "sink_failed"
    OUTCOME_UNKNOWN = "outcome_unknown"


class ConstructionFailurePolicy(StrEnum):
    WITHHOLD = "withhold"


class ConstructionPlanReason(StrEnum):
    READY = "ready"
    SOURCE_PORT_CLOSED = "source_port_closed"
    SOURCE_SUBJECT_MISMATCH = "source_subject_mismatch"
    PORT_SINK_MISMATCH = "port_sink_mismatch"
    PROFILE_PORT_MISMATCH = "profile_port_mismatch"
    STAGE_ORDINAL_INVALID = "stage_ordinal_invalid"
    STAGE_ID_DUPLICATE = "stage_id_duplicate"
    OPERATOR_PROTOCOL_MISMATCH = "operator_protocol_mismatch"
    OPERATOR_SUBJECT_MISMATCH = "operator_subject_mismatch"
    GATE_SUBJECT_MISMATCH = "gate_subject_mismatch"
    SINK_SUBJECT_MISMATCH = "sink_subject_mismatch"


class ConstructionAdmissionState(StrEnum):
    ADMITTED = "admitted"
    WITHHELD = "withheld"


class ConstructionAdmissionReason(StrEnum):
    CURRENT = "current"
    IDENTITY_DRIFT = "identity_drift"
    AUTHORITY_DENIED = "authority_denied"
    UNAVAILABLE = "unavailable"


class ConstructionSourceFailure(StrEnum):
    FAILED = "source_failed"
    INVALID = "source_invalid"
    CUSTODY_LOST = "custody_lost"
    UNCERTAIN = "source_uncertain"


class ConstructionStageResultState(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    INVALID = "invalid"
    UNCERTAIN = "uncertain"


class ConstructionGateResultState(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    INVALID = "invalid"
    UNCERTAIN = "uncertain"


class ConstructionGateVerdict(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


class ConstructionSinkState(StrEnum):
    WITHHELD = "withheld"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    OUTCOME_UNKNOWN = "outcome_unknown"


class ConstructionWithholdReason(StrEnum):
    SOURCE_FAILED = "source_failed"
    SOURCE_INVALID = "source_invalid"
    CUSTODY_LOST = "custody_lost"
    SOURCE_UNCERTAIN = "source_uncertain"
    OPERATOR_IDENTITY_DRIFT = "operator_identity_drift"
    OPERATOR_AUTHORITY_DENIED = "operator_authority_denied"
    OPERATOR_UNAVAILABLE = "operator_unavailable"
    OPERATOR_FAILED = "operator_failed"
    OPERATOR_INVALID = "operator_invalid"
    OPERATOR_UNCERTAIN = "operator_uncertain"
    GATE_IDENTITY_DRIFT = "gate_identity_drift"
    GATE_AUTHORITY_DENIED = "gate_authority_denied"
    GATE_UNAVAILABLE = "gate_unavailable"
    GATE_DENIED = "gate_denied"
    GATE_FAILED = "gate_failed"
    GATE_INVALID = "gate_invalid"
    GATE_UNCERTAIN = "gate_uncertain"
    APPROVAL_REQUIRED = "approval_required"
    SINK_IDENTITY_DRIFT = "sink_identity_drift"
    SINK_AUTHORITY_DENIED = "sink_authority_denied"
    SINK_UNAVAILABLE = "sink_unavailable"


class ConstructionHandlerShape(StrEnum):
    IMMUTABLE_SUBJECT_TRANSFORM_V1 = "immutable_subject_transform.v1"
    FROZEN_MAPPING_TRANSFORM_V1 = "frozen_mapping_transform.v1"


class ConstructionInitiatorKind(StrEnum):
    HOST = "host"
    PLUGIN = "plugin"


@dataclass(frozen=True, slots=True, repr=False)
class Sha256Digest:
    value: str

    def __post_init__(self) -> None:
        if type(self.value) is not str or DIGEST_PATTERN.fullmatch(self.value) is None:
            raise ConstructionFlowValidationError("value must be a lowercase SHA-256 digest.")

    def __repr__(self) -> str:
        return "<sha256 digest>"


@dataclass(frozen=True, slots=True)
class ConstructionContractIdentity:
    """Opaque exact contract identity; availability and authority are separate."""

    steward_id: str
    contract_id: str
    contract_digest: Sha256Digest

    def __post_init__(self) -> None:
        object.__setattr__(self, "steward_id", require_namespaced_id("steward_id", self.steward_id))
        object.__setattr__(
            self,
            "contract_id",
            require_namespaced_versioned_id("contract_id", self.contract_id),
        )
        require_exact_type("contract_digest", self.contract_digest, Sha256Digest)


@dataclass(frozen=True, slots=True)
class ConstructionAdapterIdentity:
    adapter_id: str
    adapter_revision: Sha256Digest

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "adapter_id",
            require_namespaced_versioned_id("adapter_id", self.adapter_id),
        )
        require_exact_type("adapter_revision", self.adapter_revision, Sha256Digest)


@dataclass(frozen=True, slots=True)
class ConstructionProfileIdentity:
    profile_id: str
    profile_revision: Sha256Digest

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "profile_id",
            require_namespaced_versioned_id("profile_id", self.profile_id),
        )
        require_exact_type("profile_revision", self.profile_revision, Sha256Digest)


@dataclass(frozen=True, slots=True)
class ConstructionAuthorityBinding:
    authority_contract: ConstructionContractIdentity
    scope_commitment: Sha256Digest

    def __post_init__(self) -> None:
        require_exact_type(
            "authority_contract",
            self.authority_contract,
            ConstructionContractIdentity,
        )
        require_exact_type("scope_commitment", self.scope_commitment, Sha256Digest)


@dataclass(frozen=True, slots=True, repr=False)
class ConstructionOperationId:
    value: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", require_opaque_id("operation_id", self.value))

    def __repr__(self) -> str:
        return "<construction operation id>"


@dataclass(frozen=True, slots=True, repr=False)
class ConstructionExecutionId:
    value: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", require_opaque_id("execution_id", self.value))

    def __repr__(self) -> str:
        return "<construction execution id>"


def require_namespaced_id(field_name: str, value: str) -> str:
    snapshot = require_bounded_text(field_name, value, MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES)
    if IDENTIFIER_PATTERN.fullmatch(snapshot) is None:
        raise ConstructionFlowValidationError(f"{field_name} must be a namespaced identifier.")
    return snapshot


def require_namespaced_versioned_id(field_name: str, value: str) -> str:
    snapshot = require_namespaced_id(field_name, value)
    match = VERSIONED_IDENTIFIER_PATTERN.fullmatch(snapshot)
    if match is None or int(match.group("version")) > MAX_VERSION_COMPONENT:
        raise ConstructionFlowValidationError(
            f"{field_name} must end in a supported positive .vN version."
        )
    return snapshot


def require_opaque_id(field_name: str, value: str) -> str:
    snapshot = require_bounded_text(field_name, value, MAX_CONSTRUCTION_OPERATION_ID_BYTES)
    if _SAFE_OPAQUE_ID_PATTERN.fullmatch(snapshot) is None:
        raise ConstructionFlowValidationError(f"{field_name} must be a log-safe ASCII identifier.")
    return snapshot


def require_bounded_text(field_name: str, value: str, maximum_bytes: int) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ConstructionFlowValidationError(f"{field_name} must be non-empty and unpadded.")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ConstructionFlowValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )
    encoded = value.encode("utf-8", errors="strict")
    if len(encoded) > maximum_bytes:
        raise ConstructionFlowValidationError(f"{field_name} exceeds its byte limit.")
    return value


def require_exact_type(field_name: str, value: object, expected: type[object]) -> None:
    if type(value) is not expected:
        raise ConstructionFlowValidationError(
            f"{field_name} must be an exact {expected.__name__} value."
        )
