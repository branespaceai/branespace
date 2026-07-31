from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class CapabilityBindingValidationError(ValueError):
    """Raised when capability binding contract data is invalid."""


class CapabilityBindingPlanState(StrEnum):
    READY = "ready"
    BLOCKED = "blocked"


class CapabilityRoleBindingState(StrEnum):
    SELECTED = "selected"
    OMITTED = "omitted"
    MISSING_REQUIRED = "missing_required"
    UNBOUND_REQUIRED = "unbound_required"
    AMBIGUOUS = "ambiguous"
    INVALID_PROVIDER = "invalid_provider"
    CAPABILITY_MISMATCH = "capability_mismatch"


@dataclass(frozen=True)
class CapabilityRoleBindingRequirement:
    capability_name: str
    provider_id: str | None = None
    required: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "capability_name",
            require_non_empty("capability_name", self.capability_name),
        )
        if self.provider_id is not None:
            object.__setattr__(
                self,
                "provider_id",
                require_non_empty("provider_id", self.provider_id),
            )
        if not isinstance(self.required, bool):
            raise CapabilityBindingValidationError("required must be a bool.")


@dataclass(frozen=True)
class CapabilityRoleBindingProvider:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider_id", require_non_empty("provider_id", self.provider_id))
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        object.__setattr__(
            self,
            "capability_name",
            require_non_empty("capability_name", self.capability_name),
        )
        object.__setattr__(self, "risk_class", require_non_empty("risk_class", self.risk_class))


@dataclass(frozen=True)
class CapabilityRoleBinding:
    state: CapabilityRoleBindingState
    reason: str
    capability_name: str
    required: bool
    requested_provider_id: str | None
    provider_count: int
    selected_provider: CapabilityRoleBindingProvider | None
    providers: tuple[CapabilityRoleBindingProvider, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.state, CapabilityRoleBindingState):
            raise CapabilityBindingValidationError("state must be a CapabilityRoleBindingState.")
        object.__setattr__(self, "reason", require_non_empty("reason", self.reason))
        object.__setattr__(
            self,
            "capability_name",
            require_non_empty("capability_name", self.capability_name),
        )
        if not isinstance(self.required, bool):
            raise CapabilityBindingValidationError("required must be a bool.")
        if self.requested_provider_id is not None:
            object.__setattr__(
                self,
                "requested_provider_id",
                require_non_empty("requested_provider_id", self.requested_provider_id),
            )
        if not isinstance(self.provider_count, int):
            raise CapabilityBindingValidationError("provider_count must be an int.")
        if self.provider_count < 0:
            raise CapabilityBindingValidationError("provider_count must not be negative.")
        if self.selected_provider is not None and not isinstance(
            self.selected_provider,
            CapabilityRoleBindingProvider,
        ):
            raise CapabilityBindingValidationError(
                "selected_provider must be a CapabilityRoleBindingProvider."
            )
        object.__setattr__(self, "providers", tuple(self.providers))
        for provider in self.providers:
            if not isinstance(provider, CapabilityRoleBindingProvider):
                raise CapabilityBindingValidationError(
                    "providers must contain CapabilityRoleBindingProvider values."
                )


@dataclass(frozen=True)
class CapabilityBindingPlan:
    """Read-only singleton-role selection diagnostics, never execution authority."""

    state: CapabilityBindingPlanState
    reason: str
    bindings: tuple[CapabilityRoleBinding, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.state, CapabilityBindingPlanState):
            raise CapabilityBindingValidationError("state must be a CapabilityBindingPlanState.")
        object.__setattr__(self, "reason", require_non_empty("reason", self.reason))
        object.__setattr__(self, "bindings", tuple(self.bindings))
        for binding in self.bindings:
            if not isinstance(binding, CapabilityRoleBinding):
                raise CapabilityBindingValidationError(
                    "bindings must contain CapabilityRoleBinding values."
                )


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise CapabilityBindingValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise CapabilityBindingValidationError(f"{field_name} must not be empty or padded.")
    return value
