from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    validate_json_value,
)
from branespace.kernel.domain.secrets import SecretRef, SecretRefValidationError

SECRET_KEY_PARTS = ("api_key", "apikey", "password", "secret", "token", "credential")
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
    validate_secret_boundary(key, value)


def validate_secret_boundary(key: str, value: Any) -> None:
    if is_secret_key(key):
        require_secret_ref(value)
        return
    if is_secret_ref(value):
        return

    reject_nested_raw_secrets(value)


def reject_nested_raw_secrets(value: Any) -> None:
    if is_secret_ref(value):
        return

    if has_secret_ref_marker(value):
        require_secret_ref(value)
        return

    if isinstance(value, Mapping):
        for nested_key, nested_value in value.items():
            if is_secret_key(str(nested_key)):
                require_secret_ref(nested_value)
                continue
            reject_nested_raw_secrets(nested_value)
        return

    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        for nested_value in value:
            reject_nested_raw_secrets(nested_value)


def raise_raw_secret_value() -> None:
    raise SettingsValidationError(
        "secret-like settings must reference a secret, not store a raw value."
    )


def require_secret_ref(value: Any) -> None:
    try:
        SecretRef.from_settings_value(value)
    except SecretRefValidationError as exc:
        raise SettingsValidationError(
            "secret-like settings must reference a secret, not store a raw value."
        ) from exc


def has_secret_ref_marker(value: Any) -> bool:
    return isinstance(value, Mapping) and "secret_ref" in value


def is_secret_key(key: str) -> bool:
    lowered = key.lower()
    return any(part in lowered for part in SECRET_KEY_PARTS)


def is_secret_ref(value: Any) -> bool:
    try:
        SecretRef.from_settings_value(value)
    except SecretRefValidationError:
        return False
    return True
