from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class RiskClass(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"
    PHYSICAL_OBSERVE = "physical.observe"
    PHYSICAL_SIMULATE = "physical.simulate"
    PHYSICAL_ACTUATE = "physical.actuate"
    PHYSICAL_EMERGENCY_STOP = "physical.emergency_stop"


class PermissionValidationError(ValueError):
    """Raised when permission contract data is invalid."""


PERMISSION_EVENT_SOURCE = "kernel.permissions"
PERMISSION_GRANTED_EVENT_TYPE = "kernel.permission.granted"


@dataclass(frozen=True)
class PermissionRequest:
    caller_plugin_id: str
    capability_name: str

    def __post_init__(self) -> None:
        require_non_empty("caller_plugin_id", self.caller_plugin_id)
        require_non_empty("capability_name", self.capability_name)


@dataclass(frozen=True)
class PermissionGrant:
    caller_plugin_id: str
    capability_name: str
    risk_class: RiskClass

    def __post_init__(self) -> None:
        require_non_empty("caller_plugin_id", self.caller_plugin_id)
        require_non_empty("capability_name", self.capability_name)
        object.__setattr__(self, "risk_class", validate_risk_class(self.risk_class))


@dataclass(frozen=True)
class PermissionGrantRecord:
    caller_plugin_id: str
    capability_name: str
    risk_class: RiskClass
    granted_by: str | None
    granted_at: str

    def __post_init__(self) -> None:
        require_non_empty("caller_plugin_id", self.caller_plugin_id)
        require_non_empty("capability_name", self.capability_name)
        object.__setattr__(self, "risk_class", validate_risk_class(self.risk_class))
        if self.granted_by is not None:
            require_non_empty("granted_by", self.granted_by)
        require_non_empty("granted_at", self.granted_at)

    def to_grant(self) -> PermissionGrant:
        return PermissionGrant(
            caller_plugin_id=self.caller_plugin_id,
            capability_name=self.capability_name,
            risk_class=self.risk_class,
        )


@dataclass(frozen=True)
class PermissionDecision:
    request: PermissionRequest
    allowed: bool
    reason: str

    def __post_init__(self) -> None:
        if not isinstance(self.request, PermissionRequest):
            raise PermissionValidationError("request must be a PermissionRequest.")
        if not isinstance(self.allowed, bool):
            raise PermissionValidationError("allowed must be a bool.")
        require_non_empty("reason", self.reason)


def require_non_empty(field_name: str, value: str) -> None:
    if not isinstance(value, str):
        raise PermissionValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise PermissionValidationError(f"{field_name} must not be empty or padded.")


def validate_risk_class(value: RiskClass | str) -> RiskClass:
    if isinstance(value, RiskClass):
        return value
    if isinstance(value, str):
        try:
            return RiskClass(value)
        except ValueError as exc:
            raise PermissionValidationError("risk_class is not supported.") from exc
    raise PermissionValidationError("risk_class must be a string.")
