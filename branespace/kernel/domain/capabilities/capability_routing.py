from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class CapabilityRouteValidationError(ValueError):
    """Raised when capability route contract data is invalid."""


class CapabilityRouteState(StrEnum):
    NONE = "none"
    SELECTED = "selected"
    AMBIGUOUS = "ambiguous"
    INVALID_PROVIDER = "invalid_provider"
    CAPABILITY_MISMATCH = "capability_mismatch"


@dataclass(frozen=True)
class CapabilityRouteRequest:
    capability_name: str
    provider_id: str | None = None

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


@dataclass(frozen=True)
class CapabilityRouteProvider:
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
class CapabilityRouteDecision:
    state: CapabilityRouteState
    reason: str
    capability_name: str
    requested_provider_id: str | None
    provider_count: int
    selected_provider: CapabilityRouteProvider | None
    providers: tuple[CapabilityRouteProvider, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.state, CapabilityRouteState):
            raise CapabilityRouteValidationError("state must be a CapabilityRouteState.")
        object.__setattr__(self, "reason", require_non_empty("reason", self.reason))
        object.__setattr__(
            self,
            "capability_name",
            require_non_empty("capability_name", self.capability_name),
        )
        if self.requested_provider_id is not None:
            object.__setattr__(
                self,
                "requested_provider_id",
                require_non_empty("requested_provider_id", self.requested_provider_id),
            )
        if not isinstance(self.provider_count, int):
            raise CapabilityRouteValidationError("provider_count must be an int.")
        if self.provider_count < 0:
            raise CapabilityRouteValidationError("provider_count must not be negative.")
        if self.selected_provider is not None and not isinstance(
            self.selected_provider,
            CapabilityRouteProvider,
        ):
            raise CapabilityRouteValidationError(
                "selected_provider must be a CapabilityRouteProvider."
            )
        object.__setattr__(self, "providers", tuple(self.providers))
        for provider in self.providers:
            if not isinstance(provider, CapabilityRouteProvider):
                raise CapabilityRouteValidationError(
                    "providers must contain CapabilityRouteProvider values."
                )


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise CapabilityRouteValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise CapabilityRouteValidationError(f"{field_name} must not be empty or padded.")
    return value
