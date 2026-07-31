from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.substrate.json_values import freeze_json_like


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
PERMISSION_REVOKED_EVENT_TYPE = "kernel.permission.revoked"


class PermissionGrantStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"


class PermissionGrantAuditAction(StrEnum):
    GRANTED = "granted"
    REVOKED = "revoked"


PERMISSION_GRANT_AUDIT_PAYLOAD_FIELDS = frozenset(
    {
        "caller_plugin_id",
        "capability_name",
        "risk_class",
    }
)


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
    status: PermissionGrantStatus = PermissionGrantStatus.ACTIVE
    revoked_by: str | None = None
    revoked_at: str | None = None

    def __post_init__(self) -> None:
        require_non_empty("caller_plugin_id", self.caller_plugin_id)
        require_non_empty("capability_name", self.capability_name)
        object.__setattr__(self, "risk_class", validate_risk_class(self.risk_class))
        object.__setattr__(self, "status", validate_grant_status(self.status))
        if self.granted_by is not None:
            require_non_empty("granted_by", self.granted_by)
        require_non_empty("granted_at", self.granted_at)
        if self.revoked_by is not None:
            require_non_empty("revoked_by", self.revoked_by)
        if self.revoked_at is not None:
            require_non_empty("revoked_at", self.revoked_at)
        if self.status is PermissionGrantStatus.ACTIVE and (
            self.revoked_by is not None or self.revoked_at is not None
        ):
            raise PermissionValidationError(
                "active permission grants must not have revoke metadata."
            )
        if self.status is PermissionGrantStatus.REVOKED and self.revoked_at is None:
            raise PermissionValidationError("revoked permission grants require revoked_at.")

    def to_grant(self) -> PermissionGrant:
        if self.status is not PermissionGrantStatus.ACTIVE:
            raise PermissionValidationError("revoked permission grants are not effective.")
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


def permission_grant_audit_action_for_event_type(
    event_type: str,
) -> PermissionGrantAuditAction:
    if event_type == PERMISSION_GRANTED_EVENT_TYPE:
        return PermissionGrantAuditAction.GRANTED
    if event_type == PERMISSION_REVOKED_EVENT_TYPE:
        return PermissionGrantAuditAction.REVOKED
    raise PermissionValidationError("event type is not a permission grant audit event.")


def parse_permission_grant_audit_payload(payload: Mapping[str, Any]) -> Mapping[str, str]:
    if frozenset(payload) != PERMISSION_GRANT_AUDIT_PAYLOAD_FIELDS:
        raise PermissionValidationError(
            "permission grant audit payload fields do not match schema."
        )
    risk_class = validate_risk_class(payload["risk_class"])
    parsed = {
        "caller_plugin_id": _audit_required_text(
            "caller_plugin_id",
            payload["caller_plugin_id"],
        ),
        "capability_name": _audit_required_text(
            "capability_name",
            payload["capability_name"],
        ),
        "risk_class": risk_class.value,
    }
    return freeze_json_like(parsed)


def _audit_required_text(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise PermissionValidationError(f"{field_name} must be a string.")
    require_non_empty(field_name, value)
    return value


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


def validate_grant_status(value: PermissionGrantStatus | str) -> PermissionGrantStatus:
    if isinstance(value, PermissionGrantStatus):
        return value
    if isinstance(value, str):
        try:
            return PermissionGrantStatus(value)
        except ValueError as exc:
            raise PermissionValidationError("permission grant status is not supported.") from exc
    raise PermissionValidationError("permission grant status must be a string.")
