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


@dataclass(frozen=True)
class PermissionRequest:
    caller_plugin_id: str
    capability_name: str
    risk_class: RiskClass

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


@dataclass(frozen=True)
class PermissionDecision:
    request: PermissionRequest
    allowed: bool
    reason: str

    def __post_init__(self) -> None:
        require_non_empty("reason", self.reason)


def require_non_empty(field_name: str, value: str) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise ValueError(f"{field_name} must not be empty or padded.")
