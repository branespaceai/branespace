from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    validate_json_value,
)
from branespace.kernel.domain.substrate.secrets import (
    SecretValueValidationError,
    validate_secret_value_for_key,
)

SETTING_EVENT_TYPE = "kernel.setting.set"
SETTING_EVENT_SOURCE = "kernel.settings"


class SettingsValidationError(ValueError):
    """Raised when a setting cannot be written safely."""


@dataclass(frozen=True)
class Setting:
    scope_type: str
    scope_id: str
    key: str
    value: Any
    created_at: str
    updated_at: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "scope_type", require_non_empty("scope_type", self.scope_type))
        object.__setattr__(self, "scope_id", require_non_empty("scope_id", self.scope_id))
        object.__setattr__(self, "key", require_non_empty("key", self.key))
        object.__setattr__(self, "created_at", require_non_empty("created_at", self.created_at))
        object.__setattr__(self, "updated_at", require_non_empty("updated_at", self.updated_at))
        validate_setting_value(self.key, self.value)
        object.__setattr__(self, "value", freeze_json_like(self.value))


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise SettingsValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise SettingsValidationError(f"{field_name} must not be empty or padded.")
    return value


def validate_setting_value(key: str, value: Any) -> None:
    try:
        validate_json_value(value)
    except JsonValueValidationError as exc:
        raise SettingsValidationError("setting value must be JSON-compatible.") from exc
    try:
        validate_secret_value_for_key(key, value)
    except SecretValueValidationError as exc:
        raise SettingsValidationError(
            "secret-like settings must reference a secret, not store a raw value."
        ) from exc
