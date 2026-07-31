from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)


class CapabilityInvocationValidationError(ValueError):
    """Raised when capability invocation envelope data violates invariants."""


@dataclass(frozen=True)
class CapabilityInvocationRequestEnvelope:
    invocation_id: str
    command_name: str
    command_origin: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    selected_provider_id: str
    selected_provider_plugin_id: str
    selected_capability_name: str
    selected_risk_class: str
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "invocation_id",
            require_non_empty("invocation_id", self.invocation_id),
        )
        object.__setattr__(
            self,
            "command_name",
            require_non_empty("command_name", self.command_name),
        )
        object.__setattr__(
            self,
            "command_origin",
            require_non_empty("command_origin", self.command_origin),
        )
        object.__setattr__(
            self,
            "caller_plugin_id",
            require_non_empty("caller_plugin_id", self.caller_plugin_id),
        )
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
        object.__setattr__(
            self,
            "selected_provider_id",
            require_non_empty("selected_provider_id", self.selected_provider_id),
        )
        object.__setattr__(
            self,
            "selected_provider_plugin_id",
            require_non_empty(
                "selected_provider_plugin_id",
                self.selected_provider_plugin_id,
            ),
        )
        object.__setattr__(
            self,
            "selected_capability_name",
            require_non_empty("selected_capability_name", self.selected_capability_name),
        )
        object.__setattr__(
            self,
            "selected_risk_class",
            require_non_empty("selected_risk_class", self.selected_risk_class),
        )
        object.__setattr__(
            self,
            "payload",
            freeze_invocation_json_object("payload", self.payload),
        )


@dataclass(frozen=True)
class CapabilityInvocationResponseEnvelope:
    invocation_id: str
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    data: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "invocation_id",
            require_non_empty("invocation_id", self.invocation_id),
        )
        object.__setattr__(
            self,
            "provider_id",
            require_non_empty("provider_id", self.provider_id),
        )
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
        object.__setattr__(
            self,
            "data",
            freeze_invocation_json_object("data", self.data),
        )


def freeze_invocation_json_object(field_name: str, value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CapabilityInvocationValidationError(f"{field_name} must be a JSON object.")
    try:
        compatible_value = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise CapabilityInvocationValidationError(
            f"{field_name} must be JSON-compatible: {exc}"
        ) from exc
    if not isinstance(compatible_value, dict):
        raise CapabilityInvocationValidationError(f"{field_name} must be a JSON object.")
    return freeze_json_like(compatible_value)


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise CapabilityInvocationValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise CapabilityInvocationValidationError(f"{field_name} must not be empty or padded.")
    return value
