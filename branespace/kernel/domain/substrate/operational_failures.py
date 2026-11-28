"""Bounded operational facts. Action references carry no execution authority."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass

from branespace.kernel.domain.capabilities.provider_failures import (
    CAPABILITY_PROVIDER_FAILURE_CODES,
)
from branespace.kernel.domain.substrate.branes import RelationTargetType

OPERATIONAL_FAILURE_SOURCE = "kernel.operational_failures"
OPERATIONAL_FAILURE_BRANE_TYPE = "core.operational_failure"
OBSERVED = "core.operational_failure.observed"
RECOVERY_REQUESTED = "core.operational_failure.recovery_requested"
RECOVERY_RESULT = "core.operational_failure.recovery_result"
RESOLVED = "core.operational_failure.resolved"
RECOVERY_OPTIONS_UPDATED = "core.operational_failure.recovery_options_updated"
OPERATIONAL_FAILURE_EVENT_TYPES = (
    OBSERVED,
    RECOVERY_REQUESTED,
    RECOVERY_RESULT,
    RESOLVED,
    RECOVERY_OPTIONS_UPDATED,
)
DIAGNOSTIC_CODES = CAPABILITY_PROVIDER_FAILURE_CODES | {
    "operation_failed",
    "response_invalid",
    "plugin_unavailable",
    "permission_unavailable",
    "indexing_failed",
    "index_cleanup_required",
    "index_cleanup_unconfirmed",
    "indexing_outcome_unknown",
    "tool_outcome_unknown",
    "recovery_failed",
    "recovery_unavailable",
    "outcome_unconfirmed",
    "memory_index_unconfirmed",
    "memory_layout_table_unconfirmed",
    "memory_layout_grant_unconfirmed",
}
RECOVERY_LABEL_KEYS = frozenset(
    {
        "retry_indexing",
        "clean_unused_index",
        "check_index_cleanup",
        "rebuild_index",
        "check_indexing_outcome",
        "check_request_outcome",
        "check_memory_native_step",
        "finish_connection_setup",
        "open_settings",
        "disable_plugin",
    }
)
_IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/-]{0,511}\Z")

REPORTING_ACKNOWLEDGED = "core.operational_reporting.gap_acknowledged"
REPORTING_SOURCE = "kernel.operational_reporting"
REPORTING_BRANE_TYPE = "core.operational_reporting.acknowledgement"
REPORTING_STAGES = frozenset({"unknown", "capture", "observation", "resolution"})


def reporting_gap_id(value):
    if type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("reporting gap identity is invalid")
    return value


class OperationalFailureConflict(ValueError):
    """The observed failure or recovery binding has changed."""


class OperationalStatusUnavailable(RuntimeError):
    """The projection cannot prove a complete current operational status."""


def identity(value: str) -> None:
    if type(value) is not str or _IDENTITY.fullmatch(value) is None:
        raise ValueError("operational identity is invalid")


def revision(value: int, *, minimum: int = 0) -> None:
    if type(value) is not int or not minimum <= value < 2**53:
        raise ValueError("operational revision is invalid")


@dataclass(frozen=True, slots=True)
class FailureEvidence:
    target_type: RelationTargetType
    target_id: str
    revision: str = "1"

    def __post_init__(self) -> None:
        object.__setattr__(self, "target_type", RelationTargetType(self.target_type))
        identity(self.target_id)
        identity(self.revision)


def validate_evidence(evidence: tuple[FailureEvidence, ...]) -> None:
    if (
        type(evidence) is not tuple
        or not 1 <= len(evidence) <= 8
        or any(type(item) is not FailureEvidence for item in evidence)
        or len({(item.target_type, item.target_id) for item in evidence}) != len(evidence)
    ):
        raise ValueError("operational evidence is invalid")


@dataclass(frozen=True, slots=True)
class RecoveryAction:
    action_id: str
    capability_id: str
    plugin_id: str
    binding_id: str
    target_id: str
    label_key: str
    mode: str = "retry"
    expected_revision: int = 0

    def __post_init__(self) -> None:
        for value in (
            self.action_id,
            self.capability_id,
            self.plugin_id,
            self.binding_id,
            self.target_id,
        ):
            identity(value)
        if self.label_key not in RECOVERY_LABEL_KEYS or self.mode not in (
            "retry",
            "reconcile",
            "abandon",
        ):
            raise ValueError("operational recovery action is invalid")
        revision(self.expected_revision)


@dataclass(frozen=True, slots=True)
class FailureObservation:
    problem_key: str
    plugin_id: str
    operation: str
    scope_id: str
    diagnostic_code: str
    evidence: tuple[FailureEvidence, ...]
    actions: tuple[RecoveryAction, ...] = ()
    outcome: str = "failed"

    def __post_init__(self) -> None:
        for value in (self.problem_key, self.plugin_id, self.operation, self.scope_id):
            identity(value)
        if self.diagnostic_code not in DIAGNOSTIC_CODES:
            raise ValueError("operational diagnostic code is invalid")
        if self.outcome not in ("failed", "outcome_unknown"):
            raise ValueError("operational outcome is invalid")
        validate_evidence(self.evidence)
        if (
            type(self.actions) is not tuple
            or len(self.actions) > 4
            or any(type(item) is not RecoveryAction for item in self.actions)
            or len({item.action_id for item in self.actions}) != len(self.actions)
        ):
            raise ValueError("operational actions are invalid")
        if len(json.dumps(self.payload(), ensure_ascii=False).encode()) > 8192:
            raise ValueError("operational metadata exceeds its bound")

    def payload(self) -> dict:
        return json.loads(json.dumps(asdict(self)))

    @property
    def receipt_id(self) -> str:
        # Source revisions identify facts; diagnosis and polling do not create facts.
        value = [self.problem_key, [asdict(item) for item in self.evidence]]
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    @classmethod
    def from_payload(cls, payload: dict) -> FailureObservation:
        values = dict(payload)
        values["evidence"] = tuple(FailureEvidence(**item) for item in values["evidence"])
        values["actions"] = tuple(RecoveryAction(**item) for item in values["actions"])
        return cls(**values)


@dataclass(frozen=True, slots=True)
class RecoveryRequest:
    request_id: str
    failure_id: str
    expected_revision: int
    observation_revision: int
    action: RecoveryAction
    operation_id: str
    status: str = "pending"
    evidence: tuple[FailureEvidence, ...] = ()
    resolution_applied: bool = False

    def __post_init__(self) -> None:
        for value in (self.request_id, self.failure_id, self.operation_id):
            identity(value)
        revision(self.expected_revision, minimum=1)
        revision(self.observation_revision, minimum=1)
        if type(self.action) is not RecoveryAction or self.status not in (
            "pending",
            "failed",
            "outcome_unknown",
            "succeeded",
            "inconclusive",
        ):
            raise ValueError("operational recovery request is invalid")
        if self.status == "pending":
            if self.evidence or self.resolution_applied:
                raise ValueError("pending recovery cannot have a result")
        else:
            validate_evidence(self.evidence)
        if type(self.resolution_applied) is not bool or (
            self.resolution_applied and self.status != "succeeded"
        ):
            raise ValueError("operational recovery resolution is invalid")

    def payload(self) -> dict:
        return json.loads(json.dumps(asdict(self)))

    @classmethod
    def from_payload(cls, payload: dict) -> RecoveryRequest:
        values = dict(payload)
        values["action"] = RecoveryAction(**values["action"])
        values["evidence"] = tuple(FailureEvidence(**item) for item in values["evidence"])
        return cls(**values)


@dataclass(frozen=True, slots=True)
class RecoveryClaim:
    request: RecoveryRequest
    claimed: bool


@dataclass(frozen=True, slots=True)
class OperationalFailure:
    failure_id: str
    observation: FailureObservation
    revision: int
    observation_revision: int
    active: bool
    first_observed_at: str
    last_observed_at: str
    event_id: str
    event_sequence: int
    previous_failure_id: str | None = None
    last_request: RecoveryRequest | None = None

    def __post_init__(self) -> None:
        identity(self.failure_id)
        identity(self.event_id)
        if self.previous_failure_id is not None:
            identity(self.previous_failure_id)
        revision(self.revision, minimum=1)
        revision(self.observation_revision, minimum=1)
        revision(self.event_sequence, minimum=1)
        if self.observation_revision > self.revision or type(self.active) is not bool:
            raise ValueError("operational failure revision is invalid")
        if type(self.observation) is not FailureObservation:
            raise ValueError("operational observation is invalid")
        if self.last_request is not None and (
            type(self.last_request) is not RecoveryRequest
            or self.last_request.failure_id != self.failure_id
        ):
            raise ValueError("operational recovery belongs to a different failure")
        for value in (self.first_observed_at, self.last_observed_at):
            if type(value) is not str or not value or len(value) > 40:
                raise ValueError("operational observation time is invalid")

    @property
    def problem_key(self) -> str:
        return self.observation.problem_key

    @property
    def plugin_id(self) -> str:
        return self.observation.plugin_id

    @property
    def operation(self) -> str:
        return self.observation.operation

    @property
    def scope_id(self) -> str:
        return self.observation.scope_id

    @property
    def diagnostic_code(self) -> str:
        return self.observation.diagnostic_code

    @property
    def evidence(self) -> tuple[FailureEvidence, ...]:
        return self.observation.evidence

    @property
    def actions(self) -> tuple[RecoveryAction, ...]:
        return self.observation.actions

    @property
    def outcome(self) -> str:
        return self.observation.outcome

    def payload(self) -> dict:
        return json.loads(json.dumps(asdict(self)))

    @classmethod
    def from_payload(cls, payload: dict) -> OperationalFailure:
        values = dict(payload)
        values["observation"] = FailureObservation.from_payload(values["observation"])
        if values["last_request"] is not None:
            values["last_request"] = RecoveryRequest.from_payload(values["last_request"])
        return cls(**values)
